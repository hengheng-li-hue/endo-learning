"""五库合流证据聚合引擎（FS3 v0.2 + 模态分流 + 优雅降级）离线单元测试。"""
import json
import unittest
from unittest.mock import patch

from src import evidence_aggregator as agg


class AggregatorTests(unittest.TestCase):
    def test_fs3_red_line_from_fda_and_mgi_direct(self):
        # 1) openFDA HIGH_RISK 必须触发 RED_LINE_BLOCK
        res_fda = agg.evaluate_fs3_v02(
            fda_result={
                "fda_repro_flag": "HIGH_RISK",
                "set_id": "set-001",
                "matched_risk_phrases": ["contraindicated in pregnancy"],
            },
            woi_tiers={},
        )
        self.assertEqual(res_fda["fs3_grade"], "RED_LINE_BLOCK")
        self.assertIn("FDA_HIGH_RISK", res_fda["tier1_triggers"])

        # 2) MGI 直接表型命中 female_infertility 必须触发 RED_LINE_BLOCK
        vegfa_prof = {
            "status": "ok",
            "approvedSymbol": "VEGFA",
            "mouse_repro_hits": [{
                "modelPhenotypeId": "MP:0001926",
                "modelPhenotypeLabel": "female infertility",
                "targetInModelMgiId": "MGI:103178",
                "label_matches": ["female_infertility"],
                "class_matches": ["reproductive_system"],
            }],
            "safetyLiabilities": [],
        }
        res_mgi = agg.evaluate_fs3_v02(target_profiles=[vegfa_prof], woi_tiers={})
        self.assertEqual(res_mgi["fs3_grade"], "RED_LINE_BLOCK")
        self.assertIn("MGI_DIRECT_REPRO_RED_LINE", res_mgi["tier1_triggers"])

    def test_fs3_class_only_and_protein_woi_core_are_caution(self):
        # 仅宽泛分类命中（无 direct label_matches）应为 CAUTION 而非 RED_LINE_BLOCK
        ptgs1_prof = {
            "status": "ok",
            "approvedSymbol": "PTGS1",
            "mouse_repro_hits": [{
                "modelPhenotypeId": "MP:0009999",
                "modelPhenotypeLabel": "abnormal parturition",
                "targetInModelMgiId": "MGI:97797",
                "label_matches": [],
                "class_matches": ["reproductive_system"],
            }],
            "safetyLiabilities": [],
        }
        woi_tiers = {"PTGS1": {"tier": "Tier1_Core_Curated", "woi_celltype": "Luminal", "function_note": "COX-1"}}
        res = agg.evaluate_fs3_v02(
            target_profiles=[ptgs1_prof],
            mechanism_gene_symbols=["PTGS1"],
            woi_tiers=woi_tiers,
        )
        self.assertEqual(res["fs3_grade"], "CAUTION")
        self.assertIn("MGI_BROAD_REPRO_CLASS", res["tier2_triggers"])
        self.assertIn("WOI_CORE_PROTEIN_TARGET", res["tier2_triggers"])
        self.assertEqual(res["tier2_woi_core_genes"], ["PTGS1"])

    def test_fs3_clean_pass(self):
        res = agg.evaluate_fs3_v02(
            fda_result={"fda_repro_flag": "NO_FLAG_FOUND", "set_id": "set-clean", "matched_risk_phrases": []},
            target_profiles=[],
            woi_risk_flag="OTHER_HIT",
            woi_core_hits=[],
            woi_penalty=0.8,
            black_box_warning=False,
            woi_tiers={},
        )
        self.assertEqual(res["fs3_grade"], "PASS")
        json.dumps(res, allow_nan=False)

    def test_modality_routing_branches(self):
        # 分支 1：MGI 直接红线 -> 阻止全身小分子
        mgi_prof = {
            "status": "ok",
            "approvedSymbol": "VEGFA",
            "tractability": [{"modality": "SM", "label": "Approved Drug", "value": True}],
            "drugAndClinicalCandidates": {"count": 10},
            "mouse_repro_hits": [{"label_matches": ["female_infertility"], "class_matches": []}],
        }
        r1 = agg.recommend_modality(mgi_prof)
        self.assertEqual(r1["recommended_modality"], "siRNA_ASO_local_targeted_or_exclude")

        # 分支 2：临床小分子 + 无 MGI 红线 -> 现货小分子重定位
        sm_prof = {
            "status": "ok",
            "approvedSymbol": "ADRB1",
            "tractability": [{"modality": "SM", "label": "Approved Drug", "value": True}],
            "drugAndClinicalCandidates": {"count": 20},
            "mouse_repro_hits": [],
        }
        r2 = agg.recommend_modality(sm_prof)
        self.assertEqual(r2["recommended_modality"], "repurpose_small_molecule")

        # 分支 3：无小分子成药性 -> siRNA/ASO 递送
        undrug_prof = {
            "status": "ok",
            "approvedSymbol": "PROK1",
            "tractability": [{"modality": "AB", "label": "UniProt loc high conf", "value": True}],
            "drugAndClinicalCandidates": {"count": 0},
            "mouse_repro_hits": [],
        }
        r3 = agg.recommend_modality(undrug_prof)
        self.assertEqual(r3["recommended_modality"], "siRNA_ASO_targeted_delivery")

    def test_graceful_degradation_and_strict_json(self):
        # 模拟临床试验接口抛异常，聚合器应记录 warnings 且正常返回严格 JSON
        with patch.object(agg.chembl, "resolve_molecule", return_value={"status": "not_found", "query": "TestDrug"}), \
             patch.object(agg.opentargets, "search_drug_profile", return_value={"status": "not_found", "query": "TestDrug"}), \
             patch.object(agg.fda_label, "get_fda_repro_safety", return_value={"status": "not_found", "fda_repro_flag": "NOT_IN_FDA"}), \
             patch.object(agg.clinicaltrials, "search_trials", side_effect=RuntimeError("ct timeout")), \
             patch.object(agg.pubmed, "search_endo_literature", return_value=[{"status": "ok", "pmid": "11111111"}]), \
             patch.object(agg.pubmed, "search_repro_safety_literature", return_value=[]):
            rec = agg.audit_drug_candidate("TestDrug", lincs_row={"drug": "TestDrug", "reversal_score": float("nan")})
            self.assertTrue(any("clinicaltrials_exception" in w for w in rec["warnings"]))
            self.assertEqual(rec["verified_citations"]["verified_pmids"], ["11111111"])
            self.assertIsNone(rec["lincs"]["reversal_score"])
            json.dumps(rec, allow_nan=False)
