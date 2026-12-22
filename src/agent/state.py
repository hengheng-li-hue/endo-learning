"""EndoSafe-Agent LangGraph 4 步确定性安全审计状态契约（显式分离工具事实与 LLM 推理文案）。"""
from __future__ import annotations

from typing import Any, Literal, TypedDict


class AuditState(TypedDict, total=False):
    """LangGraph 状态机全流程共享状态，清晰划分为 5 组不可混淆字段。"""

    # ---------- 1. 任务输入与运行配置 ----------
    mode: Literal["audit", "discovery"]
    entity_name: str
    entity_type: Literal["drug", "target"]
    lincs_row: dict[str, Any] | None
    use_mcp: bool
    refresh: bool
    max_pubmed: int
    max_trials: int
    max_targets_to_audit: int

    # ---------- 2. 4 步确定性工具落地证据槽 ----------
    step1_mechanism: dict[str, Any]
    step2_clinical: dict[str, Any]
    step3_repro_safety: dict[str, Any]
    step4_modality: dict[str, Any]

    # ---------- 3. 确定性锁死裁决（严禁下游 LLM 改写红线等级或治疗模态） ----------
    locked_fs3_grade: Literal["PASS", "CAUTION", "RED_LINE_BLOCK"]
    locked_modality: str
    tier1_triggers: list[str]
    tier2_triggers: list[str]

    # ---------- 4. 工具实际返回的真实引用白名单（供周六引用真伪硬核验消费） ----------
    verified_pmids: list[str]
    verified_ncts: list[str]
    verified_fda_set_ids: list[str]
    verified_chembl_ids: list[str]

    # ---------- 5. 报告生成、核验自愈与全链路可观测指标 ----------
    draft_report: dict[str, Any] | None
    verification_passed: bool
    verification_errors: list[str]
    verification_report: dict[str, Any]
    retry_count: int
    guardrail_sanitized: bool
    trace: list[dict[str, Any]]
    token_usage: dict[str, Any]
    warnings: list[str]


def make_initial_state(
    entity_name: str,
    entity_type: Literal["drug", "target"],
    *,
    mode: Literal["audit", "discovery"] = "audit",
    lincs_row: dict[str, Any] | None = None,
    use_mcp: bool = False,
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
) -> AuditState:
    """构造干净、类型完备的初始 AuditState，避免各节点出现 KeyError 或脏默认值。"""
    return AuditState(
        mode=mode,
        entity_name=(entity_name or "").strip(),
        entity_type=entity_type,
        lincs_row=lincs_row,
        use_mcp=bool(use_mcp),
        refresh=bool(refresh),
        max_pubmed=int(max_pubmed),
        max_trials=int(max_trials),
        max_targets_to_audit=int(max_targets_to_audit),
        step1_mechanism={},
        step2_clinical={},
        step3_repro_safety={},
        step4_modality={},
        locked_fs3_grade="CAUTION",
        locked_modality="insufficient_target_data",
        tier1_triggers=[],
        tier2_triggers=[],
        verified_pmids=[],
        verified_ncts=[],
        verified_fda_set_ids=[],
        verified_chembl_ids=[],
        draft_report=None,
        verification_passed=False,
        verification_errors=[],
        verification_report={},
        retry_count=0,
        guardrail_sanitized=False,
        trace=[],
        token_usage={
            "model": "",
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "latency_sec": 0.0,
            "estimated_cost_usd": 0.0,
            "calls": 0,
        },
        warnings=[],
    )
