"""第 3 周正式 pytest 综合测试套件：覆盖 5 大客户端、快照缓存、重定位打分、FS3 v0.2、模态分流与 MCP 零重构规范。"""
from __future__ import annotations

import inspect
import json
from unittest.mock import patch

import pandas as pd
import pytest
import requests

from src import drug_repurposing as dr
from src import evidence_aggregator as agg
from src.clients import chembl, clinicaltrials, fda_label, opentargets, pubmed
from src.clients.http_utils import SnapshotClient


def _json_resp(status: int, payload: dict) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload).encode("utf-8")
    return r


def _text_resp(status: int, text: str) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = text.encode("utf-8")
    return r


@pytest.fixture()
def tmp_http(tmp_path):
    client = SnapshotClient(tmp_path, min_interval_sec=0)
    yield client
    client.session.close()


# ---------------------------------------------------------------------------
# 1. 快照缓存底座（带 fetched_at 时间戳 + 缓存命中 0 次新联网 + 退避重试）
# ---------------------------------------------------------------------------
def test_01_snapshot_cache_timestamp_and_hit(tmp_http):
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, {"ok": True})) as send:
        snap1 = tmp_http.request_json("GET", "https://example.org/api", params={"q": "PGR"})
        snap2 = tmp_http.request_json("GET", "https://example.org/api", params={"q": "PGR"})
        assert send.call_count == 1
        assert tmp_http.hits == 1
        assert snap1["fetched_at"] == snap2["fetched_at"]
        assert snap1["source"] == "https://example.org/api"
        assert snap1["payload"] == {"ok": True}
        json.dumps(snap1, allow_nan=False)


def test_02_snapshot_text_cache_for_xml(tmp_http):
    with patch.object(tmp_http.session, "request", return_value=_text_resp(200, "<root/>")) as send:
        s1 = tmp_http.request_text("GET", "https://example.org/xml", params={"id": "1"})
        s2 = tmp_http.request_text("GET", "https://example.org/xml", params={"id": "1"})
        assert send.call_count == 1
        assert tmp_http.hits == 1
        assert s1["payload"] == "<root/>"
        assert s1 == s2


# ---------------------------------------------------------------------------
# 2. 五大生物数据库客户端：正常解析 + 无效输入优雅兜底
# ---------------------------------------------------------------------------
def test_03_opentargets_exact_match_and_invalid_fallback(tmp_http):
    ok_search = {"data": {"search": {"hits": [{"id": "ENSG00000082175", "name": "PGR"}]}}}
    miss_search = {"data": {"search": {"hits": [{"id": "ENSG00000101856", "name": "PGRMC1"}]}}}
    with patch.object(opentargets, "HTTP", tmp_http):
        with patch.object(tmp_http.session, "request", return_value=_json_resp(200, ok_search)):
            res_ok = opentargets.resolve_target("PGR")
            assert res_ok["status"] == "ok"
            assert res_ok["id"] == "ENSG00000082175"
            json.dumps(res_ok, allow_nan=False)
        with patch.object(tmp_http.session, "request", return_value=_json_resp(200, miss_search)):
            res_miss = opentargets.resolve_target("FAKE_GENE_XYZ")
            assert res_miss["status"] == "not_found"
            json.dumps(res_miss, allow_nan=False)


