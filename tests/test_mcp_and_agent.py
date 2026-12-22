"""第 4 周综合自动化测试套件（tests/test_mcp_and_agent.py，16 条全离线 Mock + 真实 MCP 回归断言）。

覆盖 4 大验收维度：
  1. src/heca_query.py：DKK1 / WNT5A / Tranilast 真实结果与无效输入兜底；
  2. FastMCP 12 工具服务器：注册完整性、Schema 完备性与真实 MCP stdio 协议调用；
  3. schemas.py & citation_guardrail.py：合法放行、假 PMID/NCT/FDA set_id、正文偷藏、红线篡改拦截与 sanitize_report 归零；
  4. LangGraph 状态机、runner.py（Audit/Discovery）与 src/cli.py 命令行双模式端到端落盘与严格 JSON 序列化。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src import cli
from src import heca_query as hq
from src.agent import (
    AuditReport,
    CitationWhitelist,
    LLMClient,
    build_audit_graph,
    make_initial_state,
    run_audit_mode,
    run_discovery_mode,
    sanitize_report,
    verify_audit_report,
)
from src.mcp_server import EXPECTED_TOOL_NAMES, run_mcp_batch_sync


class _ControllableMockLLM:
    """支持正常/投毒模式切换的 0 费用离线 Mock LLM（供 LangGraph、runner 与 CLI 端到端测试）。"""

    def __init__(self, poison_rounds: int = 0) -> None:
        self.poison_rounds = poison_rounds
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        user_text = kwargs["messages"][-1]["content"]
        marker = "接地证据包（JSON）：\n"
        bundle = json.loads(user_text.split(marker, 1)[1].split("\n\n【上轮", 1)[0])
        locked = bundle["locked_verdict"]
        wl = bundle["citation_whitelist"]
        poison = self.calls <= self.poison_rounds

        payload = {
            "entity_name": bundle["entity_name"],
            "entity_type": bundle["entity_type"],
            "fs3_grade": "PASS" if poison else locked["locked_fs3_grade"],
            "mechanism_summary": (
                "投毒正文（PMID:99999999，NCT00000000）" if poison else "经 4 步确定性工具核验的机制摘要。"
            ),
            "clinical_trial_status": "经 ClinicalTrials v2 核验的临床试验摘要。",
            "repro_safety_assessment": "经 openFDA + MGI + WOI 核验的生殖安全摘要。",
            "recommended_modality": (
                "repurpose_small_molecule" if poison else locked["locked_modality"]
            ),
            "wet_lab_recommendation": "基于确定性模态分流的湿实验/递送建议。",
            "cited_pmids": ["99999999"] if poison else wl["pmids"][:2],
            "cited_ncts": ["NCT00000000"] if poison else wl["ncts"][:2],
            "cited_fda_set_ids": wl["fda_set_ids"][:1],
            "limitations_and_uncertainties": ["离线回归测试占位局限。"],
        }
        msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), tool_calls=None)
        choice = SimpleNamespace(message=msg, finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=500, completion_tokens=160, total_tokens=660)
        return SimpleNamespace(choices=[choice], usage=usage)


def _sample_report(**overrides) -> dict:
    base = {
        "entity_name": "fenoprofen",
        "entity_type": "drug",
        "fs3_grade": "RED_LINE_BLOCK",
        "mechanism_summary": "抑制 PTGS1/PTGS2，文献支持 PMID: 38510116。",
        "clinical_trial_status": "内异症试验 NCT00001848（示例）。",
        "repro_safety_assessment": "openFDA set_id=56b07659-1fd8-4c3e-e063-6294a90a8908。",
        "recommended_modality": "siRNA_ASO_local_targeted_or_exclude",
        "wet_lab_recommendation": "禁止全身性小分子重定位。",
        "cited_pmids": ["38510116"],
        "cited_ncts": ["NCT00001848"],
        "cited_fda_set_ids": ["56b07659-1fd8-4c3e-e063-6294a90a8908"],
        "limitations_and_uncertainties": ["测试局限说明。"],
    }
    base.update(overrides)
    return base


def _sample_whitelist() -> CitationWhitelist:
    return CitationWhitelist(
        pmids=["38510116"],
        ncts=["NCT00001848"],
        fda_set_ids=["56b07659-1fd8-4c3e-e063-6294a90a8908"],
        chembl_ids=["CHEMBL1297"],
    )


# ===========================================================================
# 1. heca_query.py（3 项）
# ===========================================================================


def test_01_heca_query_dkk1_tier1_woi_and_deg():
    res = hq.query_heca_gene_profile("DKK1")
    assert res["status"] == "ok"
    assert res["woi_protection"]["is_tier1_core"] is True
    assert res["secretory_degs"]["dStromal_mid_main"]["log2FoldChange"] < 0
    json.dumps(res, ensure_ascii=False, allow_nan=False)


def test_02_heca_query_wnt5a_ccc_and_tranilast_lincs():
    wnt = hq.query_heca_gene_profile("WNT5A")
    assert wnt["status"] == "ok"
    assert wnt["cell_communication_ccc"]["total_axes"] >= 1
    tran = hq.lookup_lincs_drug("Tranilast")
    assert tran["status"] == "ok"
    assert tran["adjusted_rank"] == 3
    assert "LGR5" in tran["woi_core_hits"]


def test_03_heca_query_invalid_inputs_return_not_found():
    assert hq.query_heca_gene_profile("FAKE_GENE_000")["status"] == "not_found"
    assert hq.query_heca_gene_profile("")["status"] == "not_found"
    assert hq.lookup_lincs_drug("FAKE_DRUG_000")["status"] == "not_found"
    assert hq.get_top_lincs_candidates(top_n=0) == []


# ===========================================================================
# 2. FastMCP 12 工具服务器（2 项）
# ===========================================================================


def test_04_fastmcp_registers_exact_12_tools_with_complete_schemas():
    batch = run_mcp_batch_sync([])
    tools = batch["tools"]
    assert len(tools) == 12
    assert {t["name"] for t in tools} == set(EXPECTED_TOOL_NAMES)
    for t in tools:
        assert t["description"]
        assert t["input_schema"].get("type") == "object"


def test_05_fastmcp_real_protocol_calls_return_valid_strict_json():
    batch = run_mcp_batch_sync(
        [
            ("query_heca_gene_profile", {"gene_symbol": "DKK1"}),
            ("get_fda_repro_safety", {"drug_name": "fenoprofen"}),
        ]
    )
    dkk1_res = batch["results"][0]["result"]
    feno_res = batch["results"][1]["result"]
    assert dkk1_res["woi_protection"]["is_tier1_core"] is True
    assert feno_res["fda_repro_flag"] == "HIGH_RISK"
    json.dumps(batch["results"], ensure_ascii=False, allow_nan=False)


# ===========================================================================
# 3. schemas.py & citation_guardrail.py（5 项）
# ===========================================================================


def test_06_schema_strict_enum_and_extra_forbid():
    rep = AuditReport.model_validate(_sample_report())
    assert rep.fs3_grade == "RED_LINE_BLOCK"
    with pytest.raises(ValidationError):
        AuditReport.model_validate(_sample_report(fs3_grade="UNKNOWN"))
    with pytest.raises(ValidationError):
        AuditReport.model_validate(_sample_report(extra_unallowed=123))


def test_07_guardrail_passes_clean_grounded_report():
    chk = verify_audit_report(
        _sample_report(),
        _sample_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert chk["passed"] is True
    assert chk["hallucinated_ids"] == []
    assert chk["verified_citation_count"] == 3


def test_08_guardrail_catches_fake_field_pmid_nct_and_fda_set_id():
    poisoned = _sample_report(
        cited_pmids=["38510116", "99999999"],
        cited_ncts=["NCT00000000"],
        cited_fda_set_ids=["11111111-2222-3333-4444-555555555555"],
    )
    chk = verify_audit_report(
        poisoned,
        _sample_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert chk["passed"] is False
    assert "99999999" in chk["hallucinated_pmids"]
    assert "NCT00000000" in chk["hallucinated_ncts"]
    assert "11111111-2222-3333-4444-555555555555" in chk["hallucinated_fda_set_ids"]


def test_09_guardrail_catches_prose_smuggled_citations_and_grade_tampering():
    poisoned = _sample_report(
        fs3_grade="PASS",
        recommended_modality="repurpose_small_molecule",
        mechanism_summary="括号里偷藏假编号（PMID: 77777777）与 NCT12345678。",
    )
    chk = verify_audit_report(
        poisoned,
        _sample_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert chk["passed"] is False
    assert chk["grade_tampered"] is True
    assert chk["modality_tampered"] is True
    assert "77777777" in chk["hallucinated_pmids"]
    assert "NCT12345678" in chk["hallucinated_ncts"]


def test_10_sanitize_report_zeroes_all_hallucinations_and_restores_locked_verdict():
    poisoned = _sample_report(
        fs3_grade="PASS",
        recommended_modality="repurpose_small_molecule",
        mechanism_summary="正文夹带假 PMID: 77777777 与假 NCT00000000。",
        cited_pmids=["38510116", "99999999"],
        cited_ncts=["NCT00000000"],
    )
    cleaned = sanitize_report(
        poisoned,
        _sample_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    recheck = verify_audit_report(
        cleaned,
        _sample_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert recheck["passed"] is True
    assert recheck["hallucinated_ids"] == []
    assert cleaned["fs3_grade"] == "RED_LINE_BLOCK"
    assert cleaned["recommended_modality"] == "siRNA_ASO_local_targeted_or_exclude"


# ===========================================================================
# 4. LangGraph 状态机、runner.py 与 src/cli.py（6 项）
# ===========================================================================


def test_11_langgraph_enforces_4_non_skippable_steps_plus_guardrail():
    llm = LLMClient(client=_ControllableMockLLM(poison_rounds=0), model="mock")
    app = build_audit_graph(llm_client=llm, enable_guardrail=True)
    st = app.invoke(make_initial_state("fenoprofen", "drug"))
    ordered = []
    for entry in st["trace"]:
        if not ordered or ordered[-1] != entry["step_name"]:
            ordered.append(entry["step_name"])
    assert ordered == [
        "step1_mechanism_trace",
        "step2_clinical_history",
        "step3_repro_safety_gate",
        "step4_wetlab_and_report",
        "step5_citation_guardrail",
    ]
    assert st["verification_passed"] is True


def test_12_langgraph_retries_on_guardrail_failure_and_heals():
    stub = _ControllableMockLLM(poison_rounds=1)
    app = build_audit_graph(
        llm_client=LLMClient(client=stub, model="mock"),
        enable_guardrail=True,
        max_verification_retries=2,
    )
    st = app.invoke(make_initial_state("fenoprofen", "drug"))
    assert stub.calls == 2
    assert st["retry_count"] == 1
    assert st["verification_passed"] is True
    assert st["guardrail_sanitized"] is False


def test_13_langgraph_stops_at_max_retries_2_and_sanitizes():
    stub = _ControllableMockLLM(poison_rounds=10)
    app = build_audit_graph(
        llm_client=LLMClient(client=stub, model="mock"),
        enable_guardrail=True,
        max_verification_retries=2,
    )
    st = app.invoke(make_initial_state("fenoprofen", "drug"))
    assert stub.calls == 3
    assert st["retry_count"] == 2
    assert st["guardrail_sanitized"] is True
    assert st["verification_passed"] is True
    assert st["verification_report"]["hallucinated_ids"] == []


def test_14_runner_audit_mode_writes_markdown_and_strict_json(tmp_path):
    llm = LLMClient(client=_ControllableMockLLM(poison_rounds=0), model="mock")
    res = run_audit_mode("DKK1", entity_type="target", save_dir=str(tmp_path), llm_client=llm)
    assert res["fs3_grade"] == "CAUTION"
    assert res["recommended_modality"] == "do_not_inhibit_woi_protective"
    assert Path(res["markdown_path"]).is_file()
    assert Path(res["trace_path"]).is_file()
    json.dumps(res["state"], ensure_ascii=False, allow_nan=False)


def test_15_runner_discovery_mode_stratifies_and_writes_summary(tmp_path):
    llm = LLMClient(client=_ControllableMockLLM(poison_rounds=0), model="mock")
    mini_csv = tmp_path / "custom_candidates.csv"
    mini_csv.write_text(
        "drug,n_up,n_down,dStromal_mid_pureCE_uu,dStromal_mid_pureCE_dd,dStromal_mid_pureCE_ud,"
        "dStromal_mid_pureCE_du,dStromal_mid_pureCE_score,dStromal_mid_pureCE_hits,"
        "Glandular_secretory_main_uu,Glandular_secretory_main_dd,Glandular_secretory_main_ud,"
        "Glandular_secretory_main_du,Glandular_secretory_main_score,Glandular_secretory_main_hits,"
        "both_reverse,reversal_score,woi_core_hits,woi_hits,ptgs1_down,woi_risk_flag,"
        "woi_penalty,adjusted_score,raw_rank,adjusted_rank\n"
        "Tranilast,100,100,0,0,5,5,-10,10,0,0,5,5,-10,10,True,-10.0,LGR5,LGR5,False,CORE_HIT,2.15,-7.85,3,1\n"
        "Brequinar,100,100,0,0,4,4,-8,8,0,0,3,3,-6,6,True,-7.0,,ABCA1,False,OTHER_HIT,0.6,-6.4,9,2\n",
        encoding="utf-8",
    )
    res = run_discovery_mode(
        top_n=2,
        exclude_woi_core_hit=False,
        lincs_csv=str(mini_csv),
        save_dir=str(tmp_path / "disc"),
        llm_client=llm,
    )
    assert res["count"] == 2
    assert "Tranilast" in res["stratified"]["CAUTION"]
    assert "Brequinar" in res["stratified"]["RED_LINE_BLOCK"]
    assert Path(res["summary_markdown_path"]).is_file()
    assert Path(res["summary_json_path"]).is_file()


def test_16_cli_audit_and_discover_commands_run_cleanly(tmp_path, capsys):
    llm = LLMClient(client=_ControllableMockLLM(poison_rounds=0), model="mock")

    rc1 = cli.main(
        ["audit", "--entity", "PROK1", "--type", "target", "--save-dir", str(tmp_path / "cli_audit")],
        llm_client=llm,
    )
    out1 = capsys.readouterr().out
    assert rc1 == 0
    assert "PROK1" in out1
    assert "siRNA_ASO_targeted_delivery" in out1
    assert "PASSED" in out1

    mini_csv = tmp_path / "cli_lincs.csv"
    mini_csv.write_text(
        "drug,n_up,n_down,dStromal_mid_pureCE_uu,dStromal_mid_pureCE_dd,dStromal_mid_pureCE_ud,"
        "dStromal_mid_pureCE_du,dStromal_mid_pureCE_score,dStromal_mid_pureCE_hits,"
        "Glandular_secretory_main_uu,Glandular_secretory_main_dd,Glandular_secretory_main_ud,"
        "Glandular_secretory_main_du,Glandular_secretory_main_score,Glandular_secretory_main_hits,"
        "both_reverse,reversal_score,woi_core_hits,woi_hits,ptgs1_down,woi_risk_flag,"
        "woi_penalty,adjusted_score,raw_rank,adjusted_rank\n"
        "Tranilast,100,100,0,0,5,5,-10,10,0,0,5,5,-10,10,True,-10.0,LGR5,LGR5,False,CORE_HIT,2.15,-7.85,3,1\n",
        encoding="utf-8",
    )
    rc2 = cli.main(
        [
            "discover",
            "--top-n",
            "1",
            "--lincs-csv",
            str(mini_csv),
            "--save-dir",
            str(tmp_path / "cli_disc"),
        ],
        llm_client=llm,
    )
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert "Discovery Mode" in out2
    assert "Tranilast" in out2
