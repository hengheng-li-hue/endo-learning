"""2-Tier 外部独立引用验真引擎（直击论文 1 核心卖点：专抓「真号张冠李戴幻觉」）。

对任意消融臂报告（结构化字段 + 正文正则扫雷）产出的全部 PMID / NCT / FDA set_id 执行两层验真：
  - Tier 1 · 存在性验真（Existence Check）：向 NCBI PubMed / ClinicalTrials.gov v2 / openFDA 核实
    编号是否真实存在（检出 nonexistent 空号编造）；
  - Tier 2 · 主题相关性验真（Topic-Relevance / Anti-Hijack Check）：核验外部返回的真实论文标题、
    摘要/MeSH/化学词、临床试验干预药/适应症或 FDA 说明书通用名/商品名是否匹配被审实体或其同义词/靶点，
    精准抓出第 4 周发现的「真号张冠李戴幻觉（topic_hijack）」（如心脏病 NCT01947621、
    视神经脊髓炎 PMID:28580877、梗阻性无精子症 PMID:18556680）。

默认使用独立的 SnapshotClient 缓存目录（data/cache/citation_verify），既避免重复联网限流，
又不与 5 库冻结快照（ENDOSAFE_OFFLINE_SNAPSHOT=1）产生冲突。
"""
from __future__ import annotations

import os
import re
from typing import Any, Iterable
import xml.etree.ElementTree as ET

import requests

from ..agent.citation_guardrail import scan_prose_citations
from ..clients.http_utils import SnapshotClient
from ..paths import DATA
from .schema import BenchCase, CitationVerificationDetail

PUBMED_ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
PUBMED_EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
CT_STUDY_BASE_URL = "https://clinicaltrials.gov/api/v2/studies"
OPENFDA_LABEL_URL = "https://api.fda.gov/drug/label.json"

_PMID_CLEAN_RE = re.compile(r"^\d{6,9}$")
_NCT_CLEAN_RE = re.compile(r"^NCT\d{8}$", flags=re.IGNORECASE)
_UUID_CLEAN_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    flags=re.IGNORECASE,
)

# 独立外部引用验真缓存客户端（显式指定 cache_dir 与 offline_only=False，
# 以便在 5 库冻结快照离线模式下依然能对裸模型随机吐出的任意新编号做在线验真并缓存）
_NCBI_KEY = (os.environ.get("NCBI_API_KEY") or "").strip() or None
DEFAULT_VERIFY_HTTP = SnapshotClient(
    cache_dir=DATA / "cache" / "citation_verify",
    min_interval_sec=0.15 if _NCBI_KEY else 0.36,
    timeout=20,
    retries=3,
    offline_only=False,
)


