"""EndoSafe-MCP 标准协议服务器与官方 MCP 客户端桥接包。

注意：不在 __init__.py 中急切导入 .server，避免 `python -m src.mcp_server.server`
触发 runpy 的 sys.modules 重复导入 RuntimeWarning。
"""
from .client_bridge import (
    AsyncMCPToolClient,
    call_mcp_tool_sync,
    list_mcp_tools_sync,
    run_mcp_batch_sync,
)

# 全部 12 个标准 MCP 工具的权威名称清单（与 server.py 保持一致）
EXPECTED_TOOL_NAMES: tuple[str, ...] = (
    # 单细胞与重定位组（3）
    "query_heca_gene_profile",
    "get_top_lincs_candidates",
    "lookup_lincs_drug",
    # 5 大权威生物与生殖安全库组（7）
    "get_target_profile",
    "resolve_molecule",
    "get_drug_mechanisms",
    "get_fda_repro_safety",
    "search_endo_literature",
    "search_repro_safety_literature",
    "search_trials",
    # FS3 v0.2 确定性聚合审计组（2）
    "audit_drug_candidate",
    "audit_target_candidate",
)

__all__ = [
    "AsyncMCPToolClient",
    "EXPECTED_TOOL_NAMES",
    "call_mcp_tool_sync",
    "list_mcp_tools_sync",
    "run_mcp_batch_sync",
]
