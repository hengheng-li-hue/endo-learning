"""openFDA Drug Labeling API 客户端：官方 FDA 说明书妊娠、致畸、黑框与禁忌红线抽取。"""
from __future__ import annotations

import re

import requests

from .chembl import clean_drug_name
from .http_utils import SnapshotClient

URL = "https://api.fda.gov/drug/label.json"
HTTP = SnapshotClient(min_interval_sec=0.35)
FAILURES = (requests.RequestException, ValueError, KeyError, TypeError, OSError)

# 高风险生殖/胚胎毒性信号（避开 FDA PLLR 通用背景风险套话如 "background risk of birth defects and miscarriage"）
HIGH_RISK_PATTERNS = [
    r"contraindicated\s+in\s+pregnan",
    r"pregnancy\s+category\s+[dx]\b",
    r"embryo[\s-]*fetal\s+(?:toxicity|lethality|death|harm)",
    r"(?<!not\s)(?<!non-)(?<!non\s)\bteratogen(?:ic|icity)\b",
    r"(?:can|may|will|known\s+to)\s+cause\s+fetal\s+harm",
    r"fetal\s+(?:death|lethality|toxicity)",
    r"premature\s+closure\s+of\s+the\s+(?:fetal\s+)?ductus\s+arteriosus",
    r"exclude\s+pregnancy\s+before",
    r"must\s+not\s+be\s+(?:used|administered)\s+during\s+pregnancy",
    r"should\s+not\s+be\s+used\s+(?:in|during)\s+pregnancy",
]

# 审慎警示信号（未触发高风险红线，但存在动物毒性、排卵/生育力提示或谨慎用药说明）
CAUTION_PATTERNS = [
    r"pregnancy\s+category\s+c\b",
    r"animal\s+reproduction\s+studies",
    r"impaired\s+fertility|impairment\s+of\s+fertility",
    r"delay\s+or\s+prevent\s+rupture\s+of\s+ovarian\s+follicles|reversible\s+infertility",
    r"ovulation|implantation",
    r"discontinue[^.]{0,60}pregnancy|avoid[^.]{0,60}pregnancy",
    r"potential\s+(?:risk|benefit)\s+to\s+the\s+fetus",
    r"effective\s+contraception|non[\s-]*hormonal\s+contraception",
]

# 排除否定语境（如 "no evidence of teratogenicity" / "not teratogenic"）
NEGATION_PREFIX_RE = re.compile(
    r"(?:no\s+evidence\s+of|not\s+found\s+to\s+be|not\s+shown\s+to\s+be|no\s+indication\s+of|did\s+not\s+cause|not)\s+$",
    flags=re.IGNORECASE,
)


def _join_field(label: dict, key: str) -> str:
    val = label.get(key)
    if not val:
        return ""
    if isinstance(val, list):
        return " ".join(str(x).strip() for x in val if x).strip()
    return str(val).strip()


def _snippet(text: str, max_len: int = 600) -> str | None:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return None
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3].rstrip() + "..."


def _pick_best_label(results: list[dict], target_lower: str) -> dict:
    """在多份 SPL 说明书中优先选择通用名精确匹配、含妊娠/黑框信息且生效日期最新的版本。"""
    def score(item: dict) -> tuple:
        openfda = item.get("openfda") or {}
        generics = [g.lower() for g in openfda.get("generic_name") or []]
        exact = 1 if target_lower in generics else 0
        single_ing = 1 if (len(generics) == 1 and target_lower in generics[0]) else 0
        has_preg = 1 if (item.get("pregnancy") or item.get("teratogenic_effects")) else 0
        has_box = 1 if item.get("boxed_warning") else 0
        eff = str(item.get("effective_time") or "")
        return (exact, single_ing, has_preg, has_box, eff)

    return max(results, key=score)


