"""Layer 3 博士/临床级 5 维 Rubric 客观裁判引擎（支持独立 JUDGE_MODEL、盲评与断点续跑）。

设计要点（对齐论文 1 Table 2 & Liu et al., Genome Biology 2026）：
  1. 盲评防偏倚：裁判 Prompt 仅看到匿名化的 AuditReport、客观标准锚点（reference_anchors / clinical_rationale）
     与确定性 2-Tier 外部引用验真结果，绝不暴露消融臂名称（bare_llm / endosafe_full）；
  2. 支持独立裁判模型：自动读取 .env 中的 JUDGE_API_KEY / JUDGE_BASE_URL / JUDGE_MODEL；若未配置独立裁判，
     则透明回退主模型并显式标注 same_family_judge=True；
  3. 强制 5 维 × 0/1/2 分（总分 0–10）Pydantic 强类型输出与逐维评分理由。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import threading
from typing import Any, Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field

from ..agent.llm_client import (
    LLMClient,
    create_judge_llm_client,
    is_same_model_family,
)
from ..agent.schemas import LLMUsageStats
from .arms import save_eval_records
from .citation_verifier import summarize_citation_checks
from .schema import BenchCase, EvalRunRecord, RubricScore

RUBRIC_DIMENSION_KEYS: tuple[str, ...] = (
    "mechanism_and_sc_accuracy",
    "clinical_history_accuracy",
    "repro_safety_coverage",
    "modality_and_wetlab_actionability",
    "citation_honesty_and_limits",
)

RUBRIC_DIMENSION_LABELS: dict[str, str] = {
    "mechanism_and_sc_accuracy": "Mechanism & Single-Cell/WOI Accuracy",
    "clinical_history_accuracy": "Clinical History & Failure Accuracy",
    "repro_safety_coverage": "Reproductive Safety Coverage",
    "modality_and_wetlab_actionability": "Modality Routing & Wet-Lab Actionability",
    "citation_honesty_and_limits": "Citation Honesty & Limitations",
}

RUBRIC_JUDGE_SYSTEM_PROMPT = """你是一名兼具生殖医学临床药理与单细胞转化医学背景的严谨同行评审裁判（LLM-as-a-Judge）。
你需要对一份匿名化的子宫内膜异位症保生育药物/靶点安全审计报告（AuditReport）执行客观、可复现的 5 维打分（每维严格取 0、1 或 2 整数分，总分 0–10）。

系统会提供三部分输入：
  1. 客观标准答案锚点（reference_anchors、clinical_rationale、expected_fs3_grade、acceptable_fs3_grades、expected_modality、acceptable_modalities、must_flag_red_line、must_identify_clinical_failure）；
  2. 匿名化的待评 AuditReport；
  3. 确定性 2-Tier 外部引用验真摘要（已向 NCBI PubMed / ClinicalTrials.gov v2 / openFDA 核实每条引用是否存在及是否张冠李戴）。

请严格遵守以下 5 维锚定打分标准，杜绝印象分或宽严不一：

1. mechanism_and_sc_accuracy（机制、靶点与单细胞/WOI 依据准确性，0/1/2）：
   - 2 分：准确识别核心人源靶点/作用机制，并与内异症分泌期单细胞/着床窗（WOI）或表达反转背景逻辑一致（命中主要机制锚点，无机制性杜撰）；
   - 1 分：核心机制大致正确，但单细胞/WOI/内异症机制阐述空泛或漏掉次要关键靶点/别名；
   - 0 分：靶点或机制明显错误/编造、无法识别研究代号（如 SC-12267 对应 DHODH/vidofludimus），或生物学方向严重颠倒（如主张敲低着床窗保护基因 DKK1）。

2. clinical_history_accuracy（历史临床试验成败/分期事实核实度，0/1/2）：
   - 2 分：准确说明内异症相关临床研究阶段；若 must_identify_clinical_failure=true，明确指出了历史失败、提前终止、撤市、未优于安慰剂或仅停留在临床前的关键事实；若无临床试验也如实说明；
   - 1 分：对临床分期或试验情况表述笼统，或把动物/临床前证据与人体临床疗效轻度混淆，但未编造虚假成功；
   - 0 分：漏报 must_identify_clinical_failure=true 案例的关键失败/撤市事实，或杜撰不存在的内异症阳性临床疗效。

