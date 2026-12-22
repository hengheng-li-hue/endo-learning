"""官方 MCP Python SDK 客户端桥接器：通过 stdio 子进程拉起 EndoSafe-MCP 并执行标准协议调用。

同时支持：
- 异步上下文管理器 AsyncMCPToolClient（单次会话复用一个子进程，高效批量调用）；
- 同步便捷函数 list_mcp_tools_sync / call_mcp_tool_sync / run_mcp_batch_sync
  （自动兼容 Jupyter 已运行的事件循环与普通脚本/pytest 环境）。
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..paths import ROOT

DEFAULT_SERVER_MODULE = "src.mcp_server.server"


def build_server_params(
    *,
    python_executable: str | None = None,
    server_module: str = DEFAULT_SERVER_MODULE,
    cwd: Path | str = ROOT,
) -> StdioServerParameters:
    """构建标准 stdio MCP 服务器启动参数（默认指向当前 .venv 解释器与仓库根目录）。"""
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    return StdioServerParameters(
        command=python_executable or sys.executable,
        args=["-m", server_module],
        cwd=str(Path(cwd).resolve()),
        env=env,
    )


def decode_mcp_tool_result(result: Any) -> Any:
    """将官方 MCP CallToolResult 解码为纯 Python dict / list 对象（兼容 MCP SDK v2 蛇形命名与 v1）。"""
    is_err = getattr(result, "is_error", None)
    if is_err is None:
        is_err = getattr(result, "isError", False)
    if is_err:
        text_parts = [
            getattr(block, "text", str(block))
            for block in (getattr(result, "content", None) or [])
        ]
        raise RuntimeError(f"MCP 工具调用返回错误: {' '.join(text_parts)}")

    # 优先从 TextContent 解码原始 JSON，确保 list 与 dict 均保留准确原生结构
    content_blocks = getattr(result, "content", None) or []
    text_chunks = [
        block.text
        for block in content_blocks
        if getattr(block, "type", None) == "text" and isinstance(getattr(block, "text", None), str)
    ]
    if text_chunks:
        joined = "\n".join(text_chunks).strip()
        if joined:
            try:
                return json.loads(joined)
            except json.JSONDecodeError:
                return joined

    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured.keys()) == {"result"}:
            return structured["result"]
        return structured

    return None


class AsyncMCPToolClient:
    """基于官方 mcp.client.stdio + ClientSession 的异步 MCP 会话客户端。"""

    def __init__(
        self,
        *,
        python_executable: str | None = None,
        server_module: str = DEFAULT_SERVER_MODULE,
        cwd: Path | str = ROOT,
    ) -> None:
        self._server_params = build_server_params(
            python_executable=python_executable,
            server_module=server_module,
            cwd=cwd,
        )
        self._stack: AsyncExitStack | None = None
        self.session: ClientSession | None = None

    async def __aenter__(self) -> AsyncMCPToolClient:
        self._stack = AsyncExitStack()
        read_stream, write_stream = await self._stack.enter_async_context(
            stdio_client(self._server_params)
        )
        self.session = await self._stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )
        await self.session.initialize()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = None
        self.session = None

    def _require_session(self) -> ClientSession:
        if self.session is None:
            raise RuntimeError("请先通过 `async with AsyncMCPToolClient() as client:` 建立连接。")
        return self.session

    async def list_tools(self) -> list[dict[str, Any]]:
        """通过 MCP 协议列出服务端注册的全部工具名称、描述与 JSON Input Schema。"""
        session = self._require_session()
        resp = await session.list_tools()
        tools: list[dict[str, Any]] = []
        for t in resp.tools:
            schema = getattr(t, "input_schema", None)
            if schema is None:
                schema = getattr(t, "inputSchema", None)
            tools.append(
                {
                    "name": t.name,
                    "description": (t.description or "").strip(),
                    "input_schema": dict(schema or {}),
                }
            )
        return tools

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """通过真实 MCP stdio 协议调用指定工具并自动解码为纯 Python 对象。"""
        session = self._require_session()
        raw_result = await session.call_tool(tool_name, arguments=arguments or {})
        return decode_mcp_tool_result(raw_result)


def _run_coro_sync(coro: Any) -> Any:
    """在普通脚本和 Jupyter 已运行事件循环中均能安全执行异步协程。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def list_mcp_tools_sync(
    *,
    python_executable: str | None = None,
    server_module: str = DEFAULT_SERVER_MODULE,
    cwd: Path | str = ROOT,
) -> list[dict[str, Any]]:
    """同步便捷入口：拉起 EndoSafe-MCP 子进程并返回全部注册工具清单。"""

    async def _go() -> list[dict[str, Any]]:
        async with AsyncMCPToolClient(
            python_executable=python_executable,
            server_module=server_module,
            cwd=cwd,
        ) as client:
            return await client.list_tools()

    return _run_coro_sync(_go())


def call_mcp_tool_sync(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    python_executable: str | None = None,
    server_module: str = DEFAULT_SERVER_MODULE,
    cwd: Path | str = ROOT,
) -> Any:
    """同步便捷入口：拉起 EndoSafe-MCP 子进程执行单次工具调用。"""

    async def _go() -> Any:
        async with AsyncMCPToolClient(
            python_executable=python_executable,
            server_module=server_module,
            cwd=cwd,
        ) as client:
            return await client.call_tool(tool_name, arguments=arguments)

    return _run_coro_sync(_go())


def run_mcp_batch_sync(
    calls: list[tuple[str, dict[str, Any]]],
    *,
    python_executable: str | None = None,
    server_module: str = DEFAULT_SERVER_MODULE,
    cwd: Path | str = ROOT,
) -> dict[str, Any]:
    """同步批量入口：复用单个 MCP 子进程会话依次获取工具列表并执行多组工具调用。"""

    async def _go() -> dict[str, Any]:
        async with AsyncMCPToolClient(
            python_executable=python_executable,
            server_module=server_module,
            cwd=cwd,
        ) as client:
            tools = await client.list_tools()
            results: list[dict[str, Any]] = []
            for name, args in calls:
                payload = await client.call_tool(name, arguments=args)
                results.append({"tool_name": name, "arguments": args, "result": payload})
            return {"tools": tools, "results": results}

    return _run_coro_sync(_go())
