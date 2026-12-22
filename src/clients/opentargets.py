"""Open Targets Platform 查询。仅接受精确符号或药物首选名，缺失不补零。"""
import re

import requests

from .http_utils import SnapshotClient

URL = "https://api.platform.opentargets.org/api/v4/graphql"
HTTP = SnapshotClient()
DISEASES = {"endometriosis": "MONDO_0005133", "infertility": "HP_0000789"}
SEARCH = """
query Search($term:String!, $kind:String!) {
  search(queryString:$term,entityNames:[$kind],page:{index:0,size:25}) {
    hits { id name }
  }
}"""
PROFILE = """
query Profile($id:String!, $diseases:[String!]!) {
  meta {dataVersion {year month iteration}}
  target(ensemblId:$id) {
    id approvedSymbol approvedName
    associatedDiseases(Bs:$diseases) {rows {score disease {id name}}}
    tractability {modality label value}
    safetyLiabilities {event eventId datasource literature url}
    drugAndClinicalCandidates {count rows {id maxClinicalStage drug {id name}}}
    mousePhenotypes {
      modelPhenotypeId modelPhenotypeLabel targetInModelMgiId targetInModel
      modelPhenotypeClasses {id label}
      biologicalModels {id allelicComposition geneticBackground literature}
    }
  }
}"""
DRUG = """
query DrugProfile($id:String!) {
  meta {dataVersion {year month iteration}}
  drug(chemblId:$id) {
    id name drugType maximumClinicalStage description
    mechanismsOfAction { rows { actionType mechanismOfAction targets {id approvedSymbol} } }
  }
}"""

# 区分具体表型与宽泛分类。生殖系统分类也可能包含雄性表型。
RULES = {
    "female_infertility": r"\bfemale (?:in|sub)fertility\b|\b(?:reduced|decreased|abnormal) female fertility",
    "embryonic_lethality": r"(?:embryonic|embryo|prenatal).*?(?:lethal|death|mortality)|lethality.*embryonic",
    "implantation": r"implantation",
    "reproductive_system": r"reproductive system",
}


def _validate(payload):
    if not isinstance(payload, dict) or payload.get("errors") or not isinstance(payload.get("data"), dict):
        raise ValueError(str(payload)[:400])


def _query(query, variables, refresh):
    snap = HTTP.request_json("POST", URL, body=dict(query=query, variables=variables),
                             refresh=refresh, validate=_validate)
    return snap["payload"]["data"], snap["fetched_at"]


def _error(term, reason, status="error"):
    return dict(query=term, status=status, error=str(reason), source=URL)


def _resolve(term, kind, refresh):
    if not term:
        return _error(term, "empty_query", "not_found")
    data, stamp = _query(SEARCH, {"term": term, "kind": kind}, refresh)
    exact = [h for h in data["search"]["hits"] if h["name"].casefold() == term.casefold()]
    if not exact:
        return _error(term, "no_exact_match_in_first_25", "not_found")
    if len(exact) > 1:
        return _error(term, "ambiguous_exact_match", "ambiguous")
    return dict(status="ok", query=term, **exact[0], source=URL, fetched_at=stamp)


FAILURES = (requests.RequestException, ValueError, KeyError, TypeError, OSError)


def resolve_target(gene_symbol: str, refresh: bool = False) -> dict:
    """按人类基因符号精确查找 Ensembl ID。"""
    try:
        return _resolve(gene_symbol.strip().upper(), "target", refresh)
    except FAILURES as exc:
        return _error(gene_symbol, exc)


def mouse_hits(rows: list[dict]) -> list[dict]:
    """提取命中证据与匹配层级，不推断基因型、人体风险或特定数据提供者。"""
    hits = []
    for row in rows:
        direct = row.get("modelPhenotypeLabel") or ""
        classes = " ".join(c["label"] for c in row.get("modelPhenotypeClasses") or [])
        tags = [k for k, pattern in RULES.items() if re.search(pattern, direct, re.I)]
        broad = [k for k, pattern in RULES.items() if re.search(pattern, classes, re.I)]
        if tags or broad:
            hits.append(dict(**row, label_matches=tags, class_matches=broad))
    return hits


def get_target_profile(gene_symbol: str, refresh: bool = False) -> dict:
    """返回关联分、成药性、安全记录、候选药与带模型信息的小鼠表型。"""
    hit = resolve_target(gene_symbol, refresh)
    if hit["status"] != "ok":
        return hit
    try:
        data, stamp = _query(PROFILE, {"id": hit["id"], "diseases": list(DISEASES.values())}, refresh)
        target = data["target"]
        if not target or target["approvedSymbol"].casefold() != hit["name"].casefold():
            return _error(gene_symbol, "target_identity_mismatch")
        scores = {r["disease"]["id"]: r["score"] for r in target["associatedDiseases"]["rows"]}
        return dict(**target, status="ok", source=URL, fetched_at=stamp,
                    data_version=data["meta"]["dataVersion"],
                    disease_scores={k: scores.get(v) for k,v in DISEASES.items()},
                    mouse_repro_hits=mouse_hits(target["mousePhenotypes"] or []))
    except FAILURES as exc:
        return _error(gene_symbol, exc)


def search_drug_profile(drug_name: str, refresh: bool = False) -> dict:
    """药物首选名查询，返回 ChEMBL ID、最高临床阶段和作用机制。"""
    try:
        hit = _resolve(drug_name.strip(), "drug", refresh)
        if hit["status"] != "ok":
            return hit
        data, stamp = _query(DRUG, {"id": hit["id"]}, refresh)
        if not data["drug"]:
            return _error(drug_name, "missing_drug", "not_found")
        return dict(**data["drug"], status="ok", source=URL, fetched_at=stamp,
                    data_version=data["meta"]["dataVersion"])
    except FAILURES as exc:
        return _error(drug_name, exc)
