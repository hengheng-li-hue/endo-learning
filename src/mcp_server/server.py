"""EndoSafe-MCP 标准 FastMCP 服务器（12 个零重构生物医药与保生育安全工具）。

⚠️ MCP stdio 协议铁律：
- stdout 专供 JSON-RPC 协议帧通信，本模块绝不向 stdout 执行 print()；
- 所有运行日志强制定向至 sys.stderr，并以 show_banner=False 启动。

启动方式（由 MCP 客户端通过 stdio 子进程拉起）：
    .venv/bin/python -m src.mcp_server.server
"""
from __future__ import annotations

import logging
import sys
from typing import Any

from fastmcp import FastMCP

from .. import evidence_aggregator, heca_query
from ..clients import chembl, clinicaltrials, fda_label, opentargets, pubmed

# 强制将全部日志定向至 stderr，彻底杜绝任何文本污染 MCP stdio 协议的 stdout 通道
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
    force=True,
)
logger = logging.getLogger("endo_safe_mcp")

# 全部 12 个标准 MCP 工具的权威清单（供自动化测试与客户端验收核对）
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

mcp = FastMCP(
    "EndoSafe-MCP",
    instructions=(
        "EndoSafe-MCP 提供育龄期子宫内膜异位症保生育药物重定位与靶点安全审计所需的 12 个确定性工具，"
        "覆盖 HECA 全量分泌期单细胞 DEG/WOI/LIANA+ 通讯、LINCS 表达反转重排、"
        "Open Targets/MGI、ChEMBL、openFDA、PubMed、ClinicalTrials.gov v2 及 FS3 v0.2 五库合流审计。"
    ),
)


def _compact_target_profile(raw_profile: dict[str, Any]) -> dict[str, Any]:
    """裁剪 Open Targets 靶点档案，防止 ESR1 等 360 KB 全量小鼠表型撑爆下游 LLM 上下文。"""
    if raw_profile.get("status") != "ok":
        return raw_profile

    tractability_true = [
        t for t in (raw_profile.get("tractability") or []) if t.get("value") is True
    ]
    direct_hits: list[dict[str, Any]] = []
    class_only_count = 0
    for row in raw_profile.get("mouse_repro_hits") or []:
        if row.get("label_matches"):
            direct_hits.append(
                {
                    "modelPhenotypeId": row.get("modelPhenotypeId"),
                    "modelPhenotypeLabel": row.get("modelPhenotypeLabel"),
                    "targetInModelMgiId": row.get("targetInModelMgiId"),
                    "targetInModel": row.get("targetInModel"),
                    "label_matches": row.get("label_matches", []),
                    "class_matches": row.get("class_matches", []),
                }
            )
        elif row.get("class_matches"):
            class_only_count += 1

    cand = raw_profile.get("drugAndClinicalCandidates") or {}
    return {
        "status": "ok",
        "id": raw_profile.get("id"),
        "approvedSymbol": raw_profile.get("approvedSymbol"),
        "approvedName": raw_profile.get("approvedName"),
        "disease_scores": raw_profile.get("disease_scores"),
        "tractability": tractability_true,
        "safetyLiabilities": (raw_profile.get("safetyLiabilities") or [])[:15],
        "drugAndClinicalCandidates": {
            "count": cand.get("count", 0),
            "rows": (cand.get("rows") or [])[:10],
        },
        "mouse_repro_hits": direct_hits[:20],
        "mouse_repro_direct_count": len(direct_hits),
        "mouse_repro_class_only_count": class_only_count,
        "data_version": raw_profile.get("data_version"),
        "source": raw_profile.get("source"),
        "fetched_at": raw_profile.get("fetched_at"),
    }


# ===========================================================================
# 一、单细胞与重定位组（3 个工具）
# ===========================================================================


@mcp.tool()
def query_heca_gene_profile(gene_symbol: str) -> dict[str, Any]:
    """查询人源基因在 HECA 分泌期 4 亚群 Pseudobulk DEG、822 基因着床窗（WOI）保护基线及 LIANA+ 异常通讯中的全貌。"""
    return heca_query.query_heca_gene_profile(gene_symbol)


@mcp.tool()
def get_top_lincs_candidates(
    top_n: int = 15,
    exclude_woi_core_hit: bool = False,
) -> list[dict[str, Any]]:
    """按 adjusted_rank 提取 LINCS L1000 表达反转 + WOI 惩罚重排后的 Top 候选老药清单（供 Discovery Mode 使用）。"""
    return heca_query.get_top_lincs_candidates(
        top_n=int(top_n),
        exclude_woi_core_hit=bool(exclude_woi_core_hit),
    )


