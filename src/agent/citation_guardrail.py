"""程序级引用真伪硬核验器（Citation Verification Guardrail，100% 确定性 Python，绝不依赖 LLM 自判）。

三重硬校验：
  1. 结构化字段白名单核验（cited_pmids / cited_ncts / cited_fda_set_ids）；
  2. 自由文本全字段正则扫雷（捕捉正文括号或顿号串中夹带的假 PMID / NCT / FDA set_id UUID）；
  3. 确定性红线与治疗模态防篡改核验（fs3_grade == locked_fs3_grade 且 recommended_modality == locked_modality）。

当 LangGraph 自愈回环重试达到上限仍存在越界编号或等级篡改时，触发 sanitize_report()
执行确定性清洗与锁死覆写，从工程底层保证最终对外输出假引用率严格为 0.0%。
"""
from __future__ import annotations

import copy
import re
from typing import Any

from .schemas import AuditReport, CitationWhitelist

# 匹配单个或顿号/逗号/斜杠串接的 PMID / PubMed 编号语境，例如：
#   "PMID: 99999999" / "PMID 28782224、38164347" / "PubMed 42818379、42668641"
_PMID_CONTEXT_RE = re.compile(
    r"\b(?:PMID|PubMed)\s*[:#：]?\s*(\d{6,9}(?:\s*[,，、/;&]\s*(?:(?:PMID|PubMed)\s*[:#：]?\s*)?\d{6,9})*)",
    flags=re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"\b\d{6,9}\b")
_NCT_RE = re.compile(r"\bNCT\d{8}\b", flags=re.IGNORECASE)
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    flags=re.IGNORECASE,
)

# 自由文本字段清单（逐一正则扫雷，防止正文偷藏编造编号）
PROSE_FIELDS: tuple[str, ...] = (
    "mechanism_summary",
    "clinical_trial_status",
    "repro_safety_assessment",
    "wet_lab_recommendation",
)


def _extract_whitelist(source: Any) -> CitationWhitelist:
    """支持直接传入 AuditState 字典、CitationWhitelist 实例或 verified_* 字典。"""
    if isinstance(source, CitationWhitelist):
        return source
    if isinstance(source, dict):
        return CitationWhitelist.from_verified_dict(source)
    return CitationWhitelist()


def _normalize_report_dict(report: AuditReport | dict[str, Any]) -> dict[str, Any]:
    if isinstance(report, AuditReport):
        return report.model_dump()
    if isinstance(report, dict):
        return copy.deepcopy(report)
    raise TypeError(f"report 必须为 AuditReport 或 dict，实际收到 {type(report).__name__}")


def scan_prose_citations(report_dict: dict[str, Any]) -> dict[str, list[str]]:
    """对报告所有自由文本字段及 limitations 列表做全量正则扫雷，提取全部提及的 PMID / NCT / UUID set_id。"""
    chunks: list[str] = []
    for field in PROSE_FIELDS:
        val = report_dict.get(field)
        if isinstance(val, str) and val.strip():
            chunks.append(val)
    for item in report_dict.get("limitations_and_uncertainties") or []:
        if isinstance(item, str) and item.strip():
            chunks.append(item)

    full_text = "\n".join(chunks)

    prose_pmids: list[str] = []
    seen_p: set[str] = set()
    for match in _PMID_CONTEXT_RE.finditer(full_text):
        for num in _DIGITS_RE.findall(match.group(1)):
            if num not in seen_p:
                seen_p.add(num)
                prose_pmids.append(num)

    prose_ncts: list[str] = []
    seen_n: set[str] = set()
    for raw_nct in _NCT_RE.findall(full_text):
        up = raw_nct.upper()
        if up not in seen_n:
            seen_n.add(up)
            prose_ncts.append(up)

    prose_set_ids: list[str] = []
    seen_s: set[str] = set()
    for raw_uuid in _UUID_RE.findall(full_text):
        low = raw_uuid.lower()
        if low not in seen_s:
            seen_s.add(low)
            prose_set_ids.append(low)

    return {
        "pmids": prose_pmids,
        "ncts": prose_ncts,
        "fda_set_ids": prose_set_ids,
    }


