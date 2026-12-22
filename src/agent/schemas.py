"""EndoSafe-Agent 强类型 Pydantic v2 数据契约（审计报告、引用白名单、工具追踪与成本统计）。"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_PMID_PREFIX_RE = re.compile(r"^pmid\s*[:#-]?\s*", flags=re.IGNORECASE)


def _clean_id_list(
    values: Any,
    *,
    strip_pmid_prefix: bool = False,
    upper: bool = False,
) -> list[str]:
    """清洗并保序去重标识符列表，允许兼容单字符串或空值输入。"""
    if values is None:
        return []
    if isinstance(values, str):
        items = [values]
    elif isinstance(values, (list, tuple, set)):
        items = list(values)
    else:
        raise TypeError(f"期望字符串列表，实际收到 {type(values).__name__}")

    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in items:
        text = str(raw).strip()
        if not text:
            continue
        if strip_pmid_prefix:
            text = _PMID_PREFIX_RE.sub("", text).strip()
        if upper:
            text = text.upper()
        if text and text not in seen:
            seen.add(text)
            cleaned.append(text)
    return cleaned


class CitationWhitelist(BaseModel):
    """当次审计过程中工具实际返回并经核验的真实外部证据白名单。"""

    model_config = ConfigDict(extra="forbid")

    pmids: list[str] = Field(
        default_factory=list,
        description="工具实际返回的 PubMed PMID 列表（纯数字字符串，如 39123456）",
    )
    ncts: list[str] = Field(
        default_factory=list,
        description="工具实际返回的 ClinicalTrials.gov NCT 编号列表（如 NCT00001848）",
    )
    fda_set_ids: list[str] = Field(
        default_factory=list,
        description="工具实际返回的 openFDA 官方药品说明书 set_id 列表",
    )
    chembl_ids: list[str] = Field(
        default_factory=list,
        description="工具实际返回的 ChEMBL 分子或靶点标准编号列表（如 CHEMBL81）",
    )

    @field_validator("pmids", mode="before")
    @classmethod
    def _norm_pmids(cls, value: Any) -> list[str]:
        return _clean_id_list(value, strip_pmid_prefix=True)

    @field_validator("ncts", mode="before")
    @classmethod
    def _norm_ncts(cls, value: Any) -> list[str]:
        return _clean_id_list(value, upper=True)

    @field_validator("fda_set_ids", mode="before")
    @classmethod
    def _norm_fda_set_ids(cls, value: Any) -> list[str]:
        return _clean_id_list(value)

    @field_validator("chembl_ids", mode="before")
    @classmethod
    def _norm_chembl_ids(cls, value: Any) -> list[str]:
        return _clean_id_list(value, upper=True)

    def merge(self, other: CitationWhitelist) -> CitationWhitelist:
        """合并两份白名单并返回新对象（不修改原实例）。"""
        return CitationWhitelist(
            pmids=[*self.pmids, *other.pmids],
            ncts=[*self.ncts, *other.ncts],
            fda_set_ids=[*self.fda_set_ids, *other.fda_set_ids],
            chembl_ids=[*self.chembl_ids, *other.chembl_ids],
        )

    @classmethod
    def from_verified_dict(cls, payload: dict[str, Any] | None) -> CitationWhitelist:
        """兼容第 3 周 evidence_aggregator 的 verified_* 键名与标准键名。"""
        data = payload or {}
        return cls(
            pmids=data.get("pmids", data.get("verified_pmids", [])),
            ncts=data.get("ncts", data.get("verified_ncts", [])),
            fda_set_ids=data.get("fda_set_ids", data.get("verified_fda_set_ids", [])),
            chembl_ids=data.get("chembl_ids", data.get("verified_chembl_ids", [])),
        )


class ToolTraceEntry(BaseModel):
    """单次工具调用的结构化执行追踪记录，供可观测性与审计 Trace 落盘。"""

    model_config = ConfigDict(extra="forbid")

    step_name: str = Field(..., min_length=1, description="所属推理或状态机步骤名称")
    tool_name: str = Field(..., min_length=1, description="被调用的工具或函数名称")
    status: Literal["ok", "not_found", "partial", "error", "skipped"] = Field(
        ..., description="本次工具调用的执行状态"
    )
    latency_sec: float = Field(..., ge=0.0, description="单次工具调用耗时（秒）")
    summary: str = Field(..., description="本次工具返回结果的核心事实摘要")
    arguments: dict[str, Any] = Field(
        default_factory=dict,
        description="本次工具调用的入参字典（仅保留基础 JSON 类型）",
    )
    error: str | None = Field(
        default=None,
        description="若工具调用异常则记录可读错误说明",
    )


class LLMUsageStats(BaseModel):
    """单次或累计 LLM API 调用的 Token、延迟与估算费用统计（对齐论文 Table 2）。"""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(..., min_length=1, description="实际调用的模型名称")
    prompt_tokens: int = Field(default=0, ge=0, description="输入提示词 Token 数")
    completion_tokens: int = Field(default=0, ge=0, description="模型生成输出 Token 数")
    total_tokens: int = Field(default=0, ge=0, description="输入与输出 Token 总数")
    latency_sec: float = Field(default=0.0, ge=0.0, description="API 往返累计延迟（秒）")
    estimated_cost_usd: float = Field(
        default=0.0, ge=0.0, description="按公开单价估算的美元费用（USD）"
    )
    calls: int = Field(default=1, ge=0, description="累计 LLM API 请求次数")


class AuditReport(BaseModel):
    """EndoSafe-Agent 标准机读保生育立项尽调报告 Schema（强类型约束）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    entity_name: str = Field(
        ..., min_length=1, description="被审计药物名称或人源基因靶点符号"
    )
    entity_type: Literal["drug", "target"] = Field(
        ..., description="被审计实体类型：drug（药物）或 target（基因靶点）"
    )
    fs3_grade: Literal["PASS", "CAUTION", "RED_LINE_BLOCK"] = Field(
        ...,
        description="FS3 v0.2 保生育生殖安全综合评级：PASS / CAUTION / RED_LINE_BLOCK",
    )
    mechanism_summary: str = Field(
        ...,
        min_length=1,
        description="作用机制、核心人源靶点、HECA 单细胞/着床窗及 LINCS 表达反转机制摘要",
    )
    clinical_trial_status: str = Field(
        ...,
        min_length=1,
        description="内异症临床试验进展、失败/提前终止原因及妊娠排除条款摘要",
    )
    repro_safety_assessment: str = Field(
        ...,
        min_length=1,
        description="保生育与胚胎发育安全性综合评估（openFDA 妊娠/黑框标签、MGI 小鼠表型与着床窗 WOI 红线）",
    )
    recommended_modality: str = Field(
        ...,
        min_length=1,
        description=(
            "推荐治疗模态路线（例如 repurpose_small_molecule、small_molecule_or_siRNA_ASO、"
            "siRNA_ASO_targeted_delivery、siRNA_ASO_local_targeted_or_exclude、"
            "do_not_inhibit_woi_protective 或 not_recommended_due_to_repro_red_line）"
        ),
    )
    wet_lab_recommendation: str = Field(
        ...,
        min_length=1,
        description="下一步可执行湿实验或递送验证建议（如保生育双终点模型或局部靶向递送验证）",
    )
    cited_pmids: list[str] = Field(
        default_factory=list,
        description="本轮工具实际返回并被引用的真实 PubMed PMID（纯数字字符串，严禁编造）",
    )
    cited_ncts: list[str] = Field(
        default_factory=list,
        description="本轮工具实际返回并被引用的真实 ClinicalTrials.gov NCT 编号（严禁编造）",
    )
    cited_fda_set_ids: list[str] = Field(
        default_factory=list,
        description="本轮工具实际返回并被引用的真实 openFDA 说明书 set_id（未在 FDA 上市留空列表）",
    )
    limitations_and_uncertainties: list[str] = Field(
        default_factory=list,
        description="当前证据缺口、物种外推局限、未上市缺标签或待湿实验确认的不确定项列表",
    )

    @field_validator("cited_pmids", mode="before")
    @classmethod
    def _norm_cited_pmids(cls, value: Any) -> list[str]:
        return _clean_id_list(value, strip_pmid_prefix=True)

    @field_validator("cited_ncts", mode="before")
    @classmethod
    def _norm_cited_ncts(cls, value: Any) -> list[str]:
        return _clean_id_list(value, upper=True)

    @field_validator("cited_fda_set_ids", mode="before")
    @classmethod
    def _norm_cited_fda_set_ids(cls, value: Any) -> list[str]:
        return _clean_id_list(value)

    @field_validator("limitations_and_uncertainties", mode="before")
    @classmethod
    def _norm_limitations(cls, value: Any) -> list[str]:
        return _clean_id_list(value)
