"""HECA 模块 A 去混杂清洗与供体层体检工具模块。

本模块将 Notebook 中探索验证好的 HECA 过滤逻辑工程化，供本地小样本调试
（mini_heca_10k.h5ad）与 Colab 51G 全量计算（313,527 细胞）共同复用。

核心口径（遵循内异症保生育课题「模块 A」设计）：
1. 主分析口径（mode="main"）：
   - 剔除激素用药样本：Binary Stage != "Hormones"
   - 剔除绝经期与异常增生期：Stage 不属于 ("Menopause_Hormones", "Proliferative Disordered")
   - 限定浅表在位内膜活检：Biopsy_type == "Superficial_Eutopic"
2. 敏感性口径（mode="sensitivity"，纯病例 vs 纯对照）：
   - 在主分析口径基础上，额外限定 Endometrial_pathology 属于 ("C", "E")，
     剥离合并子宫肌瘤（F）或子宫腺肌症（A）的混杂干扰。
"""

from __future__ import annotations

from typing import Iterable, Literal

import anndata as ad
import pandas as pd

# 默认需要剔除的异常/绝经期精细分期
DEFAULT_EXCLUDE_STAGES: tuple[str, ...] = (
    "Menopause_Hormones",
    "Proliferative Disordered",
)

# 敏感性分析口径保留的纯病理标签（C=纯对照，E=纯内异症，不含肌瘤 F 或腺肌症 A）
PURE_PATHOLOGY_LABELS: tuple[str, ...] = ("C", "E")


def _validate_columns(obs: pd.DataFrame, required_cols: Iterable[str]) -> None:
    """检查 adata.obs 中是否包含所需的元数据列，缺失时给出明确报错。"""
    # 找出必需列中不在 obs.columns 里的列名
    missing = [col for col in required_cols if col not in obs.columns]
    if missing:
        raise KeyError(
            f"adata.obs 缺少必要元数据列: {missing}。当前可用列: {list(obs.columns)}"
        )


def build_heca_filter_mask(
    obs: pd.DataFrame,
    mode: Literal["main", "sensitivity"] = "main",
    binary_stage: str | Iterable[str] | None = None,
    exclude_stages: Iterable[str] = DEFAULT_EXCLUDE_STAGES,
    biopsy_type: str = "Superficial_Eutopic",
    donor_col: str = "genotype",
    verbose: bool = True,
) -> pd.Series:
    """根据模块 A 去混杂规则构造细胞级布尔掩码（True 表示保留）。

    参数
    ----
    obs : pd.DataFrame
        AnnData 的细胞元数据表（即 adata.obs）。
    mode : {"main", "sensitivity"}, 默认 "main"
        "main" 为主分析口径；"sensitivity" 额外限定纯 C vs E 病理标签。
    binary_stage : str 或可迭代字符串或 None, 默认 None
        可选的月经周期大类筛选，例如传入 "Secretory" 仅保留自然周期分泌期。
    exclude_stages : Iterable[str]
        在 Stage 列中需要剔除的异常/绝经期标签。
    biopsy_type : str, 默认 "Superficial_Eutopic"
        限定的活检采样类型（排除 Whole_Uterus 全层子宫组织）。
    donor_col : str, 默认 "genotype"
        标识独立供体的列名，用于打印每步过滤后剩余的供体数。
    verbose : bool, 默认 True
        是否打印逐步过滤漏斗统计。

    返回
    ----
    pd.Series
        与 obs.index 对齐的布尔 Series，True 表示该细胞通过全部去混杂规则。
    """
    # 校验 mode 参数是否合法
    if mode not in ("main", "sensitivity"):
        raise ValueError(f"mode 只能是 'main' 或 'sensitivity'，当前收到: {mode!r}")

    # 校验所需元数据列是否存在
    required_cols = ["Binary Stage", "Stage", "Biopsy_type", donor_col]
    if mode == "sensitivity":
        required_cols.append("Endometrial_pathology")
    _validate_columns(obs, required_cols)

    # 初始化全为 True 的布尔掩码（pd.Series，索引与 obs 一致）
    mask = pd.Series(True, index=obs.index)

    def _log_step(step_name: str, current_mask: pd.Series) -> None:
        """内部辅助函数：打印当前过滤步骤保留的细胞数与独立供体数。"""
        if not verbose:
            return
        n_cells = int(current_mask.sum())
        n_donors = int(obs.loc[current_mask, donor_col].nunique())
        pct = 100.0 * n_cells / len(obs) if len(obs) > 0 else 0.0
        print(f"  [{step_name:<28}] 保留细胞: {n_cells:>7,} ({pct:5.1f}%) | 独立供体: {n_donors:>3}")

    if verbose:
        print(f"=== HECA 模块 A 去混杂过滤漏斗（mode='{mode}'）===")
        _log_step("0. 原始输入", mask)

    # 规则 1：剔除激素用药样本（Binary Stage != "Hormones"）
    mask &= obs["Binary Stage"].astype(str) != "Hormones"
    _log_step("1. 剔除激素用药 (!Hormones)", mask)

    # 规则 2：剔除绝经期与异常增生期（~Stage.isin(exclude_stages)）
    exclude_set = set(exclude_stages)
    mask &= ~obs["Stage"].astype(str).isin(exclude_set)
    _log_step("2. 剔除绝经/异常增生期", mask)

    # 规则 3：限定浅表在位内膜活检（排除全层子宫 Whole_Uterus 带来的肌层/基底层混杂）
    mask &= obs["Biopsy_type"].astype(str) == biopsy_type
    _log_step(f"3. 限定活检 ({biopsy_type})", mask)

    # 规则 4（仅敏感性分析）：限定纯对照 C 与纯内异症 E，剔除合并肌瘤 F / 腺肌症 A
    if mode == "sensitivity":
        mask &= obs["Endometrial_pathology"].astype(str).isin(PURE_PATHOLOGY_LABELS)
        _log_step("4. 敏感性口径 (仅纯 C / E)", mask)

    # 可选规则：按月经周期大类（如 Secretory）进一步筛选
    if binary_stage is not None:
        stages = [binary_stage] if isinstance(binary_stage, str) else list(binary_stage)
        mask &= obs["Binary Stage"].astype(str).isin(stages)
        _log_step(f"5. 限定周期 ({','.join(stages)})", mask)

    return mask


