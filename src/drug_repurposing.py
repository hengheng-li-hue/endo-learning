"""在位内膜探索性排序。完整排序用 KS，Enrichr 双向集合用方向计数。"""
from pathlib import Path
import hashlib

import numpy as np
import pandas as pd
import requests

URL = "https://maayanlab.cloud/Enrichr/geneSetLibrary?mode=text&libraryName=LINCS_L1000_Chem_Pert_Consensus_Sigs"
SHA256 = "bf0cd48341a75ad708f644af827b7aa779b3930563934963f3540209e732a103"


def load_lincs(path: str | Path) -> dict[str, dict[str, set[str]]]:
    """优先使用本地快照。上游版本变化时停止，避免混用不同批次。"""
    path = Path(path)
    if path.exists():
        raw = path.read_bytes()
    else:
        response = requests.get(URL, timeout=(10, 90))
        response.raise_for_status()
        raw = response.content
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("LINCS 文件与本课快照不一致，请核对来源及版本")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    drugs = {}
    for line in raw.decode().splitlines():
        term, _, *genes = line.split("\t")
        name, direction = term.rsplit(" ", 1)
        pair = drugs.setdefault(name, {})
        if direction in pair:
            raise ValueError(term)
        pair[direction] = set(genes) - {""}
    for name, pair in drugs.items():
        if not pair.get("Up") or not pair.get("Down") or pair["Up"] & pair["Down"]:
            raise ValueError(name)
    return drugs


def build_disease_signature(
    deg_csv: str | Path,
    top_k: int = 100,
    drop_ribo_mito: bool = True,
) -> dict[str, list[str]]:
    """复用周一的清洗规则，按正负 Wald 统计量分别取前 K 个基因。"""
    if top_k < 1:
        raise ValueError("top_k 必须为正整数")
    df = pd.read_csv(deg_csv).dropna(subset=["gene", "stat"])
    df["gene"] = df.gene.str.strip()
    df = df.sort_values("stat", key=abs, ascending=False).drop_duplicates("gene")
    if drop_ribo_mito:
        noise = r"^(?:MT-|RPSA$|RP[SL]P\d+$|RP[SL]\d+(?:[ABXY]\d*|L\d*|AL)?$)"
        df = df[~df.gene.str.match(noise)]
    return {"up_genes": df[df.stat > 0].nlargest(top_k, "stat").gene.tolist(),
            "down_genes": df[df.stat < 0].nsmallest(top_k, "stat").gene.tolist()}


def compute_ks_enrichment(
    gene_list: list[str],
    ranked_drug_genes: list[str] | np.ndarray,
    return_positions: bool = False,
) -> float | tuple[float, np.ndarray]:
    """计算单个基因集在药物排序列表中的经典 CMap KS 富集得分 ES（范围 [-1, +1]）。

    参数
    ----
    gene_list : list[str]
        待检基因集合（如疾病上调基因或下调基因）。
    ranked_drug_genes : list[str] | np.ndarray
        按药物扰动效应从高到低排列的基因列表（队头=被药物最强烈拉高，队尾=被药物最强烈压低）。
    return_positions : bool
        若为 True，额外返回命中基因在队列中的 1-based 排序位置数组（供画条形码图）。

    返回
    ----
    float 或 (float, np.ndarray)
        ES > 0 表示基因集富集在药物队头（被药物拉高）；
        ES < 0 表示基因集富集在药物队尾（被药物压低）；
        若无任何基因命中，返回 0.0。
    """
    n = len(ranked_drug_genes)
    if n == 0 or len(gene_list) == 0:
        return (0.0, np.array([], dtype=int)) if return_positions else 0.0

    # 建立“基因名 -> 1-based 排位”哈希表，实现 O(1) 快速查位
    rank_map = {g: idx + 1 for idx, g in enumerate(ranked_drug_genes)}
    # 找出 gene_list 中在药物基因库里存在的命中排位（去重后升序排列）
    hit_positions = np.array(
        sorted({rank_map[g] for g in gene_list if g in rank_map}),
        dtype=np.float64,
    )
    t = len(hit_positions)
    if t == 0:
        return (0.0, np.array([], dtype=int)) if return_positions else 0.0

    # 构造 1..t 的序号向量 j
    j = np.arange(1, t + 1, dtype=np.float64)
    # 计算向队头偏移的最大值 a
    a = float(np.max(j / t - hit_positions / n))
    # 计算向队尾偏移的最大值 b
    b = float(np.max(hit_positions / n - (j - 1.0) / t))
    # 取绝对值更大的一侧作为有符号富集得分 ES
    es = a if a > b else -b

    if return_positions:
        return es, hit_positions.astype(int)
    return es


def compute_reversal_score(
    up_genes: list[str],
    down_genes: list[str],
    ranked_drug_genes: list[str] | np.ndarray,
) -> dict:
    """计算疾病特征（Up + Down）与单款药物扰动排序之间的表达反转得分。

    核心公式：reversal_score = es_up - es_down（理论范围 [-2, +2]，越负表示反转越强）。
    返回值全部使用纯 Python 基础类型（JSON/MCP 友好，不含裸 NaN 或 numpy 标量）。
    """
    # 分别计算疾病 Up 和 Down 基因集在药物队列里的 KS 富集得分及命中位置
    es_up, pos_up = compute_ks_enrichment(up_genes, ranked_drug_genes, return_positions=True)
    es_down, pos_down = compute_ks_enrichment(down_genes, ranked_drug_genes, return_positions=True)

    # 反转得分 = ES_up - ES_down（越负越好）
    reversal_score = float(es_up - es_down)

    return {
        "es_up": round(float(es_up), 4),
        "es_down": round(float(es_down), 4),
        "reversal_score": round(reversal_score, 4),
        "n_up_input": int(len(set(up_genes))),
        "n_down_input": int(len(set(down_genes))),
        "n_up_hit": int(len(pos_up)),
        "n_down_hit": int(len(pos_down)),
        "n_drug_genes": int(len(ranked_drug_genes)),
    }