def test_04_chembl_desalt_resolve_and_parent_mechanism_fallback(tmp_http):
    assert chembl.clean_drug_name("fenoprofen calcium") == "fenoprofen"
    assert chembl.clean_drug_name("elagolix sodium") == "elagolix"
    mol_payload = {
        "molecules": [{
            "molecule_chembl_id": "CHEMBL1297",
            "pref_name": "FENOPROFEN",
            "max_phase": "4.0",
            "black_box_warning": 1,
            "oral": True,
            "molecule_type": "Small molecule",
            "first_approval": 1976,
            "molecule_hierarchy": {"parent_chembl_id": "CHEMBL1297"},
        }]
    }
    mech_empty = {"mechanisms": []}
    mech_parent = {
        "mechanisms": [{
            "molecule_chembl_id": "CHEMBL2103736",
            "parent_molecule_chembl_id": "CHEMBL1297",
            "target_chembl_id": "CHEMBL221",
            "action_type": "INHIBITOR",
            "mechanism_of_action": "Cyclooxygenase inhibitor",
            "direct_interaction": 1,
        }]
    }
    target_meta = {
        "targets": [{
            "target_chembl_id": "CHEMBL221",
            "pref_name": "Prostaglandin G/H synthase 1",
            "organism": "Homo sapiens",
            "target_type": "SINGLE PROTEIN",
            "target_components": [{
                "target_component_synonyms": [{"syn_type": "GENE_SYMBOL", "component_synonym": "PTGS1"}]
            }],
        }]
    }
    with patch.object(chembl, "HTTP", tmp_http):
        with patch.object(tmp_http.session, "request", return_value=_json_resp(200, mol_payload)):
            mol = chembl.resolve_molecule("fenoprofen")
            assert mol["status"] == "ok" and mol["molecule_chembl_id"] == "CHEMBL1297"
        with patch.object(
            tmp_http.session,
            "request",
            side_effect=[_json_resp(200, mech_empty), _json_resp(200, mech_parent), _json_resp(200, target_meta)],
        ):
            mechs = chembl.get_drug_mechanisms("CHEMBL1297")
            assert len(mechs) == 1
            assert mechs[0]["gene_symbols"] == ["PTGS1"]
            json.dumps(mechs, allow_nan=False)


def test_05_openfda_red_line_negation_guard_and_not_found(tmp_http):
    high_payload = {
        "results": [{
            "set_id": "fda-set-mtx",
            "effective_time": "20250201",
            "openfda": {"generic_name": ["METHOTREXATE"]},
            "boxed_warning": ["EMBRYO-FETAL TOXICITY. Contraindicated in pregnancy."],
            "pregnancy": ["May cause fetal death and teratogenic effects."],
        }]
    }
    with patch.object(fda_label, "HTTP", tmp_http):
        with patch.object(tmp_http.session, "request", return_value=_json_resp(200, high_payload)):
            res = fda_label.get_fda_repro_safety("methotrexate")
            assert res["fda_repro_flag"] == "HIGH_RISK"
            assert res["set_id"] == "fda-set-mtx"
            json.dumps(res, allow_nan=False)
        with patch.object(tmp_http.session, "request", return_value=_json_resp(404, {"error": {"code": "NOT_FOUND"}})):
            miss = fda_label.get_fda_repro_safety("FAKE_DRUG_XYZ")
            assert miss["status"] == "not_found"
            assert miss["fda_repro_flag"] == "NOT_IN_FDA"
            json.dumps(miss, allow_nan=False)

    # 通用背景风险套话 + 否定语境不应误标为 HIGH_RISK
    flag, phrases = fda_label._classify_repro_risk({
        "pregnancy": "Studies showed no evidence of teratogenicity. Background risk of birth defects and miscarriage."
    })
    assert flag == "NO_FLAG_FOUND" and phrases == []


def test_06_pubmed_dual_search_returns_real_pmid_structure(tmp_http):
    esearch = {"esearchresult": {"idlist": ["39000001"]}}
    xml = """<?xml version="1.0"?>
    <PubmedArticleSet><PubmedArticle>
      <MedlineCitation><PMID>39000001</PMID>
        <Article>
          <Journal><ISOAbbreviation>Hum Reprod</ISOAbbreviation>
            <JournalIssue><PubDate><Year>2025</Year></PubDate></JournalIssue>
          </Journal>
          <ArticleTitle>Fertility-sparing evaluation in endometriosis.</ArticleTitle>
          <Abstract><AbstractText>Preserved implantation.</AbstractText></Abstract>
        </Article>
      </MedlineCitation>
    </PubmedArticle></PubmedArticleSet>"""
    with patch.object(pubmed, "HTTP", tmp_http), patch.object(
        tmp_http.session, "request", side_effect=[_json_resp(200, esearch), _text_resp(200, xml)]
    ):
        arts = pubmed.search_repro_safety_literature("tranilast", max_results=3)
        assert len(arts) == 1
        assert arts[0]["pmid"] == "39000001"
        assert arts[0]["pub_year"] == 2025
        assert arts[0]["pubmed_url"].endswith("/39000001/")
        json.dumps(arts, allow_nan=False)
    assert pubmed.search_endo_literature("") == []