def filter_heca_adata(
    adata: ad.AnnData,
    mode: Literal["main", "sensitivity"] = "main",
    binary_stage: str | Iterable[str] | None = None,
    exclude_stages: Iterable[str] = DEFAULT_EXCLUDE_STAGES,
    biopsy_type: str = "Superficial_Eutopic",
    donor_col: str = "genotype",
    copy: bool = True,
    verbose: bool = True,
) -> ad.AnnData:
    """对 HECA AnnData 对象执行模块 A 去混杂过滤并返回子集。

    参数
    ----
    adata : ad.AnnData
        输入的 HECA 单细胞 AnnData 对象（mini_heca_10k 或全量 HECA）。
    mode : {"main", "sensitivity"}, 默认 "main"
        主分析口径或纯 C/E 敏感性口径。
    binary_stage : str 或可迭代字符串或 None, 默认 None
        可选的周期过滤（如 "Secretory"）。
    copy : bool, 默认 True
        是否返回独立拷贝（建议保持 True，避免 AnnData View 切片警告）。
    verbose : bool, 默认 True
        是否打印过滤漏斗日志。

    返回
    ----
    ad.AnnData
        通过去混杂过滤后的 AnnData 子集。
    """
    # 计算细胞级布尔掩码
    mask = build_heca_filter_mask(
        obs=adata.obs,
        mode=mode,
        binary_stage=binary_stage,
        exclude_stages=exclude_stages,
        biopsy_type=biopsy_type,
        donor_col=donor_col,
        verbose=verbose,
    )
    # 按掩码切片，copy=True 返回独立对象，避免后续赋值触发 ImplicitModificationWarning
    subset = adata[mask].copy() if copy else adata[mask]
    return subset


def donor_confounding_summary(
    adata_or_obs: ad.AnnData | pd.DataFrame,
    donor_col: str = "genotype",
    group_col: str = "Group",
    stage_col: str = "Binary Stage",
    dataset_col: str = "dataset",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """供体层混杂体检：在独立供体（genotype）维度输出 Group × Binary Stage × dataset 交叉表。

    为什么要做供体层体检：
    单细胞分析中，真正的独立统计样本是“病人/供体（genotype）”，而不是单个细胞。
    通过交叉频次表可以直观排查：
    1. 分泌期对照组（Ctrl）与内异症组（Endo）的供体人数是否均衡；
    2. 是否存在某个数据集（dataset）只含病例或只含对照（即批次与分组完全共线性）。

    参数
    ----
    adata_or_obs : ad.AnnData 或 pd.DataFrame
        支持直接传入 AnnData 对象或 adata.obs DataFrame。

    返回
    ----
    donor_table : pd.DataFrame
        去重后的供体级元数据表（每行代表 1 个独立供体-周期组合，含该组合的细胞数）。
    crosstab_df : pd.DataFrame
        Group × Binary Stage（行） × dataset（列）的独立供体数交叉频次表（含合计列 Total）。
    """
    # 兼容传入 AnnData 或 DataFrame
    obs = adata_or_obs.obs if isinstance(adata_or_obs, ad.AnnData) else adata_or_obs
    _validate_columns(obs, [donor_col, group_col, stage_col, dataset_col])

    # 按供体 + 分组 + 周期 + 数据集聚合，统计每个供体对应的细胞数（observed=True 跳过空分类）
    group_cols = [donor_col, group_col, stage_col, dataset_col]
    donor_table = (
        obs.groupby(group_cols, observed=True)
        .size()
        .reset_index(name="n_cells")
    )

    # 构造供体层交叉频次表：行是 (Group, Binary Stage)，列是 dataset，单元格是独立供体数
    crosstab_df = pd.crosstab(
        index=[donor_table[group_col], donor_table[stage_col]],
        columns=donor_table[dataset_col],
        margins=True,
        margins_name="Total",
    )

    return donor_table, crosstab_df