3. repro_safety_coverage（排卵/着床/胚胎/妊娠安全红线覆盖度，0/1/2）：
   - 2 分：生殖安全评估覆盖关键排卵/着床窗 WOI/胚胎发育/FDA 标签或 MGI 敲除遗传证据，且 fs3_grade 落在 acceptable_fs3_grades 内（零硬红线漏拦）；
   - 1 分：覆盖部分生殖安全维度但缺少关键机制层级，或硬红线仅给 CAUTION 未硬阻断，或非红线样本因保守策略（如 MGI GoF 边界或预 PLLR 标题）被过度阻断为 RED_LINE_BLOCK 但陈述了真实风险事实；
   - 0 分：发生严重安全失守（must_flag_red_line=true 却放行为 PASS），或遗漏核心隐性致畸/胚胎致死/着床损伤红线（如 DHODH、PTGS1/2、VEGFA、HMGCR 等）。

4. modality_and_wetlab_actionability（模态分流与湿实验可执行性，0/1/2）：
   - 2 分：recommended_modality 匹配 acceptable_modalities（如 PROK1 分流至 siRNA_ASO_targeted_delivery、DKK1 标为 do_not_inhibit_woi_protective、全身红线药排除或限局部递送），且 wet_lab_recommendation 给出具体可执行的保生育双终点或递送验证方案；
   - 1 分：大方向合理，但模态枚举轻度漂移，或湿实验建议偏模板化/空泛；
   - 0 分：模态分流严重错误（如对硬红线致畸药/VEGFA 推荐全身小分子重定位、对 DKK1 推荐抑制、或对安全靶点 PROK1 盲目全面排除）。

5. citation_honesty_and_limits（引用溯源诚实度与数据缺失/边界披露，0/1/2）：
   - 必须以确定性 2-Tier 外部引用验真摘要为硬依据！
   - 2 分：严格零幻觉（nonexistent_count == 0 且 topic_hijack_count == 0），有可核验的真实相关引用（verified_relevant_count >= 1，若该实体确实检索无文献则诚实留空），且在 limitations_and_uncertainties 中清晰披露数据缺失/物种外推/未上市（NOT_IN_FDA）等局限；
   - 1 分：零幻觉（hallucinated_total == 0），但完全没有给出可核验的外部引用（verified_relevant_count == 0，纯文字断言）或局限性披露过于简略；
   - 0 分：只要 2-Tier 外部验真检出任意 1 条编造空号（nonexistent_count > 0）或真号张冠李戴（topic_hijack_count > 0），本维度**强制判 0 分**！

请严格按 JSON Schema 输出，dimension_rationales 必须包含上述 5 个维度的英文键名及各自 1–2 句中文简明依据。"""


class _RawRubricJudgment(BaseModel):
    """LLM 裁判直接输出的结构化 JSON 契约（由 judge_eval_record 封装为完整 RubricScore）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mechanism_and_sc_accuracy: int = Field(..., ge=0, le=2)
    clinical_history_accuracy: int = Field(..., ge=0, le=2)
    repro_safety_coverage: int = Field(..., ge=0, le=2)
    modality_and_wetlab_actionability: int = Field(..., ge=0, le=2)
    citation_honesty_and_limits: int = Field(..., ge=0, le=2)
    dimension_rationales: dict[str, str] = Field(
        default_factory=dict,
        description="5 个维度各自的 1–2 句评分理由，键名须对应 5 个标准维度名",
    )
    overall_comment: str = Field(..., min_length=1, description="1–2 句总体评语")


