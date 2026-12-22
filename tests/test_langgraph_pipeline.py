"""第 4 周周五离线单元测试：验证 LangGraph 4 步不可跳过确定性状态机（0 API 费用）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from src.agent import (
    AuditReport,
    LLMClient,
    build_audit_graph,
    make_initial_state,
    run_audit_graph,
)
from src.agent.graph import GRAPH_REPORT_SYSTEM_PROMPT, _extract_ot_pmids


class _EchoLockedLLMStub:
    """0 费用离线 Mock 客户端：从输入证据包读取确定性锁死等级与白名单并返回合法 AuditReport JSON。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        user_text = kwargs["messages"][-1]["content"]
        # 提取输入给 LLM 的接地证据包 JSON，验证锁死字段与白名单已被完整注入
        marker = "接地证据包（JSON）：\n"
        bundle = json.loads(user_text.split(marker, 1)[1].split("\n\n【上轮", 1)[0])
        locked = bundle["locked_verdict"]
        wl = bundle["citation_whitelist"]

        payload = {
            "entity_name": bundle["entity_name"],
            "entity_type": bundle["entity_type"],
            "fs3_grade": locked["locked_fs3_grade"],
            "mechanism_summary": "离线 Mock 综合：已接入步骤 1 确定性单细胞与靶点证据。",
            "clinical_trial_status": "离线 Mock 综合：已接入步骤 2 ClinicalTrials 证据。",
            "repro_safety_assessment": "离线 Mock 综合：严格遵循步骤 3 FS3 v0.2 确定性红线判定。",
            "recommended_modality": locked["locked_modality"],
            "wet_lab_recommendation": "离线 Mock 综合：按步骤 4 模态分流给出湿实验建议。",
            "cited_pmids": wl["pmids"][:2],
            "cited_ncts": wl["ncts"][:2],
            "cited_fda_set_ids": wl["fda_set_ids"][:1],
            "limitations_and_uncertainties": ["离线单元测试占位局限说明。"],
        }
        msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), tool_calls=None)
        choice = SimpleNamespace(message=msg, finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=800, completion_tokens=220, total_tokens=1020)
        return SimpleNamespace(choices=[choice], usage=usage)


def test_graph_topology_is_strictly_4_sequential_nodes_and_zero_leakage_prompt():
    """状态机拓扑必须严格包含 4 个按顺序串联的节点，且 System Prompt 严守 Zero-Leakage。"""
    app = build_audit_graph(llm_client=LLMClient(client=_EchoLockedLLMStub(), model="mock-model"))
    mermaid = app.get_graph().draw_mermaid()

    for node in (
        "node_mechanism_trace",
        "node_clinical_history",
        "node_repro_safety_gate",
        "node_wetlab_and_report",
    ):
        assert node in mermaid

    assert "node_mechanism_trace --> node_clinical_history" in mermaid
    assert "node_clinical_history --> node_repro_safety_gate" in mermaid
    assert "node_repro_safety_gate --> node_wetlab_and_report" in mermaid

    # Zero-Leakage 审计：System Prompt 绝不能泄露任何基准测试药名或靶点名
    for forbidden in ("fenoprofen", "Brequinar", "Tranilast", "raloxifene", "PROK1", "VEGFA", "DKK1"):
        assert forbidden.lower() not in GRAPH_REPORT_SYSTEM_PROMPT.lower()


def test_extract_ot_pmids_collects_safety_and_mouse_literature():
    """Open Targets safetyLiabilities 与 mousePhenotypes 中的纯数字 PMID 必须被采集进白名单。"""
    fake_ot = {
        "status": "ok",
        "safetyLiabilities": [
            {"event": "thrombosis", "literature": "38773351"},
            {"event": "other", "literature": "not-a-pmid"},
        ],
        "mousePhenotypes": [
            {"biologicalModels": [{"literature": ["12345678", "PMC999"]}]},
        ],
    }
    assert _extract_ot_pmids(fake_ot) == ["38773351", "12345678"]


def test_langgraph_drug_pipeline_fenoprofen_red_line_and_step_order():
    """药物链路（fenoprofen）：4 步不可跳过，锁死 RED_LINE_BLOCK，收集真实 FDA set_id 与 PMIDs。"""
    stub = _EchoLockedLLMStub()
    mock_llm = LLMClient(client=stub, model="mock-model")

    final_state = run_audit_graph("fenoprofen", entity_type="drug", llm_client=mock_llm)

    # 校验 4 个核心审计阶段 + 出口引用护栏全部按严格顺序出现在 trace 中，无跳过
    seen_steps = []
    for entry in final_state["trace"]:
        if not seen_steps or seen_steps[-1] != entry["step_name"]:
            seen_steps.append(entry["step_name"])
    assert seen_steps == [
        "step1_mechanism_trace",
        "step2_clinical_history",
        "step3_repro_safety_gate",
        "step4_wetlab_and_report",
        "step5_citation_guardrail",
    ]
    assert final_state["verification_passed"] is True
    assert final_state["verification_report"]["hallucinated_ids"] == []

    assert final_state["locked_fs3_grade"] == "RED_LINE_BLOCK"
    assert "FDA_HIGH_RISK" in final_state["tier1_triggers"]
    assert "MGI_DIRECT_REPRO_RED_LINE" in final_state["tier1_triggers"]
    assert final_state["locked_modality"] == "siRNA_ASO_local_targeted_or_exclude"
    assert len(final_state["verified_fda_set_ids"]) >= 1
    assert len(final_state["verified_pmids"]) >= 1
    assert final_state["token_usage"]["calls"] == 1

    # 确认最终报告通过 Pydantic 强校验且与锁死值 100% 一致
    rep = AuditReport.model_validate(final_state["draft_report"])
    assert rep.fs3_grade == "RED_LINE_BLOCK"
    assert rep.recommended_modality == final_state["locked_modality"]
    json.dumps(final_state, ensure_ascii=False, allow_nan=False)


def test_langgraph_target_pipeline_prok1_routes_to_sirna_aso():
    """靶点链路（PROK1）：4 步不可跳过，锁死 PASS + siRNA_ASO_targeted_delivery 模态分流。"""
    stub = _EchoLockedLLMStub()
    mock_llm = LLMClient(client=stub, model="mock-model")

    init = make_initial_state("PROK1", "target")
    app = build_audit_graph(llm_client=mock_llm)
    final_state = app.invoke(init)

    assert final_state["entity_type"] == "target"
    assert final_state["locked_fs3_grade"] == "PASS"
    assert final_state["locked_modality"] == "siRNA_ASO_targeted_delivery"
    assert final_state["step3_repro_safety"]["fda_label"] is None
    assert final_state["token_usage"]["calls"] == 1

    rep = AuditReport.model_validate(final_state["draft_report"])
    assert rep.entity_type == "target"
    assert rep.recommended_modality == "siRNA_ASO_targeted_delivery"
    json.dumps(final_state, ensure_ascii=False, allow_nan=False)
