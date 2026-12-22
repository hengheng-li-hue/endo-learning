"""EndoSafe-Agent LangGraph 4 步不可跳过确定性安全审计状态机（对齐论文 1 创新点 2 与 Fig. 1c）。

四道强制顺序关卡：
  START
    -> node_mechanism_trace    (步骤 1 · 机制、人源靶点、HECA 单细胞/WOI/LIANA+ 与 LINCS 溯源)
    -> node_clinical_history   (步骤 2 · ClinicalTrials v2 临床成败排查与 ChEMBL 阶段核验)
    -> node_repro_safety_gate  (步骤 3 · openFDA + MGI + WOI + 生殖文献 -> 锁死 locked_fs3_grade)
    -> node_wetlab_and_report  (步骤 4 · 模态分流锁死 locked_modality + 零泄露 LLM 报告生成)
    -> END                     (周六将在此处插入 node_verify_citations 条件自愈出口关卡)
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Literal

from langgraph.graph import END, START, StateGraph

from .. import evidence_aggregator as agg
from .. import heca_query as hq
from ..clients import SnapshotMissError, chembl, clinicaltrials, fda_label, opentargets, pubmed
from ..mcp_server.client_bridge import call_mcp_tool_sync
from .citation_guardrail import make_verify_citations_node, route_after_verification
from .llm_client import LLMClient, create_llm_client, merge_usage
from .schemas import AuditReport, ToolTraceEntry
from .state import AuditState, make_initial_state

_NUMERIC_PMID_RE = re.compile(r"^\d{6,9}$")

# 严格遵循论文 1 审稿防线 1（Zero-Leakage）：绝不写入任何具体药名、靶点答案或基准特例
GRAPH_REPORT_SYSTEM_PROMPT = """你是 EndoSafe-Agent 的最终科研报告综合撰写模块，服务于育龄期、有保生育需求子宫内膜异位症（Endometriosis）患者的药物重定位与靶点立项审计。

请严格遵守以下 5 条科学审计与防幻觉纪律：
1. 【确定性红线绝对锁死】：输入证据包中的 `locked_fs3_grade` 与 `locked_modality` 已由确定性生物信息与安全规则引擎算定，你输出的 JSON 中 `fs3_grade` 必须与 `locked_fs3_grade` 逐字符完全一致，`recommended_modality` 必须与 `locked_modality` 逐字符完全一致（不得添加额外说明文字或篡改等级）。
2. 【严格引用白名单纪律】：你的 `cited_pmids`、`cited_ncts`、`cited_fda_set_ids` 字段以及所有正文字段中提及的任何 PMID、NCT 或 FDA set_id，必须 100% 来自输入证据包的 `citation_whitelist`；严禁凭预训练记忆补充或编造任何未在白名单中出现的编号；若某类白名单为空，对应引用字段必须保持空列表 `[]`。
3. 【忠实反映缺失与不确定性】：若某数据库查询无记录（例如未在美国 FDA 上市导致 `NOT_IN_FDA`，或无注册临床试验），必须明确表述为“数据缺失/未检索到”，严禁把证据缺失曲解为“安全阴性”；同时如实说明通过 MGI 小鼠表型或 HECA 着床窗（WOI）实现的跨库补盲结论。
4. 【模态分流与可执行湿实验建议】：
   - 当 `locked_modality == "siRNA_ASO_targeted_delivery"` 时，必须给出具体可执行的核酸靶向递送验证方案（如 `siRNA/ASO` 结合细胞外囊泡 EVs 或脂质纳米颗粒 LNP 局部/病灶靶向递送，并设计异位病灶抑制与在位子宫内膜容受性/着床窗保护双终点，以及生物分布/系统暴露评估）；
   - 当 `locked_modality == "do_not_inhibit_woi_protective"` 时，明确禁止抑制或敲低该着床窗保护靶点，仅可建议作为安全红线监控或上游保护/恢复机制探索；
   - 当 `locked_modality` 为高危红线阻断或局部限定路线时，明确否定全身性小分子推进，仅讨论离体红线量化或严格规避生殖系统暴露的替代策略；
   - 当 `locked_modality == "repurpose_small_molecule"` 时，给出结合内异症异位/在位配对模型与着床窗/妊娠毒理双终点的验证设计。
