"""ChEMBL REST API v3 客户端：药物名称去盐标准化、作用机制与人源单蛋白活性查询。"""
from __future__ import annotations

import math
import re

import requests

from .http_utils import SnapshotClient

BASE_URL = "https://www.ebi.ac.uk/chembl/api/data"
HTTP = SnapshotClient(min_interval_sec=0.25)
FAILURES = (requests.RequestException, ValueError, KeyError, TypeError, OSError)

# 常见药用盐型、水合物与反离子后缀（按从长到短排列，避免部分截断）
SALT_SUFFIXES = sorted(
    [
        "dihydrochloride", "hydrochloride", "hydrobromide", "hcl", "hbr",
        "monohydrate", "dihydrate", "trihydrate", "hemihydrate", "hydrate", "anhydrous",
        "hemifumarate", "hemitartrate", "hemisulfate", "hemisulphate",
        "disodium", "dipotassium", "sodium", "potassium", "calcium", "magnesium", "zinc",
        "mesylate", "mesilate", "besylate", "besilate", "tosylate", "esylate",
        "maleate", "fumarate", "succinate", "tartrate", "citrate", "malate", "oxalate",
        "sulfate", "sulphate", "phosphate", "acetate", "benzoate", "lactate", "gluconate",
        "bromide", "chloride", "iodide", "nitrate", "carbonate", "bicarbonate",
        "meglumine", "tromethamine", "diethanolamine", "ethanolamine", "potassium salt",
        "sodium salt", "calcium salt", "salt",
    ],
    key=len,
    reverse=True,
)
_SALT_PATTERN = re.compile(
    r"(?:[\s,/-]+(?:" + "|".join(re.escape(s) for s in SALT_SUFFIXES) + r"))+$",
    flags=re.IGNORECASE,
)


def clean_drug_name(drug_name: str) -> str:
    """去除药物名首尾空白、括号盐注记及常见盐型/水合物后缀，便于跨库对齐。"""
    text = (drug_name or "").strip()
    text = re.sub(r"\s*\([^)]*\)\s*$", "", text).strip()
    prev = None
    while text and text != prev:
        prev = text
        text = _SALT_PATTERN.sub("", text).strip(" ,/-")
    return re.sub(r"\s+", " ", text).strip()


def _compact(text: str) -> str:
    """去掉连字符与空格后转小写，用于匹配研究代号（如 PF-06260933 vs PF06260933）。"""
    return re.sub(r"[\s\-_]+", "", (text or "")).casefold()


def _to_float(val) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return None if (math.isnan(num) or math.isinf(num)) else num
    except (ValueError, TypeError):
        return None


def _to_int(val) -> int | None:
    num = _to_float(val)
    return int(num) if num is not None else None


def _to_bool(val) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes"):
            return True
        if low in ("0", "false", "no"):
            return False
    return None


def _error(query: str, reason, status: str = "error", url: str = BASE_URL) -> dict:
    return {
        "status": status,
        "query": query,
        "error": str(reason),
        "source": url,
    }


def _get(endpoint: str, params: dict, refresh: bool) -> tuple[dict, str, str]:
    url = f"{BASE_URL}/{endpoint.lstrip('/')}"
    snap = HTTP.request_json("GET", url, params=params, refresh=refresh)
    return snap["payload"], snap["fetched_at"], url


def _rank_molecule(mol: dict) -> tuple:
    """同一名称命中多条记录（母核 + 盐型）时，优先母核、高临床分期与口服剂型。"""
    cid = mol.get("molecule_chembl_id") or ""
    parent = (mol.get("molecule_hierarchy") or {}).get("parent_chembl_id") or ""
    is_parent = 1 if (cid and cid == parent) else 0
    phase = _to_float(mol.get("max_phase"))
    phase_rank = phase if phase is not None else -1.0
    oral = 1 if _to_bool(mol.get("oral")) else 0
    has_name = 1 if mol.get("pref_name") else 0
    return (is_parent, phase_rank, has_name, oral)


def _format_molecule(mol: dict, query: str, cleaned: str, method: str,
                     url: str, fetched_at: str) -> dict:
    hierarchy = mol.get("molecule_hierarchy") or {}
    return {
        "status": "ok",
        "query": query,
        "cleaned_query": cleaned,
        "match_method": method,
        "molecule_chembl_id": mol.get("molecule_chembl_id"),
        "parent_chembl_id": hierarchy.get("parent_chembl_id") or mol.get("molecule_chembl_id"),
        "pref_name": mol.get("pref_name"),
        "max_phase": _to_float(mol.get("max_phase")),
        "black_box_warning": _to_bool(mol.get("black_box_warning")),
        "oral": _to_bool(mol.get("oral")),
        "molecule_type": mol.get("molecule_type"),
        "first_approval": _to_int(mol.get("first_approval")),
        "source": url,
        "fetched_at": fetched_at,
    }


