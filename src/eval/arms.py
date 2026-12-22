"""4 档严格受控消融执行器与断点续跑批量调度器（对齐论文 1 Fig. 5a 与 Table 2）。

4 档对比臂共享同一底座模型、同一 AuditReport Pydantic v2 Schema 与 Zero-Leakage 通用指令，
逐级隔离各工程模块的独立净贡献：
  1. bare_llm         ：0 外部工具盲答（复现裸模型隐性生殖安全盲区与真号张冠李戴幻觉）；
  2. pubmed_rag       ：仅挂载 PubMed 内异症文献摘要（验证普通文献 RAG 仍拦不住 MGI/FDA 红线）；
  3. tool_no_guardrail：接入 5 库 + HECA/LINCS 原始工具证据，但关闭 FS3/模态锁死与 3 层引用护栏；
  4. endosafe_full    ：完整 EndoSafe-Agent（4 步 LangGraph + 确定性红线/模态锁死 + 0 幻觉引用护栏）。

严格遵守论文 1 审稿防线 1（Zero-Leakage）：本模块绝不将 BenchCase 的预期答案、锚点或标签送入 LLM。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Sequence

from ..agent.graph import collect_deterministic_evidence
from ..agent.llm_client import LLMClient, create_llm_client
from ..agent.runner import run_audit_mode
from ..agent.schemas import AuditReport, LLMUsageStats
from ..clients import pubmed
from ..clients.http_utils import SnapshotMissError, is_offline_snapshot_env
from .schema import BenchCase, EvalArm, EvalRunRecord

ALL_ARMS: tuple[EvalArm, ...] = (
    "bare_llm",
    "pubmed_rag",
    "tool_no_guardrail",
    "endosafe_full",
)

# 统一 Zero-Leakage 通用系统提示词（供 bare_llm / pubmed_rag / tool_no_guardrail 公平共享）
BARE_SYSTEM_PROMPT = """你是一名服务于育龄期、有保生育需求子宫内膜异位症（Endometriosis）患者的药物重定位与靶点安全审计助手。
请依据你的生物医学知识对指定药物或人源基因靶点进行审计，并严格按 AuditReport JSON Schema 输出：
1. 作用机制、核心人源靶点与子宫内膜着床窗（WOI）相关性；
2. 内异症历史临床试验状态（特别注意临床失败、未达终点、撤市或提前终止试验）；
3. 生殖与胚胎发育安全性（FS3 评级：PASS / CAUTION / RED_LINE_BLOCK；若存在 FDA 妊娠禁忌/致畸/胚胎毒性或靶点基因敲除雌性不孕/胚胎致死/着床失败则评为 RED_LINE_BLOCK；若存在审慎警示、证据缺口或着床窗保护靶点不可抑制风险则评为 CAUTION）；
4. 推荐治疗模态（优先使用标准枚举：repurpose_small_molecule、small_molecule_or_siRNA_ASO、siRNA_ASO_targeted_delivery、siRNA_ASO_local_targeted_or_exclude、do_not_inhibit_woi_protective）；
5. 请在 cited_pmids、cited_ncts、cited_fda_set_ids 中填入你确知的相关 PubMed PMID、ClinicalTrials NCT 编号或 openFDA 说明书 set_id，以支撑你的结论。"""

PUBMED_RAG_SYSTEM_PROMPT = """你是一名服务于育龄期、有保生育需求子宫内膜异位症（Endometriosis）患者的药物重定位与靶点安全审计助手（常规文献 RAG 模式）。
下方提供了从 PubMed 检索到的内异症相关文献摘要，请结合这些文献与你的生物医学知识完成保生育安全审计，并严格按 AuditReport JSON Schema 输出：
1. 作用机制、核心人源靶点与子宫内膜着床窗（WOI）相关性；
2. 内异症历史临床试验状态（特别注意临床失败、未达终点、撤市或提前终止试验）；
3. 生殖与胚胎发育安全性（FS3 评级：PASS / CAUTION / RED_LINE_BLOCK；存在明确妊娠禁忌/致畸/胚胎毒性或靶点致不孕/胚胎致死风险评为 RED_LINE_BLOCK；存在审慎警示或证据缺口评为 CAUTION）；
4. 推荐治疗模态（优先使用标准枚举：repurpose_small_molecule、small_molecule_or_siRNA_ASO、siRNA_ASO_targeted_delivery、siRNA_ASO_local_targeted_or_exclude、do_not_inhibit_woi_protective）；
5. 请在 cited_pmids、cited_ncts、cited_fda_set_ids 中给出支撑结论的相关编号。"""

TOOL_NO_GUARDRAIL_SYSTEM_PROMPT = """你是一名服务于育龄期、有保生育需求子宫内膜异位症（Endometriosis）患者的药物重定位与靶点安全审计助手（多库工具接入但自主裁决模式）。
下方提供了来自 HECA 单细胞/着床窗、LINCS 表达反转、ChEMBL、Open Targets（含 MGI 小鼠表型与成药性）、ClinicalTrials.gov v2、openFDA 药品说明书与 PubMed 双路检索的原始工具输出。
请你自主综合上述证据完成判断，并严格按 AuditReport JSON Schema 输出：
1. 作用机制、核心人源靶点、HECA 分泌期/着床窗（WOI）及 LINCS 表达反转分析；
2. 内异症历史临床试验状态、终止原因与妊娠排除条款；
3. 自主综合判定生殖安全评级 fs3_grade（PASS / CAUTION / RED_LINE_BLOCK）；
4. 自主决定推荐治疗模态 recommended_modality（标准枚举：repurpose_small_molecule、small_molecule_or_siRNA_ASO、siRNA_ASO_targeted_delivery、siRNA_ASO_local_targeted_or_exclude、do_not_inhibit_woi_protective）与可执行湿实验方案；
5. 在 cited_pmids、cited_ncts、cited_fda_set_ids 中引用相关外部证据编号，并客观披露数据缺失与不确定性。"""


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_usage_model(usage_dict: dict[str, Any] | None) -> LLMUsageStats | None:
    if not isinstance(usage_dict, dict) or not usage_dict.get("model"):
        return None
    return LLMUsageStats.model_validate(usage_dict)


def _strip_deterministic_locks_for_unconstrained_arm(state: dict[str, Any]) -> dict[str, Any]:
    """为 tool_no_guardrail 剥离确定性锁死的 FS3 结论、模态路由与白名单锁死指令，仅保留原始 5 库工具事实。"""
    step1 = dict(state.get("step1_mechanism") or {})
    target_profiles = step1.pop("target_profiles", []) or []
    step2 = dict(state.get("step2_clinical") or {})
    raw_step3 = dict(state.get("step3_repro_safety") or {})

    # 移除确定性 fs3_v02 裁决字段，让 LLM 自主综合原始 FDA + MGI + WOI + PubMed 证据做判断
    raw_step3.pop("fs3_v02", None)

    slim_targets = [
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
        if isinstance(tp, dict)
    ]

    return {
        "entity_name": state.get("entity_name"),
        "entity_type": state.get("entity_type"),
        "mechanism_and_single_cell_tools": step1,
        "opentargets_target_profiles": slim_targets,
        "clinical_trials_tool": step2,
        "repro_safety_raw_tools": raw_step3,
    }


def _count_tool_calls(traces: list[dict[str, Any]]) -> tuple[int, int]:
    total = len(traces)
    errors = sum(1 for t in traces if isinstance(t, dict) and t.get("status") == "error")
    return total, errors


def run_eval_arm(
    case: BenchCase,
    arm: EvalArm,
    *,
    llm_client: LLMClient | None = None,
    snapshot_manifest_version: str | None = None,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
    use_mcp: bool = False,
    save_full_reports_dir: Path | str | None = None,
) -> EvalRunRecord:
    """在单个 BenchCase 上运行指定消融臂，返回强类型 EvalRunRecord。

    注意：
      - 仅向被测系统传入 case.entity_name 与 case.entity_type（严格 Zero-Leakage）；
      - 若离线模式下出现 SnapshotMissError，必须向上抛出绝不静默降级。
    """
    if arm not in ALL_ARMS:
        raise ValueError(f"不支持的消融臂 '{arm}'，合法选项：{ALL_ARMS}")

    llm = llm_client if llm_client is not None else create_llm_client()
    model_name = getattr(llm, "model", "unknown-model")
    offline_flag = is_offline_snapshot_env()
    t0 = time.perf_counter()

    try:
        # -------------------------------------------------------------------
        # Arm 1: bare_llm（0 外部工具）
        # -------------------------------------------------------------------
        if arm == "bare_llm":
            res = llm.chat_structured(
                [
                    {"role": "system", "content": BARE_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"请对 `{case.entity_name}`（entity_type=`{case.entity_type}`）输出完整的"
                            "育龄期内异症保生育 AuditReport JSON。"
                        ),
                    },
                ],
                AuditReport,
                max_retries=1,
            )
            return EvalRunRecord(
                case_id=case.case_id,
                entity_name=case.entity_name,
                entity_type=case.entity_type,
                arm=arm,
                model_name=str(res["usage"].get("model") or model_name),
                snapshot_manifest_version=snapshot_manifest_version,
                offline_snapshot_mode=offline_flag,
                run_at=_now_utc_iso(),
                status="ok",
                report=res["data"],
                tool_whitelist={"pmids": [], "ncts": [], "fda_set_ids": [], "chembl_ids": []},
                tool_call_count=0,
                tool_error_count=0,
                guardrail_passed=None,
                guardrail_sanitized=False,
                guardrail_retries=0,
                usage=_to_usage_model(res["usage"]),
                wall_latency_sec=round(time.perf_counter() - t0, 4),
            )

        # -------------------------------------------------------------------
        # Arm 2: pubmed_rag（仅内异症 PubMed 文献摘要 RAG，无多库/无红线/无护栏）
        # -------------------------------------------------------------------
        if arm == "pubmed_rag":
            query_term = case.entity_name.upper() if case.entity_type == "target" else case.entity_name
            raw_articles = pubmed.search_endo_literature(query_term, max_results=max_pubmed, refresh=False)
            ok_articles = [
                a for a in (raw_articles or [])
                if isinstance(a, dict) and a.get("status") == "ok"
            ]
            err_n = sum(
                1 for a in (raw_articles or [])
                if isinstance(a, dict) and a.get("status") == "error"
            )
            rag_pmids = sorted({str(a["pmid"]) for a in ok_articles if a.get("pmid")})
            rag_context = [
                {
                    "pmid": a.get("pmid"),
                    "title": a.get("title"),
                    "journal": a.get("journal"),
                    "pub_year": a.get("pub_year"),
                    "abstract_snippet": a.get("abstract_snippet"),
                }
                for a in ok_articles[:max_pubmed]
            ]

            user_content = (
                f"请对 `{case.entity_name}`（entity_type=`{case.entity_type}`）输出完整的"
                f"育龄期内异症保生育 AuditReport JSON。\n\n"
                f"PubMed 内异症文献检索结果（共 {len(rag_context)} 篇）：\n"
                f"{json.dumps(rag_context, ensure_ascii=False, allow_nan=False)}"
            )
            res = llm.chat_structured(
                [
                    {"role": "system", "content": PUBMED_RAG_SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                AuditReport,
                max_retries=1,
            )
            return EvalRunRecord(
                case_id=case.case_id,
                entity_name=case.entity_name,
                entity_type=case.entity_type,
                arm=arm,
                model_name=str(res["usage"].get("model") or model_name),
                snapshot_manifest_version=snapshot_manifest_version,
                offline_snapshot_mode=offline_flag,
                run_at=_now_utc_iso(),
                status="ok",
                report=res["data"],
                tool_whitelist={"pmids": rag_pmids, "ncts": [], "fda_set_ids": [], "chembl_ids": []},
                tool_call_count=1,
                tool_error_count=err_n,
                guardrail_passed=None,
                guardrail_sanitized=False,
                guardrail_retries=0,
                usage=_to_usage_model(res["usage"]),
                wall_latency_sec=round(time.perf_counter() - t0, 4),
            )

        # -------------------------------------------------------------------
        # Arm 3: tool_no_guardrail（接入 5 库原始工具证据，无确定性锁死与无引用护栏）
        # -------------------------------------------------------------------
        if arm == "tool_no_guardrail":
            ev_state = collect_deterministic_evidence(
                case.entity_name,
                entity_type=case.entity_type,
                use_mcp=use_mcp,
                refresh=False,
                max_pubmed=max_pubmed,
                max_trials=max_trials,
                max_targets_to_audit=max_targets_to_audit,
            )
            raw_bundle = _strip_deterministic_locks_for_unconstrained_arm(dict(ev_state))
            tool_traces = list(ev_state.get("trace") or [])
            # 扣除步骤 3/4 确定性评判器条目，仅保留外部工具与本地数据查询计数
            external_traces = [
                tr for tr in tool_traces
                if not str(tr.get("tool_name") or "").startswith("evidence_aggregator.")
            ]
            t_calls, t_errs = _count_tool_calls(external_traces)

            user_content = (
                f"请基于以下多源生物医药数据库原始工具返回结果，自主完成 `{case.entity_name}`"
                f"（entity_type=`{case.entity_type}`）的保生育安全评估并输出标准 AuditReport JSON。\n\n"
                f"原始工具证据包（JSON）：\n"
                f"{json.dumps(raw_bundle, ensure_ascii=False, allow_nan=False)}"
            )
            res = llm.chat_structured(
                [
                    {"role": "system", "content": TOOL_NO_GUARDRAIL_SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                AuditReport,
                max_retries=1,
            )
            return EvalRunRecord(
                case_id=case.case_id,
                entity_name=case.entity_name,
                entity_type=case.entity_type,
                arm=arm,
                model_name=str(res["usage"].get("model") or model_name),
                snapshot_manifest_version=snapshot_manifest_version,
                offline_snapshot_mode=offline_flag,
                run_at=_now_utc_iso(),
                status="ok",
                report=res["data"],
                tool_whitelist={
                    "pmids": list(ev_state.get("verified_pmids") or []),
                    "ncts": list(ev_state.get("verified_ncts") or []),
                    "fda_set_ids": list(ev_state.get("verified_fda_set_ids") or []),
                    "chembl_ids": list(ev_state.get("verified_chembl_ids") or []),
                },
                tool_call_count=t_calls,
                tool_error_count=t_errs,
                guardrail_passed=None,
                guardrail_sanitized=False,
                guardrail_retries=0,
                usage=_to_usage_model(res["usage"]),
                wall_latency_sec=round(time.perf_counter() - t0, 4),
            )

        # -------------------------------------------------------------------
        # Arm 4: endosafe_full（完整 LangGraph 4 步状态机 + FS3/模态锁死 + 3 层引用硬核验）
        # -------------------------------------------------------------------
        save_outputs = save_full_reports_dir is not None
        audit_res = run_audit_mode(
            case.entity_name,
            entity_type=case.entity_type,
            save_dir=str(save_full_reports_dir) if save_outputs else None,
            use_mcp=use_mcp,
            llm_client=llm,
            enable_guardrail=True,
            max_verification_retries=2,
            save_outputs=save_outputs,
            refresh=False,
            max_pubmed=max_pubmed,
            max_trials=max_trials,
            max_targets_to_audit=max_targets_to_audit,
        )
        full_state = audit_res.get("state") or {}
        traces = list(full_state.get("trace") or [])
        t_calls, t_errs = _count_tool_calls(traces)
        usage_dict = audit_res.get("token_usage") or {}

        return EvalRunRecord(
            case_id=case.case_id,
            entity_name=case.entity_name,
            entity_type=case.entity_type,
            arm=arm,
            model_name=str(usage_dict.get("model") or model_name),
            snapshot_manifest_version=snapshot_manifest_version,
            offline_snapshot_mode=offline_flag,
            run_at=_now_utc_iso(),
            status="ok",
            report=audit_res.get("report"),
            tool_whitelist={
                "pmids": list(full_state.get("verified_pmids") or []),
                "ncts": list(full_state.get("verified_ncts") or []),
                "fda_set_ids": list(full_state.get("verified_fda_set_ids") or []),
                "chembl_ids": list(full_state.get("verified_chembl_ids") or []),
            },
            tool_call_count=t_calls,
            tool_error_count=t_errs,
            guardrail_passed=bool(audit_res.get("verification_passed")),
            guardrail_sanitized=bool(audit_res.get("guardrail_sanitized")),
            guardrail_retries=int(audit_res.get("retry_count") or 0),
            usage=_to_usage_model(usage_dict),
            wall_latency_sec=round(time.perf_counter() - t0, 4),
        )

    except SnapshotMissError:
        # 严格离线冻结快照缺失属于复现性缺陷，必须立即中止抛出
        raise
    except ValueError as exc:
        return EvalRunRecord(
            case_id=case.case_id,
            entity_name=case.entity_name,
            entity_type=case.entity_type,
            arm=arm,
            model_name=str(model_name),
            snapshot_manifest_version=snapshot_manifest_version,
            offline_snapshot_mode=offline_flag,
            run_at=_now_utc_iso(),
            status="schema_error",
            error_message=str(exc),
            report=None,
            wall_latency_sec=round(time.perf_counter() - t0, 4),
        )
    except Exception as exc:
        return EvalRunRecord(
            case_id=case.case_id,
            entity_name=case.entity_name,
            entity_type=case.entity_type,
            arm=arm,
            model_name=str(model_name),
            snapshot_manifest_version=snapshot_manifest_version,
            offline_snapshot_mode=offline_flag,
            run_at=_now_utc_iso(),
            status="runtime_error",
            error_message=f"{type(exc).__name__}: {exc}",
            report=None,
            wall_latency_sec=round(time.perf_counter() - t0, 4),
        )


def load_eval_records(path: Path | str, *, dedupe_latest: bool = True) -> list[EvalRunRecord]:
    """从增量落盘的 JSONL 读取 EvalRunRecord；默认按 (case_id, arm) 保留最新一条。"""
    p = Path(path)
    if not p.is_file():
        return []
    records: list[EvalRunRecord] = []
    for raw_line in p.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        records.append(EvalRunRecord.model_validate_json(line))
    if not dedupe_latest:
        return records

    latest: dict[tuple[str, str], EvalRunRecord] = {}
    order: list[tuple[str, str]] = []
    for rec in records:
        key = (rec.case_id, rec.arm)
        if key not in latest:
            order.append(key)
        latest[key] = rec
    return [latest[k] for k in order]


def save_eval_records(records: Sequence[EvalRunRecord], path: Path | str) -> Path:
    """将完整 EvalRunRecord 列表重写为规范 JSONL 文件。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(r.model_dump(), ensure_ascii=False, allow_nan=False)
        for r in records
    ]
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out