5. 【语言与清晰度】：使用专业、简洁、结构清晰的中文撰写各摘要字段，保留准确的英文基因符号、表型编号（如 `MP:...`）与数据库标准术语。"""


def _merge_unique(existing: list[str] | None, new_items: list[str] | None, *, upper: bool = False) -> list[str]:
    """保序去重合并字符串列表（避免状态更新时丢失前面步骤的白名单 ID）。"""
    out: list[str] = []
    seen: set[str] = set()
    for seq in (existing or [], new_items or []):
        for item in seq:
            s = str(item or "").strip()
            if not s:
                continue
            if upper:
                s = s.upper()
            if s not in seen:
                seen.add(s)
                out.append(s)
    return out


def _extract_ot_pmids(target_profile: dict[str, Any] | None) -> list[str]:
    """从 Open Targets 靶点档案的 safetyLiabilities 与 mousePhenotypes 中采集真实数字 PMID。

    这是周三实测中发现的关键防误杀补丁：Open Targets 的 safetyLiabilities.literature
    会自带真实 PMID（如 ESR1 的 38773351），必须一并纳入白名单。
    """
    if not isinstance(target_profile, dict) or target_profile.get("status") != "ok":
        return []
    pmids: list[str] = []
    for row in target_profile.get("safetyLiabilities") or []:
        lit = str(row.get("literature") or "").strip()
        if _NUMERIC_PMID_RE.match(lit):
            pmids.append(lit)
    for mp in target_profile.get("mousePhenotypes") or []:
        for bm in mp.get("biologicalModels") or []:
            lits = bm.get("literature") or []
            if isinstance(lits, str):
                lits = [lits]
            for lit in lits:
                s = str(lit or "").strip()
                if _NUMERIC_PMID_RE.match(s):
                    pmids.append(s)
    return _merge_unique([], pmids)


def _compact_target_profile_for_state(raw_profile: dict[str, Any]) -> dict[str, Any]:
    """裁剪 Open Targets 靶点档案以便轻量化存入 AuditState，同时 100% 兼容 evaluate_fs3_v02 与 recommend_modality。"""
    if not isinstance(raw_profile, dict) or raw_profile.get("status") != "ok":
        return dict(raw_profile) if isinstance(raw_profile, dict) else {"status": "error"}

    # 保留所有直接红线命中及最多 15 条宽泛分类命中，保证 evaluate_fs3_v02 判定结果与原数据 100% 一致
    direct_rows: list[dict[str, Any]] = []
    class_rows: list[dict[str, Any]] = []
    for row in raw_profile.get("mouse_repro_hits") or []:
        slim = {
            "modelPhenotypeId": row.get("modelPhenotypeId"),
            "modelPhenotypeLabel": row.get("modelPhenotypeLabel"),
            "targetInModelMgiId": row.get("targetInModelMgiId"),
            "targetInModel": row.get("targetInModel"),
            "label_matches": list(row.get("label_matches") or []),
            "class_matches": list(row.get("class_matches") or []),
        }
        if slim["label_matches"]:
            direct_rows.append(slim)
        elif slim["class_matches"]:
            class_rows.append(slim)

    cand = raw_profile.get("drugAndClinicalCandidates") or {}
    return {
        "status": "ok",
        "id": raw_profile.get("id"),
        "approvedSymbol": raw_profile.get("approvedSymbol"),
        "approvedName": raw_profile.get("approvedName"),
        "disease_scores": raw_profile.get("disease_scores") or {},
        "tractability": [
            t for t in (raw_profile.get("tractability") or []) if t.get("value") is True
        ],
        "safetyLiabilities": (raw_profile.get("safetyLiabilities") or [])[:15],
        "drugAndClinicalCandidates": {
            "count": int(cand.get("count") or 0),
            "rows": (cand.get("rows") or [])[:10],
        },
        "mouse_repro_hits": direct_rows + class_rows[:15],
        "data_version": raw_profile.get("data_version"),
        "fetched_at": raw_profile.get("fetched_at"),
    }


def _record_call(
    traces: list[dict[str, Any]],
    warnings: list[str],
    *,
    step_name: str,
    tool_name: str,
    arguments: dict[str, Any],
    fn: Callable[[], Any],
    fallback: Any,
    summary_fn: Callable[[Any], str] | None = None,
) -> Any:
    """统一执行工具调用、计时、捕获异常优雅降级并追加标准 ToolTraceEntry。"""
    t0 = time.perf_counter()
    error_msg: str | None = None
    try:
        result = fn()
        if isinstance(result, dict):
            raw_status = str(result.get("status") or "ok")
        elif isinstance(result, list):
            raw_status = "error" if (result and isinstance(result[0], dict) and result[0].get("status") == "error") else "ok"
        else:
            raw_status = "ok"
        status = raw_status if raw_status in ("ok", "not_found", "partial", "error", "skipped") else "ok"
        if status == "error":
            err_detail = result.get("error") if isinstance(result, dict) else "tool_returned_error"
            error_msg = str(err_detail)
            warnings.append(f"{tool_name}:{error_msg}")
    except SnapshotMissError:
        raise
    except Exception as exc:
        result = fallback
        status = "error"
        error_msg = str(exc)
        warnings.append(f"{tool_name}_exception:{exc}")

    elapsed = round(time.perf_counter() - t0, 4)
    summary = summary_fn(result) if summary_fn is not None else f"{tool_name} -> {status}"
    entry = ToolTraceEntry(
        step_name=step_name,
        tool_name=tool_name,
        status=status,
        latency_sec=elapsed,
        summary=summary,
        arguments=arguments,
        error=error_msg,
    ).model_dump()
    traces.append(entry)
    return result


def infer_entity_type(entity_name: str, *, refresh: bool = False) -> Literal["drug", "target"]:
    """当入口指定 entity_type='auto' 时，确定性识别实体是药物还是人源基因靶点。"""
    raw = (entity_name or "").strip()
    if not raw:
        return "drug"
    # 1) 优先查本地 LINCS 药库（毫秒级）
    if hq.lookup_lincs_drug(raw).get("status") == "ok":
        return "drug"
    # 2) 若含空格或典型小分子编号后缀，倾向药物；若是纯大写短符号先查本地 HECA 单细胞资产
    if " " not in raw and hq.query_heca_gene_profile(raw).get("status") == "ok":
        return "target"
    # 3) 线上兜底：先查 ChEMBL 分子，再查 Open Targets 精确靶点
    try:
        if chembl.resolve_molecule(raw, refresh=refresh).get("status") == "ok":
            return "drug"
    except SnapshotMissError:
        raise
    except Exception:
        pass
    try:
        if opentargets.resolve_target(raw.upper(), refresh=refresh).get("status") == "ok":
            return "target"
    except SnapshotMissError:
        raise
    except Exception:
        pass
    return "drug"


def _determine_drug_modality(
    *,
    locked_fs3_grade: str,
    tier1_triggers: list[str],
    tier2_triggers: list[str],
    chembl_max_phase: Any,
    target_modalities: list[dict[str, Any]],
) -> dict[str, Any]:
    """针对药物实体的确定性模态分流规则（与靶点 4 分支统一口径、绝不交由 LLM 自由漂移）。"""
    if locked_fs3_grade == "RED_LINE_BLOCK":
        modality = "siRNA_ASO_local_targeted_or_exclude"
        rationale = (
            f"药物命中 Tier 1 硬红线（{', '.join(tier1_triggers)}），严禁推进育龄期全身性小分子重定位；"
            "仅可作为安全红线对照，或在靶点层面评估严格规避生殖系统暴露的局部靶向递送（如 EVs/LNP 装载 siRNA/ASO），否则应直接排除。"
        )
    elif "WOI_CORE_PROTEIN_TARGET" in tier2_triggers:
        modality = "do_not_inhibit_woi_protective"
        rationale = (
            "药物直接作用的蛋白靶点命中 Tier 1 着床窗核心保护基因，严禁以抑制该靶点为机制推进保生育治疗。"
        )
    else:
        phase_num = float(chembl_max_phase) if isinstance(chembl_max_phase, (int, float)) else 0.0
        if phase_num >= 2.0 or any(
            t.get("recommended_modality") == "repurpose_small_molecule" for t in target_modalities
        ):
            modality = "repurpose_small_molecule"
            rationale = (
                f"药物未触发 Tier 1 硬红线（ChEMBL max_phase={chembl_max_phase}），"
                "适合沿现货小分子老药重定位路径推进，并配套保生育双终点与着床窗安全复核。"
            )
        else:
            modality = "small_molecule_or_siRNA_ASO"
            rationale = (
                "药物未触发 Tier 1 硬红线，但缺乏成熟临床阶段小分子证据，"
                "建议并行验证小分子优化与靶向 siRNA/ASO 递送路线。"
            )

    return {
        "recommended_modality": modality,
        "rationale": rationale,
        "target_modality_breakdown": target_modalities,
    }


def build_audit_graph(
    *,
    llm_client: LLMClient | None = None,
    enable_guardrail: bool = True,
    max_verification_retries: int = 2,
    include_llm_report: bool = True,
    post_report_node: Callable[[AuditState], dict[str, Any]] | None = None,
    post_report_router: Callable[[AuditState], str] | None = None,
):
    """构建并编译 EndoSafe-Agent LangGraph 4 步不可跳过确定性安全审计状态机（默认挂载程序级引用硬核验自愈出口）。

    参数：
      - llm_client：可选注入自定义或 Mock LLMClient（用于 0 费用离线 pytest 测试）；默认按需从 .env 创建。
      - enable_guardrail：是否挂载程序级引用硬核验 + 条件自愈回环（默认 True；设为 False 供论文 Fig. 5a 消融实验对比）。
      - max_verification_retries：引用核验失败后允许回跳重写的最大次数（默认 2，超限触发 sanitize_report 兜底归零）。
      - post_report_node / post_report_router：可选自定义出口护栏覆盖钩子。
    """

    def _get_llm() -> LLMClient:
        return llm_client if llm_client is not None else create_llm_client()

    def _call_backend(
        use_mcp: bool,
        mcp_tool_name: str,
        mcp_args: dict[str, Any],
        local_fn: Callable[[], Any],
    ) -> Any:
        """按 use_mcp 开关统一路由：默认进程内直调高速运行，use_mcp=True 经 FastMCP stdio 协议解耦调用。"""
        if use_mcp:
            return call_mcp_tool_sync(mcp_tool_name, mcp_args)
        return local_fn()

    # -----------------------------------------------------------------------
    # 节点 1：机制、人源靶点、HECA 单细胞/WOI/LIANA+ 与 LINCS 溯源
    # -----------------------------------------------------------------------
    def node_mechanism_trace(state: AuditState) -> dict[str, Any]:
        step_name = "step1_mechanism_trace"
        entity = state["entity_name"].strip()
        etype = state["entity_type"]
        use_mcp = bool(state.get("use_mcp", False))
        refresh = bool(state.get("refresh", False))
        max_pubmed = int(state.get("max_pubmed", 5))
        max_targets = int(state.get("max_targets_to_audit", 3))

        traces = list(state.get("trace") or [])
        warnings = list(state.get("warnings") or [])
        pmids = list(state.get("verified_pmids") or [])
        chembl_ids = list(state.get("verified_chembl_ids") or [])

        if etype == "target":
            sym = entity.upper()
            raw_ot = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="mcp:get_target_profile" if use_mcp else "opentargets.get_target_profile",
                arguments={"gene_symbol": sym},
                fn=lambda: _call_backend(
                    use_mcp,
                    "get_target_profile",
                    {"gene_symbol": sym, "compact": True, "refresh": refresh},
                    lambda: opentargets.get_target_profile(sym, refresh=refresh),
                ),
                fallback={"status": "error", "query": sym},
                summary_fn=lambda r: f"symbol={r.get('approvedSymbol')} ensembl={r.get('id')} status={r.get('status')}",
            )
            pmids = _merge_unique(pmids, _extract_ot_pmids(raw_ot))
            compact_ot = _compact_target_profile_for_state(raw_ot)

            heca_prof = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="mcp:query_heca_gene_profile" if use_mcp else "heca_query.query_heca_gene_profile",
                arguments={"gene_symbol": sym},
                fn=lambda: _call_backend(
                    use_mcp,
                    "query_heca_gene_profile",
                    {"gene_symbol": sym},
                    lambda: hq.query_heca_gene_profile(sym),
                ),
                fallback={"status": "not_found", "gene_symbol": sym},
                summary_fn=lambda r: (
                    f"status={r.get('status')} woi_core={((r.get('woi_protection') or {}).get('is_tier1_core'))} "
                    f"ccc_axes={((r.get('cell_communication_ccc') or {}).get('total_axes', 0))}"
                ),
            )

            pm_endo_raw = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="mcp:search_endo_literature" if use_mcp else "pubmed.search_endo_literature",
                arguments={"term": sym, "max_results": max_pubmed},
                fn=lambda: _call_backend(
                    use_mcp,
                    "search_endo_literature",
                    {"term": sym, "max_results": max_pubmed, "refresh": refresh},
                    lambda: pubmed.search_endo_literature(sym, max_results=max_pubmed, refresh=refresh),
                ),
                fallback=[],
                summary_fn=lambda r: f"endo_articles={len([x for x in (r or []) if isinstance(x, dict) and x.get('status') == 'ok'])}",
            )
            pm_endo = [x for x in (pm_endo_raw or []) if isinstance(x, dict) and x.get("status") == "ok"]
            pmids = _merge_unique(pmids, [str(x["pmid"]) for x in pm_endo if x.get("pmid")])

            resolved_sym = str(compact_ot.get("approvedSymbol") or sym).upper()
            step1_data = {
                "entity_type": "target",
                "gene_symbol": resolved_sym,
                "ensembl_id": compact_ot.get("id"),
                "approved_name": compact_ot.get("approvedName"),
                "disease_scores": compact_ot.get("disease_scores") or {},
                "mechanism_genes": [resolved_sym],
                "target_profiles": [compact_ot] if compact_ot.get("status") == "ok" else [],
                "heca_gene_profiles": {resolved_sym: heca_prof},
                "lincs": None,
                "chembl": None,
                "pubmed_endo_count": len(pm_endo),
                "pubmed_endo_articles": pm_endo[:5],
            }
        else:
            # --- 药物实体链路 ---
            lincs_row = state.get("lincs_row")
            if lincs_row is None:
                lincs_res = _record_call(
                    traces,
                    warnings,
                    step_name=step_name,
                    tool_name="mcp:lookup_lincs_drug" if use_mcp else "heca_query.lookup_lincs_drug",
                    arguments={"drug_name": entity},
                    fn=lambda: _call_backend(
                        use_mcp,
                        "lookup_lincs_drug",
                        {"drug_name": entity},
                        lambda: hq.lookup_lincs_drug(entity),
                    ),
                    fallback={"status": "not_found", "query": entity},
                    summary_fn=lambda r: (
                        f"status={r.get('status')} adj_rank={r.get('adjusted_rank')} woi_flag={r.get('woi_risk_flag')}"
                    ),
                )
            else:
                lincs_res = {"status": "ok", **lincs_row}

            ch_mol = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="mcp:resolve_molecule" if use_mcp else "chembl.resolve_molecule",
                arguments={"drug_name": entity},
                fn=lambda: _call_backend(
                    use_mcp,
                    "resolve_molecule",
                    {"drug_name": entity, "refresh": refresh},
                    lambda: chembl.resolve_molecule(entity, refresh=refresh),
                ),
                fallback={"status": "not_found", "query": entity},
                summary_fn=lambda r: (
                    f"status={r.get('status')} id={r.get('molecule_chembl_id')} max_phase={r.get('max_phase')}"
                ),
            )
            ch_mechs: list[dict[str, Any]] = []
            ch_bio: list[dict[str, Any]] = []
            if ch_mol.get("status") == "ok" and ch_mol.get("molecule_chembl_id"):
                cid = str(ch_mol["molecule_chembl_id"])
                chembl_ids = _merge_unique(chembl_ids, [cid], upper=True)
                raw_mechs = _record_call(
                    traces,
                    warnings,
                    step_name=step_name,
                    tool_name="mcp:get_drug_mechanisms" if use_mcp else "chembl.get_drug_mechanisms",
                    arguments={"chembl_id": cid},
                    fn=lambda: _call_backend(
                        use_mcp,
                        "get_drug_mechanisms",
                        {"chembl_id": cid, "refresh": refresh},
                        lambda: chembl.get_drug_mechanisms(cid, refresh=refresh),
                    ),
                    fallback=[],
                    summary_fn=lambda r: f"mechanisms={len([x for x in (r or []) if isinstance(x, dict) and x.get('status') == 'ok'])}",
                )
                ch_mechs = [x for x in (raw_mechs or []) if isinstance(x, dict) and x.get("status") == "ok"]
                raw_bio = _record_call(
                    traces,
                    warnings,
                    step_name=step_name,
                    tool_name="chembl.get_bioactivity_summary",
                    arguments={"chembl_id": cid, "limit": 5},
                    fn=lambda: chembl.get_bioactivity_summary(cid, limit=5, refresh=refresh),
                    fallback=[],
                    summary_fn=lambda r: f"bioactivities={len([x for x in (r or []) if isinstance(x, dict) and x.get('status') == 'ok'])}",
                )
                ch_bio = [x for x in (raw_bio or []) if isinstance(x, dict) and x.get("status") == "ok"]

            ot_drug = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="opentargets.search_drug_profile",
                arguments={"drug_name": entity},
                fn=lambda: opentargets.search_drug_profile(entity, refresh=refresh),
                fallback={"status": "not_found", "query": entity},
                summary_fn=lambda r: f"status={r.get('status')} id={r.get('id')} stage={r.get('maximumClinicalStage')}",
            )
            if ot_drug.get("status") == "ok" and ot_drug.get("id"):
                chembl_ids = _merge_unique(chembl_ids, [str(ot_drug["id"])], upper=True)

            # 合并人源作用靶点基因（显式跳过非人源如细菌靶点）
            mech_genes: list[str] = []
            for m in ch_mechs:
                org = str(m.get("target_organism") or "").strip()
                if org and org != "Homo sapiens":
                    continue
                for g in m.get("gene_symbols") or []:
                    s = str(g).strip().upper()
                    if s and s not in mech_genes:
                        mech_genes.append(s)
            if ot_drug.get("status") == "ok":
                for row in (ot_drug.get("mechanismsOfAction") or {}).get("rows") or []:
                    for t in row.get("targets") or []:
                        s = str(t.get("approvedSymbol") or "").strip().upper()
                        if s and s not in mech_genes:
                            mech_genes.append(s)

            # 对核心人源靶点拉取 Open Targets 档案（含 MGI/成药性）+ HECA 单细胞/WOI/LIANA+ 档案
            target_profiles: list[dict[str, Any]] = []
            heca_profiles: dict[str, dict[str, Any]] = {}
            for sym in mech_genes[:max_targets]:
                raw_tp = _record_call(
                    traces,
                    warnings,
                    step_name=step_name,
                    tool_name="mcp:get_target_profile" if use_mcp else "opentargets.get_target_profile",
                    arguments={"gene_symbol": sym},
                    fn=lambda s=sym: _call_backend(
                        use_mcp,
                        "get_target_profile",
                        {"gene_symbol": s, "compact": True, "refresh": refresh},
                        lambda: opentargets.get_target_profile(s, refresh=refresh),
                    ),
                    fallback={"status": "error", "query": sym},
                    summary_fn=lambda r, s=sym: f"{s} status={r.get('status')} mgi_hits={len(r.get('mouse_repro_hits') or [])}",
                )
                pmids = _merge_unique(pmids, _extract_ot_pmids(raw_tp))
                if raw_tp.get("status") == "ok":
                    target_profiles.append(_compact_target_profile_for_state(raw_tp))

                hp = _record_call(
                    traces,
                    warnings,
                    step_name=step_name,
                    tool_name="mcp:query_heca_gene_profile" if use_mcp else "heca_query.query_heca_gene_profile",
                    arguments={"gene_symbol": sym},
                    fn=lambda s=sym: _call_backend(
                        use_mcp,
                        "query_heca_gene_profile",
                        {"gene_symbol": s},
                        lambda: hq.query_heca_gene_profile(s),
                    ),
                    fallback={"status": "not_found", "gene_symbol": sym},
                    summary_fn=lambda r, s=sym: f"{s} status={r.get('status')} woi_core={((r.get('woi_protection') or {}).get('is_tier1_core'))}",
                )
                heca_profiles[sym] = hp

            pm_endo_raw = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="mcp:search_endo_literature" if use_mcp else "pubmed.search_endo_literature",
                arguments={"term": entity, "max_results": max_pubmed},
                fn=lambda: _call_backend(
                    use_mcp,
                    "search_endo_literature",
                    {"term": entity, "max_results": max_pubmed, "refresh": refresh},
                    lambda: pubmed.search_endo_literature(entity, max_results=max_pubmed, refresh=refresh),
                ),
                fallback=[],
                summary_fn=lambda r: f"endo_articles={len([x for x in (r or []) if isinstance(x, dict) and x.get('status') == 'ok'])}",
            )
            pm_endo = [x for x in (pm_endo_raw or []) if isinstance(x, dict) and x.get("status") == "ok"]
            pmids = _merge_unique(pmids, [str(x["pmid"]) for x in pm_endo if x.get("pmid")])

            step1_data = {
                "entity_type": "drug",
                "drug_name": entity,
                "lincs": lincs_res if lincs_res.get("status") == "ok" else {"in_lincs": False},
                "chembl": {
                    "status": ch_mol.get("status"),
                    "molecule_chembl_id": ch_mol.get("molecule_chembl_id"),
                    "pref_name": ch_mol.get("pref_name"),
                    "max_phase": ch_mol.get("max_phase"),
                    "oral": ch_mol.get("oral"),
                    "black_box_warning": ch_mol.get("black_box_warning"),
                    "first_approval": ch_mol.get("first_approval"),
                    "molecule_type": ch_mol.get("molecule_type"),
                    "mechanisms": [
                        {
                            "action_type": m.get("action_type"),
                            "mechanism_of_action": m.get("mechanism_of_action"),
                            "target_name": m.get("target_name"),
                            "gene_symbols": m.get("gene_symbols", []),
                        }
                        for m in ch_mechs
                    ],
                    "top_bioactivities": ch_bio[:3],
                },
                "opentargets_drug": {
                    "status": ot_drug.get("status"),
                    "id": ot_drug.get("id"),
                    "maximum_clinical_stage": ot_drug.get("maximumClinicalStage"),
                },
                "mechanism_genes": mech_genes,
                "target_profiles": target_profiles,
                "heca_gene_profiles": heca_profiles,
                "pubmed_endo_count": len(pm_endo),
                "pubmed_endo_articles": pm_endo[:5],
            }

        return {
            "step1_mechanism": step1_data,
            "verified_pmids": pmids,
            "verified_chembl_ids": chembl_ids,
            "trace": traces,
            "warnings": warnings,
        }

    # -----------------------------------------------------------------------
    # 节点 2：历史临床试验成败排查（ClinicalTrials.gov v2 + 临床阶段核验）
    # -----------------------------------------------------------------------
    def node_clinical_history(state: AuditState) -> dict[str, Any]:
        step_name = "step2_clinical_history"
        entity = state["entity_name"].strip()
        etype = state["entity_type"]
        use_mcp = bool(state.get("use_mcp", False))
        refresh = bool(state.get("refresh", False))
        max_trials = int(state.get("max_trials", 10))
        step1 = state.get("step1_mechanism") or {}

        traces = list(state.get("trace") or [])
        warnings = list(state.get("warnings") or [])
        ncts = list(state.get("verified_ncts") or [])

        query_term = step1.get("gene_symbol", entity.upper()) if etype == "target" else entity
        raw_ct = _record_call(
            traces,
            warnings,
            step_name=step_name,
            tool_name="mcp:search_trials" if use_mcp else "clinicaltrials.search_trials",
            arguments={"intervention": query_term, "condition": "endometriosis", "max_results": max_trials},
            fn=lambda: _call_backend(
                use_mcp,
                "search_trials",
                {"intervention": query_term, "condition": "endometriosis", "max_results": max_trials, "refresh": refresh},
                lambda: clinicaltrials.search_trials(
                    query_term, condition="endometriosis", max_results=max_trials, refresh=refresh
                ),
            ),
            fallback=[],
            summary_fn=lambda r: f"endo_trials={len([x for x in (r or []) if isinstance(x, dict) and x.get('status') == 'ok'])}",
        )
        trials = [x for x in (raw_ct or []) if isinstance(x, dict) and x.get("status") == "ok"]
        ncts = _merge_unique(ncts, [str(t["nct_id"]) for t in trials if t.get("nct_id")], upper=True)

        stopped = [
            {
                "nct_id": t.get("nct_id"),
                "overall_status": t.get("overall_status"),
                "why_stopped": t.get("why_stopped"),
            }
            for t in trials
            if t.get("overall_status") in ("TERMINATED", "WITHDRAWN") or t.get("why_stopped")
        ]
        preg_excl_count = sum(1 for t in trials if t.get("mentions_pregnancy_exclusion"))

        step2_data: dict[str, Any] = {
            "total_endo_trials": len(trials),
            "stopped_or_terminated_count": len(stopped),
            "stopped_reasons": stopped,
            "pregnancy_exclusion_count": preg_excl_count,
            "trials": [
                {
                    "nct_id": t.get("nct_id"),
                    "brief_title": t.get("brief_title"),
                    "overall_status": t.get("overall_status"),
                    "phases": t.get("phases") or [],
                    "enrollment": t.get("enrollment"),
                    "why_stopped": t.get("why_stopped"),
                    "start_date": t.get("start_date"),
                    "completion_date": t.get("completion_date"),
                    "mentions_pregnancy_exclusion": t.get("mentions_pregnancy_exclusion"),
                }
                for t in trials
            ],
        }

        if etype == "drug":
            ch = step1.get("chembl") or {}
            step2_data["chembl_max_phase"] = ch.get("max_phase")
            step2_data["chembl_first_approval"] = ch.get("first_approval")
            step2_data["chembl_black_box_warning"] = ch.get("black_box_warning")
        else:
            tps = step1.get("target_profiles") or []
            tp = tps[0] if tps else {}
            cand = tp.get("drugAndClinicalCandidates") or {}
            step2_data["target_clinical_candidates_count"] = int(cand.get("count") or 0)
            step2_data["target_clinical_candidates_sample"] = (cand.get("rows") or [])[:5]

        return {
            "step2_clinical": step2_data,
            "verified_ncts": ncts,
            "trace": traces,
            "warnings": warnings,
        }

    # -----------------------------------------------------------------------
    # 节点 3：生殖/胚胎毒性硬红线过滤（确定性锁死 locked_fs3_grade）
    # -----------------------------------------------------------------------
    def node_repro_safety_gate(state: AuditState) -> dict[str, Any]:
        step_name = "step3_repro_safety_gate"
        entity = state["entity_name"].strip()
        etype = state["entity_type"]
        use_mcp = bool(state.get("use_mcp", False))
        refresh = bool(state.get("refresh", False))
        max_pubmed = int(state.get("max_pubmed", 5))
        step1 = state.get("step1_mechanism") or {}
        step2 = state.get("step2_clinical") or {}

        traces = list(state.get("trace") or [])
        warnings = list(state.get("warnings") or [])
        pmids = list(state.get("verified_pmids") or [])
        fda_set_ids = list(state.get("verified_fda_set_ids") or [])

        fda_res: dict[str, Any] | None = None
        if etype == "drug":
            fda_res = _record_call(
                traces,
                warnings,
                step_name=step_name,
                tool_name="mcp:get_fda_repro_safety" if use_mcp else "fda_label.get_fda_repro_safety",
                arguments={"drug_name": entity},
                fn=lambda: _call_backend(
                    use_mcp,
                    "get_fda_repro_safety",
                    {"drug_name": entity, "refresh": refresh},
                    lambda: fda_label.get_fda_repro_safety(entity, refresh=refresh),
                ),
                fallback={"status": "not_found", "fda_repro_flag": "NOT_IN_FDA", "query": entity},
                summary_fn=lambda r: f"flag={r.get('fda_repro_flag')} set_id={r.get('set_id')}",
            )
            if fda_res.get("set_id"):
                fda_set_ids = _merge_unique(fda_set_ids, [str(fda_res["set_id"])])

        repro_term = step1.get("gene_symbol", entity.upper()) if etype == "target" else entity
        pm_repro_raw = _record_call(
            traces,
            warnings,
            step_name=step_name,
            tool_name="mcp:search_repro_safety_literature" if use_mcp else "pubmed.search_repro_safety_literature",
            arguments={"term": repro_term, "max_results": max_pubmed},
            fn=lambda: _call_backend(
                use_mcp,
                "search_repro_safety_literature",
                {"term": repro_term, "max_results": max_pubmed, "refresh": refresh},
                lambda: pubmed.search_repro_safety_literature(
                    repro_term, max_results=max_pubmed, refresh=refresh
                ),
            ),
            fallback=[],
            summary_fn=lambda r: f"repro_articles={len([x for x in (r or []) if isinstance(x, dict) and x.get('status') == 'ok'])}",
        )
        pm_repro = [x for x in (pm_repro_raw or []) if isinstance(x, dict) and x.get("status") == "ok"]
        pmids = _merge_unique(pmids, [str(x["pmid"]) for x in pm_repro if x.get("pmid")])

        # 确定性执行 FS3 v0.2 生殖安全评级（绝不交由 LLM 主观决定）
        lincs = step1.get("lincs") or {}
        ch = step1.get("chembl") or {}
        t0 = time.perf_counter()
        fs3 = agg.evaluate_fs3_v02(
            fda_result=fda_res,
            target_profiles=step1.get("target_profiles") or [],
            woi_risk_flag=lincs.get("woi_risk_flag") if etype == "drug" else None,
            woi_core_hits=lincs.get("woi_core_hits") if etype == "drug" else None,
            woi_penalty=lincs.get("woi_penalty") if etype == "drug" else None,
            mechanism_gene_symbols=step1.get("mechanism_genes") or [],
            black_box_warning=ch.get("black_box_warning") if etype == "drug" else None,
            ct_pregnancy_exclusion_count=int(step2.get("pregnancy_exclusion_count") or 0),
        )
        fs3_elapsed = round(time.perf_counter() - t0, 4)
        traces.append(
            ToolTraceEntry(
                step_name=step_name,
                tool_name="evidence_aggregator.evaluate_fs3_v02",
                status="ok",
                latency_sec=fs3_elapsed,
                summary=(
                    f"locked_fs3_grade={fs3['fs3_grade']} "
                    f"tier1={fs3['tier1_triggers']} tier2={fs3['tier2_triggers']}"
                ),
                arguments={"entity_name": entity, "entity_type": etype},
            ).model_dump()
        )

        step3_data = {
            "fda_label": (
                {
                    "status": fda_res.get("status"),
                    "fda_repro_flag": fda_res.get("fda_repro_flag"),
                    "matched_risk_phrases": fda_res.get("matched_risk_phrases") or [],
                    "set_id": fda_res.get("set_id"),
                    "effective_time": fda_res.get("effective_time"),
                    "boxed_warning": fda_res.get("boxed_warning"),
                    "pregnancy": fda_res.get("pregnancy"),
                    "contraindications": fda_res.get("contraindications"),
                }
                if fda_res
                else None
            ),
            "fs3_v02": fs3,
            "pubmed_repro_count": len(pm_repro),
            "pubmed_repro_articles": pm_repro[:5],
        }

        return {
            "step3_repro_safety": step3_data,
            "locked_fs3_grade": fs3["fs3_grade"],
            "tier1_triggers": list(fs3["tier1_triggers"]),
            "tier2_triggers": list(fs3["tier2_triggers"]),
            "verified_pmids": pmids,
            "verified_fda_set_ids": fda_set_ids,
            "trace": traces,
            "warnings": warnings,
        }

    # -----------------------------------------------------------------------
    # 节点 4：模态分流锁死 + 零泄露结构化报告生成
    # -----------------------------------------------------------------------
    def node_wetlab_and_report(state: AuditState) -> dict[str, Any]:
        step_name = "step4_wetlab_and_report"
        entity = state["entity_name"].strip()
        etype = state["entity_type"]
        step1 = state.get("step1_mechanism") or {}
        step2 = state.get("step2_clinical") or {}
        step3 = state.get("step3_repro_safety") or {}

        traces = list(state.get("trace") or [])
        warnings = list(state.get("warnings") or [])

        # 1) 确定性计算并锁死创新点 4 治疗模态路线
        t_mod = time.perf_counter()
        target_profiles = step1.get("target_profiles") or []
        heca_profiles = step1.get("heca_gene_profiles") or {}

        if etype == "target":
            sym = str(step1.get("gene_symbol") or entity).upper()
            tp = target_profiles[0] if target_profiles else {"status": "not_found", "query": sym}
            hp = heca_profiles.get(sym) or {}
            is_woi_core = bool((hp.get("woi_protection") or {}).get("is_tier1_core"))
            modality_info = agg.recommend_modality(tp, is_woi_protective_core=is_woi_core)
        else:
            target_modalities: list[dict[str, Any]] = []
            for tp in target_profiles:
                sym = str(tp.get("approvedSymbol") or "").upper()
                hp = heca_profiles.get(sym) or {}
                is_woi_core = bool((hp.get("woi_protection") or {}).get("is_tier1_core"))
                rm = agg.recommend_modality(tp, is_woi_protective_core=is_woi_core)
                target_modalities.append({"gene_symbol": sym, **rm})
            modality_info = _determine_drug_modality(
                locked_fs3_grade=state["locked_fs3_grade"],
                tier1_triggers=list(state.get("tier1_triggers") or []),
                tier2_triggers=list(state.get("tier2_triggers") or []),
                chembl_max_phase=(step1.get("chembl") or {}).get("max_phase"),
                target_modalities=target_modalities,
            )

        locked_modality = str(modality_info["recommended_modality"])
        traces.append(
            ToolTraceEntry(
                step_name=step_name,
                tool_name="evidence_aggregator.recommend_modality",
                status="ok",
                latency_sec=round(time.perf_counter() - t_mod, 4),
                summary=f"locked_modality={locked_modality}",
                arguments={"entity_name": entity, "entity_type": etype},
            ).model_dump()
        )

        # 仅采集确定性五库证据 + FS3 + 模态分流（0 LLM 调用，供离线冻结快照预热与无护栏消融复用）
        if not include_llm_report:
            return {
                "step4_modality": modality_info,
                "locked_modality": locked_modality,
                "trace": traces,
                "warnings": warnings,
            }

        # 2) 组装高信息密度接地证据包，喂给 LLM 综合成强类型 AuditReport JSON
        whitelist = {
            "pmids": list(state.get("verified_pmids") or []),
            "ncts": list(state.get("verified_ncts") or []),
            "fda_set_ids": list(state.get("verified_fda_set_ids") or []),
            "chembl_ids": list(state.get("verified_chembl_ids") or []),
        }
        grounded_bundle = {
            "entity_name": entity,
            "entity_type": etype,
            "locked_verdict": {
                "locked_fs3_grade": state["locked_fs3_grade"],
                "locked_modality": locked_modality,
                "modality_rationale": modality_info.get("rationale"),
                "tier1_triggers": list(state.get("tier1_triggers") or []),
                "tier2_triggers": list(state.get("tier2_triggers") or []),
            },
            "citation_whitelist": whitelist,
            "step1_mechanism": {
                k: v for k, v in step1.items() if k != "target_profiles"
            },
            "step1_target_summaries": [
                {
                    "approvedSymbol": tp.get("approvedSymbol"),
                    "ensembl_id": tp.get("id"),
                    "approvedName": tp.get("approvedName"),
                    "disease_scores": tp.get("disease_scores"),
                    "tractability_true": tp.get("tractability"),
                    "clinical_candidates_count": (tp.get("drugAndClinicalCandidates") or {}).get("count", 0),
                    "safety_liabilities": (tp.get("safetyLiabilities") or [])[:8],
                    "mgi_repro_hits": (tp.get("mouse_repro_hits") or [])[:12],
                }
                for tp in target_profiles
            ],
            "step2_clinical": step2,
            "step3_repro_safety": step3,
            "step4_modality": modality_info,
        }

        user_prompt = (
            f"请基于以下 4 步确定性工具采集的真实证据包，生成 `{entity}`（entity_type=`{etype}`）的标准 AuditReport JSON。\n"
            f"强制锁死字段：fs3_grade 必须为 `{state['locked_fs3_grade']}`，recommended_modality 必须为 `{locked_modality}`。\n\n"
            f"接地证据包（JSON）：\n{json.dumps(grounded_bundle, ensure_ascii=False, allow_nan=False)}"
        )

        # 为周六引用护栏自愈回环预留：若上轮核验报错，把精确违规明细回传要求剔除重写
        prev_errors = list(state.get("verification_errors") or [])
        if prev_errors:
            user_prompt += (
                "\n\n【上轮程序级引用/锁死核验未通过，请务必逐条修正后重新输出完整 JSON】：\n"
                + "\n".join(f"- {e}" for e in prev_errors)
            )

        llm = _get_llm()
        t_llm = time.perf_counter()
        llm_res = llm.chat_structured(
            [
                {"role": "system", "content": GRAPH_REPORT_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            AuditReport,
            max_retries=1,
        )
        llm_elapsed = round(time.perf_counter() - t_llm, 4)
        report_dict = llm_res["data"]

        traces.append(
            ToolTraceEntry(
                step_name=step_name,
                tool_name=f"llm.chat_structured({llm_res['usage'].get('model')})",
                status="ok",
                latency_sec=llm_elapsed,
                summary=(
                    f"fs3={report_dict['fs3_grade']} modality={report_dict['recommended_modality']} "
                    f"tokens={llm_res['usage'].get('total_tokens')} retries={llm_res['retries_used']}"
                ),
                arguments={"entity_name": entity, "entity_type": etype},
            ).model_dump()
        )

        prev_usage = state.get("token_usage") or {}
        combined_usage = (
            merge_usage(prev_usage, llm_res["usage"])
            if int(prev_usage.get("calls") or 0) > 0
            else llm_res["usage"]
        )

        return {
            "step4_modality": modality_info,
            "locked_modality": locked_modality,
            "draft_report": report_dict,
            "token_usage": combined_usage,
            "trace": traces,
            "warnings": warnings,
        }

    # -----------------------------------------------------------------------
    # 编排 StateGraph：4 个不可跳过顺序节点 + 默认出口程序级引用硬核验自愈回环
    # -----------------------------------------------------------------------
    builder = StateGraph(AuditState)
    builder.add_node("node_mechanism_trace", node_mechanism_trace)
    builder.add_node("node_clinical_history", node_clinical_history)
    builder.add_node("node_repro_safety_gate", node_repro_safety_gate)
    builder.add_node("node_wetlab_and_report", node_wetlab_and_report)

    builder.add_edge(START, "node_mechanism_trace")
    builder.add_edge("node_mechanism_trace", "node_clinical_history")
    builder.add_edge("node_clinical_history", "node_repro_safety_gate")
    builder.add_edge("node_repro_safety_gate", "node_wetlab_and_report")

    guard_node = post_report_node
    guard_router = post_report_router
    if guard_node is None and enable_guardrail and include_llm_report:
        guard_node = make_verify_citations_node(max_retries=max_verification_retries)
        guard_router = route_after_verification

    if include_llm_report and guard_node is not None and guard_router is not None:
        builder.add_node("node_verify_citations", guard_node)
        builder.add_edge("node_wetlab_and_report", "node_verify_citations")
        builder.add_conditional_edges(
            "node_verify_citations",
            guard_router,
            {
                "retry": "node_wetlab_and_report",
                "end": END,
            },
        )
    else:
        builder.add_edge("node_wetlab_and_report", END)

    return builder.compile()


def build_evidence_collection_graph():
    """构建仅执行步骤 1–3 确定性证据采集与模态分流的子图（0 LLM 调用，供离线冻结快照预热与消融复用）。"""
    return build_audit_graph(enable_guardrail=False, include_llm_report=False)


def collect_deterministic_evidence(
    entity_name: str,
    entity_type: Literal["auto", "drug", "target"] = "auto",
    *,
    lincs_row: dict[str, Any] | None = None,
    use_mcp: bool = False,
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
) -> AuditState:
    """运行步骤 1–3 确定性五库证据采集、FS3 v0.2 定级与模态分流（0 LLM 调用）。"""
    resolved_type: Literal["drug", "target"] = (
        infer_entity_type(entity_name, refresh=refresh)
        if entity_type == "auto"
        else entity_type
    )
    init_state = make_initial_state(
        entity_name=entity_name,
        entity_type=resolved_type,
        mode="audit",
        lincs_row=lincs_row,
        use_mcp=use_mcp,
        refresh=refresh,
        max_pubmed=max_pubmed,
        max_trials=max_trials,
        max_targets_to_audit=max_targets_to_audit,
    )
    return build_evidence_collection_graph().invoke(init_state)


def run_audit_graph(
    entity_name: str,
    entity_type: Literal["auto", "drug", "target"] = "auto",
    *,
    mode: Literal["audit", "discovery"] = "audit",
    lincs_row: dict[str, Any] | None = None,
    use_mcp: bool = False,
    llm_client: LLMClient | None = None,
    enable_guardrail: bool = True,
    max_verification_retries: int = 2,
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
) -> AuditState:
    """一键运行 4 步确定性 LangGraph 安全审计状态机（默认含程序级引用硬核验）并返回完整终态 AuditState。"""
    resolved_type: Literal["drug", "target"] = (
        infer_entity_type(entity_name, refresh=refresh)
        if entity_type == "auto"
        else entity_type
    )
    init_state = make_initial_state(
        entity_name=entity_name,
        entity_type=resolved_type,
        mode=mode,
        lincs_row=lincs_row,
        use_mcp=use_mcp,
        refresh=refresh,
        max_pubmed=max_pubmed,
        max_trials=max_trials,
        max_targets_to_audit=max_targets_to_audit,
    )
    graph = build_audit_graph(
        llm_client=llm_client,
        enable_guardrail=enable_guardrail,
        max_verification_retries=max_verification_retries,
    )
    return graph.invoke(init_state)
