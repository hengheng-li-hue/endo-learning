"""周五 4 大新客户端（ChEMBL / openFDA / PubMed / ClinicalTrials）离线回归测试。"""
import json
import tempfile
import unittest
from unittest.mock import patch

import requests

from src.clients import chembl, clinicaltrials, fda_label, pubmed
from src.clients.http_utils import SnapshotClient


def _json_response(status: int, payload: dict) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload).encode("utf-8")
    return r


def _text_response(status: int, text: str) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = text.encode("utf-8")
    return r


class FridayClientsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = SnapshotClient(tmp.name, min_interval_sec=0)
        self.addCleanup(self.client.session.close)

    def test_clean_drug_name_strips_salts(self):
        self.assertEqual(chembl.clean_drug_name("fenoprofen calcium"), "fenoprofen")
        self.assertEqual(chembl.clean_drug_name("elagolix sodium"), "elagolix")
        self.assertEqual(chembl.clean_drug_name("Metformin Hydrochloride"), "Metformin")
        self.assertEqual(chembl.clean_drug_name("DrugX (monohydrate)"), "DrugX")

    def test_chembl_resolve_and_strict_json(self):
        payload = {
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
        with patch.object(chembl, "HTTP", self.client), patch.object(
            self.client.session, "request", return_value=_json_response(200, payload)
        ):
            res = chembl.resolve_molecule("fenoprofen")
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["molecule_chembl_id"], "CHEMBL1297")
            self.assertEqual(res["max_phase"], 4.0)
            self.assertTrue(res["black_box_warning"])
            json.dumps(res, allow_nan=False)

    def test_fda_high_risk_and_negation_guard(self):
        high_payload = {
            "results": [{
                "set_id": "abc-123",
                "effective_time": "20250101",
                "openfda": {"generic_name": ["METHOTREXATE"]},
                "boxed_warning": ["EMBRYO-FETAL TOXICITY: contraindicated in pregnancy."],
                "pregnancy": ["May cause fetal death and teratogenic effects."],
            }]
        }
        with patch.object(fda_label, "HTTP", self.client), patch.object(
            self.client.session, "request", return_value=_json_response(200, high_payload)
        ):
            res = fda_label.get_fda_repro_safety("methotrexate")
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["fda_repro_flag"], "HIGH_RISK")
            self.assertEqual(res["set_id"], "abc-123")
            json.dumps(res, allow_nan=False)

        # 否定语境不应被误标为 HIGH_RISK
        neg_flag, _ = fda_label._classify_repro_risk({
            "pregnancy": "Animal studies showed no evidence of teratogenicity. Background risk of birth defects and miscarriage."
        })
        self.assertEqual(neg_flag, "NO_FLAG_FOUND")

    def test_fda_not_found_returns_structured_status(self):
        with patch.object(fda_label, "HTTP", self.client), patch.object(
            self.client.session, "request", return_value=_json_response(404, {"error": {"code": "NOT_FOUND"}})
        ):
            res = fda_label.get_fda_repro_safety("FAKE_DRUG_XYZ")
            self.assertEqual(res["status"], "not_found")
            self.assertEqual(res["fda_repro_flag"], "NOT_IN_FDA")
            json.dumps(res, allow_nan=False)

    def test_pubmed_xml_parse_and_cache(self):
        esearch = {"esearchresult": {"idlist": ["12345678"]}}
        efetch_xml = """<?xml version="1.0"?>
        <PubmedArticleSet>
          <PubmedArticle>
            <MedlineCitation>
              <PMID>12345678</PMID>
              <Article>
                <Journal>
                  <ISOAbbreviation>Fertil Steril</ISOAbbreviation>
                  <JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue>
                </Journal>
                <ArticleTitle>Test endometriosis study.</ArticleTitle>
                <Abstract><AbstractText Label="RESULT">Reduced lesion size.</AbstractText></Abstract>
              </Article>
            </MedlineCitation>
          </PubmedArticle>
        </PubmedArticleSet>"""
        replies = [_json_response(200, esearch), _text_response(200, efetch_xml)]
        with patch.object(pubmed, "HTTP", self.client), patch.object(
            self.client.session, "request", side_effect=replies
        ):
            rows = pubmed.search_endo_literature("simvastatin", max_results=2)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["pmid"], "12345678")
            self.assertEqual(rows[0]["pub_year"], 2024)
            self.assertIn("pubmed.ncbi.nlm.nih.gov/12345678", rows[0]["pubmed_url"])
            json.dumps(rows, allow_nan=False)
            # 第二次调用应完全命中快照缓存（不触发新网络请求）
            rows2 = pubmed.search_endo_literature("simvastatin", max_results=2)
            self.assertEqual(rows2, rows)
            self.assertEqual(self.client.hits, 2)

    def test_clinicaltrials_parses_why_stopped_and_pregnancy(self):
        ct_payload = {
            "studies": [{
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT99999999", "briefTitle": "Endo Trial"},
                    "statusModule": {"overallStatus": "TERMINATED", "whyStopped": "Lack of efficacy"},
                    "designModule": {"phases": ["PHASE2"], "enrollmentInfo": {"count": 120}},
                    "eligibilityModule": {"eligibilityCriteria": "Exclusion: Pregnant or lactating women."},
                }
            }]
        }
        with patch.object(clinicaltrials, "HTTP", self.client), patch.object(
            self.client.session, "request", return_value=_json_response(200, ct_payload)
        ):
            rows = clinicaltrials.search_trials("raloxifene", condition="endometriosis")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["nct_id"], "NCT99999999")
            self.assertEqual(rows[0]["why_stopped"], "Lack of efficacy")
            self.assertTrue(rows[0]["mentions_pregnancy_exclusion"])
            json.dumps(rows, allow_nan=False)
