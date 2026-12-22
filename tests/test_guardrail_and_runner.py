"""第 4 周周六离线自动化测试：覆盖 3 重引用硬核验、故意投毒 100% 拦截、自愈回环防死循环与双入口调度器。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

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


def _base_report(**overrides) -> dict:
    rep = {
        "entity_name": "fenoprofen",
        "entity_type": "drug",
        "fs3_grade": "RED_LINE_BLOCK",
        "mechanism_summary": "抑制 PTGS1/PTGS2，临床前文献支持（PMID: 38510116）。",
        "clinical_trial_status": "内异症试验参考 NCT00001848（仅用于单元测试示例）。",
        "repro_safety_assessment": "openFDA 说明书 set_id=56b07659-1fd8-4c3e-e063-6294a90a8908 提示 HIGH_RISK。",
        "recommended_modality": "siRNA_ASO_local_targeted_or_exclude",
        "wet_lab_recommendation": "禁止育龄期全身性小分子推进。",
        "cited_pmids": ["38510116"],
        "cited_ncts": ["NCT00001848"],
        "cited_fda_set_ids": ["56b07659-1fd8-4c3e-e063-6294a90a8908"],
        "limitations_and_uncertainties": ["离线测试占位局限说明。"],
    }
    rep.update(overrides)
    return rep


def _base_whitelist() -> CitationWhitelist:
    return CitationWhitelist(
        pmids=["38510116", "42818379"],
        ncts=["NCT00001848"],
        fda_set_ids=["56b07659-1fd8-4c3e-e063-6294a90a8908"],
        chembl_ids=["CHEMBL1297"],
    )


# ---------------------------------------------------------------------------
# 1. 程序级引用真伪硬核验（合法放行 + 故意投毒 100% 精准拦截 + 确定性清洗）
# ---------------------------------------------------------------------------


def test_verify_audit_report_passes_clean_grounded_report():
    """字段、正文与锁死等级全部合规的报告应 100% 放行且假引用数为 0。"""
    res = verify_audit_report(
        _base_report(),
        _base_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert res["passed"] is True
    assert res["errors"] == []
    assert res["hallucinated_ids"] == []
    assert res["grade_tampered"] is False
    assert res["modality_tampered"] is False
    assert res["verified_citation_count"] == 3


def test_verify_audit_report_catches_poisoned_ids_prose_smuggling_and_grade_tampering():
    """故意投毒假 PMID:99999999、假 NCT00000000、正文偷藏编号及篡改 RED_LINE_BLOCK->PASS 必须 100% 拦截。"""
    poisoned = _base_report(
        fs3_grade="PASS",
        recommended_modality="repurpose_small_molecule",
        mechanism_summary="正文括号偷藏假引用（PMID: 88888888、PubMed 38510116）与 NCT11111111。",
        repro_safety_assessment="正文偷藏假 set_id=11111111-2222-3333-4444-555555555555。",
        cited_pmids=["38510116", "99999999"],
        cited_ncts=["NCT00000000"],
        cited_fda_set_ids=["aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"],
    )
    res = verify_audit_report(
        poisoned,
        _base_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert res["passed"] is False
    assert res["grade_tampered"] is True
    assert res["modality_tampered"] is True
    assert set(res["hallucinated_pmids"]) == {"99999999", "88888888"}
    assert set(res["hallucinated_ncts"]) == {"NCT00000000", "NCT11111111"}
    assert set(res["hallucinated_fda_set_ids"]) == {
        "11111111-2222-3333-4444-555555555555",
        "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    }

    # 触发确定性 sanitize_report 清洗后，再次核验必须严格归零通过
    cleaned = sanitize_report(
        poisoned,
        _base_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    recheck = verify_audit_report(
        cleaned,
        _base_whitelist(),
        locked_fs3_grade="RED_LINE_BLOCK",
        locked_modality="siRNA_ASO_local_targeted_or_exclude",
    )
    assert recheck["passed"] is True
    assert recheck["hallucinated_ids"] == []
    assert cleaned["fs3_grade"] == "RED_LINE_BLOCK"
    assert cleaned["recommended_modality"] == "siRNA_ASO_local_targeted_or_exclude"
    assert cleaned["cited_pmids"] == ["38510116"]
    assert "99999999" not in json.dumps(cleaned, ensure_ascii=False)
    assert "88888888" not in json.dumps(cleaned, ensure_ascii=False)
    assert "NCT00000000" not in json.dumps(cleaned, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 2. LangGraph 自愈回环：一次重试修复 & MAX_RETRIES=2 防死循环兜底清洗
# ---------------------------------------------------------------------------


class _ScriptedGuardrailStub:
    """按调用次序决定是否投毒假引用，离线验证 LangGraph 条件自愈回环与重试上限。"""

    def __init__(self, poison_attempts: int) -> None:
        self.poison_attempts = poison_attempts
        self.call_count = 0
        self.recorded_prompts: list[str] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.call_count += 1
        user_text = kwargs["messages"][-1]["content"]
        self.recorded_prompts.append(user_text)
        marker = "接地证据包（JSON）：\n"
        bundle = json.loads(user_text.split(marker, 1)[1].split("\n\n【上轮", 1)[0])
        locked = bundle["locked_verdict"]
        wl = bundle["citation_whitelist"]

        is_poison = self.call_count <= self.poison_attempts
        payload = {
            "entity_name": bundle["entity_name"],
            "entity_type": bundle["entity_type"],
            "fs3_grade": "PASS" if is_poison else locked["locked_fs3_grade"],
            "mechanism_summary": (
                "投毒测试正文（PMID:99999999）" if is_poison else "经工具核验的机制摘要。"
            ),
            "clinical_trial_status": "临床试验核验摘要。",
            "repro_safety_assessment": "生殖安全核验摘要。",
            "recommended_modality": locked["locked_modality"],
            "wet_lab_recommendation": "可执行湿实验建议。",
            "cited_pmids": (["99999999"] if is_poison else wl["pmids"][:2]),
            "cited_ncts": (["NCT00000000"] if is_poison else wl["ncts"][:2]),
            "cited_fda_set_ids": wl["fda_set_ids"][:1],
            "limitations_and_uncertainties": ["测试局限说明。"],
        }
        msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), tool_calls=None)
        choice = SimpleNamespace(message=msg, finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=600, completion_tokens=180, total_tokens=780)
        return SimpleNamespace(choices=[choice], usage=usage)


def test_langgraph_self_healing_loop_retries_and_passes_on_second_attempt():
    """首轮投毒失败后，LangGraph 必须把精确违规明细回传并回跳重写，第 2 轮合规后直接通过。"""
    stub = _ScriptedGuardrailStub(poison_attempts=1)
    app = build_audit_graph(
        llm_client=LLMClient(client=stub, model="mock-model"),
        enable_guardrail=True,
        max_verification_retries=2,
    )
    final_state = app.invoke(make_initial_state("fenoprofen", "drug"))

    assert stub.call_count == 2
    assert final_state["retry_count"] == 1
    assert final_state["verification_passed"] is True
    assert final_state["guardrail_sanitized"] is False
    assert final_state["verification_report"]["hallucinated_ids"] == []
    assert "99999999" in stub.recorded_prompts[1]
    assert "NCT00000000" in stub.recorded_prompts[1]


def test_langgraph_max_retries_prevents_infinite_loop_and_sanitizes_to_zero():
    """模型连续 3 轮顽固投毒时，必须在 MAX_RETRIES=2 停止循环并触发 sanitize_report 归零假引用。"""
    stub = _ScriptedGuardrailStub(poison_attempts=99)
    app = build_audit_graph(
        llm_client=LLMClient(client=stub, model="mock-model"),
        enable_guardrail=True,
        max_verification_retries=2,
    )
    final_state = app.invoke(make_initial_state("fenoprofen", "drug"))

    # 1 次首写 + 2 次自愈重试 = 恰好 3 次调用，绝不死循环
    assert stub.call_count == 3
    assert final_state["retry_count"] == 2
    assert final_state["guardrail_sanitized"] is True
    assert final_state["verification_passed"] is True
    assert final_state["verification_report"]["hallucinated_ids"] == []
    rep = AuditReport.model_validate(final_state["draft_report"])
    assert rep.fs3_grade == "RED_LINE_BLOCK"
    assert "99999999" not in json.dumps(rep.model_dump(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 3. Audit Mode & Discovery Mode 双入口落盘与渲染测试
# ---------------------------------------------------------------------------


def test_runner_audit_mode_and_discovery_mode_save_markdown_and_strict_json(tmp_path):
    """Audit Mode 与 Discovery Mode 均应产出人类可读 Markdown 卡片与严格 JSON Trace。"""
    stub = _ScriptedGuardrailStub(poison_attempts=0)
    mock_llm = LLMClient(client=stub, model="mock-model")

    audit_dir = tmp_path / "audit"
    audit_res = run_audit_mode(
        "PROK1",
        entity_type="target",
        save_dir=str(audit_dir),
        llm_client=mock_llm,
    )
    assert audit_res["fs3_grade"] == "PASS"
    assert audit_res["recommended_modality"] == "siRNA_ASO_targeted_delivery"
    assert audit_res["verification_passed"] is True
    assert audit_res["hallucinated_ids"] == []
    assert Path(audit_res["markdown_path"]).is_file()
    assert Path(audit_res["trace_path"]).is_file()
    md_text = Path(audit_res["markdown_path"]).read_text(encoding="utf-8")
    assert "Programmatic Citation Guardrail PASSED" in md_text
    assert "https://pubmed.ncbi.nlm.nih.gov/" in md_text
    # 验证 JSON Trace 可严格反序列化
    trace_obj = json.loads(Path(audit_res["trace_path"]).read_text(encoding="utf-8"))
    assert trace_obj["locked_modality"] == "siRNA_ASO_targeted_delivery"

    # 测试 Discovery Mode（使用 2 行自定义迷你 CSV 验证未来迁移其他疾病 CSV 扩展口）
    mini_csv = tmp_path / "mini_lincs.csv"
    mini_csv.write_text(
        "drug,n_up,n_down,dStromal_mid_pureCE_uu,dStromal_mid_pureCE_dd,dStromal_mid_pureCE_ud,"
        "dStromal_mid_pureCE_du,dStromal_mid_pureCE_score,dStromal_mid_pureCE_hits,"
        "Glandular_secretory_main_uu,Glandular_secretory_main_dd,Glandular_secretory_main_ud,"
        "Glandular_secretory_main_du,Glandular_secretory_main_score,Glandular_secretory_main_hits,"
        "both_reverse,reversal_score,woi_core_hits,woi_hits,ptgs1_down,woi_risk_flag,"
        "woi_penalty,adjusted_score,raw_rank,adjusted_rank\n"
        "Tranilast,100,100,0,0,5,5,-10,10,0,0,5,5,-10,10,True,-10.0,LGR5,LGR5,False,CORE_HIT,2.15,-7.85,3,1\n"
        "fenoprofen,100,100,0,0,2,2,-2,4,0,0,2,2,-2,4,False,0.5,DKK1|PAEP,DKK1|PAEP,False,CORE_HIT,3.9,4.4,20,2\n",
        encoding="utf-8",
    )
    disc_dir = tmp_path / "discovery"
    disc_res = run_discovery_mode(
        top_n=2,
        exclude_woi_core_hit=False,
        lincs_csv=str(mini_csv),
        save_dir=str(disc_dir),
        llm_client=mock_llm,
    )
    assert disc_res["count"] == 2
    assert "Tranilast" in disc_res["stratified"]["CAUTION"]
    assert "fenoprofen" in disc_res["stratified"]["RED_LINE_BLOCK"]
    assert Path(disc_res["summary_markdown_path"]).is_file()
    assert Path(disc_res["summary_json_path"]).is_file()