def verify_audit_report(
    report: AuditReport | dict[str, Any],
    whitelist_or_state: CitationWhitelist | dict[str, Any],
    *,
    locked_fs3_grade: str | None = None,
    locked_modality: str | None = None,
) -> dict[str, Any]:
    """执行三重确定性硬核验，返回详细核验报告（含精确越界 ID 列表与防篡改标志）。"""
    raw_dict = _normalize_report_dict(report)
    wl = _extract_whitelist(whitelist_or_state)

    # 若未显式传 locked_*，自动尝试从 AuditState 中读取
    if locked_fs3_grade is None and isinstance(whitelist_or_state, dict):
        locked_fs3_grade = whitelist_or_state.get("locked_fs3_grade")
    if locked_modality is None and isinstance(whitelist_or_state, dict):
        locked_modality = whitelist_or_state.get("locked_modality")

    # 统一清洗结构化引用字段（兼容未先经 Pydantic 校验的裸字典）
    norm_report = AuditReport.model_validate(raw_dict)
    report_dict = norm_report.model_dump()

    wl_pmids = set(wl.pmids)
    wl_ncts = {x.upper() for x in wl.ncts}
    wl_sets = {x.lower() for x in wl.fda_set_ids}

    errors: list[str] = []

    # --- 第 1 重：结构化引用字段白名单核验 ---
    bad_field_pmids = [p for p in norm_report.cited_pmids if p not in wl_pmids]
    bad_field_ncts = [n for n in norm_report.cited_ncts if n.upper() not in wl_ncts]
    bad_field_sets = [s for s in norm_report.cited_fda_set_ids if s.lower() not in wl_sets]

    if bad_field_pmids:
        errors.append(
            f"[结构化字段假 PMID] cited_pmids 含未在工具白名单中的编号：{bad_field_pmids}"
        )
    if bad_field_ncts:
        errors.append(
            f"[结构化字段假 NCT] cited_ncts 含未在工具白名单中的编号：{bad_field_ncts}"
        )
    if bad_field_sets:
        errors.append(
            f"[结构化字段假 FDA set_id] cited_fda_set_ids 含未在工具白名单中的编号：{bad_field_sets}"
        )

    # --- 第 2 重：自由文本全字段正则扫雷 ---
    prose_hits = scan_prose_citations(report_dict)
    bad_prose_pmids = [p for p in prose_hits["pmids"] if p not in wl_pmids]
    bad_prose_ncts = [n for n in prose_hits["ncts"] if n.upper() not in wl_ncts]
    bad_prose_sets = [s for s in prose_hits["fda_set_ids"] if s.lower() not in wl_sets]

    if bad_prose_pmids:
        errors.append(
            f"[正文偷藏假 PMID] 正文文本出现未在工具白名单中的 PMID：{bad_prose_pmids}"
        )
    if bad_prose_ncts:
        errors.append(
            f"[正文偷藏假 NCT] 正文文本出现未在工具白名单中的 NCT：{bad_prose_ncts}"
        )
    if bad_prose_sets:
        errors.append(
            f"[正文偷藏假 FDA set_id] 正文文本出现未在工具白名单中的 set_id：{bad_prose_sets}"
        )

    # --- 第 3 重：红线与治疗模态防篡改核验 ---
    grade_tampered = bool(locked_fs3_grade and norm_report.fs3_grade != locked_fs3_grade)
    modality_tampered = bool(locked_modality and norm_report.recommended_modality != locked_modality)
    if grade_tampered:
        errors.append(
            f"[红线等级篡改] 报告 fs3_grade='{norm_report.fs3_grade}' 与确定性锁死等级 "
            f"locked_fs3_grade='{locked_fs3_grade}' 不一致，禁止改写！"
        )
    if modality_tampered:
        errors.append(
            f"[治疗模态篡改] 报告 recommended_modality='{norm_report.recommended_modality}' 与确定性锁死模态 "
            f"locked_modality='{locked_modality}' 不一致，必须逐字一致！"
        )

    all_bad_pmids = sorted(set(bad_field_pmids) | set(bad_prose_pmids))
    all_bad_ncts = sorted(set(bad_field_ncts) | set(bad_prose_ncts))
    all_bad_sets = sorted(set(bad_field_sets) | set(bad_prose_sets))

    hallucinated_ids = (
        [f"PMID:{p}" for p in all_bad_pmids]
        + [f"NCT:{n}" for n in all_bad_ncts]
        + [f"FDA_SET_ID:{s}" for s in all_bad_sets]
    )

    verified_cited = (
        len([p for p in norm_report.cited_pmids if p in wl_pmids])
        + len([n for n in norm_report.cited_ncts if n.upper() in wl_ncts])
        + len([s for s in norm_report.cited_fda_set_ids if s.lower() in wl_sets])
    )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "hallucinated_ids": hallucinated_ids,
        "hallucinated_pmids": all_bad_pmids,
        "hallucinated_ncts": all_bad_ncts,
        "hallucinated_fda_set_ids": all_bad_sets,
        "grade_tampered": grade_tampered,
        "modality_tampered": modality_tampered,
        "verified_citation_count": verified_cited,
        "prose_citation_scan": prose_hits,
    }


