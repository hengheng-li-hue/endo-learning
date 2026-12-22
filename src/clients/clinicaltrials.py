"""ClinicalTrials.gov API v2 客户端：抓取内异症临床试验状态、终止原因与妊娠排除标记。"""
from __future__ import annotations

import re

import requests

from .http_utils import SnapshotClient

URL = "https://clinicaltrials.gov/api/v2/studies"
HTTP = SnapshotClient(min_interval_sec=0.30)
FAILURES = (requests.RequestException, ValueError, KeyError, TypeError, OSError)

# 检测入排标准中是否提及妊娠、哺乳或避孕排除要求
PREGNANCY_EXCLUSION_RE = re.compile(
    r"\b(?:pregnan(?:t|cy)|breast[\s-]*feeding|lactat(?:ing|ion)|"
    r"contracepti(?:on|ve)|childbearing\s+potential|positive\s+pregnancy\s+test)\b",
    flags=re.IGNORECASE,
)


def _to_int(val) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def search_trials(
    intervention: str,
    condition: str = "endometriosis",
    max_results: int = 10,
    refresh: bool = False,
) -> list[dict]:
    """按干预药物与适应症查询 ClinicalTrials.gov v2 临床试验，返回真实 NCT 编号与终止原因。"""
    intr = (intervention or "").strip()
    cond = (condition or "").strip()
    if not intr or max_results <= 0:
        return []

    params = {
        "query.intr": intr,
        "pageSize": int(max_results),
        "format": "json",
    }
    if cond:
        params["query.cond"] = cond

    try:
        snap = HTTP.request_json("GET", URL, params=params, refresh=refresh)
        studies = snap["payload"].get("studies") or []
        results: list[dict] = []
        for study in studies:
            proto = study.get("protocolSection") or {}
            ident = proto.get("identificationModule") or {}
            status_mod = proto.get("statusModule") or {}
            design_mod = proto.get("designModule") or {}
            elig_mod = proto.get("eligibilityModule") or {}

            nct_id = ident.get("nctId")
            if not nct_id:
                continue

            criteria_text = elig_mod.get("eligibilityCriteria") or ""
            enrollment = _to_int((design_mod.get("enrollmentInfo") or {}).get("count"))
            why_stopped = status_mod.get("whyStopped")
            if isinstance(why_stopped, str):
                why_stopped = re.sub(r"\s+", " ", why_stopped).strip() or None

            results.append({
                "status": "ok",
                "nct_id": nct_id,
                "brief_title": ident.get("briefTitle"),
                "overall_status": status_mod.get("overallStatus"),
                "phases": list(design_mod.get("phases") or []),
                "enrollment": enrollment,
                "why_stopped": why_stopped,
                "start_date": (status_mod.get("startDateStruct") or {}).get("date"),
                "completion_date": (status_mod.get("completionDateStruct") or {}).get("date"),
                "mentions_pregnancy_exclusion": bool(PREGNANCY_EXCLUSION_RE.search(criteria_text)),
                "trial_url": f"https://clinicaltrials.gov/study/{nct_id}",
                "source": URL,
                "fetched_at": snap["fetched_at"],
            })
        return results
    except FAILURES as exc:
        return [{
            "status": "error",
            "query": {"intervention": intr, "condition": cond},
            "error": str(exc),
            "source": URL,
        }]