@mcp.tool()
def lookup_lincs_drug(drug_name: str) -> dict[str, Any]:
    """按英文药名（大小写不敏感）查询 LINCS 反转得分、跨亚群方向与 WOI 着床窗下调命中明细。"""
    return heca_query.lookup_lincs_drug(drug_name)


# ===========================================================================
# 二、5 大权威生物与生殖安全库组（7 个工具）
# ===========================================================================


@mcp.tool()
def get_target_profile(
    gene_symbol: str,
    compact: bool = True,
    refresh: bool = False,
) -> dict[str, Any]:
    """查询 Open Targets 靶点档案：内异症/不孕关联分、4 赛道成药性、安全警示及 MGI 小鼠直接生殖/胚胎红线表型。"""
    raw = opentargets.get_target_profile(gene_symbol, refresh=refresh)
    return _compact_target_profile(raw) if compact else raw


@mcp.tool()
def resolve_molecule(drug_name: str, refresh: bool = False) -> dict[str, Any]:
    """在 ChEMBL REST v3 中解析并去盐标准化药物名称，返回 ChEMBL ID、临床最高分期 max_phase 与黑框警示。"""
    return chembl.resolve_molecule(drug_name, refresh=refresh)


@mcp.tool()
def get_drug_mechanisms(chembl_id: str, refresh: bool = False) -> list[dict[str, Any]]:
    """按 ChEMBL ID 查询药物官方作用机制（含盐型自动回退母核分子），返回人源作用靶点基因符号与作用类型。"""
    return chembl.get_drug_mechanisms(chembl_id, refresh=refresh)


@mcp.tool()
def get_fda_repro_safety(drug_name: str, refresh: bool = False) -> dict[str, Any]:
    """查询 openFDA 官方药品说明书的妊娠、致畸、黑框与禁忌证摘要，返回 fda_repro_flag 与官方 set_id。"""
    return fda_label.get_fda_repro_safety(drug_name, refresh=refresh)


@mcp.tool()
def search_endo_literature(
    term: str,
    max_results: int = 8,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """在 NCBI PubMed 检索指定药物或基因与子宫内膜异位症相关的真实学术文献与 PMID。"""
    return pubmed.search_endo_literature(term, max_results=int(max_results), refresh=refresh)


@mcp.tool()
def search_repro_safety_literature(
    term: str,
    max_results: int = 8,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """在 NCBI PubMed 检索指定药物或基因与妊娠、致畸、胚胎毒性、着床或生育安全相关的真实文献与 PMID。"""
    return pubmed.search_repro_safety_literature(
        term, max_results=int(max_results), refresh=refresh
    )


@mcp.tool()
def search_trials(
    intervention: str,
    condition: str = "endometriosis",
    max_results: int = 10,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """查询 ClinicalTrials.gov API v2，获取真实 NCT 编号、临床阶段、提前终止原因（why_stopped）与妊娠排除标记。"""
    return clinicaltrials.search_trials(
        intervention=intervention,
        condition=condition,
        max_results=int(max_results),
        refresh=refresh,
    )


# ===========================================================================
# 三、FS3 v0.2 确定性聚合审计组（2 个工具）
# ===========================================================================


@mcp.tool()
def audit_drug_candidate(
    drug_name: str,
    role: str = "LINCS_Candidate",
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
) -> dict[str, Any]:
    """执行单药五库合流确定性审计（LINCS + 5 大权威库 + FS3 v0.2 评级 + 真实引用白名单）。"""
    return evidence_aggregator.audit_drug_candidate(
        drug_name,
        role=role,
        refresh=refresh,
        max_pubmed=int(max_pubmed),
        max_trials=int(max_trials),
        max_targets_to_audit=int(max_targets_to_audit),
    )


@mcp.tool()
def audit_target_candidate(
    gene_symbol: str,
    refresh: bool = False,
    max_pubmed: int = 5,
) -> dict[str, Any]:
    """执行单基因靶点级保生育审计（Open Targets/MGI + WOI 保护基线 + PubMed + 创新点 4 模态分流）。"""
    return evidence_aggregator.audit_target_candidate(
        gene_symbol,
        refresh=refresh,
        max_pubmed=int(max_pubmed),
    )


def main() -> None:
    """以标准 stdio 协议启动 EndoSafe-MCP 服务器（关闭启动横幅确保 stdout 绝对纯净）。"""
    logger.info("Starting EndoSafe-MCP server over stdio (%d tools)", len(EXPECTED_TOOL_NAMES))
    mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
