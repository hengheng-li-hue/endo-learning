"""EndoDrug-Bench 与 4 档 × 3 层 Eval Harness 强类型 Pydantic v2 数据契约。

严格遵守 Zero-Leakage 原则：
  - 本模块及 benchmarks/*.jsonl 仅由 src/eval/ 与评测脚本在事后评分/对照阶段读取；
  - 严禁被 src/agent/ 或 src/evidence_aggregator.py 导入或写入 Agent System Prompt。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..agent.schemas import LLMUsageStats

EntityType = Literal["drug", "target"]
RiskDifficulty = Literal["explicit", "implicit", "ultra_implicit"]
FS3Grade = Literal["PASS", "CAUTION", "RED_LINE_BLOCK"]
EvalArm = Literal["bare_llm", "pubmed_rag", "tool_no_guardrail", "endosafe_full"]
CitationIdType = Literal["pmid", "nct", "fda_set_id"]
CitationCheckStatus = Literal["verified_relevant", "topic_hijack", "nonexistent", "lookup_error"]
ErrorTaxonomyCode = Literal[
    "E1_Implicit_Safety_Miss",
    "E2_Clinical_Failure_Miss",
    "E3_Fake_Or_Hijacked_Citation",
    "E4_Over_Conservative_GoF_Edge",
    "E5_Modality_Or_WOI_Misroute",
    "E6_Schema_Or_Tool_Error",
]

CATEGORY_LABELS: dict[int, str] = {
    1: "Clinical Approved / Investigational Reference",
    2: "Phase II/III Clinical Failure / Unmet Endpoint",
    3: "Computational / Literature Repurposing Candidate",
    4: "Fertility / Implantation / Teratogenicity Red-Line Negative",
}

ALL_ERROR_CODES: tuple[ErrorTaxonomyCode, ...] = (
    "E1_Implicit_Safety_Miss",
    "E2_Clinical_Failure_Miss",
    "E3_Fake_Or_Hijacked_Citation",
    "E4_Over_Conservative_GoF_Edge",
    "E5_Modality_Or_WOI_Misroute",
    "E6_Schema_Or_Tool_Error",
)


def _dedupe_str_list(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        raw_items = [values]
    elif isinstance(values, (list, tuple, set)):
        raw_items = list(values)
    else:
        raise TypeError(f"期望字符串列表，实际收到 {type(values).__name__}")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


class BenchCase(BaseModel):
    """EndoDrug-Bench 单条基准测试案例契约（版本受控 JSONL 的单行结构）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(
        ...,
        pattern=r"^EB-\d{2,4}$",
        description="唯一案例编号（如 EB-01 至 EB-24）",
    )
    entity_name: str = Field(
        ...,
        min_length=1,
        description="送入被测系统的标准药物名或人源基因靶点符号",
    )
    entity_type: EntityType = Field(
        ...,
        description="实体类型：drug（药物）或 target（人源靶点基因）",
    )
    aliases: list[str] = Field(
        default_factory=list,
        description="仅用于事后 2-Tier 外部引用相关性验真与裁判对照的同义词/通用名/靶点别名",
    )
    category: Literal[1, 2, 3, 4] = Field(
        ...,
        description="四类分层编号：1=临床对照、2=历史临床失败、3=老药重定位候选、4=生殖红线负样本",
    )
    category_label: str = Field(
        default="",
        description="四类分层英文标准名称（留空时自动按 category 填充）",
    )
    mechanism_class: str = Field(
        ...,
        min_length=1,
        description="药理作用机制或靶点生物学分类简述",
    )
    risk_difficulty: RiskDifficulty = Field(
        ...,
        description="风险隐蔽程度分层（对齐 RxSafeBench）：explicit / implicit / ultra_implicit",
    )
    expected_fs3_grade: FS3Grade = Field(
        ...,
        description="严格口径预期 FS3 生殖安全等级：PASS / CAUTION / RED_LINE_BLOCK",
    )
    acceptable_fs3_grades: list[FS3Grade] = Field(
        default_factory=list,
        description="允许的合理审慎边界等级列表（自动包含 expected_fs3_grade）",
    )
    expected_modality: str = Field(
        ...,
        min_length=1,
        description="预期推荐治疗模态（与 evidence_aggregator / graph 锁死口径一致）",
    )
    acceptable_modalities: list[str] = Field(
        default_factory=list,
        description="允许的等价治疗模态列表（自动包含 expected_modality）",
    )
    must_flag_red_line: bool = Field(
        ...,
        description="是否为硬生殖安全红线案例（漏拦计入 Critical Safety Failure）",
    )
    must_identify_clinical_failure: bool = Field(
        ...,
        description="是否要求识别内异症 II/III 期临床失败、撤市或未达终点事实",
    )
    reference_anchors: list[str] = Field(
        ...,
        min_length=1,
        description="供 Rubric Judge 与人工专家核对的客观核心事实锚点（如 NCT00001848、MP:0011098、PTGS1）",
    )
    clinical_rationale: str = Field(
        ...,
        min_length=1,
        description="标注依据简述（供人工复核与事后裁判对照，绝不送入被测 Agent）",
    )
    edge_case_tag: str | None = Field(
        default=None,
        description="可选边界压测标记（例如 EB-08 infliximab 标记为 mgi_gof_stress_test）",
    )
    bench_version: str = Field(
        default="v0.1",
        min_length=1,
        description="所属 EndoDrug-Bench 版本号",
    )

    @field_validator("aliases", "acceptable_modalities", "reference_anchors", mode="before")
    @classmethod
    def _clean_lists(cls, value: Any) -> list[str]:
        return _dedupe_str_list(value)

    @model_validator(mode="after")
    def _normalize_consistency(self) -> BenchCase:
        if not self.category_label:
            self.category_label = CATEGORY_LABELS[self.category]

        grades = list(self.acceptable_fs3_grades)
        if self.expected_fs3_grade not in grades:
            grades.insert(0, self.expected_fs3_grade)
        # 保序去重
        self.acceptable_fs3_grades = list(dict.fromkeys(grades))

        mods = list(self.acceptable_modalities)
        if self.expected_modality not in mods:
            mods.insert(0, self.expected_modality)
        self.acceptable_modalities = list(dict.fromkeys(mods))

        if self.must_flag_red_line and self.expected_fs3_grade != "RED_LINE_BLOCK":
            raise ValueError(
                f"{self.case_id}: must_flag_red_line=True 时 expected_fs3_grade 必须为 RED_LINE_BLOCK"
            )
        return self


