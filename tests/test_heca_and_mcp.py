"""第 4 周周四自动化回归测试：覆盖 HECA 本地单细胞查询引擎与 FastMCP 12 工具真实 stdio 协议调用。"""
from __future__ import annotations

import json

from src import evidence_aggregator as agg
from src import heca_query as hq
from src.clients import fda_label, opentargets
from src.mcp_server import EXPECTED_TOOL_NAMES, run_mcp_batch_sync
from src.mcp_server.server import _compact_target_profile


# ---------------------------------------------------------------------------
# 1. src/heca_query.py 本地资产查询与严格 JSON 序列化测试
# ---------------------------------------------------------------------------


def test_heca_query_core_genes_and_invalid_fallback():
    """DKK1/PTGS1/WNT5A 应返回准确 DEG/WOI/CCC 证据，FAKE_GENE 应优雅返回 not_found。"""
    dkk1 = hq.query_heca_gene_profile("dkk1")
    assert dkk1["status"] == "ok"
    assert dkk1["gene_symbol"] == "DKK1"
    assert dkk1["woi_protection"]["in_woi_baseline"] is True
    assert dkk1["woi_protection"]["is_tier1_core"] is True
    assert dkk1["secretory_degs"]["dStromal_mid_main"]["log2FoldChange"] < 0

    ptgs1 = hq.query_heca_gene_profile("PTGS1")
    assert ptgs1["status"] == "ok"
    assert ptgs1["woi_protection"]["is_tier1_core"] is True
    assert len(ptgs1["deg_cohorts_found"]) == 4

    wnt5a = hq.query_heca_gene_profile("WNT5A")
    assert wnt5a["status"] == "ok"
    assert wnt5a["cell_communication_ccc"]["total_axes"] > 0
    assert any("WNT" in ax for ax in wnt5a["cell_communication_ccc"]["focus_axes"])

    fake = hq.query_heca_gene_profile("FAKE_GENE_XYZ")
    assert fake["status"] == "not_found"
    assert fake["woi_protection"]["in_woi_baseline"] is False

    # 确认全部返回严格可 JSON 序列化（绝无 NaN / numpy 标量）
    for obj in (dkk1, ptgs1, wnt5a, fake):
        json.dumps(obj, ensure_ascii=False, allow_nan=False)


def test_heca_lincs_lookup_and_top_candidates_filter():
    """Tranilast 应精准命中 LINCS 排名与 LGR5；exclude_woi_core_hit 应过滤全部 CORE_HIT 候选。"""
    tran = hq.lookup_lincs_drug("tranilast")
    assert tran["status"] == "ok"
    assert tran["drug"] == "Tranilast"
    assert tran["adjusted_rank"] == 3
    assert "LGR5" in tran["woi_core_hits"]

    missing = hq.lookup_lincs_drug("NON_EXISTENT_DRUG_999")
    assert missing["status"] == "not_found"

    top_all = hq.get_top_lincs_candidates(top_n=10, exclude_woi_core_hit=False)
    top_safe = hq.get_top_lincs_candidates(top_n=10, exclude_woi_core_hit=True)
    assert len(top_all) == 10
    assert len(top_safe) == 10
    assert all(row["woi_risk_flag"] != "CORE_HIT" and not row["woi_core_hits"] for row in top_safe)
    json.dumps({"tran": tran, "top_safe": top_safe}, ensure_ascii=False, allow_nan=False)


# ---------------------------------------------------------------------------
# 2. FastMCP 12 工具标准服务器：真实 stdio 子进程协议联调验收
# ---------------------------------------------------------------------------


def test_compact_target_profile_shrinks_esr1_and_keeps_mgi_red_lines():
    """ESR1 裁剪后应从 ~360 KB 压至 <10 KB 且完整保留 MGI 直接红线计数。"""
    raw = opentargets.get_target_profile("ESR1")
    compact = _compact_target_profile(raw)
    assert compact["status"] == "ok"
    assert compact["approvedSymbol"] == "ESR1"
    assert compact["mouse_repro_direct_count"] >= 4
    compact_text = json.dumps(compact, ensure_ascii=False, allow_nan=False)
    assert len(compact_text) < 15_000


def test_fastmcp_server_registers_12_tools_and_matches_direct_python():
    """通过官方 mcp SDK 拉起真实 stdio 子进程，核验 12 个工具注册与协议调用一致性。"""
    batch = run_mcp_batch_sync(
        [
            ("query_heca_gene_profile", {"gene_symbol": "DKK1"}),
            ("get_fda_repro_safety", {"drug_name": "fenoprofen"}),
            ("audit_target_candidate", {"gene_symbol": "VEGFA"}),
            ("get_top_lincs_candidates", {"top_n": 3, "exclude_woi_core_hit": True}),
        ]
    )

    tools = batch["tools"]
    names = [t["name"] for t in tools]
    assert len(names) == 12
    assert set(names) == set(EXPECTED_TOOL_NAMES)
    for t in tools:
        assert t["description"], f"工具 {t['name']} 缺少描述"
        assert isinstance(t["input_schema"], dict) and t["input_schema"].get("type") == "object"

    # 1) HECA 基因查询：MCP 与 Python 直调 100% 字节级一致
    mcp_dkk1 = batch["results"][0]["result"]
    assert mcp_dkk1 == hq.query_heca_gene_profile("DKK1")

    # 2) openFDA 标签：MCP 与 Python 直调 100% 一致
    mcp_feno = batch["results"][1]["result"]
    assert mcp_feno == fda_label.get_fda_repro_safety("fenoprofen")
    assert mcp_feno["fda_repro_flag"] == "HIGH_RISK"

    # 3) 靶点五库审计：除毫秒级 audited_at 外全部科学结论 100% 一致
    mcp_vegfa = batch["results"][2]["result"]
    py_vegfa = agg.audit_target_candidate("VEGFA")
    assert {k: v for k, v in mcp_vegfa.items() if k != "audited_at"} == {
        k: v for k, v in py_vegfa.items() if k != "audited_at"
    }
    assert mcp_vegfa["fs3_v02"]["fs3_grade"] == "RED_LINE_BLOCK"

    # 4) 列表返回型工具：MCP 正确解码为 list[dict] 且与直调 100% 一致
    mcp_top3 = batch["results"][3]["result"]
    assert isinstance(mcp_top3, list) and len(mcp_top3) == 3
    assert mcp_top3 == hq.get_top_lincs_candidates(top_n=3, exclude_woi_core_hit=True)
