"""模型无关的 OpenAI 兼容 LLM 统一客户端（默认 DeepSeek，支持零改码跨模型切换、Token/延迟/费用计量与 Pydantic 自修复）。"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import Any, TypeVar

from dotenv import dotenv_values
from openai import OpenAI
from pydantic import BaseModel, ValidationError

from ..paths import ROOT

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_ENV_PATH = ROOT / ".env"

# 常见 OpenAI 兼容模型公开参考单价（美元 / 100 万 tokens，用于论文 Table 2 成本估算口径）
MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "deepseek-chat": {"input": 0.27, "output": 1.10},
    "deepseek-reasoner": {"input": 0.55, "output": 2.19},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "qwen-plus": {"input": 0.40, "output": 1.20},
    "qwen-max": {"input": 1.60, "output": 6.40},
    "gemini-2.5-flash": {"input": 0.15, "output": 0.60},
}

_PLACEHOLDER_MARKERS = ("your_", "replace_me", "sk-xxx", "<你的")
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", flags=re.IGNORECASE | re.DOTALL)

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMConfig:
    """从 .env 或环境变量加载的模型无关客户端配置（__repr__ 自动脱敏，防止日志泄露密钥）。"""

    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout: float = 60.0

    def __repr__(self) -> str:
        return (
            f"LLMConfig(api_key='***REDACTED***', base_url={self.base_url!r}, "
            f"model={self.model!r}, timeout={self.timeout!r})"
        )


def _is_placeholder_key(value: str) -> bool:
    low = (value or "").strip().lower()
    if not low:
        return True
    return any(marker in low for marker in _PLACEHOLDER_MARKERS)


def _read_env_merged(env_path: Path | str = DEFAULT_ENV_PATH) -> dict[str, str]:
    """合并 .env 与当前进程环境变量（无副作用，不污染全局 os.environ，修改 .env 后无需重启内核）。"""
    merged: dict[str, str] = {}
    path = Path(env_path)
    if path.is_file():
        for k, v in dotenv_values(path).items():
            if v is not None:
                merged[k] = str(v)
    for key in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "JUDGE_API_KEY",
        "JUDGE_BASE_URL",
        "JUDGE_MODEL",
    ):
        env_val = os.getenv(key)
        if env_val is not None and env_val.strip():
            merged[key] = env_val
    return merged


_MODEL_FAMILY_PREFIXES: tuple[tuple[str, str], ...] = (
    ("deepseek", "deepseek"),
    ("gpt-", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("claude", "anthropic"),
    ("gemini", "google"),
    ("qwen", "qwen"),
    ("llama", "meta"),
    ("grok", "xai"),
    ("mistral", "mistral"),
    ("glm", "zhipu"),
    ("kimi", "moonshot"),
    ("moonshot", "moonshot"),
)


def infer_model_family(model_name: str | None) -> str:
    """提取模型所属家族标识，用于判定 LLM-as-a-Judge 是否与被测模型同源（防自评偏倚透明披露）。"""
    low = (model_name or "").strip().lower()
    if not low:
        return "unknown"
    # 兼容带 provider/ 前缀的模型名（如 openai/gpt-4o-mini、deepseek/deepseek-chat）
    tail = low.split("/")[-1]
    for candidate in (tail, low):
        for prefix, family in _MODEL_FAMILY_PREFIXES:
            if candidate.startswith(prefix):
                return family
    return tail.split("-")[0]


def is_same_model_family(tested_model: str | None, judge_model: str | None) -> bool:
    """判断裁判模型与被测模型是否同源（完全同名或属于同一模型家族返回 True）。"""
    t = (tested_model or "").strip().lower()
    j = (judge_model or "").strip().lower()
    if not t or not j:
        return True
    if t == j:
        return True
    return infer_model_family(t) == infer_model_family(j)


def has_valid_judge_config(env_path: Path | str = DEFAULT_ENV_PATH) -> bool:
    """安全检测是否显式配置了独立的 JUDGE_MODEL / JUDGE_API_KEY（不打印、不返回密钥内容）。"""
    env_map = _read_env_merged(env_path)
    judge_model = (env_map.get("JUDGE_MODEL") or "").strip()
    judge_key = (env_map.get("JUDGE_API_KEY") or "").strip()
    fallback_key = (env_map.get("LLM_API_KEY") or "").strip()
    has_key = (not _is_placeholder_key(judge_key)) or (not _is_placeholder_key(fallback_key))
    return bool(judge_model) and has_key


def load_judge_llm_config(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    tested_model: str | None = None,
    timeout: float = 60.0,
    env_path: Path | str = DEFAULT_ENV_PATH,
) -> tuple[LLMConfig, bool]:
    """加载独立裁判模型配置；未配置 JUDGE_* 时自动回退主力模型并标记 same_family_judge=True。

    返回 `(LLMConfig, same_family_judge)`：
      - 支持独立网关（同时设 JUDGE_API_KEY / JUDGE_BASE_URL / JUDGE_MODEL）；
      - 也支持同网关异模型（仅设 JUDGE_MODEL，复用 LLM_API_KEY / LLM_BASE_URL）；
      - 若均未设置 JUDGE_*，则自动回退主力模型并将 same_family_judge 设为 True 以便论文透明披露。
    """
    env_map = _read_env_merged(env_path)
    ref_tested = (tested_model or env_map.get("LLM_MODEL") or DEFAULT_MODEL).strip()

    raw_judge_key = (
        api_key
        if api_key is not None
        else (env_map.get("JUDGE_API_KEY") or "")
    ).strip()
    if _is_placeholder_key(raw_judge_key):
        raw_judge_key = (env_map.get("LLM_API_KEY") or "").strip()
    if _is_placeholder_key(raw_judge_key):
        raise ValueError(
            "未检测到有效的 JUDGE_API_KEY 或回退 LLM_API_KEY。"
            "请在本地 .env 中配置 JUDGE_API_KEY/JUDGE_MODEL 或主模型 LLM_API_KEY。"
        )

    resolved_base = (
        base_url
        if base_url is not None
        else (env_map.get("JUDGE_BASE_URL") or env_map.get("LLM_BASE_URL") or DEFAULT_BASE_URL)
    ).strip()
    resolved_model = (
        model
        if model is not None
        else (env_map.get("JUDGE_MODEL") or env_map.get("LLM_MODEL") or DEFAULT_MODEL)
    ).strip()

    cfg = LLMConfig(
        api_key=raw_judge_key,
        base_url=resolved_base or DEFAULT_BASE_URL,
        model=resolved_model or DEFAULT_MODEL,
        timeout=float(timeout),
    )
    same_family = is_same_model_family(ref_tested, cfg.model)
    return cfg, same_family


def has_valid_llm_api_key(env_path: Path | str = DEFAULT_ENV_PATH) -> bool:
    """安全检测 LLM_API_KEY 是否已配置且非占位符（不打印、不返回密钥内容）。"""
    env_map = _read_env_merged(env_path)
    key = (env_map.get("LLM_API_KEY") or "").strip()
    return not _is_placeholder_key(key)


def load_llm_config(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 60.0,
    env_path: Path | str = DEFAULT_ENV_PATH,
) -> LLMConfig:
    """读取 .env 与环境变量并组装 LLMConfig；仅读取 LLM_API_KEY，绝不误用其他平台的 Key。"""
    env_map = _read_env_merged(env_path)

    resolved_key = (
        api_key if api_key is not None else env_map.get("LLM_API_KEY") or ""
    ).strip()
    if _is_placeholder_key(resolved_key):
        raise ValueError(
            "未检测到有效的 LLM_API_KEY。请参照仓库根目录 .env.example，"
            "在本地 .env（已被 .gitignore 屏蔽）中安全写入 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL。"
        )

    resolved_base = (
        base_url if base_url is not None else env_map.get("LLM_BASE_URL") or DEFAULT_BASE_URL
    ).strip()
    resolved_model = (
        model if model is not None else env_map.get("LLM_MODEL") or DEFAULT_MODEL
    ).strip()

    return LLMConfig(
        api_key=resolved_key,
        base_url=resolved_base or DEFAULT_BASE_URL,
        model=resolved_model or DEFAULT_MODEL,
        timeout=float(timeout),
    )


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """按模型公开单价表估算单次调用美元成本（未知模型安全返回 0.0）。"""
    name = (model or "").strip().lower()
    pricing = MODEL_PRICING_USD_PER_1M.get(name)
    if pricing is None:
        for prefix, rates in MODEL_PRICING_USD_PER_1M.items():
            if name.startswith(prefix):
                pricing = rates
                break
    if pricing is None:
        return 0.0
    cost = (
        max(0, int(prompt_tokens)) * pricing["input"]
        + max(0, int(completion_tokens)) * pricing["output"]
    ) / 1_000_000.0
    return round(cost, 6)


def merge_usage(*usages: dict[str, Any]) -> dict[str, Any]:
    """累加多轮 LLM 调用（工具循环或校验重试）的 Token、延迟与费用统计。"""
    valid = [u for u in usages if isinstance(u, dict)]
    if not valid:
        return {
            "model": DEFAULT_MODEL,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "latency_sec": 0.0,
            "estimated_cost_usd": 0.0,
            "calls": 0,
        }
    return {
        "model": str(valid[-1].get("model") or DEFAULT_MODEL),
        "prompt_tokens": sum(int(u.get("prompt_tokens") or 0) for u in valid),
        "completion_tokens": sum(int(u.get("completion_tokens") or 0) for u in valid),
        "total_tokens": sum(int(u.get("total_tokens") or 0) for u in valid),
        "latency_sec": round(sum(float(u.get("latency_sec") or 0.0) for u in valid), 4),
        "estimated_cost_usd": round(
            sum(float(u.get("estimated_cost_usd") or 0.0) for u in valid), 6
        ),
        "calls": sum(int(u.get("calls", 1) or 0) for u in valid),
    }


def _extract_json_text(raw_text: str) -> str:
    """兼容模型偶发输出 ```json ... ``` 代码块或首尾解释文字，提取最外层 JSON 对象文本。"""
    text = (raw_text or "").strip()
    if not text:
        return ""
    fence = _FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    if text.startswith("{") and text.endswith("}"):
        return text
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def build_schema_instruction(schema_cls: type[BaseModel]) -> str:
    """生成嵌入 System Prompt 的 JSON Schema 约束指令（显式含 json 关键字以兼容 DeepSeek json_object 模式）。"""
    schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False, indent=2)
    return (
        "你必须严格输出一个合法的 JSON 对象（不要输出 Markdown 代码块或任何额外解释文字），"
        "且所有字段名、枚举值与数据类型必须 100% 符合以下 JSON Schema（禁止新增未定义字段）：\n"
        f"{schema_json}"
    )


def _serialize_tool_calls(raw_tool_calls: Any) -> list[dict[str, Any]]:
    """将 OpenAI SDK 返回的 tool_calls 对象转为纯 Python JSON 字典列表。"""
    serialized: list[dict[str, Any]] = []
    for tc in raw_tool_calls or []:
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            serialized.append(
                {
                    "id": str(tc.get("id") or ""),
                    "type": str(tc.get("type") or "function"),
                    "function": {
                        "name": str(fn.get("name") or ""),
                        "arguments": str(fn.get("arguments") or "{}"),
                    },
                }
            )
        else:
            fn = getattr(tc, "function", None)
            serialized.append(
                {
                    "id": str(getattr(tc, "id", "") or ""),
                    "type": str(getattr(tc, "type", "function") or "function"),
                    "function": {
                        "name": str(getattr(fn, "name", "") or ""),
                        "arguments": str(getattr(fn, "arguments", "{}") or "{}"),
                    },
                }
            )
    return serialized


def _extract_usage_dict(resp: Any, model: str, latency_sec: float) -> dict[str, Any]:
    usage_obj = getattr(resp, "usage", None)
    if isinstance(usage_obj, dict):
        prompt_t = int(usage_obj.get("prompt_tokens") or 0)
        comp_t = int(usage_obj.get("completion_tokens") or 0)
        total_t = int(usage_obj.get("total_tokens") or (prompt_t + comp_t))
    elif usage_obj is not None:
        prompt_t = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        comp_t = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        total_t = int(getattr(usage_obj, "total_tokens", 0) or (prompt_t + comp_t))
    else:
        prompt_t = comp_t = total_t = 0

    return {
        "model": model,
        "prompt_tokens": prompt_t,
        "completion_tokens": comp_t,
        "total_tokens": total_t,
        "latency_sec": round(latency_sec, 4),
        "estimated_cost_usd": estimate_cost_usd(model, prompt_t, comp_t),
        "calls": 1,
    }


class LLMClient:
    """轻量 OpenAI 兼容统一客户端，内置延迟/Token/费用统计与 DeepSeek 稳定结构化输出自修复。"""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
        env_path: Path | str = DEFAULT_ENV_PATH,
        client: Any | None = None,
    ) -> None:
        if client is not None:
            self.base_url = (base_url or DEFAULT_BASE_URL).strip()
            self.model = (model or DEFAULT_MODEL).strip()
            self.timeout = float(timeout)
            self._client = client
        else:
            cfg = load_llm_config(
                api_key=api_key,
                base_url=base_url,
                model=model,
                timeout=timeout,
                env_path=env_path,
            )
            self.base_url = cfg.base_url
            self.model = cfg.model
            self.timeout = cfg.timeout
            self._client = OpenAI(
                api_key=cfg.api_key,
                base_url=cfg.base_url,
                timeout=cfg.timeout,
            )

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """执行一次标准 Chat Completions 请求，返回纯 JSON 友好结果与完整 Token/延迟/费用计量。"""
        target_model = (model or self.model).strip()
        kwargs: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "temperature": float(temperature),
        }
        if tools is not None:
            kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
        if response_format is not None:
            kwargs["response_format"] = response_format
        if max_tokens is not None:
            kwargs["max_tokens"] = int(max_tokens)

        t0 = time.perf_counter()
        resp = self._client.chat.completions.create(**kwargs)
        latency_sec = time.perf_counter() - t0

        choice = resp.choices[0]
        msg = choice.message
        content = getattr(msg, "content", None)
        if content is None:
            content = ""
        tool_calls = _serialize_tool_calls(getattr(msg, "tool_calls", None))

        # 组装可直接拼回多轮 messages 的标准 assistant 消息字典
        assistant_message: dict[str, Any] = {"role": "assistant", "content": content}
        if tool_calls:
            assistant_message["tool_calls"] = tool_calls

        usage = _extract_usage_dict(resp, target_model, latency_sec)
        return {
            "content": content,
            "tool_calls": tool_calls,
            "assistant_message": assistant_message,
            "finish_reason": getattr(choice, "finish_reason", None),
            "usage": usage,
        }

    def chat_structured(
        self,
        messages: list[dict[str, Any]],
        schema_cls: type[T],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        max_retries: int = 1,
        model: str | None = None,
    ) -> dict[str, Any]:
        """DeepSeek 推荐结构化输出：response_format=json_object + Schema 注入 + Pydantic 校验与自动纠错重试。"""
        schema_instruction = build_schema_instruction(schema_cls)
        working_messages = [dict(m) for m in messages]

        if working_messages and working_messages[0].get("role") == "system":
            base_sys = str(working_messages[0].get("content") or "").rstrip()
            working_messages[0]["content"] = f"{base_sys}\n\n{schema_instruction}"
        else:
            working_messages.insert(0, {"role": "system", "content": schema_instruction})

        usages: list[dict[str, Any]] = []
        last_error: Exception | None = None
        last_raw = ""

        for attempt in range(max(0, int(max_retries)) + 1):
            reply = self.chat(
                working_messages,
                response_format={"type": "json_object"},
                temperature=temperature,
                max_tokens=max_tokens,
                model=model,
            )
            usages.append(reply["usage"])
            last_raw = reply["content"]
            cleaned_json = _extract_json_text(last_raw)

            try:
                parsed = schema_cls.model_validate_json(cleaned_json)
                return {
                    "parsed": parsed,
                    "data": parsed.model_dump(),
                    "raw_content": last_raw,
                    "retries_used": attempt,
                    "usage": merge_usage(*usages),
                }
            except (ValidationError, ValueError) as exc:
                last_error = exc
                if attempt >= int(max_retries):
                    break
                # 将校验失败详情精准喂回模型，触发一次自动自修复重试
                working_messages.append({"role": "assistant", "content": last_raw})
                working_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "你上一次返回的 JSON 未通过 Pydantic 强类型校验，请仅输出修复后的合法 JSON 对象，"
                            f"不要添加额外文字。具体校验错误如下：\n{exc}"
                        ),
                    }
                )

        raise ValueError(
            f"结构化输出在 {int(max_retries) + 1} 次尝试后仍未通过 {schema_cls.__name__} 校验：{last_error}"
        ) from last_error


def create_llm_client(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 60.0,
    env_path: Path | str = DEFAULT_ENV_PATH,
) -> LLMClient:
    """工厂函数：基于 .env 与环境变量创建统一 LLMClient 实例。"""
    return LLMClient(
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout=timeout,
        env_path=env_path,
    )


def create_judge_llm_client(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    tested_model: str | None = None,
    timeout: float = 60.0,
    env_path: Path | str = DEFAULT_ENV_PATH,
) -> tuple[LLMClient, bool]:
    """工厂函数：创建 Rubric 裁判 LLMClient，并返回 `(client, same_family_judge)`。"""
    cfg, same_family = load_judge_llm_config(
        api_key=api_key,
        base_url=base_url,
        model=model,
        tested_model=tested_model,
        timeout=timeout,
        env_path=env_path,
    )
    client = LLMClient(
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        model=cfg.model,
        timeout=cfg.timeout,
    )
    return client, same_family
