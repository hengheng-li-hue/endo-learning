"""第 4 周周三离线单元测试：覆盖 Pydantic 强类型 Schema、.env 安全加载、费用统计与 DeepSeek 自修复重试。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.agent import (
    AuditReport,
    CitationWhitelist,
    LLMClient,
    LLMConfig,
    ToolTraceEntry,
    estimate_cost_usd,
    has_valid_llm_api_key,
    load_llm_config,
    merge_usage,
)


def _fake_completion(
    content: str = "",
    *,
    tool_calls: list | None = None,
    prompt_tokens: int = 100,
    completion_tokens: int = 50,
    finish_reason: str = "stop",
):
    """构造与 OpenAI SDK ChatCompletion 形状一致的离线伪响应对象。"""
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(message=msg, finish_reason=finish_reason)
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )
    return SimpleNamespace(choices=[choice], usage=usage)


class _StubOpenAIClient:
    """按队列顺序返回预设伪响应并记录全部入参，0 费用离线测试 LLMClient。"""

    def __init__(self, responses: list):
        self._responses = list(responses)
        self.recorded_calls: list[dict] = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    def _create(self, **kwargs):
        self.recorded_calls.append(kwargs)
        if not self._responses:
            raise AssertionError("Stub 响应队列已耗尽")
        return self._responses.pop(0)


def _valid_report_dict(**overrides) -> dict:
    base = {
        "entity_name": "Brequinar",
        "entity_type": "drug",
        "fs3_grade": "RED_LINE_BLOCK",
        "mechanism_summary": "抑制人源 DHODH（嘧啶从头合成限速酶）。",
        "clinical_trial_status": "ClinicalTrials.gov v2 未检索到内异症相关临床试验。",
        "repro_safety_assessment": "openFDA 未在美上市，但 MGI 敲除 DHODH 导致器官发生期胚胎致死。",
        "recommended_modality": "siRNA_ASO_local_targeted_or_exclude",
        "wet_lab_recommendation": "因靶点存在全身胚胎致死硬红线，不建议推进全身小分子验证。",
        "cited_pmids": ["PMID:12345678", "12345678"],
        "cited_ncts": ["nct00001848"],
        "cited_fda_set_ids": [],
        "limitations_and_uncertainties": ["缺乏人类妊娠临床数据，结论基于小鼠基因敲除证据。"],
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. Pydantic v2 Schema 强类型校验测试
# ---------------------------------------------------------------------------


def test_audit_report_normalization_and_strict_json():
    """AuditReport 应规范化 PMID/NCT 并确保 model_dump() 严格可 JSON 序列化。"""
    report = AuditReport.model_validate(_valid_report_dict())
    assert report.cited_pmids == ["12345678"]
    assert report.cited_ncts == ["NCT00001848"]
    # 验证严格 JSON 序列化无 NaN/非基础类型
    serialized = json.dumps(report.model_dump(), ensure_ascii=False, allow_nan=False)
    assert "RED_LINE_BLOCK" in serialized


def test_audit_report_rejects_invalid_grade_and_extra_fields():
    """非法 fs3_grade 枚举或未定义多余字段必须被 Pydantic 严格拦截。"""
    with pytest.raises(ValidationError):
        AuditReport.model_validate(_valid_report_dict(fs3_grade="MAYBE_SAFE"))

    with pytest.raises(ValidationError):
        AuditReport.model_validate(_valid_report_dict(hallucinated_extra_field="boom"))


def test_citation_whitelist_from_week3_dict_and_merge():
    """CitationWhitelist 应无缝兼容第 3 周 verified_* 字段并支持去重合并。"""
    wl_a = CitationWhitelist.from_verified_dict(
        {
            "verified_pmids": ["PMID:39000001", "39000002"],
            "verified_ncts": ["nct00001848"],
            "verified_fda_set_ids": ["set-abc"],
            "verified_chembl_ids": ["chembl81"],
        }
    )
    wl_b = CitationWhitelist(pmids=["39000002", "39000003"], ncts=["NCT00001848"])
    merged = wl_a.merge(wl_b)
    assert merged.pmids == ["39000001", "39000002", "39000003"]
    assert merged.ncts == ["NCT00001848"]
    assert merged.fda_set_ids == ["set-abc"]
    assert merged.chembl_ids == ["CHEMBL81"]


def test_tool_trace_entry_validation():
    """ToolTraceEntry 应校验合法状态与非负延迟。"""
    entry = ToolTraceEntry(
        step_name="native_loop_step_1",
        tool_name="get_fda_repro_safety",
        status="ok",
        latency_sec=0.012,
        summary="fda_repro_flag=HIGH_RISK",
        arguments={"drug_name": "raloxifene"},
    )
    assert entry.status == "ok"

    with pytest.raises(ValidationError):
        ToolTraceEntry(
            step_name="step1",
            tool_name="t",
            status="ok",
            latency_sec=-0.5,
            summary="bad",
        )


# ---------------------------------------------------------------------------
# 2. .env 凭据隔离、脱敏与成本统计测试
# ---------------------------------------------------------------------------


def test_load_llm_config_never_hijacks_openai_key_and_redacts_repr(tmp_path, monkeypatch):
    """未设 LLM_API_KEY 时即使存在 OPENAI_API_KEY 也必须报错，且 LLMConfig.__repr__ 严格脱敏。"""
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-other-platform-should-not-be-used")

    empty_env = tmp_path / ".env"
    empty_env.write_text("LLM_API_KEY=your_deepseek_api_key_here\n", encoding="utf-8")

    assert has_valid_llm_api_key(env_path=empty_env) is False
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        load_llm_config(env_path=empty_env)

    # 写入临时测试 key 验证正常加载与 repr 脱敏
    valid_env = tmp_path / ".env.valid"
    valid_env.write_text(
        "LLM_API_KEY=sk-test-secret-9999\n"
        "LLM_BASE_URL=https://api.deepseek.com\n"
        "LLM_MODEL=deepseek-chat\n",
        encoding="utf-8",
    )
    assert has_valid_llm_api_key(env_path=valid_env) is True
    cfg = load_llm_config(env_path=valid_env)
    assert isinstance(cfg, LLMConfig)
    assert cfg.base_url == "https://api.deepseek.com"
    assert cfg.model == "deepseek-chat"
    assert "sk-test-secret-9999" not in repr(cfg)
    assert "REDACTED" in repr(cfg)


def test_cost_estimation_and_usage_merge():
    """费用估算与多轮调用累加应准确且兼容未知模型。"""
    c = estimate_cost_usd("deepseek-chat", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    assert c == pytest.approx(1.37, abs=1e-6)
    assert estimate_cost_usd("unknown-local-model", 1000, 1000) == 0.0

    merged = merge_usage(
        {
            "model": "deepseek-chat",
            "prompt_tokens": 200,
            "completion_tokens": 100,
            "total_tokens": 300,
            "latency_sec": 0.5,
            "estimated_cost_usd": 0.000164,
            "calls": 1,
        },
        {
            "model": "deepseek-chat",
            "prompt_tokens": 300,
            "completion_tokens": 150,
            "total_tokens": 450,
            "latency_sec": 0.7,
            "estimated_cost_usd": 0.000246,
            "calls": 1,
        },
    )
    assert merged["prompt_tokens"] == 500
    assert merged["completion_tokens"] == 250
    assert merged["total_tokens"] == 750
    assert merged["calls"] == 2
    assert merged["latency_sec"] == pytest.approx(1.2, abs=1e-4)


# ---------------------------------------------------------------------------
# 3. LLMClient 原生 Tool Calling 序列化与 DeepSeek 结构化自修复测试
# ---------------------------------------------------------------------------


def test_llm_client_chat_serializes_tool_calls_and_tracks_usage():
    """chat() 应把 SDK tool_calls 转为纯 JSON 字典并产出可直接拼回 messages 的 assistant_message。"""
    fake_tc = SimpleNamespace(
        id="call_001",
        type="function",
        function=SimpleNamespace(
            name="get_fda_repro_safety",
            arguments='{"drug_name": "raloxifene"}',
        ),
    )
    stub = _StubOpenAIClient(
        [_fake_completion("", tool_calls=[fake_tc], prompt_tokens=400, completion_tokens=30, finish_reason="tool_calls")]
    )
    client = LLMClient(client=stub, model="deepseek-chat")
    res = client.chat([{"role": "user", "content": "audit raloxifene"}], tools=[])

    assert len(res["tool_calls"]) == 1
    assert res["tool_calls"][0]["function"]["name"] == "get_fda_repro_safety"
    assert res["assistant_message"]["role"] == "assistant"
    assert res["assistant_message"]["tool_calls"][0]["id"] == "call_001"
    assert res["usage"]["prompt_tokens"] == 400
    assert res["usage"]["estimated_cost_usd"] > 0
    # 确认结果本身可严格 JSON 序列化
    json.dumps(res, ensure_ascii=False, allow_nan=False)


def test_chat_structured_strips_markdown_fence_and_injects_json_object_mode():
    """chat_structured() 应自动使用 json_object 模式、注入 JSON Schema 并兼容 ```json 包裹。"""
    fenced_payload = "```json\n" + json.dumps(_valid_report_dict(), ensure_ascii=False) + "\n```"
    stub = _StubOpenAIClient([_fake_completion(fenced_payload, prompt_tokens=500, completion_tokens=200)])
    client = LLMClient(client=stub, model="deepseek-chat")

    result = client.chat_structured(
        [
            {"role": "system", "content": "你是严谨的内异症保生育药物审计专家。"},
            {"role": "user", "content": "请生成审计报告。"},
        ],
        AuditReport,
    )

    assert result["retries_used"] == 0
    assert isinstance(result["parsed"], AuditReport)
    assert result["parsed"].fs3_grade == "RED_LINE_BLOCK"
    assert result["usage"]["calls"] == 1
    # 校验传给底层 SDK 的 response_format 与 system prompt
    sent_kwargs = stub.recorded_calls[0]
    assert sent_kwargs["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in sent_kwargs["messages"][0]["content"]


def test_chat_structured_self_repairs_validation_error_in_one_retry():
    """首轮返回非法 fs3_grade 时，chat_structured() 应将 Pydantic 错误回传并完成 1 次自动修复。"""
    bad_json = json.dumps(_valid_report_dict(fs3_grade="HIGH_DANGER"), ensure_ascii=False)
    good_json = json.dumps(_valid_report_dict(fs3_grade="RED_LINE_BLOCK"), ensure_ascii=False)
    stub = _StubOpenAIClient(
        [
            _fake_completion(bad_json, prompt_tokens=400, completion_tokens=150),
            _fake_completion(good_json, prompt_tokens=650, completion_tokens=160),
        ]
    )
    client = LLMClient(client=stub, model="deepseek-chat")

    result = client.chat_structured(
        [{"role": "user", "content": "请审计 Brequinar"}],
        AuditReport,
        max_retries=1,
    )

    assert result["retries_used"] == 1
    assert result["parsed"].fs3_grade == "RED_LINE_BLOCK"
    assert result["usage"]["calls"] == 2
    assert result["usage"]["prompt_tokens"] == 1050
    # 确认第二次调用把校验错误喂给了模型
    retry_messages = stub.recorded_calls[1]["messages"]
    assert retry_messages[-2]["role"] == "assistant"
    assert retry_messages[-1]["role"] == "user"
    assert "Pydantic" in retry_messages[-1]["content"]


def test_chat_structured_raises_after_retries_exhausted():
    """连续失败超过 max_retries 时应抛出清晰的 ValueError。"""
    stub = _StubOpenAIClient(
        [
            _fake_completion("{not valid json"),
            _fake_completion('{"entity_name": "X"}'),
        ]
    )
    client = LLMClient(client=stub, model="deepseek-chat")

    with pytest.raises(ValueError, match="AuditReport"):
        client.chat_structured(
            [{"role": "user", "content": "audit"}],
            AuditReport,
            max_retries=1,
        )