def _classify_repro_risk(sections: dict[str, str]) -> tuple[str, list[str]]:
    """根据官方说明书核心章节文本判定生殖安全红线等级，并列出触发短语。"""
    # 黑框警告或禁忌症里同时出现妊娠/胚胎相关词也直接记为高风险
    combined_preg = " ".join(
        sections.get(k, "")
        for k in (
            "pregnancy",
            "pregnancy_or_breast_feeding",
            "teratogenic_effects",
            "females_and_males_of_reproductive_potential",
        )
    )
    box_and_contra = " ".join(
        sections.get(k, "") for k in ("boxed_warning", "contraindications")
    )
    all_text = f"{box_and_contra} {combined_preg}"

    high_hits: list[str] = []
    for pat in HIGH_RISK_PATTERNS:
        for m in re.finditer(pat, all_text, flags=re.IGNORECASE):
            prefix = all_text[max(0, m.start() - 35) : m.start()]
            if NEGATION_PREFIX_RE.search(prefix):
                continue
            high_hits.append(m.group(0).strip())
            break

    # 额外检查黑框/禁忌中是否直接出现 pregnancy + toxic/harm/contraindicated
    if re.search(r"\bpregnan(?:t|cy)\b", box_and_contra, flags=re.IGNORECASE):
        high_hits.append("pregnancy_in_boxed_warning_or_contraindications")

    if high_hits:
        return "HIGH_RISK", sorted(set(high_hits))

    caution_hits: list[str] = []
    for pat in CAUTION_PATTERNS:
        m = re.search(pat, all_text, flags=re.IGNORECASE)
        if m:
            caution_hits.append(m.group(0).strip())

    if caution_hits:
        return "CAUTION", sorted(set(caution_hits))

    return "NO_FLAG_FOUND", []


def get_fda_repro_safety(drug_name: str, refresh: bool = False) -> dict:
    """查询 openFDA 官方药品说明书的妊娠、致畸、黑框警告与禁忌证摘要及生殖安全标记。"""
    raw = (drug_name or "").strip()
    if not raw:
        return {
            "status": "not_found",
            "query": drug_name,
            "fda_repro_flag": "NOT_IN_FDA",
            "error": "empty_query",
            "source": URL,
        }

    cleaned = clean_drug_name(raw)
    terms = [raw] if cleaned.casefold() == raw.casefold() else [raw, cleaned]

    # 依次按通用名、活性成分名检索；openFDA 查无结果返回 HTTP 404
    queries = []
    for t in terms:
        safe = t.replace('"', "").strip()
        if not safe:
            continue
        queries.append(("generic_name", f'openfda.generic_name:"{safe}"', safe.lower()))
        queries.append(("substance_name", f'openfda.substance_name:"{safe}"', safe.lower()))

    last_error = None
    for field_name, search_expr, target_lower in queries:
        try:
            snap = HTTP.request_json(
                "GET",
                URL,
                params={"search": search_expr, "limit": 5},
                refresh=refresh,
                cache_statuses=(404,),
            )
            if snap.get("status_code") == 404:
                continue
            results = snap["payload"].get("results") or []
            if not results:
                continue
            label = _pick_best_label(results, target_lower)
            openfda = label.get("openfda") or {}
            sections = {
                "pregnancy": _join_field(label, "pregnancy"),
                "pregnancy_or_breast_feeding": _join_field(label, "pregnancy_or_breast_feeding"),
                "teratogenic_effects": _join_field(label, "teratogenic_effects"),
                "females_and_males_of_reproductive_potential": _join_field(
                    label, "females_and_males_of_reproductive_potential"
                ),
                "boxed_warning": _join_field(label, "boxed_warning"),
                "contraindications": _join_field(label, "contraindications"),
            }
            flag, matched_phrases = _classify_repro_risk(sections)
            return {
                "status": "ok",
                "query": raw,
                "cleaned_query": cleaned,
                "match_field": field_name,
                "fda_repro_flag": flag,
                "matched_risk_phrases": matched_phrases,
                "set_id": label.get("set_id"),
                "spl_id": label.get("id"),
                "effective_time": label.get("effective_time"),
                "generic_names": list(openfda.get("generic_name") or [])[:5],
                "brand_names": list(openfda.get("brand_name") or [])[:5],
                "pregnancy": _snippet(sections["pregnancy"]),
                "pregnancy_or_breast_feeding": _snippet(sections["pregnancy_or_breast_feeding"]),
                "teratogenic_effects": _snippet(sections["teratogenic_effects"]),
                "reproductive_potential": _snippet(
                    sections["females_and_males_of_reproductive_potential"]
                ),
                "boxed_warning": _snippet(sections["boxed_warning"]),
                "contraindications": _snippet(sections["contraindications"]),
                "source": URL,
                "fetched_at": snap["fetched_at"],
            }
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                continue
            last_error = exc
        except FAILURES as exc:
            last_error = exc

    if last_error is not None:
        return {
            "status": "error",
            "query": raw,
            "fda_repro_flag": "NOT_IN_FDA",
            "error": str(last_error),
            "source": URL,
        }

    return {
        "status": "not_found",
        "query": raw,
        "cleaned_query": cleaned,
        "fda_repro_flag": "NOT_IN_FDA",
        "matched_risk_phrases": [],
        "set_id": None,
        "effective_time": None,
        "source": URL,
    }