def test_07_clinicaltrials_parses_why_stopped_and_pregnancy_exclusion(tmp_http):
    payload = {
        "studies": [{
            "protocolSection": {
                "identificationModule": {"nctId": "NCT04464187", "briefTitle": "Elagolix Endo Study"},
                "statusModule": {"overallStatus": "TERMINATED", "whyStopped": "Business decision"},
                "designModule": {"phases": ["PHASE3"], "enrollmentInfo": {"count": 48}},
                "eligibilityModule": {"eligibilityCriteria": "Exclusion: Positive pregnancy test or breastfeeding."},
            }
        }]
    }
    with patch.object(clinicaltrials, "HTTP", tmp_http), patch.object(
        tmp_http.session, "request", return_value=_json_resp(200, payload)
    ):
        trials = clinicaltrials.search_trials("elagolix", condition="endometriosis")
        assert len(trials) == 1
        assert trials[0]["nct_id"] == "NCT04464187"
        assert trials[0]["why_stopped"] == "Business decision"
        assert trials[0]["mentions_pregnancy_exclusion"] is True
        json.dumps(trials, allow_nan=False)
    assert clinicaltrials.search_trials("") == []


# ---------------------------------------------------------------------------
# 3. 药物重定位打分与 Tier 2 WOI 着床窗惩罚
# ---------------------------------------------------------------------------
def test_08_ks_reversal_score_directionality():
    # 理想反转药：把疾病上调基因压到队尾、下调基因拉到队头 -> reversal_score 强负
    ranked_ideal = ["D1", "D2", "D3", "N1", "N2", "N3", "U1", "U2", "U3"]
    res_ideal = dr.compute_reversal_score(["U1", "U2", "U3"], ["D1", "D2", "D3"], ranked_ideal)
    # 恶化药：与疾病同向 -> reversal_score 强正
    ranked_worse = list(reversed(ranked_ideal))
    res_worse = dr.compute_reversal_score(["U1", "U2", "U3"], ["D1", "D2", "D3"], ranked_worse)
    assert res_ideal["reversal_score"] < -1.0
    assert res_worse["reversal_score"] > 1.0
    json.dumps(res_ideal, allow_nan=False)


def test_09_woi_safety_penalty_demotes_core_hit(tmp_path):
    woi_csv = tmp_path / "woi.csv"
    pd.DataFrame([
        {"gene": "PTGS1", "protection_tier": "Tier1_Core_Curated"},
        {"gene": "DKK1", "protection_tier": "Tier1_Core_Curated"},
        {"gene": "OTHER1", "protection_tier": "Tier2_Secretory_Enriched"},
    ]).to_csv(woi_csv, index=False)

    cand = pd.DataFrame([
        {"drug": "HarmfulDrug", "reversal_score": -10.0, "down_genes": "PTGS1|DKK1"},
        {"drug": "SafeDrug", "reversal_score": -9.0, "down_genes": "OTHER1"},
    ])
    ranked = dr.apply_woi_safety_penalty(cand, woi_csv, core_weight=1.0, other_weight=0.05)
    assert ranked.iloc[0]["drug"] == "SafeDrug"
    harmful = ranked.loc[ranked["drug"] == "HarmfulDrug"].iloc[0]
    assert harmful["woi_risk_flag"] == "CORE_HIT"
    assert bool(harmful["ptgs1_down"]) is True
    assert harmful["woi_penalty"] == 2.0


