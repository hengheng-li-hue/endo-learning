"""EndoSafe-Agent 核心工程包：模型无关 LLM 客户端、强类型 Schema、LangGraph 状态机、引用硬护栏与双入口调度器。"""
from .citation_guardrail import (
    make_verify_citations_node,
    route_after_verification,
    sanitize_report,
    scan_prose_citations,
    verify_audit_report,
)
from .graph import (
    GRAPH_REPORT_SYSTEM_PROMPT,
    build_audit_graph,
    build_evidence_collection_graph,
    collect_deterministic_evidence,
    infer_entity_type,
    run_audit_graph,
)
from .llm_client import (
    LLMClient,
    LLMConfig,
    MODEL_PRICING_USD_PER_1M,
    build_schema_instruction,
    create_llm_client,
    estimate_cost_usd,
    has_valid_llm_api_key,
    load_llm_config,
    merge_usage,
)
from .runner import render_audit_markdown, run_audit_mode, run_discovery_mode
from .schemas import AuditReport, CitationWhitelist, LLMUsageStats, ToolTraceEntry
from .state import AuditState, make_initial_state

__all__ = [
    "AuditReport",
    "AuditState",
    "CitationWhitelist",
    "GRAPH_REPORT_SYSTEM_PROMPT",
    "LLMClient",
    "LLMConfig",
    "LLMUsageStats",
    "MODEL_PRICING_USD_PER_1M",
    "ToolTraceEntry",
    "build_audit_graph",
    "build_evidence_collection_graph",
    "build_schema_instruction",
    "collect_deterministic_evidence",
    "create_llm_client",
    "estimate_cost_usd",
    "has_valid_llm_api_key",
    "infer_entity_type",
    "load_llm_config",
    "make_initial_state",
    "make_verify_citations_node",
    "merge_usage",
    "render_audit_markdown",
    "route_after_verification",
    "run_audit_graph",
    "run_audit_mode",
    "run_discovery_mode",
    "sanitize_report",
    "scan_prose_citations",
    "verify_audit_report",
]
