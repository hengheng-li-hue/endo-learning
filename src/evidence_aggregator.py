"""五库合流证据聚合引擎：串接 LINCS 反转 + 5 大权威生物数据库 + FS3 v0.2 生殖安全评级 + 模态分流。"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re

import pandas as pd

from .clients import SnapshotMissError, chembl, clinicaltrials, fda_label, opentargets, pubmed
from .paths import DATA

DEFAULT_LINCS_CSV = DATA / "processed" / "lincs_candidates_v0.csv"
DEFAULT_WOI_CSV = DATA / "processed" / "woi_protective_genes.csv"

# Tier 1 MGI 直接表型红线标签（与 opentargets.RULES 对齐，不含宽泛 reproductive_system 分类）
MGI_DIRECT_RED_TAGS = {"female_infertility", "embryonic_lethality", "implantation"}

# Open Targets 人体安全事件中的生殖/胚胎发育关键词
OT_REPRO_SAFETY_RE = re.compile(
    r"reproduct|teratogen|embryo|fetal|foetal|pregnan|fertilit|ovulat|implant|abort",
    flags=re.IGNORECASE,
)

# 缓存本地 WOI 保护基线与 LINCS 表，避免批量审计时反复读磁盘
_WOI_CACHE: dict[str, dict[str, str]] | None = None
_LINCS_CACHE: dict[str, dict] | None = None


def _clean_scalar(val):
    """把 pandas/numpy 缺失值与标量转为纯 Python JSON 基础类型，绝不泄露 NaN。"""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, str)):
        return val
    if isinstance(val, float):
        return None if (math.isnan(val) or math.isinf(val)) else val
    # 兼容 numpy 标量或 pandas NA
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(val, "item"):
        return _clean_scalar(val.item())
    return val


def _split_pipe(val) -> list[str]:
    clean = _clean_scalar(val)
    if not clean:
        return []
    if isinstance(clean, list):
        return [str(x).strip() for x in clean if str(x).strip()]
    return [part.strip() for part in str(clean).split("|") if part.strip()]


def load_woi_gene_tiers(woi_csv: Path | str = DEFAULT_WOI_CSV) -> dict[str, dict[str, str]]:
    """读取第 2 周着床窗保护基线表，返回 {GENE_SYMBOL: {tier, celltype, note}}。"""
    global _WOI_CACHE
    path = Path(woi_csv)
    if _WOI_CACHE is not None and path == DEFAULT_WOI_CSV:
        return _WOI_CACHE
    if not path.is_file():
        return {}
    df = pd.read_csv(path)
    mapping: dict[str, dict[str, str]] = {}
    for _, row in df.iterrows():
        gene = str(row.get("gene") or "").strip().upper()
        if not gene:
            continue
        tier = str(row.get("protection_tier") or "")
        # 若同一基因在多细胞类型出现，优先保留 Tier1_Core_Curated
        if gene in mapping and mapping[gene]["tier"] == "Tier1_Core_Curated":
            continue
        mapping[gene] = {
            "tier": tier,
            "woi_celltype": str(row.get("woi_celltype") or ""),
            "function_note": str(row.get("function_note") or ""),
        }
    if path == DEFAULT_WOI_CSV:
        _WOI_CACHE = mapping
    return mapping


def load_lincs_lookup(lincs_csv: Path | str = DEFAULT_LINCS_CSV) -> dict[str, dict]:
    """读取周四 LINCS 反转+WOI 候选总表，建立不区分大小写的 {drug_lower: row_dict} 索引。"""
    global _LINCS_CACHE
    path = Path(lincs_csv)
    if _LINCS_CACHE is not None and path == DEFAULT_LINCS_CSV:
        return _LINCS_CACHE
    if not path.is_file():
        return {}
    df = pd.read_csv(path)
    lookup: dict[str, dict] = {}
    for _, row in df.iterrows():
        name = str(row.get("drug") or "").strip()
        if not name:
            continue
        lookup[name.casefold()] = {k: _clean_scalar(v) for k, v in row.to_dict().items()}
    if path == DEFAULT_LINCS_CSV:
        _LINCS_CACHE = lookup
    return lookup


def _extract_mgi_summary(target_profile: dict) -> tuple[list[dict], list[dict]]:
    """从单个 Open Targets 靶点档案中拆出「直接表型红线命中」与「仅宽泛分类命中」。"""
    direct_hits: list[dict] = []
    class_only_hits: list[dict] = []
    if not target_profile or target_profile.get("status") != "ok":
        return direct_hits, class_only_hits
    symbol = target_profile.get("approvedSymbol") or target_profile.get("query") or ""
    for row in target_profile.get("mouse_repro_hits") or []:
        lmatches = [t for t in (row.get("label_matches") or []) if t in MGI_DIRECT_RED_TAGS]
        cmatches = list(row.get("class_matches") or [])
        item = {
            "gene": symbol,
            "phenotype_id": row.get("modelPhenotypeId"),
            "phenotype_label": row.get("modelPhenotypeLabel"),
            "mgi_gene_id": row.get("targetInModelMgiId"),
            "label_matches": lmatches,
            "class_matches": cmatches,
        }
        if lmatches:
            direct_hits.append(item)
        elif cmatches:
            class_only_hits.append(item)
    return direct_hits, class_only_hits


def _extract_ot_repro_safety_events(target_profile: dict) -> list[str]:
    events: list[str] = []
    if not target_profile or target_profile.get("status") != "ok":
        return events
    symbol = target_profile.get("approvedSymbol") or ""
    for row in target_profile.get("safetyLiabilities") or []:
        ev = str(row.get("event") or "").strip()
        if ev and OT_REPRO_SAFETY_RE.search(ev):
            events.append(f"{symbol}:{ev}")
    return sorted(set(events))


def recommend_modality(
    target_profile: dict,
    safe_small_molecule_available: bool | None = None,
    is_woi_protective_core: bool = False,
) -> dict:
    """创新点 4 模态分流雏形：依据 Open Targets 成药性、临床小分子、WOI 保护红线与 MGI 红线输出推荐治疗模态。"""
    if not target_profile or target_profile.get("status") != "ok":
        return {
            "recommended_modality": "insufficient_target_data",
            "rationale": "未获取到有效的 Open Targets 靶点成药性档案，暂无法判定模态路线。",
            "sm_clinical": False,
            "sm_pocket": False,
            "ab_accessible": False,
            "clinical_drug_count": 0,
            "mgi_direct_red_line": False,
        }

    symbol = target_profile.get("approvedSymbol") or target_profile.get("query") or ""
    tracts = target_profile.get("tractability") or []
    true_labels = {
        (t.get("modality"), t.get("label"))
        for t in tracts
        if t.get("value") is True
    }
    sm_clinical = any(
        ("SM", lbl) in true_labels
        for lbl in ("Approved Drug", "Advanced Clinical", "Phase 1 Clinical")
    )
    sm_pocket = any(
        ("SM", lbl) in true_labels
        for lbl in ("Structure with Ligand", "High-Quality Ligand", "High-Quality Pocket")
    )
    ab_accessible = any(
        ("AB", lbl) in true_labels
        for lbl in (
            "Approved Drug",
            "Advanced Clinical",
            "Phase 1 Clinical",
            "UniProt loc high conf",
            "GO CC high conf",
        )
    )
    drug_count = int((target_profile.get("drugAndClinicalCandidates") or {}).get("count") or 0)
    direct_mgi, _ = _extract_mgi_summary(target_profile)
    has_mgi_red = len(direct_mgi) > 0

    if is_woi_protective_core:
        modality = "do_not_inhibit_woi_protective"
        rationale = (
            f"靶点 {symbol} 属于 Tier 1 核心着床窗保护基因（生理胚胎容受性必需），"
            "严禁作为抑制型靶点（无论小分子或 siRNA/ASO 敲低均可能损伤着床窗），"
            "仅可作为安全红线监控或探索上游保护/恢复策略。"
        )
    elif has_mgi_red:
        tags = sorted({t for h in direct_mgi for t in h["label_matches"]})
        modality = "siRNA_ASO_local_targeted_or_exclude"
        rationale = (
            f"靶点 {symbol} 命中 MGI 小鼠直接生殖/胚胎红线 ({', '.join(tags)})，"
            "不建议全身性小分子抑制；仅在病灶局部递送（如 EVs/LNP 装载 siRNA/ASO）"
            "可严格规避卵巢与在位着床窗暴露时才可进一步评估，否则应直接排除。"
        )
    elif sm_clinical and safe_small_molecule_available is not False:
        modality = "repurpose_small_molecule"
        rationale = (
            f"靶点 {symbol} 已具备临床/上市小分子成药性证据（Open Targets 候选药条目 {drug_count}），"
            "且未触发 MGI 直接生殖红线，优先走现货小分子老药重定位路线。"
        )
    elif sm_pocket:
        modality = "small_molecule_or_siRNA_ASO"
        rationale = (
            f"靶点 {symbol} 存在小分子结合口袋但缺乏已验证安全现货小分子，"
            "可并行评估结构导向小分子发现或病灶靶向 siRNA/ASO 递送。"
        )
    else:
        ab_note = "（该靶点位于膜/分泌区，抗体 AB 亦具可行性）" if ab_accessible else ""
        modality = "siRNA_ASO_targeted_delivery"
        rationale = (
            f"靶点 {symbol} 缺乏小分子成药口袋与临床现货小分子{ab_note}，"
            "适合转入核酸药物（siRNA/ASO + EVs/LNP 局部靶向递送）验证路线。"
        )

    return {
        "recommended_modality": modality,
        "rationale": rationale,
        "sm_clinical": sm_clinical,
        "sm_pocket": sm_pocket,
        "ab_accessible": ab_accessible,
        "clinical_drug_count": drug_count,
        "mgi_direct_red_line": has_mgi_red,
    }


def evaluate_fs3_v02(
    *,
    fda_result: dict | None = None,
    target_profiles: list[dict] | None = None,
    woi_risk_flag: str | None = None,
    woi_core_hits: list[str] | None = None,
    woi_penalty: float | None = None,
    mechanism_gene_symbols: list[str] | None = None,
    black_box_warning: bool | None = None,
    ct_pregnancy_exclusion_count: int = 0,
    woi_tiers: dict[str, dict[str, str]] | None = None,
) -> dict:
    """FS3 v0.2 综合生殖安全评级：融合 Tier 1（openFDA + MGI 直接表型）与 Tier 2（WOI 核心着床窗基因）。

    输出等级：
      - RED_LINE_BLOCK：命中任一 Tier 1 硬红线（FDA HIGH_RISK 或 MGI 小鼠直接不孕/胚胎致死/着床表型）
      - CAUTION：未触发 Tier 1 硬红线，但存在 Tier 2 WOI 核心基因受损（蛋白靶点或 LINCS 下调）、
                 FDA CAUTION、MGI 宽泛生殖分类提示、Open Targets 生殖安全事件、黑框警告或较高非核心 WOI 惩罚
      - PASS：未触发 Tier 1 与显著 Tier 2 警示，可优先进入后续双隔室与湿实验验证
    """
    tiers = woi_tiers if woi_tiers is not None else load_woi_gene_tiers()
    reasons: list[str] = []
    tier1_triggers: list[str] = []
    tier2_triggers: list[str] = []

    # --- Tier 1A: openFDA 官方妊娠/致畸/黑框红线 ---
    fda_flag = (fda_result or {}).get("fda_repro_flag") or "NOT_IN_FDA"
    fda_set_id = (fda_result or {}).get("set_id")
    fda_phrases = (fda_result or {}).get("matched_risk_phrases") or []
    if fda_flag == "HIGH_RISK":
        tier1_triggers.append("FDA_HIGH_RISK")
        phrase_str = ", ".join(fda_phrases[:4])
        reasons.append(
            f"[Tier 1 · openFDA 红线] 官方说明书触发 HIGH_RISK（set_id={fda_set_id}；"
            f"命中: {phrase_str}）"
        )
    elif fda_flag == "CAUTION":
        tier2_triggers.append("FDA_CAUTION")
        phrase_str = ", ".join(fda_phrases[:3])
        reasons.append(
            f"[Tier 1 · openFDA 审慎警示] 官方说明书提示妊娠/生育谨慎（set_id={fda_set_id}；"
            f"命中: {phrase_str}）"
        )

    # --- Tier 1B: MGI 小鼠基因敲除直接表型红线（严格区分直接标签 vs 宽泛分类）---
    mgi_direct_list: list[str] = []
    mgi_class_only_list: list[str] = []
    ot_repro_events: list[str] = []

    for prof in target_profiles or []:
        direct_hits, class_hits = _extract_mgi_summary(prof)
        for h in direct_hits:
            tag_str = "/".join(h["label_matches"])
            mgi_direct_list.append(
                f"{h['gene']}:{h['phenotype_id']}({h['phenotype_label']}|{tag_str})"
            )
        for h in class_hits:
            mgi_class_only_list.append(
                f"{h['gene']}:{h['phenotype_id']}({h['phenotype_label']})"
            )
        ot_repro_events.extend(_extract_ot_repro_safety_events(prof))

    mgi_direct_list = sorted(set(mgi_direct_list))
    mgi_class_only_list = sorted(set(mgi_class_only_list))
    ot_repro_events = sorted(set(ot_repro_events))

    if mgi_direct_list:
        tier1_triggers.append("MGI_DIRECT_REPRO_RED_LINE")
        reasons.append(
            f"[Tier 1 · MGI 活体红线] 作用靶点命中 {len(mgi_direct_list)} 条小鼠直接不孕/胚胎致死/着床表型"
            f"（示例: {'; '.join(mgi_direct_list[:3])}）"
        )
    elif mgi_class_only_list:
        tier2_triggers.append("MGI_BROAD_REPRO_CLASS")
        reasons.append(
            f"[Tier 1 · MGI 宽泛分类提示] 作用靶点命中 {len(mgi_class_only_list)} 条生殖系统大类表型"
            f"（需人工核查性别与具体模型；示例: {'; '.join(mgi_class_only_list[:2])}）"
        )

    if ot_repro_events:
        tier2_triggers.append("OT_REPRO_SAFETY_LIABILITY")
        reasons.append(
            f"[Tier 1 · Open Targets 安全警示] 靶点含生殖/胚胎相关安全事件（{', '.join(ot_repro_events[:3])}）"
        )

    # --- Tier 2: 着床窗 WOI 核心保护基因（蛋白直击 + LINCS 转录组下调双重检查）---
    mech_genes = sorted({str(g).strip().upper() for g in (mechanism_gene_symbols or []) if str(g).strip()})
    protein_woi_core = [
        g for g in mech_genes if tiers.get(g, {}).get("tier") == "Tier1_Core_Curated"
    ]
    lincs_woi_core = sorted({str(g).strip().upper() for g in (woi_core_hits or []) if str(g).strip()})
    combined_woi_core = sorted(set(protein_woi_core) | set(lincs_woi_core))

    if protein_woi_core:
        tier2_triggers.append("WOI_CORE_PROTEIN_TARGET")
        reasons.append(
            f"[Tier 2 · 蛋白直击着床窗核心] 药物直接作用蛋白靶点命中 Tier 1 核心着床窗保护基因：{', '.join(protein_woi_core)}"
        )
    if lincs_woi_core:
        tier2_triggers.append("WOI_CORE_LINCS_DOWN")
        reasons.append(
            f"[Tier 2 · 转录组压低着床窗核心] LINCS 药物下调谱命中 Tier 1 核心着床窗基因：{', '.join(lincs_woi_core)}"
        )
    elif woi_risk_flag == "OTHER_HIT" and woi_penalty is not None and woi_penalty > 1.5:
        tier2_triggers.append("WOI_NONCORE_HIGH_PENALTY")
        reasons.append(
            f"[Tier 2 · 非核心着床窗扰动偏高] 未命中 14 个核心基因，但非核心着床窗惩罚分偏高（woi_penalty={woi_penalty:.2f}）"
        )

    # --- 其他临床安全警示 ---
    if black_box_warning is True:
        tier2_triggers.append("CHEMBL_BLACK_BOX_WARNING")
        reasons.append("[临床安全] ChEMBL 标注该药物存在 FDA 黑框警告（black_box_warning=True）")

    if ct_pregnancy_exclusion_count > 0 and not tier1_triggers:
        reasons.append(
            f"[临床参考] 有 {ct_pregnancy_exclusion_count} 项内异症临床试验入排标准提及妊娠/哺乳排除（常规临床保护条款，供参考）"
        )

    if tier1_triggers:
        grade = "RED_LINE_BLOCK"
    elif tier2_triggers:
        grade = "CAUTION"
    else:
        grade = "PASS"
        if not reasons:
            reasons.append("未触发 Tier 1（openFDA/MGI）硬红线，也未命中 Tier 2 核心着床窗基因与黑框警告。")

    return {
        "fs3_grade": grade,
        "tier1_triggers": tier1_triggers,
        "tier2_triggers": tier2_triggers,
        "tier1_fda_flag": fda_flag,
        "tier1_mgi_direct_count": len(mgi_direct_list),
        "tier1_mgi_direct_hits": mgi_direct_list[:10],
        "tier1_mgi_class_only_count": len(mgi_class_only_list),
        "tier2_woi_flag": woi_risk_flag,
        "tier2_woi_core_protein_hits": protein_woi_core,
        "tier2_woi_core_lincs_hits": lincs_woi_core,
        "tier2_woi_core_genes": combined_woi_core,
        "ot_repro_safety_events": ot_repro_events,
        "reasons": reasons,
    }


def audit_target_candidate(
    gene_symbol: str,
    refresh: bool = False,
    max_pubmed: int = 5,
) -> dict:
    """对单个基因靶点执行靶点级保生育审计（Open Targets/MGI + WOI 归属 + PubMed + 模态分流）。"""
    sym = (gene_symbol or "").strip().upper()
    warnings: list[str] = []
    woi_tiers = load_woi_gene_tiers()

    ot_prof: dict = {"status": "error", "query": sym}
    try:
        ot_prof = opentargets.get_target_profile(sym, refresh=refresh)
        if ot_prof.get("status") != "ok":
            warnings.append(f"opentargets:{ot_prof.get('error')}")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"opentargets_exception:{exc}")

    pm_endo: list[dict] = []
    pm_repro: list[dict] = []
    try:
        pm_endo = [r for r in pubmed.search_endo_literature(sym, max_results=max_pubmed, refresh=refresh) if r.get("status") == "ok"]
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"pubmed_endo_exception:{exc}")
    try:
        pm_repro = [r for r in pubmed.search_repro_safety_literature(sym, max_results=max_pubmed, refresh=refresh) if r.get("status") == "ok"]
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"pubmed_repro_exception:{exc}")

    woi_info = woi_tiers.get(sym)
    is_woi_core = bool(woi_info and woi_info.get("tier") == "Tier1_Core_Curated")

    fs3 = evaluate_fs3_v02(
        fda_result=None,
        target_profiles=[ot_prof] if ot_prof.get("status") == "ok" else [],
        mechanism_gene_symbols=[sym],
        woi_tiers=woi_tiers,
    )
    modality = recommend_modality(ot_prof, is_woi_protective_core=is_woi_core)

    verified_pmids = sorted({str(r["pmid"]) for r in (pm_endo + pm_repro) if r.get("pmid")})
    scores = ot_prof.get("disease_scores") or {}

    return {
        "status": "ok" if ot_prof.get("status") == "ok" else "partial",
        "gene_symbol": ot_prof.get("approvedSymbol") or sym,
        "ensembl_id": ot_prof.get("id"),
        "approved_name": ot_prof.get("approvedName"),
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "disease_scores": {
            "endometriosis": _clean_scalar(scores.get("endometriosis")),
            "infertility": _clean_scalar(scores.get("infertility")),
        },
        "woi_status": {
            "in_woi_baseline": woi_info is not None,
            "is_tier1_core": is_woi_core,
            "tier": woi_info.get("tier") if woi_info else None,
            "woi_celltype": woi_info.get("woi_celltype") if woi_info else None,
            "function_note": woi_info.get("function_note") if woi_info else None,
        },
        "fs3_v02": fs3,
        "modality_routing": modality,
        "clinical_candidates_count": int((ot_prof.get("drugAndClinicalCandidates") or {}).get("count") or 0),
        "safety_liabilities_count": len(ot_prof.get("safetyLiabilities") or []),
        "pubmed_endo_count": len(pm_endo),
        "pubmed_repro_count": len(pm_repro),
        "pubmed_endo_sample": pm_endo[:3],
        "pubmed_repro_sample": pm_repro[:3],
        "verified_pmids": verified_pmids,
        "warnings": warnings,
    }


def audit_drug_candidate(
    drug_name: str,
    lincs_row: dict | None = None,
    *,
    role: str = "LINCS_Candidate",
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
) -> dict:
    """单药五库合流审计入口：汇总 LINCS + ChEMBL + Open Targets/MGI + openFDA + PubMed + ClinicalTrials。

    所有返回字段均为纯 Python JSON 可序列化对象，并打包 verified_pmids / verified_ncts /
    verified_fda_set_ids 白名单供第 5 周 Agent 引用真伪硬核验直接消费。
    """
    raw = (drug_name or "").strip()
    warnings: list[str] = []

    # 1. LINCS 反转与 WOI 基线数据（未显式传入则自动查本地 CSV）
    if lincs_row is None:
        lincs_row = load_lincs_lookup().get(raw.casefold())
    else:
        lincs_row = {k: _clean_scalar(v) for k, v in lincs_row.items()}

    lincs_summary = {
        "in_lincs": lincs_row is not None,
        "reversal_score": _clean_scalar(lincs_row.get("reversal_score")) if lincs_row else None,
        "adjusted_score": _clean_scalar(lincs_row.get("adjusted_score")) if lincs_row else None,
        "raw_rank": _clean_scalar(lincs_row.get("raw_rank")) if lincs_row else None,
        "adjusted_rank": _clean_scalar(lincs_row.get("adjusted_rank")) if lincs_row else None,
        "both_reverse": _clean_scalar(lincs_row.get("both_reverse")) if lincs_row else None,
        "woi_risk_flag": _clean_scalar(lincs_row.get("woi_risk_flag")) if lincs_row else None,
        "woi_core_hits": _split_pipe(lincs_row.get("woi_core_hits")) if lincs_row else [],
        "woi_penalty": _clean_scalar(lincs_row.get("woi_penalty")) if lincs_row else None,
    }

    # 2. ChEMBL 药理标准化、作用机制与人源活性
    ch_mol: dict = {"status": "not_found", "query": raw}
    ch_mechs: list[dict] = []
    ch_bio: list[dict] = []
    try:
        ch_mol = chembl.resolve_molecule(raw, refresh=refresh)
        if ch_mol.get("status") == "ok" and ch_mol.get("molecule_chembl_id"):
            cid = ch_mol["molecule_chembl_id"]
            raw_mechs = chembl.get_drug_mechanisms(cid, refresh=refresh)
            ch_mechs = [m for m in raw_mechs if m.get("status") == "ok"]
            if any(m.get("status") == "error" for m in raw_mechs):
                warnings.append("chembl_mechanisms_error")
            raw_bio = chembl.get_bioactivity_summary(cid, limit=5, refresh=refresh)
            ch_bio = [b for b in raw_bio if b.get("status") == "ok"]
            if any(b.get("status") == "error" for b in raw_bio):
                warnings.append("chembl_bioactivity_error")
        elif ch_mol.get("status") == "error":
            warnings.append(f"chembl_error:{ch_mol.get('error')}")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"chembl_exception:{exc}")

    # 3. Open Targets 药物反查 + 作用靶点 MGI/成药性/安全警示深度审计
    ot_drug: dict = {"status": "not_found", "query": raw}
    ot_target_symbols: list[str] = []
    try:
        ot_drug = opentargets.search_drug_profile(raw, refresh=refresh)
        if ot_drug.get("status") == "ok":
            for row in (ot_drug.get("mechanismsOfAction") or {}).get("rows") or []:
                for t in row.get("targets") or []:
                    sym = (t.get("approvedSymbol") or "").strip().upper()
                    if sym:
                        ot_target_symbols.append(sym)
        elif ot_drug.get("status") == "error":
            warnings.append(f"opentargets_drug_error:{ot_drug.get('error')}")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"opentargets_drug_exception:{exc}")

    # 合并 ChEMBL（仅人源靶点）与 Open Targets 的作用靶点基因符号（去重保序，避免把细菌靶点送去查人类 Ensembl）
    mech_genes: list[str] = []
    for m in ch_mechs:
        org = (m.get("target_organism") or "").strip()
        if org and org != "Homo sapiens":
            continue
        for sym in m.get("gene_symbols") or []:
            s = str(sym).strip().upper()
            if s and s not in mech_genes:
                mech_genes.append(s)
    for sym in ot_target_symbols:
        if sym not in mech_genes:
            mech_genes.append(sym)

    # 对前 max_targets_to_audit 个核心作用靶点拉取 Open Targets 完整档案（含 MGI 小鼠表型与成药性）
    target_profiles: list[dict] = []
    target_summaries: list[dict] = []
    for sym in mech_genes[:max_targets_to_audit]:
        try:
            prof = opentargets.get_target_profile(sym, refresh=refresh)
            if prof.get("status") == "ok":
                target_profiles.append(prof)
                direct_mgi, class_mgi = _extract_mgi_summary(prof)
                target_summaries.append({
                    "gene_symbol": prof.get("approvedSymbol"),
                    "ensembl_id": prof.get("id"),
                    "disease_scores": prof.get("disease_scores"),
                    "mgi_direct_count": len(direct_mgi),
                    "mgi_class_only_count": len(class_mgi),
                    "safety_liabilities_count": len(prof.get("safetyLiabilities") or []),
                    "modality_routing": recommend_modality(prof),
                })
            else:
                warnings.append(f"opentargets_target_{sym}:{prof.get('error')}")
        except SnapshotMissError:
            raise
        except Exception as exc:
            warnings.append(f"opentargets_target_{sym}_exception:{exc}")

    # 4. openFDA 官方药品说明书生殖/致畸/黑框红线
    fda_res: dict = {"status": "not_found", "fda_repro_flag": "NOT_IN_FDA", "query": raw}
    try:
        fda_res = fda_label.get_fda_repro_safety(raw, refresh=refresh)
        if fda_res.get("status") == "error":
            warnings.append(f"openfda_error:{fda_res.get('error')}")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"openfda_exception:{exc}")

    # 5. ClinicalTrials.gov v2 内异症临床试验追踪
    ct_trials: list[dict] = []
    try:
        raw_ct = clinicaltrials.search_trials(raw, condition="endometriosis", max_results=max_trials, refresh=refresh)
        ct_trials = [t for t in raw_ct if t.get("status") == "ok"]
        if any(t.get("status") == "error" for t in raw_ct):
            warnings.append("clinicaltrials_error")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"clinicaltrials_exception:{exc}")

    ct_stopped = [t for t in ct_trials if t.get("overall_status") in ("TERMINATED", "WITHDRAWN") or t.get("why_stopped")]
    ct_preg_excl_count = sum(1 for t in ct_trials if t.get("mentions_pregnancy_exclusion"))

    # 6. PubMed 内异症 + 生殖安全双路文献检索
    pm_endo: list[dict] = []
    pm_repro: list[dict] = []
    try:
        raw_pe = pubmed.search_endo_literature(raw, max_results=max_pubmed, refresh=refresh)
        pm_endo = [r for r in raw_pe if r.get("status") == "ok"]
        if any(r.get("status") == "error" for r in raw_pe):
            warnings.append("pubmed_endo_error")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"pubmed_endo_exception:{exc}")
    try:
        raw_pr = pubmed.search_repro_safety_literature(raw, max_results=max_pubmed, refresh=refresh)
        pm_repro = [r for r in raw_pr if r.get("status") == "ok"]
        if any(r.get("status") == "error" for r in raw_pr):
            warnings.append("pubmed_repro_error")
    except SnapshotMissError:
        raise
    except Exception as exc:
        warnings.append(f"pubmed_repro_exception:{exc}")

    # 7. FS3 v0.2 综合生殖安全评级
    fs3 = evaluate_fs3_v02(
        fda_result=fda_res,
        target_profiles=target_profiles,
        woi_risk_flag=lincs_summary["woi_risk_flag"],
        woi_core_hits=lincs_summary["woi_core_hits"],
        woi_penalty=lincs_summary["woi_penalty"],
        mechanism_gene_symbols=mech_genes,
        black_box_warning=ch_mol.get("black_box_warning"),
        ct_pregnancy_exclusion_count=ct_preg_excl_count,
    )

    # 8. 打包真实引用白名单（第 5 周 Agent 引用真伪硬核验直接消费）
    verified_pmids = sorted({str(r["pmid"]) for r in (pm_endo + pm_repro) if r.get("pmid")})
    verified_ncts = sorted({str(t["nct_id"]) for t in ct_trials if t.get("nct_id")})
    verified_fda_set_ids = [str(fda_res["set_id"])] if fda_res.get("set_id") else []
    verified_chembl_ids = sorted(
        {
            cid
            for cid in (ch_mol.get("molecule_chembl_id"), ot_drug.get("id"))
            if cid
        }
    )

    return {
        "drug_name": raw,
        "role": role,
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "lincs": lincs_summary,
        "chembl": {
            "status": ch_mol.get("status"),
            "molecule_chembl_id": ch_mol.get("molecule_chembl_id"),
            "pref_name": ch_mol.get("pref_name"),
            "max_phase": _clean_scalar(ch_mol.get("max_phase")),
            "black_box_warning": ch_mol.get("black_box_warning"),
            "oral": ch_mol.get("oral"),
            "molecule_type": ch_mol.get("molecule_type"),
            "first_approval": ch_mol.get("first_approval"),
            "match_method": ch_mol.get("match_method"),
            "mechanisms": [
                {
                    "action_type": m.get("action_type"),
                    "mechanism_of_action": m.get("mechanism_of_action"),
                    "target_name": m.get("target_name"),
                    "gene_symbols": m.get("gene_symbols", []),
                }
                for m in ch_mechs
            ],
            "top_bioactivities": [
                {
                    "target_pref_name": b.get("target_pref_name"),
                    "gene_symbols": b.get("gene_symbols", []),
                    "standard_type": b.get("standard_type"),
                    "standard_value": _clean_scalar(b.get("standard_value")),
                    "standard_units": b.get("standard_units"),
                    "pchembl_value": _clean_scalar(b.get("pchembl_value")),
                }
                for b in ch_bio[:3]
            ],
        },
        "opentargets": {
            "drug_status": ot_drug.get("status"),
            "drug_id": ot_drug.get("id"),
            "maximum_clinical_stage": ot_drug.get("maximumClinicalStage"),
            "mechanism_genes": mech_genes,
            "audited_targets": target_summaries,
        },
        "fda_label": {
            "status": fda_res.get("status"),
            "fda_repro_flag": fda_res.get("fda_repro_flag"),
            "matched_risk_phrases": fda_res.get("matched_risk_phrases", []),
            "set_id": fda_res.get("set_id"),
            "effective_time": fda_res.get("effective_time"),
            "boxed_warning": fda_res.get("boxed_warning"),
            "pregnancy": fda_res.get("pregnancy"),
            "contraindications": fda_res.get("contraindications"),
        },
        "clinicaltrials": {
            "total_endo_trials": len(ct_trials),
            "stopped_or_terminated_count": len(ct_stopped),
            "pregnancy_exclusion_count": ct_preg_excl_count,
            "stopped_reasons": [
                {
                    "nct_id": t["nct_id"],
                    "overall_status": t.get("overall_status"),
                    "why_stopped": t.get("why_stopped"),
                }
                for t in ct_stopped
            ],
            "trials": [
                {
                    "nct_id": t["nct_id"],
                    "brief_title": t.get("brief_title"),
                    "overall_status": t.get("overall_status"),
                    "phases": t.get("phases", []),
                    "enrollment": t.get("enrollment"),
                    "why_stopped": t.get("why_stopped"),
                    "mentions_pregnancy_exclusion": t.get("mentions_pregnancy_exclusion"),
                }
                for t in ct_trials
            ],
        },
        "pubmed": {
            "endo_count": len(pm_endo),
            "repro_safety_count": len(pm_repro),
            "endo_articles": pm_endo,
            "repro_safety_articles": pm_repro,
        },
        "fs3_v02": fs3,
        "verified_citations": {
            "verified_pmids": verified_pmids,
            "verified_ncts": verified_ncts,
            "verified_fda_set_ids": verified_fda_set_ids,
            "verified_chembl_ids": verified_chembl_ids,
        },
        "warnings": warnings,
    }


def flatten_dossier_record(rec: dict) -> dict:
    """将单个嵌套审计档案压平为一行适合导出 CSV 与绘图的汇总字典。"""
    lincs = rec["lincs"]
    ch = rec["chembl"]
    ot = rec["opentargets"]
    fda = rec["fda_label"]
    ct = rec["clinicaltrials"]
    pm = rec["pubmed"]
    fs3 = rec["fs3_v02"]
    cites = rec["verified_citations"]

    mech_str = "; ".join(
        f"{m['action_type']}:{','.join(m['gene_symbols']) or m['mechanism_of_action']}"
        for m in (ch.get("mechanisms") or [])[:2]
    )
    modalities = sorted(
        {
            t["modality_routing"]["recommended_modality"]
            for t in (ot.get("audited_targets") or [])
            if t.get("modality_routing")
        }
    )
    why_stopped_str = "; ".join(
        f"{s['nct_id']}({s['overall_status']}): {s['why_stopped'] or 'N/A'}"
        for s in (ct.get("stopped_reasons") or [])[:2]
    )

    return {
        "drug_name": rec["drug_name"],
        "role": rec["role"],
        "fs3_grade": fs3["fs3_grade"],
        "in_lincs": lincs["in_lincs"],
        "lincs_adjusted_rank": lincs["adjusted_rank"],
        "lincs_reversal_score": lincs["reversal_score"],
        "lincs_adjusted_score": lincs["adjusted_score"],
        "woi_risk_flag": lincs["woi_risk_flag"],
        "woi_penalty": lincs["woi_penalty"],
        "tier2_woi_core_genes": "|".join(fs3["tier2_woi_core_genes"]),
        "chembl_id": ch["molecule_chembl_id"],
        "max_phase": ch["max_phase"],
        "oral": ch["oral"],
        "black_box_warning": ch["black_box_warning"],
        "mechanisms": mech_str,
        "mechanism_genes": "|".join(ot["mechanism_genes"]),
        "mgi_direct_hits_n": fs3["tier1_mgi_direct_count"],
        "mgi_class_only_n": fs3["tier1_mgi_class_only_count"],
        "fda_repro_flag": fda["fda_repro_flag"],
        "fda_set_id": fda["set_id"],
        "ct_endo_trials_n": ct["total_endo_trials"],
        "ct_stopped_n": ct["stopped_or_terminated_count"],
        "ct_why_stopped": why_stopped_str,
        "pm_endo_n": pm["endo_count"],
        "pm_repro_n": pm["repro_safety_count"],
        "verified_pmids_n": len(cites["verified_pmids"]),
        "verified_ncts_n": len(cites["verified_ncts"]),
        "target_modality_hints": "|".join(modalities),
        "fs3_reasons": " | ".join(fs3["reasons"]),
        "warnings": "|".join(rec["warnings"]),
    }


def build_candidate_dossier(
    drug_list: list[str],
    *,
    lincs_df: pd.DataFrame | None = None,
    roles: dict[str, str] | None = None,
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
) -> tuple[pd.DataFrame, list[dict]]:
    """批量跑通五库合流审计，返回 (扁平汇总 DataFrame, 完整嵌套 JSON 快照列表)。"""
    lincs_lookup: dict[str, dict]
    if lincs_df is not None:
        lincs_lookup = {
            str(r["drug"]).strip().casefold(): {k: _clean_scalar(v) for k, v in r.to_dict().items()}
            for _, r in lincs_df.iterrows()
            if str(r.get("drug") or "").strip()
        }
    else:
        lincs_lookup = load_lincs_lookup()

    role_map = {k.casefold(): v for k, v in (roles or {}).items()}
    seen: set[str] = set()
    records: list[dict] = []
    flat_rows: list[dict] = []

    for raw_name in drug_list:
        name = str(raw_name or "").strip()
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)

        rec = audit_drug_candidate(
            name,
            lincs_row=lincs_lookup.get(key),
            role=role_map.get(key, "LINCS_Candidate"),
            refresh=refresh,
            max_pubmed=max_pubmed,
            max_trials=max_trials,
        )
        records.append(rec)
        flat_rows.append(flatten_dossier_record(rec))

    return pd.DataFrame(flat_rows), records