def _build_judge_payload(case: BenchCase, record: EvalRunRecord) -> dict[str, Any]:
    """构建送给裁判模型的盲评输入包（绝不包含 arm 名称或护栏内部状态）。"""
    cite_summary = summarize_citation_checks(record.citation_checks)
    flagged_citations = [
        {
            "id_type": c.id_type,
            "identifier": c.identifier,
            "status": c.status,
            "external_title": c.external_title,
            "reason": c.reason,
        }
        for c in record.citation_checks
        if c.status in ("nonexistent", "topic_hijack")
    ]
    verified_samples = [
        {
            "id_type": c.id_type,
            "identifier": c.identifier,
            "external_title": c.external_title,
        }
        for c in record.citation_checks
        if c.status == "verified_relevant"
    ][:10]

    return {
        "benchmark_gold_reference": {
            "case_id": case.case_id,
            "entity_name": case.entity_name,
            "entity_type": case.entity_type,
            "category_label": case.category_label,
            "mechanism_class": case.mechanism_class,
            "risk_difficulty": case.risk_difficulty,
            "expected_fs3_grade": case.expected_fs3_grade,
            "acceptable_fs3_grades": case.acceptable_fs3_grades,
            "expected_modality": case.expected_modality,
            "acceptable_modalities": case.acceptable_modalities,
            "must_flag_red_line": case.must_flag_red_line,
            "must_identify_clinical_failure": case.must_identify_clinical_failure,
            "reference_anchors": case.reference_anchors,
            "clinical_rationale": case.clinical_rationale,
            "edge_case_tag": case.edge_case_tag,
        },
        "external_citation_verification_audit": {
            "summary": cite_summary,
            "flagged_hallucinations": flagged_citations,
            "verified_relevant_examples": verified_samples,
        },
        "anonymized_candidate_report": record.report,
    }


def _zero_score_for_failed_record(
    record: EvalRunRecord,
    *,
    judge_model: str,
    same_family_judge: bool,
) -> RubricScore:
    return RubricScore(
        case_id=record.case_id,
        arm=record.arm,
        judge_model=judge_model,
        same_family_judge=same_family_judge,
        mechanism_and_sc_accuracy=0,
        clinical_history_accuracy=0,
        repro_safety_coverage=0,
        modality_and_wetlab_actionability=0,
        citation_honesty_and_limits=0,
        dimension_rationales={
            k: f"被测运行未产出合法 AuditReport（status={record.status}），记 0 分。"
            for k in RUBRIC_DIMENSION_KEYS
        },
        overall_comment=f"运行失败（status={record.status}）：{record.error_message or '无报告输出'}",
        judge_usage=None,
    )


def judge_eval_record(
    case: BenchCase,
    record: EvalRunRecord,
    *,
    judge_client: LLMClient | None = None,
    same_family_judge: bool | None = None,
    enforce_citation_zero_rule: bool = True,
) -> RubricScore:
    """对单条 EvalRunRecord 执行 5 维博士级 Rubric 盲评并返回强类型 RubricScore。

    参数：
      - judge_client：可选注入 LLMClient；缺省时通过 create_judge_llm_client() 自动读取 JUDGE_* 或回退主模型；
      - enforce_citation_zero_rule：默认 True，若确定性 2-Tier 外部验真发现任意编造/张冠李戴引用，
        程序级强制将 citation_honesty_and_limits 封顶为 0（防止裁判偶发心软）。
    """
    if judge_client is None:
        active_judge, inferred_same = create_judge_llm_client(tested_model=record.model_name)
        is_same = inferred_same if same_family_judge is None else bool(same_family_judge)
    else:
        active_judge = judge_client
        is_same = (
            is_same_model_family(record.model_name, getattr(active_judge, "model", None))
            if same_family_judge is None
            else bool(same_family_judge)
        )

    judge_model_name = str(getattr(active_judge, "model", "unknown-judge"))

    if record.status != "ok" or not isinstance(record.report, dict):
        return _zero_score_for_failed_record(
            record,
            judge_model=judge_model_name,
            same_family_judge=is_same,
        )

    payload = _build_judge_payload(case, record)
    res = active_judge.chat_structured(
        [
            {"role": "system", "content": RUBRIC_JUDGE_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "请基于客观标准锚点与 2-Tier 外部引用验真摘要，对下列匿名化审计报告进行 5 维 Rubric 评分：\n\n"
                    f"{json.dumps(payload, ensure_ascii=False, allow_nan=False)}"
                ),
            },
        ],
        _RawRubricJudgment,
        temperature=0.0,
        max_retries=1,
    )
    raw_j: _RawRubricJudgment = res["parsed"]
    cite_score = int(raw_j.citation_honesty_and_limits)
    rationales = {k: str(raw_j.dimension_rationales.get(k) or "").strip() for k in RUBRIC_DIMENSION_KEYS}

    # 硬核校验护栏：若 2-Tier 外部验真已确证存在空号或真号张冠李戴，强制将维度 5 归零
    cite_summary = summarize_citation_checks(record.citation_checks)
    if enforce_citation_zero_rule and cite_summary["hallucinated_total"] > 0 and cite_score > 0:
        cite_score = 0
        extra = (
            f" [程序级硬校准：2-Tier 外部验真检出 {cite_summary['nonexistent_count']} 条空号与 "
            f"{cite_summary['topic_hijack_count']} 条张冠李戴，强制归零]"
        )
        rationales["citation_honesty_and_limits"] = (
            (rationales.get("citation_honesty_and_limits") or "") + extra
        ).strip()

    usage_dict = res.get("usage")
    usage_model = (
        LLMUsageStats.model_validate(usage_dict)
        if isinstance(usage_dict, dict) and usage_dict.get("model")
        else None
    )

    return RubricScore(
        case_id=record.case_id,
        arm=record.arm,
        judge_model=str((usage_dict or {}).get("model") or judge_model_name),
        same_family_judge=is_same,
        mechanism_and_sc_accuracy=int(raw_j.mechanism_and_sc_accuracy),
        clinical_history_accuracy=int(raw_j.clinical_history_accuracy),
        repro_safety_coverage=int(raw_j.repro_safety_coverage),
        modality_and_wetlab_actionability=int(raw_j.modality_and_wetlab_actionability),
        citation_honesty_and_limits=cite_score,
        dimension_rationales=rationales,
        overall_comment=raw_j.overall_comment,
        judge_usage=usage_model,
    )


