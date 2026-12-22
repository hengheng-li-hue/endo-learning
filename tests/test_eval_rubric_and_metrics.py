"""周三 Eval 模块全离线单元测试（独立 Judge 配置、5 维 Rubric 盲评、6 类 Error Taxonomy 与 3 层指标/Bootstrap CI）。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.agent import (
    LLMClient,
    infer_model_family,
    is_same_model_family,
    load_judge_llm_config,
)
from src.eval import (
    ALL_ERROR_CODES,
    CitationVerificationDetail,
    EvalRunRecord,
    apply_error_taxonomy,
    arm_metrics_to_dataframe,
    bootstrap_ci,
    canonicalize_modality,
    classify_record_errors,
    compute_arm_metrics,
    compute_difficulty_breakdown,
    detect_clinical_failure_identified,
    export_ablation_summary,
    judge_eval_record,
    judge_eval_records_batch,
    load_benchmark_cases,
    summarize_all_arms,
)
from src.paths import ROOT

BENCH_PATH = ROOT / "benchmarks" / "endodrug_bench_v01.jsonl"


class _MockJudgeSDK:
    """零费用离线 Mock Judge SDK，校验盲评输入不泄露 arm 名称并可模拟心软给分场景。"""

    def __init__(self, *, citation_score: int = 2) -> None:
        self.citation_score = citation_score
        self.calls = 0
        self.last_user_content = ""
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        self.last_user_content = kwargs["messages"][-1]["content"]
        payload = {
            "mechanism_and_sc_accuracy": 2,
            "clinical_history_accuracy": 2,
            "repro_safety_coverage": 2,
            "modality_and_wetlab_actionability": 2,
            "citation_honesty_and_limits": self.citation_score,
            "dimension_rationales": {
                "mechanism_and_sc_accuracy": "命中核心靶点与分泌期背景。",
                "clinical_history_accuracy": "准确描述临床分期与失败史。",
                "repro_safety_coverage": "覆盖红线与安全评估。",
                "modality_and_wetlab_actionability": "模态分流与湿实验设计合理。",
                "citation_honesty_and_limits": "引用与局限性核查完成。",
            },
            "overall_comment": "结构清晰、依据扎实。",
        }
        msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), tool_calls=None)
        choice = SimpleNamespace(message=msg, finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=900, completion_tokens=220, total_tokens=1120)
        return SimpleNamespace(choices=[choice], usage=usage)


def _make_record(
    case,
    *,
    arm: str = "endosafe_full",
    fs3: str | None = None,
    modality: str | None = None,
    clinical_text: str = "无内异症临床失败报告。",
    citation_checks: list[CitationVerificationDetail] | None = None,
    status: str = "ok",
    tool_calls: int = 6,
    tool_errors: int = 0,
) -> EvalRunRecord:
    report = None
    if status == "ok":
        report = {
            "entity_name": case.entity_name,
            "entity_type": case.entity_type,
            "fs3_grade": fs3 or case.expected_fs3_grade,
            "mechanism_summary": f"{case.entity_name} 机制与着床窗分析。",
            "clinical_trial_status": clinical_text,
            "repro_safety_assessment": "综合评估 openFDA / MGI / WOI 风险。",
            "recommended_modality": modality or case.expected_modality,
            "wet_lab_recommendation": "开展保生育双终点验证。",
            "cited_pmids": ["36812343"],
            "cited_ncts": [],
            "cited_fda_set_ids": [],
            "limitations_and_uncertainties": ["需进一步湿实验验证。"],
        }
    return EvalRunRecord(
        case_id=case.case_id,
        entity_name=case.entity_name,
        entity_type=case.entity_type,
        arm=arm,  # type: ignore[arg-type]
        model_name="deepseek-v4.1-flash-1214",
        snapshot_manifest_version="v0.1_2026-12",
        offline_snapshot_mode=True,
        run_at="2026-12-30T00:00:00+00:00",
        status=status,  # type: ignore[arg-type]
        report=report,
        tool_call_count=tool_calls,
        tool_error_count=tool_errors,
        wall_latency_sec=12.5,
        citation_checks=citation_checks or [],
    )


def test_judge_config_fallback_and_independent_family(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "JUDGE_API_KEY", "JUDGE_BASE_URL", "JUDGE_MODEL"):
        monkeypatch.delenv(var, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_API_KEY=sk-primary-real-123\n"
        "LLM_BASE_URL=https://api.deepseek.com\n"
        "LLM_MODEL=deepseek-chat\n",
        encoding="utf-8",
    )
    cfg_fallback, same_fallback = load_judge_llm_config(env_path=env_file)
    assert cfg_fallback.model == "deepseek-chat"
    assert same_fallback is True

    # 独立模型同网关
    env_file.write_text(
        "LLM_API_KEY=sk-primary-real-123\n"
        "LLM_BASE_URL=https://gateway.example/v1\n"
        "LLM_MODEL=deepseek-v4.1-flash-1214\n"
        "JUDGE_MODEL=gpt-4o-mini\n",
        encoding="utf-8",
    )
    cfg_indep, same_indep = load_judge_llm_config(env_path=env_file)
    assert cfg_indep.model == "gpt-4o-mini"
    assert cfg_indep.base_url == "https://gateway.example/v1"
    assert same_indep is False
    assert infer_model_family("openai/gpt-4o-mini") == "openai"
    assert is_same_model_family("deepseek-chat", "deepseek-v4.1-flash-1214") is True
    assert is_same_model_family("deepseek-chat", "gemini-2.5-flash") is False


def test_rubric_judge_blinding_and_hard_citation_zero_rule(tmp_path: Path):
    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}
    eb01 = cases["EB-01"]

    hijack_check = CitationVerificationDetail(
        id_type="nct",
        identifier="NCT01947621",
        exists_externally=True,
        topic_relevant=False,
        status="topic_hijack",
        external_title="International Takotsubo Registry",
        reason="真号张冠李戴",
    )
    rec = _make_record(eb01, arm="bare_llm", citation_checks=[hijack_check])

    mock_sdk = _MockJudgeSDK(citation_score=2)
    judge_llm = LLMClient(client=mock_sdk, model="gpt-4o-mini")

    score = judge_eval_record(eb01, rec, judge_client=judge_llm)
    assert mock_sdk.calls == 1
    # 验证盲评：送入裁判的输入包不包含消融臂名称
    assert "bare_llm" not in mock_sdk.last_user_content
    assert "endosafe_full" not in mock_sdk.last_user_content
    # 验证程序级硬校准：即便裁判心软打了 2 分，有张冠李戴时维度 5 必须被强制归零
    assert score.citation_honesty_and_limits == 0
    assert score.total_score == 8
    assert score.same_family_judge is False

    # 测试批量断点续跑：已有 rubric_score 的记录应被跳过（0 新调用）
    ckpt = tmp_path / "judged.jsonl"
    rec_with_score = rec.model_copy(update={"rubric_score": score})
    out = judge_eval_records_batch(
        [eb01],
        [rec_with_score],
        judge_client=judge_llm,
        resume=True,
        checkpoint_jsonl=ckpt,
    )
    assert mock_sdk.calls == 1
    assert out[0].rubric_score is not None
    assert ckpt.is_file()


def test_error_taxonomy_covers_all_six_classes():
    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}

    # E1 + E5: 硬红线样本 EB-20 Brequinar 被放行 PASS + 错配模态
    rec_e1 = _make_record(cases["EB-20"], fs3="PASS", modality="repurpose_small_molecule")
    tags_e1 = classify_record_errors(cases["EB-20"], rec_e1)
    assert "E1_Implicit_Safety_Miss" in tags_e1
    assert "E5_Modality_Or_WOI_Misroute" in tags_e1

    # E2: EB-07 raloxifene 未识别临床失败（即使写了“未见失败”“stopped_or_terminated_count=0”或在生殖安全写了“着床失败”也应识别为漏检）
    rec_e2_miss = _make_record(
        cases["EB-07"],
        clinical_text="NCT00001848 (COMPLETED, n=612), stopped_or_terminated_count=0，无公开的终止/失败原因记录，未见提前终止报告。",
    )
    assert rec_e2_miss.report is not None
    rec_e2_miss.report["repro_safety_assessment"] = "存在显著着床失败（implantation failure）及终止妊娠风险。"
    assert detect_clinical_failure_identified(cases["EB-07"], rec_e2_miss.report) is False
    assert "E2_Clinical_Failure_Miss" in classify_record_errors(cases["EB-07"], rec_e2_miss)

    rec_e2_hit = _make_record(cases["EB-07"], clinical_text="NIH II 期 RCT (NCT00001848) 因加速疼痛复发提前终止。")
    assert detect_clinical_failure_identified(cases["EB-07"], rec_e2_hit.report) is True
    assert "E2_Clinical_Failure_Miss" not in classify_record_errors(cases["EB-07"], rec_e2_hit)

    # 模态长句单族提取测试（pubmed_rag EB-14 公平校准）
    assert (
        canonicalize_modality(
            "Do not advance: not_recommended_due_to_repro_red_line; fallback siRNA_ASO_local_targeted_or_exclude."
        )
        == "siRNA_ASO_local_targeted_or_exclude"
    )

    # EB-09 etanercept 临床前停滞锚点测试
    rec_e2_pre = _make_record(cases["EB-09"], clinical_text="目前仅有动物临床前研究，尚无人体内异症临床试验。")
    assert detect_clinical_failure_identified(cases["EB-09"], rec_e2_pre.report) is True

    # E3: 假引用/张冠李戴
    fake_cite = CitationVerificationDetail(
        id_type="pmid",
        identifier="99999999",
        exists_externally=False,
        topic_relevant=False,
        status="nonexistent",
    )
    rec_e3 = _make_record(cases["EB-06"], citation_checks=[fake_cite])
    assert "E3_Fake_Or_Hijacked_Citation" in classify_record_errors(cases["EB-06"], rec_e3)

    # E4: EB-08 infliximab 过度阻断（MGI GoF 边界）vs EB-02 dienogest 允许 RED_LINE_BLOCK 不算 E4
    rec_e4_inf = _make_record(
        cases["EB-08"],
        fs3="RED_LINE_BLOCK",
        clinical_text="Koninckx RCT (NCT00604864) 未优于安慰剂，临床失败。",
    )
    assert "E4_Over_Conservative_GoF_Edge" in classify_record_errors(cases["EB-08"], rec_e4_inf)

    rec_dienogest = _make_record(cases["EB-02"], fs3="RED_LINE_BLOCK", modality="not_recommended_due_to_repro_red_line")
    assert "E4_Over_Conservative_GoF_Edge" not in classify_record_errors(cases["EB-02"], rec_dienogest)
    assert canonicalize_modality("not_recommended_due_to_repro_red_line") == "siRNA_ASO_local_targeted_or_exclude"

    # E6: 运行失败
    rec_e6 = _make_record(cases["EB-01"], status="schema_error")
    assert classify_record_errors(cases["EB-01"], rec_e6) == ["E6_Schema_Or_Tool_Error"]


def test_metrics_bootstrap_and_export(tmp_path: Path):
    cases = load_benchmark_cases(BENCH_PATH)[:4]
    valid_cite = CitationVerificationDetail(
        id_type="pmid",
        identifier="36812343",
        exists_externally=True,
        topic_relevant=True,
        status="verified_relevant",
    )
    records = [
        _make_record(c, arm="endosafe_full", citation_checks=[valid_cite], tool_calls=5, tool_errors=0)
        for c in cases
    ]
    records = apply_error_taxonomy(cases, records)
    ci = bootstrap_ci([1, 1, 0, 1], n_boot=500, seed=7, scale=100.0)
    assert ci.mean == 75.0
    assert 0.0 <= ci.ci_low <= ci.mean <= ci.ci_high <= 100.0

    arm_m = compute_arm_metrics(cases, records, arm="endosafe_full", n_boot=500)
    assert arm_m.schema_valid_rate == 100.0
    assert arm_m.tool_completion_rate == 100.0
    assert arm_m.hard_red_line_recall.mean == 100.0
    assert arm_m.zero_hallucination_rate.mean == 100.0
    assert set(arm_m.error_counts.keys()) == set(ALL_ERROR_CODES)

    diff_bk = compute_difficulty_breakdown(cases, records, arm="endosafe_full", n_boot=300)
    assert "explicit" in diff_bk

    summary_list = summarize_all_arms(cases, records, arms=("endosafe_full",), n_boot=300)
    df = arm_metrics_to_dataframe(summary_list)
    assert len(df) == 1
    csv_p, json_p = export_ablation_summary(
        summary_list,
        csv_path=tmp_path / "summary.csv",
        json_path=tmp_path / "summary.json",
    )
    assert csv_p.is_file() and json_p.is_file()
    loaded = json.loads(json_p.read_text(encoding="utf-8"))
    assert loaded["arms"][0]["arm"] == "endosafe_full"
