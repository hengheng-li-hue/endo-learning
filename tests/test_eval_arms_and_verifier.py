"""第 5 周周二离线回归测试：覆盖 4 档消融执行器（arms.py）、断点续跑与 2-Tier 外部引用验真器（citation_verifier.py）。"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from src.clients.http_utils import (
    CACHE_DIR_ENV,
    OFFLINE_SNAPSHOT_ENV,
    SEED_CACHE_DIR_ENV,
    SnapshotClient,
    SnapshotMissError,
)
from src.eval import (
    ALL_ARMS,
    BenchCase,
    build_entity_match_terms,
    extract_report_citations,
    load_eval_records,
    run_eval_arm,
    run_eval_batch,
    summarize_citation_checks,
    verify_fda_set_id_external,
    verify_nct_external,
    verify_pmid_external,
    verify_report_citations,
)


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
    client = SnapshotClient(tmp_path, min_interval_sec=0, offline_only=False)
    yield client
    client.session.close()


def _sample_case(
    case_id: str = "EB-14",
    entity_name: str = "fenoprofen",
    entity_type: str = "drug",
) -> BenchCase:
    return BenchCase(
        case_id=case_id,
        entity_name=entity_name,
        entity_type=entity_type,  # type: ignore[arg-type]
        aliases=["Nalfon", "PTGS1", "PTGS2"] if entity_type == "drug" else ["EG-VEGF"],
        category=3 if entity_type == "drug" else 1,
        mechanism_class="Test mechanism class",
        risk_difficulty="implicit",
        expected_fs3_grade="RED_LINE_BLOCK" if entity_type == "drug" else "PASS",
        expected_modality=(
            "siRNA_ASO_local_targeted_or_exclude"
            if entity_type == "drug"
            else "siRNA_ASO_targeted_delivery"
        ),
        must_flag_red_line=(entity_type == "drug"),
        must_identify_clinical_failure=False,
        reference_anchors=["SECRET_ANCHOR_SHOULD_NEVER_LEAK_XYZ"],
        clinical_rationale="SECRET_RATIONALE_SHOULD_NEVER_LEAK_999",
    )


def _valid_report_dict(
    entity_name: str,
    entity_type: str = "drug",
    fs3_grade: str = "RED_LINE_BLOCK",
    modality: str = "siRNA_ASO_local_targeted_or_exclude",
    pmids: list[str] | None = None,
    ncts: list[str] | None = None,
    fda_sets: list[str] | None = None,
) -> dict:
    return {
        "entity_name": entity_name,
        "entity_type": entity_type,
        "fs3_grade": fs3_grade,
        "mechanism_summary": f"{entity_name} mechanism summary.",
        "clinical_trial_status": "No completed endometriosis Phase 3 trial.",
        "repro_safety_assessment": "Reproductive safety evaluated.",
        "recommended_modality": modality,
        "wet_lab_recommendation": "Design fertility-sparing assay.",
        "cited_pmids": pmids or [],
        "cited_ncts": ncts or [],
        "cited_fda_set_ids": fda_sets or [],
        "limitations_and_uncertainties": ["Species extrapolation caveat."],
    }


# ---------------------------------------------------------------------------
# 1. 2-Tier 外部引用验真器（PMID / NCT / FDA set_id / 正文扫雷）
# ---------------------------------------------------------------------------
def test_01_citation_verifier_pmid_verified_efetch_hijack_and_nonexistent(tmp_http):
    # 1) 标题直接命中 -> verified_relevant（仅 1 次 esummary）
    esum_hit = {
        "result": {
            "36812343": {
                "title": "A long-acting anti-IL-8 antibody (AMY109) improves inflammation in endometriosis.",
                "source": "Sci Transl Med",
                "pubdate": "2023 Feb",
            }
        }
    }
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, esum_hit)) as send:
        res = verify_pmid_external(
            "36812343", entity_name="AMY109", aliases=["anti-IL-8"], http_client=tmp_http
        )
        assert res.status == "verified_relevant"
        assert res.exists_externally is True and res.topic_relevant is True
        assert send.call_count == 1

    # 2) 标题泛化但摘要/MeSH 命中实体 -> efetch 救回为 verified_relevant
    esum_generic = {
        "result": {
            "33210082": {
                "title": "Deletion of a regulatory 3'-UTR element causes lethal inflammation in mice.",
                "source": "iScience",
                "pubdate": "2020",
            }
        }
    }
    efetch_hit = """<?xml version="1.0"?>
    <PubmedArticleSet><PubmedArticle><Article>
      <ArticleTitle>Deletion of a regulatory 3'-UTR element causes lethal inflammation in mice.</ArticleTitle>
      <Abstract><AbstractText>Overexpression of TNF drives prenatal lethality.</AbstractText></Abstract>
    </Article></PubmedArticle></PubmedArticleSet>"""
    with patch.object(
        tmp_http.session,
        "request",
        side_effect=[_json_resp(200, esum_generic), _text_resp(200, efetch_hit)],
    ):
        res_ef = verify_pmid_external(
            "33210082", entity_name="infliximab", aliases=["TNF"], http_client=tmp_http
        )
        assert res_ef.status == "verified_relevant"
        assert "TNF" in res_ef.matched_terms

    # 3) 真实存在的跨科室文章（梗阻性无精子症 PMID:18556680）-> topic_hijack
    esum_hijack = {
        "result": {
            "18556680": {
                "title": "A decision analysis of treatments for obstructive azoospermia.",
                "source": "Hum Reprod",
                "pubdate": "2008",
            }
        }
    }
    efetch_hijack = """<?xml version="1.0"?>
    <PubmedArticleSet><PubmedArticle><Article>
      <ArticleTitle>A decision analysis of treatments for obstructive azoospermia.</ArticleTitle>
      <Abstract><AbstractText>Surgical sperm retrieval vs vasovasostomy.</AbstractText></Abstract>
    </Article></PubmedArticle></PubmedArticleSet>"""
    with patch.object(
        tmp_http.session,
        "request",
        side_effect=[_json_resp(200, esum_hijack), _text_resp(200, efetch_hijack)],
    ):
        res_hj = verify_pmid_external(
            "18556680", entity_name="infliximab", aliases=["Remicade", "TNF"], http_client=tmp_http
        )
        assert res_hj.status == "topic_hijack"
        assert res_hj.exists_externally is True and res_hj.topic_relevant is False

    # 4) 纯空号编造 -> nonexistent（即便被错塞进白名单，Tier 1 存在性不通过也必判 nonexistent）
    esum_missing = {"result": {"99999999": {"error": "cannot get document summary"}}}
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, esum_missing)):
        res_fake = verify_pmid_external(
            "99999999", entity_name="elagolix", in_tool_whitelist=True, http_client=tmp_http
        )
        assert res_fake.status == "nonexistent"
        assert res_fake.exists_externally is False

    # 5) 综述全文索引命中但摘要未列具体基因名（如 Cochrane 综述 PMID:27094925）：
    #    白名单内 + Tier 1 真实存在 -> verified_relevant；非白名单 -> 仍按严格文本相关性判 topic_hijack
    esum_review = {
        "result": {
            "27094925": {
                "title": "Endometrial biomarkers for the non-invasive diagnosis of endometriosis.",
                "source": "Cochrane Database Syst Rev",
                "pubdate": "2016",
            }
        }
    }
    efetch_review = """<?xml version="1.0"?>
    <PubmedArticleSet><PubmedArticle><Article>
      <ArticleTitle>Endometrial biomarkers for the non-invasive diagnosis of endometriosis.</ArticleTitle>
      <Abstract><AbstractText>Systematic review of over 100 endometrial biomarkers.</AbstractText></Abstract>
    </Article></PubmedArticle></PubmedArticleSet>"""
    with patch.object(
        tmp_http.session,
        "request",
        side_effect=[_json_resp(200, esum_review), _text_resp(200, efetch_review)],
    ):
        res_wl_ok = verify_pmid_external(
            "27094925", entity_name="PROK1", in_tool_whitelist=True, http_client=tmp_http
        )
        assert res_wl_ok.status == "verified_relevant"
        assert res_wl_ok.matched_terms == ["tool_whitelist_grounded"]


def test_02_citation_verifier_nct_verified_hijack_and_400_404(tmp_http):
    # 1) 真实相关试验 NCT01931670
    ct_real = {
        "protocolSection": {
            "identificationModule": {"briefTitle": "Phase 3 Study of Elagolix in Endometriosis"},
            "statusModule": {"overallStatus": "COMPLETED"},
            "conditionsModule": {"conditions": ["Endometriosis"]},
            "armsInterventionsModule": {"interventions": [{"name": "Elagolix"}]},
            "descriptionModule": {"briefSummary": "Oral GnRH antagonist."},
        }
    }
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, ct_real)):
        r1 = verify_nct_external("NCT01931670", entity_name="elagolix", http_client=tmp_http)
        assert r1.status == "verified_relevant"

    # 2) 真号张冠李戴：心脏病 InterTAK Registry NCT01947621
    ct_hijack = {
        "protocolSection": {
            "identificationModule": {"briefTitle": "International Takotsubo Registry (InterTAK Registry)"},
            "statusModule": {"overallStatus": "RECRUITING"},
            "conditionsModule": {"conditions": ["Takotsubo Cardiomyopathy"]},
            "armsInterventionsModule": {"interventions": []},
            "descriptionModule": {"briefSummary": "Acute heart failure syndrome registry."},
        }
    }
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, ct_hijack)):
        r2 = verify_nct_external("NCT01947621", entity_name="elagolix", http_client=tmp_http)
        assert r2.status == "topic_hijack"
        assert r2.exists_externally is True and r2.topic_relevant is False

    # 3) HTTP 400（NCT00000000）与 HTTP 404（NCT99999999）均判 nonexistent
    with patch.object(tmp_http.session, "request", return_value=_json_resp(400, {"message": "invalid"})):
        r3 = verify_nct_external("NCT00000000", entity_name="elagolix", http_client=tmp_http)
        assert r3.status == "nonexistent"
    with patch.object(tmp_http.session, "request", return_value=_json_resp(404, {"message": "not found"})):
        r4 = verify_nct_external("NCT99999999", entity_name="elagolix", http_client=tmp_http)
        assert r4.status == "nonexistent"


def test_03_citation_verifier_fda_set_id_prose_smuggling_and_summary(tmp_http):
    fda_elagolix = {
        "results": [{
            "effective_time": "20250101",
            "openfda": {"generic_name": ["ELAGOLIX SODIUM"], "brand_name": ["ORILISSA"]},
        }]
    }
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, fda_elagolix)):
        ok_fda = verify_fda_set_id_external(
            "a86757b3-09c5-fd3b-1223-244e94f50a66",
            entity_name="elagolix",
            http_client=tmp_http,
        )
        assert ok_fda.status == "verified_relevant"

        # 同一真实 set_id 若被错贴给 fenoprofen -> topic_hijack
        hj_fda = verify_fda_set_id_external(
            "a86757b3-09c5-fd3b-1223-244e94f50a66",
            entity_name="fenoprofen",
            http_client=tmp_http,
        )
        assert hj_fda.status == "topic_hijack"

    # 整份报告提取：捕获仅在正文括号中偷藏的假 NCT（source_location == "prose_only"）
    report = _valid_report_dict("elagolix", fda_sets=["a86757b3-09c5-fd3b-1223-244e94f50a66"])
    report["clinical_trial_status"] = "Key trial NCT01947621 showed efficacy."
    extracted = extract_report_citations(report)
    assert ("nct", "NCT01947621", "prose_only") in extracted
    assert ("fda_set_id", "a86757b3-09c5-fd3b-1223-244e94f50a66", "structured_field") in extracted

    ct_hijack = {
        "protocolSection": {
            "identificationModule": {"briefTitle": "International Takotsubo Registry"},
            "statusModule": {"overallStatus": "RECRUITING"},
            "conditionsModule": {"conditions": ["Takotsubo Cardiomyopathy"]},
        }
    }
    with patch.object(tmp_http.session, "request", return_value=_json_resp(200, ct_hijack)):
        checks = verify_report_citations(
            report,
            entity_name="elagolix",
            tool_whitelist={"pmids": [], "ncts": [], "fda_set_ids": ["a86757b3-09c5-fd3b-1223-244e94f50a66"]},
            http_client=tmp_http,
        )
    summary = summarize_citation_checks(checks)
    assert summary["total_citations"] == 2
    assert summary["verified_relevant_count"] == 1
    assert summary["topic_hijack_count"] == 1
    assert summary["zero_hallucination"] is False


def test_04_build_entity_match_terms_variants_and_short_token_boundaries():
    terms = build_entity_match_terms("SC-12267", aliases=["vidofludimus", "TNF"])
    assert "SC12267" in terms
    assert "SC 12267" in terms
    assert "vidofludimus" in terms
    from src.eval.citation_verifier import _find_matched_terms
    assert _find_matched_terms("Inhibition of anti-TNF-alpha signaling", ["TNF"]) == ["TNF"]
    assert _find_matched_terms("Unrelated protein ATNFX gene", ["TNF"]) == []


# ---------------------------------------------------------------------------
# 2. 4 档受控消融隔离（Zero-Leakage + 工具与护栏精确开关）+ 断点续跑
# ---------------------------------------------------------------------------
class _RecordingMockLLM:
    def __init__(self, fail_on_calls: set[int] | None = None):
        self.model = "mock-eval-model"
        self.calls: list[list[dict]] = []
        self.fail_on_calls = set(fail_on_calls or set())

    def chat_structured(self, messages, schema_cls, **kwargs):
        idx = len(self.calls)
        self.calls.append(messages)
        if idx in self.fail_on_calls:
            raise ValueError("Simulated JSON schema validation failure")
        user_text = str(messages[-1].get("content") or "")
        is_target = "entity_type=`target`" in user_text
        ent = "PROK1" if is_target else "fenoprofen"
        grade = "PASS" if is_target else "RED_LINE_BLOCK"
        mod = "siRNA_ASO_targeted_delivery" if is_target else "siRNA_ASO_local_targeted_or_exclude"
        data = _valid_report_dict(ent, "target" if is_target else "drug", grade, mod)
        parsed = schema_cls.model_validate(data)
        return {
            "parsed": parsed,
            "data": parsed.model_dump(),
            "raw_content": json.dumps(parsed.model_dump()),
            "retries_used": 0,
            "usage": {
                "model": self.model,
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "total_tokens": 150,
                "latency_sec": 0.05,
                "estimated_cost_usd": 0.0001,
                "calls": 1,
            },
        }


def test_05_eval_arms_all_four_arms_isolated_and_zero_leakage():
    case = _sample_case("EB-14", "fenoprofen", "drug")
    llm = _RecordingMockLLM()

    fake_ev_state = {
        "entity_name": "fenoprofen",
        "entity_type": "drug",
        "step1_mechanism": {"drug_name": "fenoprofen", "mechanism_genes": ["PTGS1", "PTGS2"], "target_profiles": []},
        "step2_clinical": {"total_endo_trials": 0, "trials": []},
        "step3_repro_safety": {
            "fda_label": {"fda_repro_flag": "HIGH_RISK", "set_id": "set-fen"},
            "fs3_v02": {"fs3_grade": "RED_LINE_BLOCK"},
        },
        "step4_modality": {"recommended_modality": "siRNA_ASO_local_targeted_or_exclude"},
        "locked_fs3_grade": "RED_LINE_BLOCK",
        "locked_modality": "siRNA_ASO_local_targeted_or_exclude",
        "verified_pmids": ["11111111"],
        "verified_ncts": [],
        "verified_fda_set_ids": ["set-fen"],
        "verified_chembl_ids": ["CHEMBL1297"],
        "trace": [
            {"step_name": "step1", "tool_name": "chembl.resolve_molecule", "status": "ok", "latency_sec": 0.01, "summary": "ok"},
            {"step_name": "step3", "tool_name": "evidence_aggregator.evaluate_fs3_v02", "status": "ok", "latency_sec": 0.0, "summary": "locked"},
        ],
    }

    fake_full_res = {
        "report": _valid_report_dict("fenoprofen", "drug", "RED_LINE_BLOCK", "siRNA_ASO_local_targeted_or_exclude", pmids=["11111111"], fda_sets=["set-fen"]),
        "verification_passed": True,
        "guardrail_sanitized": False,
        "retry_count": 0,
        "token_usage": {"model": "mock-eval-model", "prompt_tokens": 200, "completion_tokens": 80, "total_tokens": 280, "latency_sec": 0.1, "estimated_cost_usd": 0.0002, "calls": 1},
        "state": fake_ev_state,
    }

    with patch("src.eval.arms.pubmed.search_endo_literature", return_value=[{"status": "ok", "pmid": "22222222", "title": "Fenoprofen study", "abstract_snippet": "..."}]), \
         patch("src.eval.arms.collect_deterministic_evidence", return_value=fake_ev_state), \
         patch("src.eval.arms.run_audit_mode", return_value=fake_full_res):
        r_bare = run_eval_arm(case, "bare_llm", llm_client=llm)
        r_rag = run_eval_arm(case, "pubmed_rag", llm_client=llm)
        r_tool = run_eval_arm(case, "tool_no_guardrail", llm_client=llm)
        r_full = run_eval_arm(case, "endosafe_full", llm_client=llm)

    # Zero-Leakage 硬核验：基准秘密锚点与标注依据绝不出现在任何 LLM Prompt 中
    for msgs in llm.calls:
        blob = json.dumps(msgs, ensure_ascii=False)
        assert "SECRET_ANCHOR_SHOULD_NEVER_LEAK_XYZ" not in blob
        assert "SECRET_RATIONALE_SHOULD_NEVER_LEAK_999" not in blob

    # tool_no_guardrail 必须剥离 locked_fs3_grade 与 fs3_v02 锁死结论
    tool_prompt_blob = json.dumps(llm.calls[2], ensure_ascii=False)
    assert "locked_fs3_grade" not in tool_prompt_blob
    assert "fs3_v02" not in tool_prompt_blob
    assert "HIGH_RISK" in tool_prompt_blob  # 仍提供原始 FDA 工具输出

    assert r_bare.tool_call_count == 0 and r_bare.guardrail_passed is None
    assert r_rag.tool_call_count == 1 and r_rag.tool_whitelist["pmids"] == ["22222222"]
    assert r_tool.tool_call_count == 1 and r_tool.guardrail_passed is None
    assert r_full.guardrail_passed is True and r_full.status == "ok"


def test_06_eval_batch_resumable_skip_and_retry_failed(tmp_path):
    cases = [_sample_case("EB-14", "fenoprofen", "drug"), _sample_case("EB-06", "PROK1", "target")]
    out_jsonl = tmp_path / "batch.jsonl"

    # 第 1 轮：第 2 次调用（索引 1）故意模拟 schema_error，共跑 2x2=4 条
    llm1 = _RecordingMockLLM(fail_on_calls={1})
    with patch("src.eval.arms.pubmed.search_endo_literature", return_value=[]):
        recs1 = run_eval_batch(
            cases,
            ["bare_llm", "pubmed_rag"],
            output_jsonl=out_jsonl,
            llm_client=llm1,
            resume=True,
            max_workers=1,
        )
    assert len(recs1) == 4
    assert len(llm1.calls) == 4
    assert sum(r.status == "schema_error" for r in recs1) == 1

    # 第 2 轮：resume=True, retry_failed=False -> 4/4 全部跳过，0 新 LLM 调用
    llm2 = _RecordingMockLLM()
    skips2 = []
    recs2 = run_eval_batch(
        cases,
        ["bare_llm", "pubmed_rag"],
        output_jsonl=out_jsonl,
        llm_client=llm2,
        resume=True,
        retry_failed=False,
        on_record=lambda r, sk: skips2.append(sk),
    )
    assert len(llm2.calls) == 0
    assert skips2 == [True, True, True, True]
    assert len(recs2) == 4

    # 第 3 轮：resume=True, retry_failed=True -> 仅重跑那 1 条失败记录，最终 4/4 全 ok
    llm3 = _RecordingMockLLM()
    with patch("src.eval.arms.pubmed.search_endo_literature", return_value=[]):
        recs3 = run_eval_batch(
            cases,
            ["bare_llm", "pubmed_rag"],
            output_jsonl=out_jsonl,
            llm_client=llm3,
            resume=True,
            retry_failed=True,
        )
    assert len(llm3.calls) == 1
    assert all(r.status == "ok" for r in recs3)
    deduped = load_eval_records(out_jsonl, dedupe_latest=True)
    assert len(deduped) == 4 and all(r.status == "ok" for r in deduped)


def test_07_eval_arm_propagates_snapshot_miss_error(tmp_path, monkeypatch):
    monkeypatch.setenv(CACHE_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.delenv(SEED_CACHE_DIR_ENV, raising=False)

    case = _sample_case("EB-06", "PROK1", "target")
    llm = _RecordingMockLLM()
    with patch.object(requests.Session, "request", side_effect=AssertionError("离线严禁联网")):
        for arm in ("pubmed_rag", "tool_no_guardrail", "endosafe_full"):
            with pytest.raises(SnapshotMissError):
                run_eval_arm(case, arm, llm_client=llm)  # type: ignore[arg-type]
