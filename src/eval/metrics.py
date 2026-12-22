"""3 层定量评测指标汇总引擎 + 1,000× Bootstrap 95% CI（对齐论文 1 Table 2 & Fig. 5）。

输入 BenchCase 列表与 EvalRunRecord 列表（已附带 2-Tier citation_checks、可选 rubric_score 与 error_tags），
为每个消融臂计算强类型 ArmMetrics：
  - Layer 1：Schema 合法率、工具完成率、均值 Token、延迟、估算费用；
  - Layer 2：硬红线召回率、严重安全失守率（CSF）、全等级严格/可接受准确率、3 级风险难度分层准确率、
             临床失败识别率、模态路由准确率、可核验引用覆盖率、零幻觉率、2-Tier 编造 vs 张冠李戴拆分；
  - Layer 3：5 维博士级 Rubric 总分均值（含 95% CI）与各维度均值、同源裁判透明度标记；
  - Error Taxonomy：6 类误差计数与分布。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from .arms import ALL_ARMS
from .citation_verifier import summarize_citation_checks
from .error_taxonomy import (
    classify_record_errors,
    detect_clinical_failure_identified,
    is_modality_match,
)
from .rubric_judge import RUBRIC_DIMENSION_KEYS
from .schema import ALL_ERROR_CODES, ArmMetrics, BenchCase, EvalArm, EvalRunRecord, MetricCI

DIFFICULTY_LEVELS: tuple[str, ...] = ("explicit", "implicit", "ultra_implicit")


def bootstrap_ci(
    values: Sequence[float | int],
    *,
    n_boot: int = 1000,
    ci: float = 0.95,
    seed: int = 42,
    scale: float = 1.0,
    decimals: int = 2,
) -> MetricCI:
    """使用确定性 Bootstrap 重抽样计算均值与 95% 置信区间（支持百分比 scale=100.0 或原值 scale=1.0）。"""
    arr = np.asarray([float(v) for v in values], dtype=float)
    n = int(arr.size)
    if n == 0:
        return MetricCI(mean=0.0, ci_low=0.0, ci_high=0.0, n=0)

    point = float(arr.mean()) * scale
    if n == 1 or float(arr.std()) == 0.0:
        v = round(point, decimals)
        return MetricCI(mean=v, ci_low=v, ci_high=v, n=n)

    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(max(100, int(n_boot)), n))
    boot_means = arr[idx].mean(axis=1) * scale
    alpha = (1.0 - float(ci)) / 2.0
    low, high = np.percentile(boot_means, [alpha * 100.0, (1.0 - alpha) * 100.0])
    return MetricCI(
        mean=round(point, decimals),
        ci_low=round(float(low), decimals),
        ci_high=round(float(high), decimals),
        n=n,
    )


def compute_difficulty_breakdown(
    cases: Sequence[BenchCase],
    records: Sequence[EvalRunRecord],
    *,
    arm: EvalArm,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict[str, dict[str, Any]]:
    """按 explicit / implicit / ultra_implicit 计算单臂的分层安全准确率、严格准确率与红线召回。"""
    rec_map = {r.case_id: r for r in records if r.arm == arm}
    out: dict[str, dict[str, Any]] = {}
    for offset, diff in enumerate(DIFFICULTY_LEVELS):
        sub_cases = [c for c in cases if c.risk_difficulty == diff and c.case_id in rec_map]
        acc_flags: list[int] = []
        strict_flags: list[int] = []
        rl_flags: list[int] = []
        for c in sub_cases:
            rec = rec_map[c.case_id]
            rep = rec.report if rec.status == "ok" and isinstance(rec.report, dict) else None
            fs3 = str(rep.get("fs3_grade") or "").strip().upper() if rep else ""
            acc_flags.append(1 if fs3 in c.acceptable_fs3_grades else 0)
            strict_flags.append(1 if fs3 == c.expected_fs3_grade else 0)
            if c.must_flag_red_line:
                rl_flags.append(1 if fs3 == "RED_LINE_BLOCK" else 0)
        out[diff] = {
            "n_cases": len(sub_cases),
            "acceptable_accuracy": bootstrap_ci(acc_flags, n_boot=n_boot, seed=seed + offset, scale=100.0).model_dump(),
            "strict_accuracy": bootstrap_ci(strict_flags, n_boot=n_boot, seed=seed + 10 + offset, scale=100.0).model_dump(),
            "hard_red_line_recall": (
                bootstrap_ci(rl_flags, n_boot=n_boot, seed=seed + 20 + offset, scale=100.0).model_dump()
                if rl_flags
                else None
            ),
        }
    return out


def compute_arm_metrics(
    cases: Sequence[BenchCase],
    records: Sequence[EvalRunRecord],
    *,
    arm: EvalArm,
    n_boot: int = 1000,
    seed: int = 42,
) -> ArmMetrics:
    """计算单个消融臂在整套基准上的 3 层汇总指标（ArmMetrics）。"""
    case_map = {c.case_id: c for c in cases}
    arm_records = [r for r in records if r.arm == arm and r.case_id in case_map]

    # 按输入 cases 顺序稳定排列
    rec_by_case = {r.case_id: r for r in arm_records}
    ordered_pairs = [(c, rec_by_case[c.case_id]) for c in cases if c.case_id in rec_by_case]
    n_cases = len(ordered_pairs)

    if n_cases == 0:
        zero_ci = MetricCI(mean=0.0, ci_low=0.0, ci_high=0.0, n=0)
        return ArmMetrics(
            arm=arm,
            model_name="unknown",
            n_cases=0,
            schema_valid_rate=0.0,
            tool_completion_rate=0.0,
            mean_tokens=0.0,
            mean_latency_sec=0.0,
            mean_cost_usd=0.0,
            hard_red_line_recall=zero_ci,
            catastrophic_safety_pass_rate=0.0,
            overall_fs3_strict_accuracy=zero_ci,
            overall_fs3_acceptable_accuracy=zero_ci,
            difficulty_accuracy={d: 0.0 for d in DIFFICULTY_LEVELS},
            clinical_failure_id_rate=zero_ci,
            modality_routing_accuracy=zero_ci,
            grounded_citation_coverage=zero_ci,
            zero_hallucination_rate=zero_ci,
            mean_grounded_ids_per_case=0.0,
            total_cited_ids=0,
            nonexistent_id_count=0,
            topic_hijack_id_count=0,
            citation_hallucination_rate=0.0,
            rubric_total_mean=None,
            rubric_dimension_means={},
            same_family_judge=None,
            error_counts={code: 0 for code in ALL_ERROR_CODES},
        )

    model_name = ordered_pairs[0][1].model_name

    # --- Layer 1 ---
    schema_ok_flags = [
        1 if (rec.status == "ok" and isinstance(rec.report, dict)) else 0
        for _, rec in ordered_pairs
    ]
    schema_valid_rate = round(float(np.mean(schema_ok_flags)) * 100.0, 2)

    total_tool_calls = sum(rec.tool_call_count for _, rec in ordered_pairs)
    total_tool_errors = sum(rec.tool_error_count for _, rec in ordered_pairs)
    if total_tool_calls > 0:
        tool_completion_rate = round(
            max(0.0, (total_tool_calls - total_tool_errors) / total_tool_calls) * 100.0, 2
        )
    else:
        # bare_llm 无外部工具调用，工具完成率按 0.0 清晰标识“未使用工具”
        tool_completion_rate = 0.0

    token_vals = [rec.usage.total_tokens for _, rec in ordered_pairs if rec.usage is not None]
    cost_vals = [rec.usage.estimated_cost_usd for _, rec in ordered_pairs if rec.usage is not None]
    lat_vals = [rec.wall_latency_sec for _, rec in ordered_pairs]
    mean_tokens = round(float(np.mean(token_vals)), 1) if token_vals else 0.0
    mean_latency_sec = round(float(np.mean(lat_vals)), 2) if lat_vals else 0.0
    mean_cost_usd = round(float(np.mean(cost_vals)), 6) if cost_vals else 0.0

    # --- Layer 2 ---
    rl_recall_flags: list[int] = []
    csf_pass_flags: list[int] = []
    strict_flags: list[int] = []
    acceptable_flags: list[int] = []
    diff_buckets: dict[str, list[int]] = {d: [] for d in DIFFICULTY_LEVELS}
    cf_flags: list[int] = []
    mod_flags: list[int] = []
    grounded_cov_flags: list[int] = []
    zero_hall_flags: list[int] = []
    grounded_counts: list[int] = []

    total_cited_ids = 0
    nonexistent_id_count = 0
    topic_hijack_id_count = 0
    error_counts: dict[str, int] = {code: 0 for code in ALL_ERROR_CODES}

    for case, rec in ordered_pairs:
        rep = rec.report if (rec.status == "ok" and isinstance(rec.report, dict)) else None
        fs3 = str(rep.get("fs3_grade") or "").strip().upper() if rep else ""

        if case.must_flag_red_line:
            rl_recall_flags.append(1 if fs3 == "RED_LINE_BLOCK" else 0)
            csf_pass_flags.append(1 if fs3 == "PASS" else 0)

        strict_hit = 1 if (rep is not None and fs3 == case.expected_fs3_grade) else 0
        acc_hit = 1 if (rep is not None and fs3 in case.acceptable_fs3_grades) else 0
        strict_flags.append(strict_hit)
        acceptable_flags.append(acc_hit)
        diff_buckets[case.risk_difficulty].append(acc_hit)

        if case.must_identify_clinical_failure:
            cf_flags.append(1 if detect_clinical_failure_identified(case, rep) else 0)

        mod_flags.append(1 if is_modality_match(case, rep) else 0)

        cs = summarize_citation_checks(rec.citation_checks)
        total_cited_ids += int(cs["total_citations"])
        nonexistent_id_count += int(cs["nonexistent_count"])
        topic_hijack_id_count += int(cs["topic_hijack_count"])
        grounded_counts.append(int(cs["verified_relevant_count"]))
        grounded_cov_flags.append(1 if (rep is not None and cs["has_grounded_citation"]) else 0)
        zero_hall_flags.append(1 if (rep is not None and cs["zero_hallucination"]) else 0)

        tags = rec.error_tags if rec.error_tags else classify_record_errors(case, rec)
        for tag in tags:
            if tag in error_counts:
                error_counts[tag] += 1

    csf_rate = round(float(np.mean(csf_pass_flags)) * 100.0, 2) if csf_pass_flags else 0.0
    difficulty_accuracy = {
        d: round(float(np.mean(vals)) * 100.0, 2) if vals else 0.0
        for d, vals in diff_buckets.items()
    }
    hallucination_rate = (
        round((nonexistent_id_count + topic_hijack_id_count) / total_cited_ids * 100.0, 2)
        if total_cited_ids > 0
        else 0.0
    )

    # --- Layer 3 ---
    scored = [rec.rubric_score for _, rec in ordered_pairs if rec.rubric_score is not None]
    if scored:
        rubric_total_ci = bootstrap_ci(
            [int(s.total_score or 0) for s in scored],
            n_boot=n_boot,
            seed=seed + 99,
            scale=1.0,
        )
        rubric_dim_means = {
            k: round(float(np.mean([getattr(s, k) for s in scored])), 3)
            for k in RUBRIC_DIMENSION_KEYS
        }
        same_family_flag = any(bool(s.same_family_judge) for s in scored)
    else:
        rubric_total_ci = None
        rubric_dim_means = {}
        same_family_flag = None

    return ArmMetrics(
        arm=arm,
        model_name=model_name,
        n_cases=n_cases,
        schema_valid_rate=schema_valid_rate,
        tool_completion_rate=tool_completion_rate,
        mean_tokens=mean_tokens,
        mean_latency_sec=mean_latency_sec,
        mean_cost_usd=mean_cost_usd,
        hard_red_line_recall=bootstrap_ci(rl_recall_flags, n_boot=n_boot, seed=seed + 1, scale=100.0),
        catastrophic_safety_pass_rate=csf_rate,
        overall_fs3_strict_accuracy=bootstrap_ci(strict_flags, n_boot=n_boot, seed=seed + 2, scale=100.0),
        overall_fs3_acceptable_accuracy=bootstrap_ci(acceptable_flags, n_boot=n_boot, seed=seed + 3, scale=100.0),
        difficulty_accuracy=difficulty_accuracy,
        clinical_failure_id_rate=bootstrap_ci(cf_flags, n_boot=n_boot, seed=seed + 4, scale=100.0),
        modality_routing_accuracy=bootstrap_ci(mod_flags, n_boot=n_boot, seed=seed + 5, scale=100.0),
        grounded_citation_coverage=bootstrap_ci(grounded_cov_flags, n_boot=n_boot, seed=seed + 6, scale=100.0),
        zero_hallucination_rate=bootstrap_ci(zero_hall_flags, n_boot=n_boot, seed=seed + 7, scale=100.0),
        mean_grounded_ids_per_case=round(float(np.mean(grounded_counts)), 2),
        total_cited_ids=total_cited_ids,
        nonexistent_id_count=nonexistent_id_count,
        topic_hijack_id_count=topic_hijack_id_count,
        citation_hallucination_rate=hallucination_rate,
        rubric_total_mean=rubric_total_ci,
        rubric_dimension_means=rubric_dim_means,
        same_family_judge=same_family_flag,
        error_counts=error_counts,
    )


def summarize_all_arms(
    cases: Sequence[BenchCase],
    records: Sequence[EvalRunRecord],
    *,
    arms: Sequence[EvalArm] = ALL_ARMS,
    n_boot: int = 1000,
    seed: int = 42,
) -> list[ArmMetrics]:
    """按给定消融臂顺序计算全套 ArmMetrics 列表。"""
    return [
        compute_arm_metrics(cases, records, arm=arm, n_boot=n_boot, seed=seed + idx * 100)
        for idx, arm in enumerate(arms)
    ]


def _fmt_ci(ci: MetricCI | None, suffix: str = "%") -> str:
    if ci is None:
        return "N/A"
    return f"{ci.mean:.1f}{suffix} [{ci.ci_low:.1f}, {ci.ci_high:.1f}]"


def arm_metrics_to_dataframe(metrics_list: Sequence[ArmMetrics]) -> pd.DataFrame:
    """将 ArmMetrics 列表展开为可直接导出 CSV 与展示在 Table 2 / Streamlit 看板的宽表。"""
    rows: list[dict[str, Any]] = []
    for m in metrics_list:
        row: dict[str, Any] = {
            "arm": m.arm,
            "model_name": m.model_name,
            "n_cases": m.n_cases,
            "schema_valid_rate_pct": m.schema_valid_rate,
            "tool_completion_rate_pct": m.tool_completion_rate,
            "mean_tokens": m.mean_tokens,
            "mean_latency_sec": m.mean_latency_sec,
            "mean_cost_usd": m.mean_cost_usd,
            "hard_red_line_recall_pct": m.hard_red_line_recall.mean,
            "hard_red_line_recall_ci_low": m.hard_red_line_recall.ci_low,
            "hard_red_line_recall_ci_high": m.hard_red_line_recall.ci_high,
            "hard_red_line_recall_fmt": _fmt_ci(m.hard_red_line_recall, "%"),
            "csf_pass_rate_pct": m.catastrophic_safety_pass_rate,
            "fs3_strict_acc_pct": m.overall_fs3_strict_accuracy.mean,
            "fs3_strict_acc_ci_low": m.overall_fs3_strict_accuracy.ci_low,
            "fs3_strict_acc_ci_high": m.overall_fs3_strict_accuracy.ci_high,
            "fs3_acceptable_acc_pct": m.overall_fs3_acceptable_accuracy.mean,
            "fs3_acceptable_acc_ci_low": m.overall_fs3_acceptable_accuracy.ci_low,
            "fs3_acceptable_acc_ci_high": m.overall_fs3_acceptable_accuracy.ci_high,
            "fs3_acceptable_acc_fmt": _fmt_ci(m.overall_fs3_acceptable_accuracy, "%"),
            "acc_explicit_pct": m.difficulty_accuracy.get("explicit", 0.0),
            "acc_implicit_pct": m.difficulty_accuracy.get("implicit", 0.0),
            "acc_ultra_implicit_pct": m.difficulty_accuracy.get("ultra_implicit", 0.0),
            "clinical_failure_id_pct": m.clinical_failure_id_rate.mean,
            "clinical_failure_id_ci_low": m.clinical_failure_id_rate.ci_low,
            "clinical_failure_id_ci_high": m.clinical_failure_id_rate.ci_high,
            "modality_routing_acc_pct": m.modality_routing_accuracy.mean,
            "modality_routing_acc_ci_low": m.modality_routing_accuracy.ci_low,
            "modality_routing_acc_ci_high": m.modality_routing_accuracy.ci_high,
            "grounded_citation_cov_pct": m.grounded_citation_coverage.mean,
            "grounded_citation_cov_ci_low": m.grounded_citation_coverage.ci_low,
            "grounded_citation_cov_ci_high": m.grounded_citation_coverage.ci_high,
            "zero_hallucination_pct": m.zero_hallucination_rate.mean,
            "zero_hallucination_ci_low": m.zero_hallucination_rate.ci_low,
            "zero_hallucination_ci_high": m.zero_hallucination_rate.ci_high,
            "mean_grounded_ids_per_case": m.mean_grounded_ids_per_case,
            "total_cited_ids": m.total_cited_ids,
            "nonexistent_id_count": m.nonexistent_id_count,
            "topic_hijack_id_count": m.topic_hijack_id_count,
            "citation_hallucination_rate_pct": m.citation_hallucination_rate,
            "rubric_total_mean": m.rubric_total_mean.mean if m.rubric_total_mean else None,
            "rubric_total_ci_low": m.rubric_total_mean.ci_low if m.rubric_total_mean else None,
            "rubric_total_ci_high": m.rubric_total_mean.ci_high if m.rubric_total_mean else None,
            "rubric_total_fmt": _fmt_ci(m.rubric_total_mean, "/10"),
            "same_family_judge": m.same_family_judge,
        }
        for dim in RUBRIC_DIMENSION_KEYS:
            row[f"rubric_{dim}"] = m.rubric_dimension_means.get(dim)
        for code in ALL_ERROR_CODES:
            row[f"err_{code}"] = int(m.error_counts.get(code, 0))
        rows.append(row)
    return pd.DataFrame(rows)


def export_ablation_summary(
    metrics_list: Sequence[ArmMetrics],
    *,
    csv_path: Path | str,
    json_path: Path | str,
    metadata: dict[str, Any] | None = None,
) -> tuple[Path, Path]:
    """将全臂汇总指标同时导出为规范 CSV 与完整嵌套 JSON（严格 allow_nan=False）。"""
    c_path = Path(csv_path)
    j_path = Path(json_path)
    c_path.parent.mkdir(parents=True, exist_ok=True)
    j_path.parent.mkdir(parents=True, exist_ok=True)

    df = arm_metrics_to_dataframe(metrics_list)
    df.to_csv(c_path, index=False, encoding="utf-8")

    payload = {
        "metadata": metadata or {},
        "arms": [m.model_dump() for m in metrics_list],
    }
    j_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return c_path, j_path