def _scrub_prose_text(
    text: str,
    *,
    bad_pmids: set[str],
    bad_ncts: set[str],
    bad_sets: set[str],
) -> str:
    """从单段正文中精准剔除全部未接地假编号，保留其余合法科研论述。"""
    cleaned = text

    if bad_pmids:
        def _replace_pmid_group(m: re.Match) -> str:
            full = m.group(0)
            nums = _DIGITS_RE.findall(m.group(1))
            kept = [n for n in nums if n not in bad_pmids]
            if len(kept) == len(nums):
                return full
            if not kept:
                return "[未核验PMID已剔除]"
            prefix = full[: full.find(m.group(1))]
            return f"{prefix}{'、'.join(kept)}"

        cleaned = _PMID_CONTEXT_RE.sub(_replace_pmid_group, cleaned)

    if bad_ncts:
        cleaned = _NCT_RE.sub(
            lambda m: "[未核验NCT已剔除]" if m.group(0).upper() in bad_ncts else m.group(0),
            cleaned,
        )

    if bad_sets:
        cleaned = _UUID_RE.sub(
            lambda m: "[未核验set_id已剔除]" if m.group(0).lower() in bad_sets else m.group(0),
            cleaned,
        )

    return cleaned


def sanitize_report(
    report: AuditReport | dict[str, Any],
    whitelist_or_state: CitationWhitelist | dict[str, Any],
    *,
    locked_fs3_grade: str | None = None,
    locked_modality: str | None = None,
) -> dict[str, Any]:
    """确定性终极清洗兜底：剔除全部未接地 ID（字段 + 正文）并强制覆写锁死等级与模态。"""
    raw_dict = _normalize_report_dict(report)
    wl = _extract_whitelist(whitelist_or_state)

    if locked_fs3_grade is None and isinstance(whitelist_or_state, dict):
        locked_fs3_grade = whitelist_or_state.get("locked_fs3_grade")
    if locked_modality is None and isinstance(whitelist_or_state, dict):
        locked_modality = whitelist_or_state.get("locked_modality")

    check = verify_audit_report(
        raw_dict,
        wl,
        locked_fs3_grade=locked_fs3_grade,
        locked_modality=locked_modality,
    )
    sanitized = AuditReport.model_validate(raw_dict).model_dump()

    wl_pmids = set(wl.pmids)
    wl_ncts = {x.upper() for x in wl.ncts}
    wl_sets = {x.lower() for x in wl.fda_set_ids}

    sanitized["cited_pmids"] = [p for p in sanitized["cited_pmids"] if p in wl_pmids]
    sanitized["cited_ncts"] = [n for n in sanitized["cited_ncts"] if n.upper() in wl_ncts]
    sanitized["cited_fda_set_ids"] = [
        s for s in sanitized["cited_fda_set_ids"] if s.lower() in wl_sets
    ]

    bad_pmids = set(check["hallucinated_pmids"])
    bad_ncts = {x.upper() for x in check["hallucinated_ncts"]}
    bad_sets = {x.lower() for x in check["hallucinated_fda_set_ids"]}

    if bad_pmids or bad_ncts or bad_sets:
        for field in PROSE_FIELDS:
            if isinstance(sanitized.get(field), str):
                sanitized[field] = _scrub_prose_text(
                    sanitized[field],
                    bad_pmids=bad_pmids,
                    bad_ncts=bad_ncts,
                    bad_sets=bad_sets,
                )
        sanitized["limitations_and_uncertainties"] = [
            _scrub_prose_text(
                item,
                bad_pmids=bad_pmids,
                bad_ncts=bad_ncts,
                bad_sets=bad_sets,
            )
            for item in sanitized["limitations_and_uncertainties"]
        ]

    if locked_fs3_grade:
        sanitized["fs3_grade"] = locked_fs3_grade
    if locked_modality:
        sanitized["recommended_modality"] = locked_modality

    if not check["passed"]:
        note = (
            "[护栏已执行确定性清洗] 已自动剔除未在工具白名单中的编号并锁定确定性 FS3/模态结论。"
        )
        if note not in sanitized["limitations_and_uncertainties"]:
            sanitized["limitations_and_uncertainties"].append(note)

    # 清洗后再过一次 Pydantic 校验，确保输出严格合规
    return AuditReport.model_validate(sanitized).model_dump()