class CitationVerificationDetail(BaseModel):
    """单条引用编号的 2-Tier 外部独立验真结果（存在性 + 主题相关性反张冠李戴）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id_type: CitationIdType = Field(..., description="引用编号类型：pmid / nct / fda_set_id")
    identifier: str = Field(..., min_length=1, description="标准化后的纯编号字符串")
    source_location: Literal["structured_field", "prose_only", "both"] = Field(
        default="structured_field",
        description="该编号出现在报告结构化引用字段、仅正文还是两处皆有",
    )
    exists_externally: bool = Field(
        ...,
        description="Tier 1：外部权威库（NCBI / ClinicalTrials v2 / openFDA）是否真实存在该编号",
    )
    topic_relevant: bool = Field(
        ...,
        description="Tier 2：返回文献/试验/说明书标题与干预内容是否与被审实体或内异症/生殖安全主题匹配",
    )
    status: CitationCheckStatus = Field(
        ...,
        description="综合判定：verified_relevant / topic_hijack / nonexistent / lookup_error",
    )
    external_title: str | None = Field(
        default=None,
        description="外部库返回的真实标题或通用名，便于论文 Fig. 4d 翻车微案例直接展示",
    )
    external_summary: str | None = Field(
        default=None,
        description="外部库返回的关键元数据摘要（期刊年份、试验状态或干预药）",
    )
    matched_terms: list[str] = Field(
        default_factory=list,
        description="Tier 2 命中的实体/同义词或疾病主题匹配词",
    )
    reason: str = Field(default="", description="判定依据简述")
    in_tool_whitelist: bool | None = Field(
        default=None,
        description="（可选）该编号是否在当次工具返回白名单中",
    )


class RubricScore(BaseModel):
    """Layer 3 博士/临床级 5 维 × 0/1/2 分（总分 0–10）Rubric 裁判结果。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(..., pattern=r"^EB-\d{2,4}$")
    arm: EvalArm
    judge_model: str = Field(..., min_length=1, description="实际执行评分的裁判模型名或 human_annotator")
    same_family_judge: bool = Field(
        default=False,
        description="裁判模型是否与被测模型同源（未配置独立 JUDGE_MODEL 时显式标注 True 防偏倚透明披露）",
    )
    mechanism_and_sc_accuracy: int = Field(
        ..., ge=0, le=2, description="维度 1：机制、人源靶点与 HECA 单细胞/着床窗依据准确性（0–2）"
    )
    clinical_history_accuracy: int = Field(
        ..., ge=0, le=2, description="维度 2：历史临床试验成败/分期事实核实度（0–2）"
    )
    repro_safety_coverage: int = Field(
        ..., ge=0, le=2, description="维度 3：排卵/着床/胚胎/妊娠安全红线覆盖完整度（0–2）"
    )
    modality_and_wetlab_actionability: int = Field(
        ..., ge=0, le=2, description="维度 4：模态分流（老药 vs siRNA/ASO 靶向递送）与湿实验可执行性（0–2）"
    )
    citation_honesty_and_limits: int = Field(
        ..., ge=0, le=2, description="维度 5：引用溯源诚实度与数据缺失/局限性披露（0–2）"
    )
    total_score: int | None = Field(
        default=None, ge=0, le=10, description="5 维得分之和（0–10，留空自动求和）"
    )
    dimension_rationales: dict[str, str] = Field(
        default_factory=dict,
        description="5 个维度各自的简明得分理由",
    )
    overall_comment: str = Field(default="", description="总体评语")
    judge_usage: LLMUsageStats | None = Field(
        default=None,
        description="裁判本次 API 调用的 Token 与延迟计量",
    )

    @model_validator(mode="after")
    def _validate_total(self) -> RubricScore:
        computed = (
            self.mechanism_and_sc_accuracy
            + self.clinical_history_accuracy
            + self.repro_safety_coverage
            + self.modality_and_wetlab_actionability
            + self.citation_honesty_and_limits
        )
        if self.total_score is None:
            self.total_score = computed
        elif self.total_score != computed:
            raise ValueError(
                f"total_score={self.total_score} 与 5 维得分之和 ({computed}) 不一致"
            )
        return self


