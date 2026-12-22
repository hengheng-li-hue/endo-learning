"""HECA 单细胞、着床窗保护基线（WOI）、LIANA+ 细胞通讯与 LINCS 药物重定位统一本地查询引擎。

严格遵循 MCP 零重构规范：
- 内存索引缓存 CSV 读取（首次建索引后单次查询 < 0.01s）；
- 所有输入输出均为纯 Python JSON 基础类型，绝不返回 NaN / numpy 标量；
- 无效基因或药物优雅返回 status="not_found"，绝不抛未捕获异常。
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd

from .paths import DATA

DEFAULT_DEGS_DIR = DATA / "processed" / "heca_secretory_degs"
DEFAULT_WOI_CSV = DATA / "processed" / "woi_protective_genes.csv"
DEFAULT_CCC_CSV = DATA / "processed" / "heca_secretory_ccc_top.csv"
DEFAULT_LINCS_CSV = DATA / "processed" / "lincs_candidates_v0.csv"

# 4 份第 2 周全量自然分泌期 Pseudobulk DEG 映射表（键名清晰、便于机读与溯源）
DEG_FILES: dict[str, str] = {
    "dStromal_mid_main": "heca_secretory_dStromal_mid_main_deg.csv",
    "dStromal_mid_pureCE": "heca_secretory_dStromal_mid_pureCE_deg.csv",
    "dStromal_early_main": "heca_secretory_dStromal_early_main_deg.csv",
    "Glandular_secretory_main": "heca_secretory_Glandular_secretory_main_deg.csv",
}

# 模块级内存缓存（按路径隔离，兼容测试传入自定义临时目录）
_DEG_INDEX_CACHE: dict[Path, dict[str, dict[str, dict[str, Any]]]] = {}
_WOI_INDEX_CACHE: dict[Path, dict[str, list[dict[str, Any]]]] = {}
_CCC_INDEX_CACHE: dict[Path, dict[str, list[dict[str, Any]]]] = {}
_LINCS_ROWS_CACHE: dict[Path, tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]] = {}


def clear_caches() -> None:
    """清空所有本地 CSV 内存缓存（供单元测试或更新数据后强制刷新使用）。"""
    _DEG_INDEX_CACHE.clear()
    _WOI_INDEX_CACHE.clear()
    _CCC_INDEX_CACHE.clear()
    _LINCS_ROWS_CACHE.clear()


def _clean_scalar(val: Any) -> Any:
    """将 pandas/numpy 标量与 NaN/Inf 转为原生 Python 基础类型，确保严格 JSON 可序列化。"""
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, (int, str)):
        return val
    if isinstance(val, float):
        return None if (math.isnan(val) or math.isinf(val)) else val
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(val, "item"):
        return _clean_scalar(val.item())
    return val


def _round_opt(val: Any, ndigits: int = 6) -> float | None:
    clean = _clean_scalar(val)
    if clean is None:
        return None
    try:
        return round(float(clean), ndigits)
    except (TypeError, ValueError):
        return None


def _split_pipe(val: Any) -> list[str]:
    clean = _clean_scalar(val)
    if not clean:
        return []
    if isinstance(clean, list):
        return [str(x).strip() for x in clean if str(x).strip()]
    return [part.strip() for part in str(clean).split("|") if part.strip()]


def _load_deg_index(degs_dir: Path = DEFAULT_DEGS_DIR) -> dict[str, dict[str, dict[str, Any]]]:
    """加载 4 份分泌期 Pseudobulk DEG CSV，构建 {GENE_UPPER: {cohort_name: metrics}} 索引。"""
    key = degs_dir.resolve()
    if key in _DEG_INDEX_CACHE:
        return _DEG_INDEX_CACHE[key]

    index: dict[str, dict[str, dict[str, Any]]] = {}
    if degs_dir.is_dir():
        for cohort, filename in DEG_FILES.items():
            path = degs_dir / filename
            if not path.is_file():
                continue
            df = pd.read_csv(path)
            for row in df.to_dict(orient="records"):
                gene = str(row.get("gene") or "").strip().upper()
                if not gene:
                    continue
                lfc = _clean_scalar(row.get("log2FoldChange"))
                pval = _clean_scalar(row.get("pvalue"))
                padj = _clean_scalar(row.get("padj"))
                base_mean = _clean_scalar(row.get("baseMean"))
                stat = _clean_scalar(row.get("stat"))
                direction = (
                    "up_in_endo"
                    if (isinstance(lfc, (int, float)) and lfc > 0)
                    else ("down_in_endo" if (isinstance(lfc, (int, float)) and lfc < 0) else "neutral")
                )
                index.setdefault(gene, {})[cohort] = {
                    "baseMean": _round_opt(base_mean, 4),
                    "log2FoldChange": _round_opt(lfc, 4),
                    "stat": _round_opt(stat, 4),
                    "pvalue": float(pval) if isinstance(pval, (int, float)) else None,
                    "padj": float(padj) if isinstance(padj, (int, float)) else None,
                    "direction": direction,
                    "sig_fdr_005": bool(isinstance(padj, (int, float)) and padj < 0.05),
                    "sig_nominal_005": bool(isinstance(pval, (int, float)) and pval < 0.05),
                }

    _DEG_INDEX_CACHE[key] = index
    return index


def _load_woi_index(woi_csv: Path = DEFAULT_WOI_CSV) -> dict[str, list[dict[str, Any]]]:
    """加载第 2 周着床窗保护基线表（822 唯一基因 / 964 细胞亚群条目），按基因大写键索引。"""
    key = woi_csv.resolve()
    if key in _WOI_INDEX_CACHE:
        return _WOI_INDEX_CACHE[key]

    index: dict[str, list[dict[str, Any]]] = {}
    if woi_csv.is_file():
        df = pd.read_csv(woi_csv)
        for row in df.to_dict(orient="records"):
            gene = str(row.get("gene") or "").strip().upper()
            if not gene:
                continue
            index.setdefault(gene, []).append(
                {
                    "woi_celltype": _clean_scalar(row.get("woi_celltype")),
                    "prolif_reference": _clean_scalar(row.get("prolif_reference")),
                    "protection_tier": _clean_scalar(row.get("protection_tier")),
                    "pct_secretory": _round_opt(row.get("pct_secretory"), 4),
                    "pct_proliferative": _round_opt(row.get("pct_proliferative"), 4),
                    "log2FC_woi": _round_opt(row.get("log2FC_woi"), 4),
                    "padj_woi": _clean_scalar(row.get("padj_woi")),
                    "endo_log2FC": _round_opt(row.get("endo_log2FC"), 4),
                    "endo_padj": _clean_scalar(row.get("endo_padj")),
                    "function_note": _clean_scalar(row.get("function_note")),
                }
            )

    _WOI_INDEX_CACHE[key] = index
    return index


def _extract_complex_tokens(complex_str: Any) -> set[str]:
    """拆分 LIANA+ 配体/受体复合体亚基名（如 ITGA6_ITGB4 -> {'ITGA6', 'ITGB4'}）。"""
    clean = _clean_scalar(complex_str)
    if not clean:
        return set()
    return {tok.strip().upper() for tok in str(clean).split("_") if tok.strip()}


def _load_ccc_index(ccc_csv: Path = DEFAULT_CCC_CSV) -> dict[str, list[dict[str, Any]]]:
    """加载第 2 周 LIANA+ 分泌期细胞间通讯 Top 表，按配体/受体亚基基因索引。"""
    key = ccc_csv.resolve()
    if key in _CCC_INDEX_CACHE:
        return _CCC_INDEX_CACHE[key]

    index: dict[str, list[dict[str, Any]]] = {}
    if ccc_csv.is_file():
        df = pd.read_csv(ccc_csv)
        for row in df.to_dict(orient="records"):
            lig_tokens = _extract_complex_tokens(row.get("ligand_complex"))
            rec_tokens = _extract_complex_tokens(row.get("receptor_complex"))
            all_tokens = lig_tokens | rec_tokens
            if not all_tokens:
                continue
            base_entry = {
                "source": _clean_scalar(row.get("source")),
                "target": _clean_scalar(row.get("target")),
                "ligand_complex": _clean_scalar(row.get("ligand_complex")),
                "receptor_complex": _clean_scalar(row.get("receptor_complex")),
                "lr_pair": _clean_scalar(row.get("lr_pair")),
                "cell_pair": _clean_scalar(row.get("cell_pair")),
                "lr_means_ctrl": _round_opt(row.get("lr_means_ctrl"), 4),
                "lr_means_endo": _round_opt(row.get("lr_means_endo"), 4),
                "delta_lr_means": _round_opt(row.get("delta_lr_means"), 4),
                "status": _clean_scalar(row.get("status")),
                "focus_axis": _clean_scalar(row.get("focus_axis")),
            }
            for gene in all_tokens:
                role = (
                    "ligand_and_receptor"
                    if (gene in lig_tokens and gene in rec_tokens)
                    else ("ligand" if gene in lig_tokens else "receptor")
                )
                entry = dict(base_entry, gene_role_in_ccc=role)
                index.setdefault(gene, []).append(entry)

    # 每个基因的通讯条目按 |delta_lr_means| 降序排序，最显著异常轴排前面
    for entries in index.values():
        entries.sort(
            key=lambda x: abs(x["delta_lr_means"]) if isinstance(x.get("delta_lr_means"), (int, float)) else 0.0,
            reverse=True,
        )

    _CCC_INDEX_CACHE[key] = index
    return index


def _format_lincs_row(row: dict[str, Any]) -> dict[str, Any]:
    """将单行 lincs_candidates_v0.csv 整理为干净的纯 JSON 候选药物字典。"""
    woi_core_hits = _split_pipe(row.get("woi_core_hits"))
    woi_hits = _split_pipe(row.get("woi_hits"))
    return {
        "drug": str(_clean_scalar(row.get("drug")) or "").strip(),
        "raw_rank": int(_clean_scalar(row.get("raw_rank"))) if _clean_scalar(row.get("raw_rank")) is not None else None,
        "adjusted_rank": int(_clean_scalar(row.get("adjusted_rank"))) if _clean_scalar(row.get("adjusted_rank")) is not None else None,
        "reversal_score": _round_opt(row.get("reversal_score"), 4),
        "adjusted_score": _round_opt(row.get("adjusted_score"), 4),
        "both_reverse": bool(_clean_scalar(row.get("both_reverse"))),
        "n_up": int(_clean_scalar(row.get("n_up"))) if _clean_scalar(row.get("n_up")) is not None else None,
        "n_down": int(_clean_scalar(row.get("n_down"))) if _clean_scalar(row.get("n_down")) is not None else None,
        "subpopulation_scores": {
            "dStromal_mid_pureCE": {
                "score": _round_opt(row.get("dStromal_mid_pureCE_score"), 4),
                "hits": int(_clean_scalar(row.get("dStromal_mid_pureCE_hits"))) if _clean_scalar(row.get("dStromal_mid_pureCE_hits")) is not None else 0,
                "uu": int(_clean_scalar(row.get("dStromal_mid_pureCE_uu"))) if _clean_scalar(row.get("dStromal_mid_pureCE_uu")) is not None else 0,
                "dd": int(_clean_scalar(row.get("dStromal_mid_pureCE_dd"))) if _clean_scalar(row.get("dStromal_mid_pureCE_dd")) is not None else 0,
                "ud": int(_clean_scalar(row.get("dStromal_mid_pureCE_ud"))) if _clean_scalar(row.get("dStromal_mid_pureCE_ud")) is not None else 0,
                "du": int(_clean_scalar(row.get("dStromal_mid_pureCE_du"))) if _clean_scalar(row.get("dStromal_mid_pureCE_du")) is not None else 0,
            },
            "Glandular_secretory_main": {
                "score": _round_opt(row.get("Glandular_secretory_main_score"), 4),
                "hits": int(_clean_scalar(row.get("Glandular_secretory_main_hits"))) if _clean_scalar(row.get("Glandular_secretory_main_hits")) is not None else 0,
                "uu": int(_clean_scalar(row.get("Glandular_secretory_main_uu"))) if _clean_scalar(row.get("Glandular_secretory_main_uu")) is not None else 0,
                "dd": int(_clean_scalar(row.get("Glandular_secretory_main_dd"))) if _clean_scalar(row.get("Glandular_secretory_main_dd")) is not None else 0,
                "ud": int(_clean_scalar(row.get("Glandular_secretory_main_ud"))) if _clean_scalar(row.get("Glandular_secretory_main_ud")) is not None else 0,
                "du": int(_clean_scalar(row.get("Glandular_secretory_main_du"))) if _clean_scalar(row.get("Glandular_secretory_main_du")) is not None else 0,
            },
        },
        "woi_risk_flag": _clean_scalar(row.get("woi_risk_flag")),
        "woi_penalty": _round_opt(row.get("woi_penalty"), 4),
        "ptgs1_down": bool(_clean_scalar(row.get("ptgs1_down"))),
        "woi_core_hits": woi_core_hits,
        "woi_hits_count": len(woi_hits),
        "woi_hits": woi_hits,
    }


def _load_lincs_cache(
    lincs_csv: Path = DEFAULT_LINCS_CSV,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """加载并按 adjusted_rank 排序缓存 LINCS 候选表，同时建立大小写不敏感字典索引。"""
    key = lincs_csv.resolve()
    if key in _LINCS_ROWS_CACHE:
        return _LINCS_ROWS_CACHE[key]

    rows: list[dict[str, Any]] = []
    lookup: dict[str, dict[str, Any]] = {}
    if lincs_csv.is_file():
        df = pd.read_csv(lincs_csv)
        if "adjusted_rank" in df.columns:
            df = df.sort_values(by=["adjusted_rank", "adjusted_score"], ascending=[True, True], na_position="last")
        for raw in df.to_dict(orient="records"):
            formatted = _format_lincs_row(raw)
            if not formatted["drug"]:
                continue
            rows.append(formatted)
            lookup.setdefault(formatted["drug"].casefold(), formatted)

    _LINCS_ROWS_CACHE[key] = (rows, lookup)
    return rows, lookup


# ---------------------------------------------------------------------------
# 对外 3 个 MCP-ready 高频查询函数
# ---------------------------------------------------------------------------


def query_heca_gene_profile(
    gene_symbol: str,
    *,
    degs_dir: str | None = None,
    woi_csv: str | None = None,
    ccc_csv: str | None = None,
) -> dict[str, Any]:
    """聚合查询单个基因在 HECA 分泌期 4 亚群 Pseudobulk DEG、822 基因 WOI 保护基线与 LIANA+ 异常细胞通讯中的全貌。"""
    sym = (gene_symbol or "").strip().upper()
    if not sym:
        return {
            "status": "not_found",
            "query": gene_symbol,
            "gene_symbol": "",
            "error": "empty_gene_symbol",
        }

    deg_idx = _load_deg_index(Path(degs_dir) if degs_dir else DEFAULT_DEGS_DIR)
    woi_idx = _load_woi_index(Path(woi_csv) if woi_csv else DEFAULT_WOI_CSV)
    ccc_idx = _load_ccc_index(Path(ccc_csv) if ccc_csv else DEFAULT_CCC_CSV)

    deg_hits = deg_idx.get(sym, {})
    woi_entries = woi_idx.get(sym, [])
    ccc_entries = ccc_idx.get(sym, [])

    if not deg_hits and not woi_entries and not ccc_entries:
        return {
            "status": "not_found",
            "query": gene_symbol,
            "gene_symbol": sym,
            "error": "gene_not_found_in_heca_secretory_assets",
            "secretory_degs": {},
            "woi_protection": {
                "in_woi_baseline": False,
                "is_tier1_core": False,
                "highest_tier": None,
                "entries": [],
            },
            "cell_communication_ccc": {
                "total_axes": 0,
                "axes": [],
            },
        }

    tiers = [str(e.get("protection_tier") or "") for e in woi_entries if e.get("protection_tier")]
    is_tier1_core = "Tier1_Core_Curated" in tiers
    highest_tier = "Tier1_Core_Curated" if is_tier1_core else (tiers[0] if tiers else None)

    return {
        "status": "ok",
        "query": gene_symbol,
        "gene_symbol": sym,
        "secretory_degs": deg_hits,
        "deg_cohorts_found": sorted(deg_hits.keys()),
        "woi_protection": {
            "in_woi_baseline": len(woi_entries) > 0,
            "is_tier1_core": is_tier1_core,
            "highest_tier": highest_tier,
            "woi_celltypes": sorted({str(e["woi_celltype"]) for e in woi_entries if e.get("woi_celltype")}),
            "entries": woi_entries,
        },
        "cell_communication_ccc": {
            "total_axes": len(ccc_entries),
            "focus_axes": sorted({str(e["focus_axis"]) for e in ccc_entries if e.get("focus_axis")}),
            "statuses": sorted({str(e["status"]) for e in ccc_entries if e.get("status")}),
            "axes": ccc_entries[:20],
        },
    }


def get_top_lincs_candidates(
    top_n: int = 15,
    exclude_woi_core_hit: bool = False,
    lincs_csv: str | None = None,
) -> list[dict[str, Any]]:
    """按 adjusted_rank 返回 LINCS L1000 表达反转 + WOI 惩罚重排后的 Top 候选老药列表（供 Discovery Mode 消费）。"""
    limit = int(top_n)
    if limit <= 0:
        return []

    rows, _ = _load_lincs_cache(Path(lincs_csv) if lincs_csv else DEFAULT_LINCS_CSV)
    selected: list[dict[str, Any]] = []
    for item in rows:
        if exclude_woi_core_hit and (
            item.get("woi_risk_flag") == "CORE_HIT" or len(item.get("woi_core_hits") or []) > 0
        ):
            continue
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


def lookup_lincs_drug(
    drug_name: str,
    lincs_csv: str | None = None,
) -> dict[str, Any]:
    """按药物名大小写不敏感查询 LINCS L1000 反转得分、跨亚群方向与 WOI 核心着床窗下调命中明细。"""
    raw = (drug_name or "").strip()
    if not raw:
        return {
            "status": "not_found",
            "query": drug_name,
            "error": "empty_drug_name",
        }

    _, lookup = _load_lincs_cache(Path(lincs_csv) if lincs_csv else DEFAULT_LINCS_CSV)
    hit = lookup.get(raw.casefold())
    if hit is None:
        return {
            "status": "not_found",
            "query": raw,
            "error": "drug_not_in_lincs_candidates",
        }

    return {
        "status": "ok",
        "query": raw,
        **hit,
    }