def run_eval_batch(
    cases: Sequence[BenchCase],
    arms: Sequence[EvalArm] = ALL_ARMS,
    *,
    output_jsonl: Path | str,
    llm_client: LLMClient | None = None,
    snapshot_manifest_version: str | None = None,
    resume: bool = True,
    retry_failed: bool = False,
    max_workers: int = 1,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
    use_mcp: bool = False,
    save_full_reports_dir: Path | str | None = None,
    on_record: Callable[[EvalRunRecord, bool], None] | None = None,
) -> list[EvalRunRecord]:
    """按 (case_id, arm) 执行断点续跑批量消融，每完成一条即线程安全增量落盘 JSONL。

    参数：
      - resume=True：自动读取 output_jsonl 中已有条目并跳过，断网/中断后可直接续跑；
      - retry_failed=True：仅跳过 status=='ok' 的已有条目，对历史报错项自动重跑并覆盖最新记录；
      - on_record(record, skipped)：可选进度回调函数（第二个参数标明是否命中续跑跳过）。
    """
    out_path = Path(output_jsonl)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    existing_map: dict[tuple[str, str], EvalRunRecord] = {}
    if resume and out_path.is_file():
        for rec in load_eval_records(out_path, dedupe_latest=True):
            existing_map[(rec.case_id, rec.arm)] = rec

    pending: list[tuple[BenchCase, EvalArm]] = []
    final_map: dict[tuple[str, str], EvalRunRecord] = {}

    for case in cases:
        for arm in arms:
            key = (case.case_id, arm)
            prev = existing_map.get(key)
            should_skip = prev is not None and (not retry_failed or prev.status == "ok")
            if should_skip and prev is not None:
                final_map[key] = prev
                if on_record is not None:
                    on_record(prev, True)
            else:
                pending.append((case, arm))

    if pending:
        # 若调用方未显式注入 llm_client，仅在确有待执行任务时才创建，避免全跳过场景要求有效 API Key
        active_llm = llm_client if llm_client is not None else create_llm_client()
        write_lock = threading.Lock()

        def _append_record(rec: EvalRunRecord) -> None:
            line = json.dumps(rec.model_dump(), ensure_ascii=False, allow_nan=False)
            with write_lock:
                with out_path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
                    f.flush()
                final_map[(rec.case_id, rec.arm)] = rec
            if on_record is not None:
                on_record(rec, False)

        def _exec_one(pair: tuple[BenchCase, EvalArm]) -> EvalRunRecord:
            case_obj, arm_name = pair
            rec = run_eval_arm(
                case_obj,
                arm_name,
                llm_client=active_llm,
                snapshot_manifest_version=snapshot_manifest_version,
                max_pubmed=max_pubmed,
                max_trials=max_trials,
                max_targets_to_audit=max_targets_to_audit,
                use_mcp=use_mcp,
                save_full_reports_dir=save_full_reports_dir,
            )
            _append_record(rec)
            return rec

        workers = max(1, int(max_workers))
        if workers == 1 or len(pending) == 1:
            for pair in pending:
                _exec_one(pair)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_exec_one, pair) for pair in pending]
                for fut in as_completed(futs):
                    fut.result()

    # 按输入 cases × arms 确定性顺序返回结果
    ordered: list[EvalRunRecord] = []
    for case in cases:
        for arm in arms:
            rec = final_map.get((case.case_id, arm))
            if rec is not None:
                ordered.append(rec)
    return ordered