# ---------------------------------------------------------------------------
# 4. FS3 v0.2 红线评级、创新点 4 模态分流与聚合器严格 JSON 校验
# ---------------------------------------------------------------------------
def test_10_fs3_v02_mgi_direct_blocks_even_without_fda():
    dhodh_prof = {
        "status": "ok",
        "approvedSymbol": "DHODH",
        "mouse_repro_hits": [{
            "modelPhenotypeId": "MP:0011098",
            "modelPhenotypeLabel": "embryonic lethality during organogenesis",
            "targetInModelMgiId": "MGI:1098229",
            "label_matches": ["embryonic_lethality"],
            "class_matches": ["mortality/aging"],
        }],
        "safetyLiabilities": [],
    }
    fs3 = agg.evaluate_fs3_v02(
        fda_result={"fda_repro_flag": "NOT_IN_FDA"},
        target_profiles=[dhodh_prof],
        woi_tiers={},
    )
    assert fs3["fs3_grade"] == "RED_LINE_BLOCK"
    assert "MGI_DIRECT_REPRO_RED_LINE" in fs3["tier1_triggers"]


def test_11_fs3_v02_protein_target_woi_core_catches_ptgs1():
    fs3 = agg.evaluate_fs3_v02(
        fda_result={"fda_repro_flag": "NO_FLAG_FOUND"},
        target_profiles=[],
        mechanism_gene_symbols=["PTGS1"],
        woi_tiers={"PTGS1": {"tier": "Tier1_Core_Curated", "woi_celltype": "Luminal", "function_note": "COX-1"}},
    )
    assert fs3["fs3_grade"] == "CAUTION"
    assert "WOI_CORE_PROTEIN_TARGET" in fs3["tier2_triggers"]
    assert "PTGS1" in fs3["tier2_woi_core_genes"]


def test_12_modality_routing_all_four_branches():
    # 分支 1：WOI 保护核心（DKK1）-> 严禁抑制
    dkk1 = {"status": "ok", "approvedSymbol": "DKK1", "tractability": [], "drugAndClinicalCandidates": {"count": 0}, "mouse_repro_hits": []}
    assert agg.recommend_modality(dkk1, is_woi_protective_core=True)["recommended_modality"] == "do_not_inhibit_woi_protective"

    # 分支 2：MGI 直接红线（VEGFA）-> 阻止全身小分子
    vegfa = {
        "status": "ok",
        "approvedSymbol": "VEGFA",
        "tractability": [{"modality": "SM", "label": "Approved Drug", "value": True}],
        "drugAndClinicalCandidates": {"count": 10},
        "mouse_repro_hits": [{"label_matches": ["female_infertility"], "class_matches": []}],
    }
    assert agg.recommend_modality(vegfa)["recommended_modality"] == "siRNA_ASO_local_targeted_or_exclude"

    # 分支 3：无 MGI 红线 + 临床小分子 -> 现货老药重定位
    sm_ok = {
        "status": "ok",
        "approvedSymbol": "MLNR",
        "tractability": [{"modality": "SM", "label": "Advanced Clinical", "value": True}],
        "drugAndClinicalCandidates": {"count": 3},
        "mouse_repro_hits": [],
    }
    assert agg.recommend_modality(sm_ok)["recommended_modality"] == "repurpose_small_molecule"

    # 分支 4：无小分子口袋且安全（PROK1）-> siRNA/ASO 靶向递送
    prok1 = {
        "status": "ok",
        "approvedSymbol": "PROK1",
        "tractability": [{"modality": "AB", "label": "UniProt loc high conf", "value": True}],
        "drugAndClinicalCandidates": {"count": 0},
        "mouse_repro_hits": [],
    }
    assert agg.recommend_modality(prok1)["recommended_modality"] == "siRNA_ASO_targeted_delivery"