def resolve_molecule(drug_name: str, refresh: bool = False) -> dict:
    """按药物首选名、同义词及去盐/去连字符清洗逻辑精确解析 ChEMBL 分子档案。"""
    raw = (drug_name or "").strip()
    if not raw:
        return _error(drug_name, "empty_query", status="not_found")
    cleaned = clean_drug_name(raw)
    candidates = [raw] if cleaned.casefold() == raw.casefold() else [raw, cleaned]

    try:
        # 第 1 阶：pref_name 精确匹配（大小写不敏感）
        for idx, term in enumerate(candidates):
            payload, stamp, url = _get("molecule.json", {"pref_name__iexact": term, "limit": 10}, refresh)
            mols = payload.get("molecules") or []
            if mols:
                best = max(mols, key=_rank_molecule)
                method = "pref_name_exact" if idx == 0 else "cleaned_pref_name"
                return _format_molecule(best, raw, cleaned, method, url, stamp)

        # 第 2 阶：同义词精确匹配（含研究代号、通用名别名、盐型别名）
        for idx, term in enumerate(candidates):
            payload, stamp, url = _get(
                "molecule.json",
                {"molecule_synonyms__molecule_synonym__iexact": term, "limit": 10},
                refresh,
            )
            mols = payload.get("molecules") or []
            if mols:
                best = max(mols, key=_rank_molecule)
                method = "synonym_exact" if idx == 0 else "cleaned_synonym"
                return _format_molecule(best, raw, cleaned, method, url, stamp)

        # 第 3 阶：全文检索后仅接受“去连字符/空格完全一致”的严格匹配，杜绝盲选第一条
        target_keys = {_compact(t) for t in candidates if t}
        payload, stamp, url = _get("molecule/search.json", {"q": cleaned, "limit": 15}, refresh)
        exact_norm = []
        for mol in payload.get("molecules") or []:
            names = [mol.get("pref_name") or ""]
            for syn in mol.get("molecule_synonyms") or []:
                names.append(syn.get("molecule_synonym") or "")
            if any(_compact(n) in target_keys for n in names if n):
                exact_norm.append(mol)
        if exact_norm:
            best = max(exact_norm, key=_rank_molecule)
            return _format_molecule(best, raw, cleaned, "search_compact_exact", url, stamp)

        return _error(raw, "no_exact_match_in_chembl", status="not_found", url=url)
    except FAILURES as exc:
        return _error(raw, exc)


def _fetch_target_meta(target_ids: list[str], refresh: bool) -> dict[str, dict]:
    """批量拉取靶点名称、物种与人类基因符号（一次请求完成，避免 N+1 联网）。"""
    unique_ids = sorted({tid for tid in target_ids if tid})
    if not unique_ids:
        return {}
    meta: dict[str, dict] = {}
    for i in range(0, len(unique_ids), 20):
        batch = ";".join(unique_ids[i : i + 20])
        payload, _, _ = _get(f"target/set/{batch}.json", {"limit": 50}, refresh)
        for t in payload.get("targets") or []:
            tid = t.get("target_chembl_id")
            if not tid:
                continue
            symbols = []
            for comp in t.get("target_components") or []:
                for syn in comp.get("target_component_synonyms") or []:
                    if syn.get("syn_type") == "GENE_SYMBOL" and syn.get("component_synonym"):
                        symbols.append(syn["component_synonym"])
            meta[tid] = {
                "target_name": t.get("pref_name"),
                "target_organism": t.get("organism"),
                "target_type": t.get("target_type"),
                "gene_symbols": sorted(set(symbols)),
            }
    return meta