def make_verify_citations_node(max_retries: int = 2):
    """构造挂载于 LangGraph 出口的确定性引用硬核验节点（支持最多 max_retries 次自愈回跳）。"""
    limit = max(0, int(max_retries))

    def node_verify_citations(state: dict[str, Any]) -> dict[str, Any]:
        draft = state.get("draft_report") or {}
        retry_count = int(state.get("retry_count") or 0)
        traces = list(state.get("trace") or [])

        check = verify_audit_report(draft, state)
        if check["passed"]:
            traces.append(
                {
                    "step_name": "step5_citation_guardrail",
                    "tool_name": "citation_guardrail.verify_audit_report",
                    "status": "ok",
                    "latency_sec": 0.0,
                    "summary": (
                        f"PASSED (hallucinated=0, verified_citations={check['verified_citation_count']}, "
                        f"retries_used={retry_count})"
                    ),
                    "arguments": {"retry_count": retry_count},
                    "error": None,
                }
            )
            return {
                "verification_passed": True,
                "verification_errors": [],
                "verification_report": check,
                "guardrail_sanitized": False,
                "trace": traces,
            }

        if retry_count < limit:
            next_retry = retry_count + 1
            traces.append(
                {
                    "step_name": "step5_citation_guardrail",
                    "tool_name": "citation_guardrail.verify_audit_report",
                    "status": "error",
                    "latency_sec": 0.0,
                    "summary": (
                        f"FAILED -> trigger retry {next_retry}/{limit} "
                        f"(hallucinated={check['hallucinated_ids']}, "
                        f"grade_tampered={check['grade_tampered']}, "
                        f"modality_tampered={check['modality_tampered']})"
                    ),
                    "arguments": {"retry_count": next_retry},
                    "error": "; ".join(check["errors"]),
                }
            )
            return {
                "verification_passed": False,
                "verification_errors": check["errors"],
                "verification_report": check,
                "retry_count": next_retry,
                "guardrail_sanitized": False,
                "trace": traces,
            }

        # 已达最大重试上限 -> 触发确定性 sanitize_report 强制归零假引用并覆写锁死裁决
        cleaned = sanitize_report(draft, state)
        post_check = verify_audit_report(cleaned, state)
        traces.append(
            {
                "step_name": "step5_citation_guardrail",
                "tool_name": "citation_guardrail.sanitize_report",
                "status": "ok",
                "latency_sec": 0.0,
                "summary": (
                    f"SANITIZED after {retry_count} retries "
                    f"(removed={check['hallucinated_ids']}, post_hallucinated={post_check['hallucinated_ids']})"
                ),
                "arguments": {"retry_count": retry_count},
                "error": None,
            }
        )
        return {
            "draft_report": cleaned,
            "verification_passed": bool(post_check["passed"]),
            "verification_errors": list(post_check["errors"]),
            "verification_report": post_check,
            "guardrail_sanitized": True,
            "trace": traces,
        }

    return node_verify_citations


def route_after_verification(state: dict[str, Any]) -> str:
    """LangGraph 条件路由函数：核验未通过且尚未清洗终结时回跳重写，否则直达 END。"""
    if state.get("verification_passed") or state.get("guardrail_sanitized"):
        return "end"
    return "retry"