def test_13_aggregator_skips_non_human_targets_and_serializes_strict_json():
    ch_mol = {
        "status": "ok",
        "molecule_chembl_id": "CHEMBL22",
        "pref_name": "TRIMETHOPRIM",
        "max_phase": 4.0,
        "black_box_warning": False,
        "oral": True,
        "molecule_type": "Small molecule",
        "first_approval": 1979,
        "match_method": "pref_name_exact",
    }
    ch_mechs = [{
        "status": "ok",
        "target_name": "Dihydrofolate reductase",
        "target_organism": "Escherichia coli",
        "gene_symbols": ["FOLA"],
        "action_type": "INHIBITOR",
        "mechanism_of_action": "Bacterial DHFR inhibitor",
    }]
    with patch.object(agg.chembl, "resolve_molecule", return_value=ch_mol), \
         patch.object(agg.chembl, "get_drug_mechanisms", return_value=ch_mechs), \
         patch.object(agg.chembl, "get_bioactivity_summary", return_value=[]), \
         patch.object(agg.opentargets, "search_drug_profile", return_value={"status": "not_found"}), \
         patch.object(agg.opentargets, "get_target_profile", side_effect=AssertionError("不应查询细菌基因 FOLA")), \
         patch.object(agg.fda_label, "get_fda_repro_safety", return_value={"status": "ok", "fda_repro_flag": "HIGH_RISK", "set_id": "set-tmp", "matched_risk_phrases": ["teratogenic"]}), \
         patch.object(agg.clinicaltrials, "search_trials", return_value=[]), \
         patch.object(agg.pubmed, "search_endo_literature", return_value=[]), \
         patch.object(agg.pubmed, "search_repro_safety_literature", return_value=[{"status": "ok", "pmid": "12345"}]), \
         patch.object(agg, "load_lincs_lookup", return_value={}):
        rec = agg.audit_drug_candidate("Trimethoprim")
        assert rec["warnings"] == []
        assert rec["opentargets"]["mechanism_genes"] == []
        assert rec["fs3_v02"]["fs3_grade"] == "RED_LINE_BLOCK"
        assert rec["verified_citations"]["verified_pmids"] == ["12345"]
        assert rec["verified_citations"]["verified_fda_set_ids"] == ["set-tmp"]
        json.dumps(rec, ensure_ascii=False, allow_nan=False)


def test_14_aggregator_graceful_degradation_on_api_failure():
    with patch.object(agg.chembl, "resolve_molecule", side_effect=RuntimeError("chembl down")), \
         patch.object(agg.opentargets, "search_drug_profile", side_effect=RuntimeError("ot down")), \
         patch.object(agg.fda_label, "get_fda_repro_safety", side_effect=RuntimeError("fda down")), \
         patch.object(agg.clinicaltrials, "search_trials", side_effect=RuntimeError("ct down")), \
         patch.object(agg.pubmed, "search_endo_literature", side_effect=RuntimeError("pm1 down")), \
         patch.object(agg.pubmed, "search_repro_safety_literature", side_effect=RuntimeError("pm2 down")):
        rec = agg.audit_drug_candidate("AnyDrug", lincs_row={"drug": "AnyDrug", "reversal_score": float("nan")})
        assert len(rec["warnings"]) == 6
        assert rec["lincs"]["reversal_score"] is None
        json.dumps(rec, ensure_ascii=False, allow_nan=False)


# ---------------------------------------------------------------------------
# 5. 下周 FastMCP 零重构接口规范自动化体检
# ---------------------------------------------------------------------------
def test_15_mcp_tool_readiness_signatures_and_docstrings():
    mcp_entrypoints = [
        opentargets.resolve_target,
        opentargets.get_target_profile,
        opentargets.search_drug_profile,
        chembl.resolve_molecule,
        chembl.get_drug_mechanisms,
        chembl.get_bioactivity_summary,
        fda_label.get_fda_repro_safety,
        pubmed.search_endo_literature,
        pubmed.search_repro_safety_literature,
        clinicaltrials.search_trials,
        agg.audit_drug_candidate,
        agg.audit_target_candidate,
        dr.compute_reversal_score,
        dr.build_disease_signature,
    ]
    for fn in mcp_entrypoints:
        sig = inspect.signature(fn)
        doc = inspect.getdoc(fn)
        assert doc and len(doc.strip()) >= 10, f"{fn.__name__} 缺少清晰 docstring"
        assert sig.return_annotation is not inspect._empty, f"{fn.__name__} 缺少返回值类型注解"
        for p in sig.parameters.values():
            assert p.annotation is not inspect._empty, f"{fn.__name__}.{p.name} 缺少参数类型注解"