def get_drug_mechanisms(chembl_id: str, refresh: bool = False) -> list[dict]:
    """查询药物在 ChEMBL 中的分子作用机制（靶点、action_type、机制描述）。若盐型无记录则自动回退至母核。"""
    cid = (chembl_id or "").strip().upper()
    if not cid:
        return []
    try:
        payload, stamp, url = _get("mechanism.json", {"molecule_chembl_id": cid, "limit": 50}, refresh)
        rows = payload.get("mechanisms") or []

        # 若传入母核 ID 本身未挂机制，检查是否挂在其盐型上（parent_molecule_chembl_id）
        if not rows:
            payload, stamp, url = _get(
                "mechanism.json",
                {"parent_molecule_chembl_id": cid, "limit": 50},
                refresh,
            )
            rows = payload.get("mechanisms") or []

        # 若传入盐型 ID 未挂机制，再尝试查其母核及其同母核家族
        if not rows:
            mol_payload, _, _ = _get(f"molecule/{cid}.json", {}, refresh)
            parent_id = (mol_payload.get("molecule_hierarchy") or {}).get("parent_chembl_id")
            if parent_id and parent_id != cid:
                payload, stamp, url = _get(
                    "mechanism.json",
                    {"parent_molecule_chembl_id": parent_id, "limit": 50},
                    refresh,
                )
                rows = payload.get("mechanisms") or []

        if not rows:
            return []

        target_meta = _fetch_target_meta([r.get("target_chembl_id") for r in rows], refresh)
        results = []
        for r in rows:
            tid = r.get("target_chembl_id")
            tinfo = target_meta.get(tid, {})
            results.append({
                "status": "ok",
                "molecule_chembl_id": r.get("molecule_chembl_id") or cid,
                "parent_molecule_chembl_id": r.get("parent_molecule_chembl_id"),
                "target_chembl_id": tid,
                "target_name": tinfo.get("target_name"),
                "target_organism": tinfo.get("target_organism"),
                "gene_symbols": tinfo.get("gene_symbols", []),
                "action_type": r.get("action_type"),
                "mechanism_of_action": r.get("mechanism_of_action"),
                "direct_interaction": _to_bool(r.get("direct_interaction")),
                "source": url,
                "fetched_at": stamp,
            })
        return results
    except FAILURES as exc:
        return [_error(cid, exc)]


def get_bioactivity_summary(chembl_id: str, limit: int = 10, refresh: bool = False) -> list[dict]:
    """查询药物对人源单蛋白靶点的最强 IC50/Ki/EC50 活性摘要（按 pChEMBL 降序去重）。"""
    cid = (chembl_id or "").strip().upper()
    if not cid or limit <= 0:
        return []
    try:
        fetch_n = min(max(limit * 6, 40), 100)
        params = {
            "molecule_chembl_id": cid,
            "standard_type__in": "IC50,Ki,EC50",
            "target_organism": "Homo sapiens",
            "pchembl_value__isnull": "false",
            "order_by": "-pchembl_value",
            "limit": fetch_n,
        }
        payload, stamp, url = _get("activity.json", params, refresh)
        rows = payload.get("activities") or []

        if not rows:
            mol_payload, _, _ = _get(f"molecule/{cid}.json", {}, refresh)
            parent_id = (mol_payload.get("molecule_hierarchy") or {}).get("parent_chembl_id")
            if parent_id and parent_id != cid:
                params["molecule_chembl_id"] = parent_id
                payload, stamp, url = _get("activity.json", params, refresh)
                rows = payload.get("activities") or []

        if not rows:
            return []

        target_meta = _fetch_target_meta([r.get("target_chembl_id") for r in rows], refresh)
        seen: set[tuple[str, str]] = set()
        results: list[dict] = []
        for r in rows:
            tid = r.get("target_chembl_id") or ""
            stype = r.get("standard_type") or ""
            tinfo = target_meta.get(tid, {})
            # 仅保留人源单蛋白靶点（SINGLE PROTEIN）
            if tinfo.get("target_type") and tinfo.get("target_type") != "SINGLE PROTEIN":
                continue
            key = (tid, stype)
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "status": "ok",
                "molecule_chembl_id": r.get("molecule_chembl_id") or cid,
                "target_chembl_id": tid,
                "target_pref_name": r.get("target_pref_name") or tinfo.get("target_name"),
                "target_organism": r.get("target_organism") or tinfo.get("target_organism"),
                "gene_symbols": tinfo.get("gene_symbols", []),
                "standard_type": stype,
                "standard_relation": r.get("standard_relation"),
                "standard_value": _to_float(r.get("standard_value")),
                "standard_units": r.get("standard_units"),
                "pchembl_value": _to_float(r.get("pchembl_value")),
                "assay_chembl_id": r.get("assay_chembl_id"),
                "document_chembl_id": r.get("document_chembl_id"),
                "source": url,
                "fetched_at": stamp,
            })
            if len(results) >= limit:
                break
        return results
    except FAILURES as exc:
        return [_error(cid, exc)]