def directional_counts(signature: dict[str, list[str]], pair: dict[str, set[str]]) -> dict[str, int]:
    """按疾病方向在前、化合物方向在后，返回四类交集大小。"""
    up, down = set(signature["up_genes"]), set(signature["down_genes"])
    return {"uu": len(up & pair["Up"]), "dd": len(down & pair["Down"]),
            "ud": len(up & pair["Down"]), "du": len(down & pair["Up"])}


def consensus_scores(
    signatures: dict[str, dict[str, list[str]]],
    drugs: dict[str, dict[str, set[str]]],
) -> pd.DataFrame:
    """同长度特征等权平均。负分表示反向重叠较多，零命中单独标识。"""
    sizes = {len(s[k]) for s in signatures.values() for k in ("up_genes", "down_genes")}
    if len(sizes) != 1 or 0 in sizes:
        raise ValueError("各组上下调特征须等长且非空")
    rows = []
    for name, pair in drugs.items():
        row = dict(drug=name, n_up=len(pair["Up"]), n_down=len(pair["Down"]),
                   down_genes="|".join(sorted(pair["Down"])))
        scores = []
        for group, sig in signatures.items():
            c = directional_counts(sig, pair)
            score = c["uu"] + c["dd"] - c["ud"] - c["du"]
            row.update({f"{group}_{key}": value for key, value in c.items()})
            row[group + "_score"] = score
            row[group + "_hits"] = sum(c.values())
            scores.append(score)
        row["both_reverse"] = max(scores) < 0
        row["reversal_score"] = sum(scores) / len(scores)
        rows.append(row)
    return pd.DataFrame(rows).sort_values(["reversal_score", "drug"], ignore_index=True)


def apply_woi_safety_penalty(
    candidates_df: pd.DataFrame,
    woi_csv: str | Path,
    core_weight: float = 1.0,
    other_weight: float = 0.05,
) -> pd.DataFrame:
    """对下调集合中的核心及其余 WOI 基因分别计分，按唯一基因去重。"""
    if min(core_weight, other_weight) < 0:
        raise ValueError("惩罚权重不可为负")
    woi = pd.read_csv(woi_csv)
    core = set(woi.loc[woi.protection_tier == "Tier1_Core_Curated", "gene"])
    other = set(woi.gene) - core
    if not core or candidates_df.down_genes.fillna("").eq("").any():
        raise ValueError("缺少 WOI 核心基因或化合物下调集")
    out = candidates_df.copy()
    down = out.down_genes.map(lambda s: set(s.split("|")))
    main, extra = down.map(core.intersection), down.map(other.intersection)
    out["woi_core_hits"] = main.map(lambda s: "|".join(sorted(s)))
    out["woi_hits"] = (down.map((core | other).intersection)).map(lambda s: "|".join(sorted(s)))
    out["ptgs1_down"] = down.map(lambda s: "PTGS1" in s)
    out["woi_risk_flag"] = np.select([main.map(bool), extra.map(bool)],
                                     ["CORE_HIT", "OTHER_HIT"], default="NO_HIT")
    out["woi_penalty"] = (main.map(len)*core_weight + extra.map(len)*other_weight).round(6)
    out["adjusted_score"] = (out.reversal_score + out.woi_penalty).round(6)
    for label, col in [("raw", "reversal_score"), ("adjusted", "adjusted_score")]:
        out[label + "_rank"] = out[col].rank(method="min").astype(int)
    return out.sort_values(["adjusted_score", "drug"], ignore_index=True)


def plot_top20(results: pd.DataFrame):
    """同一横轴展示两套分数，每侧独立排序，标签显示并列名次。"""
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(13, 8), sharex=True, layout="constrained")
    fig.suptitle("HECA  /  LINCS     •     Top 20 compounds by signed overlap", fontsize=17)
    for ax, col, rank, title in zip(axes, ["reversal_score", "adjusted_score"],
                                    ["raw_rank", "adjusted_rank"],
                                    ["A    Before WOI penalty", "B    After WOI penalty"]):
        top = results.sort_values([col, "drug"]).head(20)
        colors = ["#b84821" if f == "CORE_HIT" else "#157673" for f in top.woi_risk_flag]
        ax.barh(range(len(top)), top[col], color=colors, height=.58)
        ax.set_yticks(range(len(top)), [f"{r:02}   {n}" for r,n in zip(top[rank],top.drug)])
        ax.invert_yaxis()
        ax.set_title(title, loc="left", pad=14, weight="bold")
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=6)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#e3ebef")
        ax.set_xlabel("Score (lower ranks first)   •   Orange = core WOI hit", labelpad=10)
        for i,v in enumerate(top[col]):
            ax.text(v+.15, i, f"{v:g}", color="white", va="center", fontsize=9)
    return fig