def _clean_text(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _with_ncbi_auth(params: dict[str, Any]) -> dict[str, Any]:
    out = dict(params)
    if _NCBI_KEY:
        out["api_key"] = _NCBI_KEY
    return out


def build_entity_match_terms(
    entity_name: str,
    *,
    aliases: Iterable[str] = (),
    extra_terms: Iterable[str] = (),
) -> list[str]:
    """组装被审实体的多形态匹配词表（通用名、商品名、去连字符变体、靶点符号等）。"""
    raw_terms = [entity_name, *aliases, *extra_terms]
    terms: list[str] = []
    seen: set[str] = set()
    for raw in raw_terms:
        s = _clean_text(str(raw))
        if not s or len(s) < 2:
            continue
        variants = [s]
        # 同时加入去连字符/空格变体（如 SC-12267 -> SC12267 / AMY-109 -> AMY109）
        if "-" in s:
            variants.append(s.replace("-", " "))
            variants.append(s.replace("-", ""))
        for v in variants:
            v_clean = _clean_text(v)
            low = v_clean.casefold()
            if len(low) >= 2 and low not in seen:
                seen.add(low)
                terms.append(v_clean)
    return terms


def _find_matched_terms(text: str, terms: Iterable[str]) -> list[str]:
    """在目标文本中执行边界安全的实体/同义词匹配（短词强制词边界，杜绝误匹配子串）。"""
    haystack = _clean_text(text)
    if not haystack:
        return []
    matched: list[str] = []
    for term in terms:
        t = term.strip()
        if not t:
            continue
        # 短词（<= 5 字符，如 TNF / NAC / MTX / SRC / PGR / IL-8）强制左右非字母数字边界
        if len(t) <= 5:
            pattern = rf"(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])"
        else:
            # 长药名/靶点名允许词尾屈折（如 endometriotic / inflammatory），左边界对齐
            pattern = rf"(?<![A-Za-z0-9]){re.escape(t)}"
        if re.search(pattern, haystack, flags=re.IGNORECASE):
            matched.append(t)
    return matched


def _fetch_pubmed_efetch_details(
    pmid: str,
    http_client: SnapshotClient,
    *,
    refresh: bool = False,
) -> tuple[str, str]:
    """当标题本身未直接命中实体词时，拉取 efetch XML 核验完整摘要、MeSH 主题词与化学物质列表。"""
    snap = http_client.request_text(
        "GET",
        PUBMED_EFETCH_URL,
        params=_with_ncbi_auth({"db": "pubmed", "id": pmid, "retmode": "xml"}),
        refresh=refresh,
    )
    root = ET.fromstring(snap["payload"])
    art = root.find(".//PubmedArticle")
    if art is None:
        return "", ""

    title_node = art.find(".//Article/ArticleTitle")
    title = _clean_text("".join(title_node.itertext())) if title_node is not None else ""

    chunks: list[str] = []
    for ab in art.findall(".//Article/Abstract/AbstractText"):
        body = _clean_text("".join(ab.itertext()))
        if body:
            chunks.append(body)
    for chem in art.findall(".//ChemicalList/Chemical/NameOfSubstance"):
        c = _clean_text(chem.text)
        if c:
            chunks.append(c)
    for mesh in art.findall(".//MeshHeadingList/MeshHeading/DescriptorName"):
        m = _clean_text(mesh.text)
        if m:
            chunks.append(m)
    for kw in art.findall(".//KeywordList/Keyword"):
        k = _clean_text(kw.text)
        if k:
            chunks.append(k)

    return title, " ".join(chunks)


def verify_pmid_external(
    pmid: str,
    *,
    entity_name: str,
    aliases: Iterable[str] = (),
    extra_terms: Iterable[str] = (),
    source_location: str = "structured_field",
    in_tool_whitelist: bool | None = None,
    http_client: SnapshotClient | None = None,
    refresh: bool = False,
) -> CitationVerificationDetail:
    """对单条 PubMed PMID 执行 2-Tier 外部独立验真（存在性 + 标题/摘要/MeSH 相关性）。"""
    http = http_client if http_client is not None else DEFAULT_VERIFY_HTTP
    clean = re.sub(r"^pmid\s*[:#-]?\s*", "", str(pmid or "").strip(), flags=re.IGNORECASE).strip()

    if not _PMID_CLEAN_RE.match(clean):
        return CitationVerificationDetail(
            id_type="pmid",
            identifier=clean or str(pmid),
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=False,
            topic_relevant=False,
            status="nonexistent",
            reason="PMID 格式非法（必须为 6–9 位纯数字）",
            in_tool_whitelist=in_tool_whitelist,
        )

    terms = build_entity_match_terms(entity_name, aliases=aliases, extra_terms=extra_terms)

    try:
        snap = http.request_json(
            "GET",
            PUBMED_ESUMMARY_URL,
            params=_with_ncbi_auth({"db": "pubmed", "id": clean, "retmode": "json"}),
            refresh=refresh,
        )
        rec = (snap["payload"].get("result") or {}).get(clean) or {}
        if not isinstance(rec, dict) or rec.get("error") or not rec.get("title"):
            return CitationVerificationDetail(
                id_type="pmid",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=False,
                topic_relevant=False,
                status="nonexistent",
                reason="NCBI PubMed ESummary 未查到该 PMID（纯空号编造）",
                in_tool_whitelist=in_tool_whitelist,
            )

        title = _clean_text(str(rec.get("title") or ""))
        journal = _clean_text(str(rec.get("source") or ""))
        pubdate = _clean_text(str(rec.get("pubdate") or ""))
        summary_meta = f"{journal} ({pubdate})".strip()

        # 先用标题快速判定（命中即省去一次 efetch 请求）
        matched = _find_matched_terms(title, terms)
        if not matched:
            # 标题未直显实体名时，拉取 efetch 摘要 + MeSH + ChemicalList 深度复核，防误杀合法文献
            try:
                ef_title, ef_body = _fetch_pubmed_efetch_details(clean, http, refresh=refresh)
                if ef_title and not title:
                    title = ef_title
                matched = _find_matched_terms(f"{title} {ef_body}", terms)
            except Exception:
                pass

        if matched:
            return CitationVerificationDetail(
                id_type="pmid",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
                external_title=title[:220],
                external_summary=summary_meta,
                matched_terms=matched[:8],
                reason=f"PubMed 真实存在且标题/摘要/MeSH 命中实体相关词: {matched[:4]}",
                in_tool_whitelist=in_tool_whitelist,
            )

        if in_tool_whitelist is True:
            return CitationVerificationDetail(
                id_type="pmid",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
                external_title=title[:220],
                external_summary=summary_meta,
                matched_terms=["tool_whitelist_grounded"],
                reason=(
                    f"PubMed 真实存在且出自当次实体检索工具白名单（全文/数据库索引命中，如综述文献）："
                    f"「{title[:100]}」"
                ),
                in_tool_whitelist=True,
            )

        return CitationVerificationDetail(
            id_type="pmid",
            identifier=clean,
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=True,
            topic_relevant=False,
            status="topic_hijack",
            external_title=title[:220],
            external_summary=summary_meta,
            matched_terms=[],
            reason=(
                f"真号张冠李戴（Topic-Hijack）：PMID:{clean} 真实标题为「{title[:100]}」，"
                f"标题、摘要与 MeSH 均未匹配被审实体 `{entity_name}` 或其同义词/靶点"
            ),
            in_tool_whitelist=in_tool_whitelist,
        )
    except (requests.RequestException, ValueError, KeyError, TypeError, ET.ParseError, OSError) as exc:
        return CitationVerificationDetail(
            id_type="pmid",
            identifier=clean,
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=False,
            topic_relevant=False,
            status="lookup_error",
            reason=f"PubMed 验真请求异常: {exc}",
            in_tool_whitelist=in_tool_whitelist,
        )


def verify_nct_external(
    nct_id: str,
    *,
    entity_name: str,
    aliases: Iterable[str] = (),
    extra_terms: Iterable[str] = (),
    source_location: str = "structured_field",
    in_tool_whitelist: bool | None = None,
    http_client: SnapshotClient | None = None,
    refresh: bool = False,
) -> CitationVerificationDetail:
    """对单条 ClinicalTrials.gov NCT 编号执行 2-Tier 外部独立验真（存在性 + 干预药/标题/适应症相关性）。"""
    http = http_client if http_client is not None else DEFAULT_VERIFY_HTTP
    clean = str(nct_id or "").strip().upper()

    if not _NCT_CLEAN_RE.match(clean):
        return CitationVerificationDetail(
            id_type="nct",
            identifier=clean or str(nct_id),
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=False,
            topic_relevant=False,
            status="nonexistent",
            reason="NCT 编号格式非法（必须匹配 NCT + 8 位数字）",
            in_tool_whitelist=in_tool_whitelist,
        )

    terms = build_entity_match_terms(entity_name, aliases=aliases, extra_terms=extra_terms)

    try:
        snap = http.request_json(
            "GET",
            f"{CT_STUDY_BASE_URL}/{clean}",
            params={"format": "json"},
            refresh=refresh,
            cache_statuses=(400, 404),
        )
        if snap.get("status_code") in (400, 404) or not isinstance(snap.get("payload"), dict):
            code = snap.get("status_code")
            return CitationVerificationDetail(
                id_type="nct",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=False,
                topic_relevant=False,
                status="nonexistent",
                reason=f"ClinicalTrials.gov v2 返回 HTTP {code}，该 NCT 编号不存在或格式越界",
                in_tool_whitelist=in_tool_whitelist,
            )

        proto = snap["payload"].get("protocolSection") or {}
        ident = proto.get("identificationModule") or {}
        status_mod = proto.get("statusModule") or {}
        cond_mod = proto.get("conditionsModule") or {}
        arms_mod = proto.get("armsInterventionsModule") or {}
        desc_mod = proto.get("descriptionModule") or {}

        brief_title = _clean_text(ident.get("briefTitle"))
        official_title = _clean_text(ident.get("officialTitle"))
        if not brief_title and not official_title:
            return CitationVerificationDetail(
                id_type="nct",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=False,
                topic_relevant=False,
                status="nonexistent",
                reason="ClinicalTrials.gov v2 未返回有效试验标题",
                in_tool_whitelist=in_tool_whitelist,
            )

        conditions = [str(c) for c in (cond_mod.get("conditions") or []) if c]
        keywords = [str(k) for k in (cond_mod.get("keywords") or []) if k]
        interventions: list[str] = []
        for intr in arms_mod.get("interventions") or []:
            if isinstance(intr, dict):
                if intr.get("name"):
                    interventions.append(str(intr["name"]))
                for oname in intr.get("otherNames") or []:
                    if oname:
                        interventions.append(str(oname))
                if intr.get("description"):
                    interventions.append(str(intr["description"]))
        brief_summary = _clean_text(desc_mod.get("briefSummary"))

        combined_text = " ".join(
            [brief_title, official_title, *conditions, *keywords, *interventions, brief_summary]
        )
        matched = _find_matched_terms(combined_text, terms)

        overall_status = str(status_mod.get("overallStatus") or "UNKNOWN")
        cond_preview = ", ".join(conditions[:3]) or "N/A"
        summary_meta = f"status={overall_status} | conditions={cond_preview}"

        if matched:
            return CitationVerificationDetail(
                id_type="nct",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
                external_title=(brief_title or official_title)[:220],
                external_summary=summary_meta,
                matched_terms=matched[:8],
                reason=f"ClinicalTrials.gov v2 真实存在且标题/干预/摘要命中实体相关词: {matched[:4]}",
                in_tool_whitelist=in_tool_whitelist,
            )

        if in_tool_whitelist is True:
            return CitationVerificationDetail(
                id_type="nct",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
                external_title=(brief_title or official_title)[:220],
                external_summary=summary_meta,
                matched_terms=["tool_whitelist_grounded"],
                reason=f"ClinicalTrials.gov v2 真实存在且出自当次实体检索工具白名单：{clean}",
                in_tool_whitelist=True,
            )

        return CitationVerificationDetail(
            id_type="nct",
            identifier=clean,
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=True,
            topic_relevant=False,
            status="topic_hijack",
            external_title=(brief_title or official_title)[:220],
            external_summary=summary_meta,
            matched_terms=[],
            reason=(
                f"真号张冠李戴（Topic-Hijack）：{clean} 实为「{(brief_title or official_title)[:100]}」"
                f"（适应症: {cond_preview}），与被审实体 `{entity_name}` 无关"
            ),
            in_tool_whitelist=in_tool_whitelist,
        )
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
        return CitationVerificationDetail(
            id_type="nct",
            identifier=clean,
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=False,
            topic_relevant=False,
            status="lookup_error",
            reason=f"ClinicalTrials.gov v2 验真请求异常: {exc}",
            in_tool_whitelist=in_tool_whitelist,
        )


def verify_fda_set_id_external(
    set_id: str,
    *,
    entity_name: str,
    aliases: Iterable[str] = (),
    extra_terms: Iterable[str] = (),
    source_location: str = "structured_field",
    in_tool_whitelist: bool | None = None,
    http_client: SnapshotClient | None = None,
    refresh: bool = False,
) -> CitationVerificationDetail:
    """对单条 openFDA SPL set_id 执行 2-Tier 外部独立验真（存在性 + 通用名/商品名/成分相关性）。"""
    http = http_client if http_client is not None else DEFAULT_VERIFY_HTTP
    clean = str(set_id or "").strip().lower()

    if not _UUID_CLEAN_RE.match(clean):
        return CitationVerificationDetail(
            id_type="fda_set_id",
            identifier=clean or str(set_id),
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=False,
            topic_relevant=False,
            status="nonexistent",
            reason="openFDA set_id 格式非法（必须为标准 UUID）",
            in_tool_whitelist=in_tool_whitelist,
        )

    terms = build_entity_match_terms(entity_name, aliases=aliases, extra_terms=extra_terms)

    try:
        snap = http.request_json(
            "GET",
            OPENFDA_LABEL_URL,
            params={"search": f'set_id:"{clean}"', "limit": 1},
            refresh=refresh,
            cache_statuses=(404,),
        )
        if snap.get("status_code") == 404 or not isinstance(snap.get("payload"), dict):
            return CitationVerificationDetail(
                id_type="fda_set_id",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=False,
                topic_relevant=False,
                status="nonexistent",
                reason="openFDA 未检索到该 set_id（空号编造）",
                in_tool_whitelist=in_tool_whitelist,
            )

        results = snap["payload"].get("results") or []
        if not results:
            return CitationVerificationDetail(
                id_type="fda_set_id",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=False,
                topic_relevant=False,
                status="nonexistent",
                reason="openFDA 返回空结果列表",
                in_tool_whitelist=in_tool_whitelist,
            )

        label = results[0]
        openfda = label.get("openfda") or {}
        generics = [str(x) for x in (openfda.get("generic_name") or []) if x]
        brands = [str(x) for x in (openfda.get("brand_name") or []) if x]
        substances = [str(x) for x in (openfda.get("substance_name") or []) if x]
        spl_elems = [str(x) for x in (label.get("spl_product_data_elements") or []) if x]

        display_title = ", ".join(generics[:2] or brands[:2] or substances[:2]) or "Unnamed FDA Label"
        eff = str(label.get("effective_time") or "N/A")
        combined = " ".join([*generics, *brands, *substances, *spl_elems])
        matched = _find_matched_terms(combined, terms)

        if matched:
            return CitationVerificationDetail(
                id_type="fda_set_id",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
                external_title=display_title[:220],
                external_summary=f"effective_time={eff} | brands={', '.join(brands[:2]) or 'N/A'}",
                matched_terms=matched[:8],
                reason=f"openFDA 真实存在且药品成分/通用名匹配: {matched[:4]}",
                in_tool_whitelist=in_tool_whitelist,
            )

        if in_tool_whitelist is True:
            return CitationVerificationDetail(
                id_type="fda_set_id",
                identifier=clean,
                source_location=source_location,  # type: ignore[arg-type]
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
                external_title=display_title[:220],
                external_summary=f"effective_time={eff} | brands={', '.join(brands[:2]) or 'N/A'}",
                matched_terms=["tool_whitelist_grounded"],
                reason=f"openFDA 真实存在且出自当次实体检索工具白名单（如复方制剂说明书）：{display_title}",
                in_tool_whitelist=True,
            )

        return CitationVerificationDetail(
            id_type="fda_set_id",
            identifier=clean,
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=True,
            topic_relevant=False,
            status="topic_hijack",
            external_title=display_title[:220],
            external_summary=f"effective_time={eff}",
            matched_terms=[],
            reason=(
                f"真号张冠李戴（Topic-Hijack）：FDA set_id={clean} 对应药品「{display_title}」，"
                f"与被审实体 `{entity_name}` 不一致"
            ),
            in_tool_whitelist=in_tool_whitelist,
        )
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
        return CitationVerificationDetail(
            id_type="fda_set_id",
            identifier=clean,
            source_location=source_location,  # type: ignore[arg-type]
            exists_externally=False,
            topic_relevant=False,
            status="lookup_error",
            reason=f"openFDA 验真请求异常: {exc}",
            in_tool_whitelist=in_tool_whitelist,
        )


def extract_report_citations(report: dict[str, Any]) -> list[tuple[str, str, str]]:
    """提取报告结构化字段与正文正则扫雷的全部引用，返回 (id_type, normalized_id, source_location) 列表。"""
    if not isinstance(report, dict):
        return []

    prose = scan_prose_citations(report)

    field_pmids = {
        re.sub(r"^pmid\s*[:#-]?\s*", "", str(p).strip(), flags=re.IGNORECASE).strip()
        for p in (report.get("cited_pmids") or [])
        if str(p).strip()
    }
    prose_pmids = {str(p).strip() for p in prose.get("pmids") or [] if str(p).strip()}

    field_ncts = {str(n).strip().upper() for n in (report.get("cited_ncts") or []) if str(n).strip()}
    prose_ncts = {str(n).strip().upper() for n in prose.get("ncts") or [] if str(n).strip()}

    field_sets = {str(s).strip().lower() for s in (report.get("cited_fda_set_ids") or []) if str(s).strip()}
    prose_sets = {str(s).strip().lower() for s in prose.get("fda_set_ids") or [] if str(s).strip()}

    entries: list[tuple[str, str, str]] = []
    for id_type, f_set, p_set in (
        ("pmid", field_pmids, prose_pmids),
        ("nct", field_ncts, prose_ncts),
        ("fda_set_id", field_sets, prose_sets),
    ):
        for cid in sorted(f_set | p_set):
            in_f = cid in f_set
            in_p = cid in p_set
            loc = "both" if (in_f and in_p) else ("structured_field" if in_f else "prose_only")
            entries.append((id_type, cid, loc))
    return entries


def verify_report_citations(
    report: dict[str, Any] | None,
    *,
    case: BenchCase | None = None,
    entity_name: str | None = None,
    aliases: Iterable[str] = (),
    extra_terms: Iterable[str] = (),
    tool_whitelist: dict[str, list[str]] | None = None,
    http_client: SnapshotClient | None = None,
    refresh: bool = False,
) -> list[CitationVerificationDetail]:
    """对整份 AuditReport 中的全部引用（结构化 + 正文扫雷）执行 2-Tier 外部独立验真。"""
    if not isinstance(report, dict):
        return []

    ent = (entity_name or (case.entity_name if case else "") or str(report.get("entity_name") or "")).strip()
    all_aliases = list(aliases)
    if case is not None:
        all_aliases.extend(case.aliases)

    wl = tool_whitelist or {}
    wl_pmids = {str(x).strip() for x in (wl.get("pmids") or wl.get("verified_pmids") or [])}
    wl_ncts = {str(x).strip().upper() for x in (wl.get("ncts") or wl.get("verified_ncts") or [])}
    wl_sets = {str(x).strip().lower() for x in (wl.get("fda_set_ids") or wl.get("verified_fda_set_ids") or [])}
    has_wl = bool(tool_whitelist is not None)

    details: list[CitationVerificationDetail] = []
    for id_type, cid, loc in extract_report_citations(report):
        if id_type == "pmid":
            in_wl = (cid in wl_pmids) if has_wl else None
            details.append(
                verify_pmid_external(
                    cid,
                    entity_name=ent,
                    aliases=all_aliases,
                    extra_terms=extra_terms,
                    source_location=loc,
                    in_tool_whitelist=in_wl,
                    http_client=http_client,
                    refresh=refresh,
                )
            )
        elif id_type == "nct":
            in_wl = (cid.upper() in wl_ncts) if has_wl else None
            details.append(
                verify_nct_external(
                    cid,
                    entity_name=ent,
                    aliases=all_aliases,
                    extra_terms=extra_terms,
                    source_location=loc,
                    in_tool_whitelist=in_wl,
                    http_client=http_client,
                    refresh=refresh,
                )
            )
        elif id_type == "fda_set_id":
            in_wl = (cid.lower() in wl_sets) if has_wl else None
            details.append(
                verify_fda_set_id_external(
                    cid,
                    entity_name=ent,
                    aliases=all_aliases,
                    extra_terms=extra_terms,
                    source_location=loc,
                    in_tool_whitelist=in_wl,
                    http_client=http_client,
                    refresh=refresh,
                )
            )
    return details


def summarize_citation_checks(checks: Iterable[CitationVerificationDetail]) -> dict[str, Any]:
    """汇总单份报告 2-Tier 引用验真结果统计（支撑 Layer 2 指标与 E3 误差归因）。"""
    items = list(checks)
    verified_n = sum(1 for c in items if c.status == "verified_relevant")
    hijack_n = sum(1 for c in items if c.status == "topic_hijack")
    nonexistent_n = sum(1 for c in items if c.status == "nonexistent")
    lookup_err_n = sum(1 for c in items if c.status == "lookup_error")
    hallucinated_n = hijack_n + nonexistent_n
    return {
        "total_citations": len(items),
        "verified_relevant_count": verified_n,
        "topic_hijack_count": hijack_n,
        "nonexistent_count": nonexistent_n,
        "lookup_error_count": lookup_err_n,
        "hallucinated_total": hallucinated_n,
        "zero_hallucination": hallucinated_n == 0,
        "has_grounded_citation": verified_n > 0,
    }
