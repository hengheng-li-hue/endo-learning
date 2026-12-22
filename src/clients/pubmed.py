"""NCBI PubMed E-utilities 客户端：内异症机制与生殖安全双路文献检索（带真实 PMID 溯源）。"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET

import requests

from .http_utils import SnapshotClient

BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
ESEARCH_URL = f"{BASE_URL}/esearch.fcgi"
EFETCH_URL = f"{BASE_URL}/efetch.fcgi"
FAILURES = (requests.RequestException, ET.ParseError, ValueError, KeyError, TypeError, OSError)

# 无 API Key 时严格限速 <= 3 req/s；检测到环境变量 NCBI_API_KEY 自动提速至 ~8 req/s
_API_KEY = (os.environ.get("NCBI_API_KEY") or "").strip() or None
HTTP = SnapshotClient(min_interval_sec=0.12 if _API_KEY else 0.35)

REPRO_SAFETY_CLAUSE = (
    '(pregnancy OR teratogenicity OR "embryo toxicity" '
    'OR implantation OR ovulation OR fertility)'
)


def _with_auth(params: dict) -> dict:
    """若有 NCBI_API_KEY 则附带请求参数；注意不把敏感 Key 写入缓存键以外的返回结果。"""
    out = dict(params)
    if _API_KEY:
        out["api_key"] = _API_KEY
    return out


def _clean_text(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _snippet(text: str, max_len: int = 500) -> str:
    clean = _clean_text(text)
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3].rstrip() + "..."


def _extract_year(article_el: ET.Element) -> int | None:
    """从 PubMed XML 多个常见年份节点依次提取 4 位发表年份。"""
    paths = [
        ".//Journal/JournalIssue/PubDate/Year",
        ".//Journal/JournalIssue/PubDate/MedlineDate",
        ".//ArticleDate/Year",
    ]
    for path in paths:
        node = article_el.find(path)
        if node is not None and node.text:
            m = re.search(r"(19|20)\d{2}", node.text)
            if m:
                return int(m.group(0))
    return None


def _parse_efetch_xml(xml_text: str, fetched_at: str) -> list[dict]:
    """解析 efetch XML，返回含真实 pmid、标题、期刊、年份、摘要片段与链接的纯 JSON 列表。"""
    root = ET.fromstring(xml_text)
    records: list[dict] = []
    for art in root.findall(".//PubmedArticle"):
        pmid = _clean_text(art.findtext(".//MedlineCitation/PMID"))
        if not pmid:
            continue
        title_node = art.find(".//Article/ArticleTitle")
        title = _clean_text("".join(title_node.itertext())) if title_node is not None else ""
        journal = _clean_text(
            art.findtext(".//Article/Journal/ISOAbbreviation")
            or art.findtext(".//Article/Journal/Title")
        )
        abstract_parts = []
        for ab in art.findall(".//Article/Abstract/AbstractText"):
            label = (ab.attrib.get("Label") or "").strip()
            body = _clean_text("".join(ab.itertext()))
            if body:
                abstract_parts.append(f"{label}: {body}" if label else body)
        abstract_snippet = _snippet(" ".join(abstract_parts), max_len=500)
        records.append({
            "status": "ok",
            "pmid": pmid,
            "title": title,
            "journal": journal,
            "pub_year": _extract_year(art),
            "abstract_snippet": abstract_snippet,
            "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "source": EFETCH_URL,
            "fetched_at": fetched_at,
        })
    return records


def _search_pubmed(query: str, max_results: int, refresh: bool) -> list[dict]:
    if not query.strip() or max_results <= 0:
        return []
    try:
        esearch_params = _with_auth({
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": int(max_results),
            "sort": "relevance",
        })
        snap = HTTP.request_json("GET", ESEARCH_URL, params=esearch_params, refresh=refresh)
        idlist = (snap["payload"].get("esearchresult") or {}).get("idlist") or []
        if not idlist:
            return []

        efetch_params = _with_auth({
            "db": "pubmed",
            "id": ",".join(idlist),
            "retmode": "xml",
        })
        xml_snap = HTTP.request_text("GET", EFETCH_URL, params=efetch_params, refresh=refresh)
        parsed = _parse_efetch_xml(xml_snap["payload"], xml_snap["fetched_at"])
        # 按 esearch 相关性顺序对齐，保证与检索结果一一对应
        by_id = {row["pmid"]: row for row in parsed}
        return [by_id[pid] for pid in idlist if pid in by_id]
    except FAILURES as exc:
        return [{
            "status": "error",
            "query": query,
            "error": str(exc),
            "source": ESEARCH_URL,
        }]


def search_endo_literature(term: str, max_results: int = 8, refresh: bool = False) -> list[dict]:
    """检索药物或靶点与子宫内膜异位症（endometriosis）相关的 PubMed 文献。"""
    clean = (term or "").strip()
    if not clean:
        return []
    query = f'("{clean}") AND (endometriosis[Title/Abstract])'
    return _search_pubmed(query, max_results=max_results, refresh=refresh)


def search_repro_safety_literature(term: str, max_results: int = 8, refresh: bool = False) -> list[dict]:
    """检索药物或靶点与妊娠、致畸、胚胎毒性、着床、排卵及生育力相关的 PubMed 安全文献。"""
    clean = (term or "").strip()
    if not clean:
        return []
    query = f'("{clean}") AND {REPRO_SAFETY_CLAUSE}'
    return _search_pubmed(query, max_results=max_results, refresh=refresh)