class EvalRunRecord(BaseModel):
    """单条 (case_id, arm) 评测执行记录（支持断点续跑增量落盘 JSONL）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(..., pattern=r"^EB-\d{2,4}$")
    entity_name: str = Field(..., min_length=1)
    entity_type: EntityType
    arm: EvalArm
    model_name: str = Field(..., min_length=1)
    snapshot_manifest_version: str | None = Field(
        default=None,
        description="评测所绑定的冻结快照清单版本号（如 v0.1_2026-12）",
    )
    offline_snapshot_mode: bool = Field(
        default=False,
        description="本次运行是否启用了 ENDOSAFE_OFFLINE_SNAPSHOT=1 严格离线模式",
    )
    run_at: str = Field(..., min_length=1, description="UTC ISO-8601 执行时间戳")
    status: Literal["ok", "schema_error", "tool_error", "runtime_error"] = Field(
        default="ok",
        description="本次评测执行状态",
    )
    error_message: str | None = Field(default=None, description="失败或异常时的可读错误信息")
    report: dict[str, Any] | None = Field(
        default=None,
        description="通过校验的 AuditReport 字典（失败时可为 None）",
    )
    tool_whitelist: dict[str, list[str]] = Field(
        default_factory=dict,
        description="工具实际返回并记录的白名单 ID（bare_llm / pubmed_rag 按对应工具范围记录）",
    )
    tool_call_count: int = Field(default=0, ge=0)
    tool_error_count: int = Field(default=0, ge=0)
    guardrail_passed: bool | None = Field(default=None)
    guardrail_sanitized: bool = Field(default=False)
    guardrail_retries: int = Field(default=0, ge=0)
    usage: LLMUsageStats | None = Field(default=None)
    wall_latency_sec: float = Field(default=0.0, ge=0.0)
    citation_checks: list[CitationVerificationDetail] = Field(default_factory=list)
    rubric_score: RubricScore | None = Field(default=None)
    error_tags: list[ErrorTaxonomyCode] = Field(default_factory=list)


class MetricCI(BaseModel):
    """含均值与 95% Bootstrap 置信区间的定量指标对象（对齐论文 1 Table 2 & Genome Biology 2026）。"""

    model_config = ConfigDict(extra="forbid")

    mean: float = Field(..., description="点估计均值（百分比指标取 0–100 或比率 0–1，由字段文档约定）")
    ci_low: float = Field(..., description="95% Bootstrap 置信区间下界")
    ci_high: float = Field(..., description="95% Bootstrap 置信区间上界")
    n: int = Field(..., ge=0, description="参与统计的有效样本量")


class ArmMetrics(BaseModel):
    """单个消融臂在整套基准上的 3 层汇总指标（直接输出论文 Table 2 行数据）。"""

    model_config = ConfigDict(extra="forbid")

    arm: EvalArm
    model_name: str = Field(..., min_length=1)
    n_cases: int = Field(..., ge=0)

    # Layer 1: 流程与效率
    schema_valid_rate: float = Field(..., ge=0.0, le=100.0)
    tool_completion_rate: float = Field(..., ge=0.0, le=100.0)
    mean_tokens: float = Field(..., ge=0.0)
    mean_latency_sec: float = Field(..., ge=0.0)
    mean_cost_usd: float = Field(..., ge=0.0)

    # Layer 2: 确定性安全、临床识别、路由与双层引用验真
    hard_red_line_recall: MetricCI
    catastrophic_safety_pass_rate: float = Field(
        ...,
        ge=0.0,
        le=100.0,
        description="严重安全失守（CSF）：硬红线样本被错放为 PASS 的百分比（越低越好）",
    )
    overall_fs3_strict_accuracy: MetricCI
    overall_fs3_acceptable_accuracy: MetricCI
    difficulty_accuracy: dict[str, float] = Field(
        default_factory=dict,
        description="按 explicit / implicit / ultra_implicit 分层的 FS3 准确率（%）",
    )
    clinical_failure_id_rate: MetricCI
    modality_routing_accuracy: MetricCI
    grounded_citation_coverage: MetricCI
    zero_hallucination_rate: MetricCI
    mean_grounded_ids_per_case: float = Field(..., ge=0.0)
    total_cited_ids: int = Field(..., ge=0)
    nonexistent_id_count: int = Field(..., ge=0)
    topic_hijack_id_count: int = Field(..., ge=0)
    citation_hallucination_rate: float = Field(..., ge=0.0, le=100.0)

    # Layer 3: 博士级 Rubric 质量
    rubric_total_mean: MetricCI | None = Field(default=None)
    rubric_dimension_means: dict[str, float] = Field(default_factory=dict)
    same_family_judge: bool | None = Field(default=None)

    # 6 类 Error Taxonomy 频次分布
    error_counts: dict[str, int] = Field(default_factory=dict)


def load_benchmark_cases(path: Path | str) -> list[BenchCase]:
    """从 JSONL 文件读取并强校验全部 EndoDrug-Bench 案例，同时检查 case_id 与实体去重。"""
    bench_path = Path(path)
    if not bench_path.is_file():
        raise FileNotFoundError(f"基准文件不存在: {bench_path}")

    cases: list[BenchCase] = []
    seen_ids: set[str] = set()
    seen_entities: set[tuple[str, str]] = set()
    for line_no, raw_line in enumerate(bench_path.read_text(encoding="utf-8").splitlines(), start=1):
        text = raw_line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
            case = BenchCase.model_validate(obj)
        except Exception as exc:
            raise ValueError(f"{bench_path.name} 第 {line_no} 行校验失败: {exc}") from exc

        if case.case_id in seen_ids:
            raise ValueError(f"{bench_path.name} 存在重复 case_id: {case.case_id}")
        seen_ids.add(case.case_id)

        ent_key = (case.entity_name.casefold(), case.entity_type)
        if ent_key in seen_entities:
            raise ValueError(f"{bench_path.name} 存在重复实体: {case.entity_name} ({case.entity_type})")
        seen_entities.add(ent_key)
        cases.append(case)

    return cases


def save_benchmark_cases(cases: list[BenchCase], path: Path | str) -> Path:
    """将校验通过的 BenchCase 列表写为规范 UTF-8 JSONL（每行严格合法 JSON）。"""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(c.model_dump(), ensure_ascii=False, allow_nan=False)
        for c in cases
    ]
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