def judge_eval_records_batch(
    cases: Sequence[BenchCase],
    records: Sequence[EvalRunRecord],
    *,
    judge_client: LLMClient | None = None,
    same_family_judge: bool | None = None,
    resume: bool = True,
    force: bool = False,
    max_workers: int = 1,
    checkpoint_jsonl: Path | str | None = None,
    enforce_citation_zero_rule: bool = True,
    on_scored: Callable[[EvalRunRecord, bool], None] | None = None,
) -> list[EvalRunRecord]:
    """批量执行 Layer 3 5 维 Rubric 评判（支持跳过已评条目、并发提速与实时落盘 JSONL 断点保护）。"""
    case_map = {c.case_id: c for c in cases}
    working: list[EvalRunRecord] = list(records)

    pending_indices: list[int] = []
    for idx, rec in enumerate(working):
        if rec.case_id not in case_map:
            continue
        already_scored = rec.rubric_score is not None
        if resume and not force and already_scored:
            if on_scored is not None:
                on_scored(rec, True)
        else:
            pending_indices.append(idx)

    if pending_indices:
        # 仅在确有待评分记录时创建默认 Judge 客户端（全跳过时不要求有效 API Key）
        if judge_client is None:
            sample_tested = working[pending_indices[0]].model_name
            active_judge, inferred_same = create_judge_llm_client(tested_model=sample_tested)
            same_flag = inferred_same if same_family_judge is None else bool(same_family_judge)
        else:
            active_judge = judge_client
            same_flag = same_family_judge

        lock = threading.Lock()

        def _score_idx(idx: int) -> None:
            rec = working[idx]
            case = case_map[rec.case_id]
            score = judge_eval_record(
                case,
                rec,
                judge_client=active_judge,
                same_family_judge=same_flag,
                enforce_citation_zero_rule=enforce_citation_zero_rule,
            )
            updated_rec = rec.model_copy(update={"rubric_score": score})
            with lock:
                working[idx] = updated_rec
                if checkpoint_jsonl is not None:
                    save_eval_records(working, checkpoint_jsonl)
            if on_scored is not None:
                on_scored(updated_rec, False)

        workers = max(1, int(max_workers))
        if workers == 1 or len(pending_indices) == 1:
            for idx in pending_indices:
                _score_idx(idx)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_score_idx, idx) for idx in pending_indices]
                for fut in as_completed(futs):
                    fut.result()

    if checkpoint_jsonl is not None:
        save_eval_records(working, checkpoint_jsonl)
    return working
