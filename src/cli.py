"""EndoSafe-Agent 极简双入口命令行工具（Audit Mode 单点尽调 ＋ Discovery Mode 批量发现）。

使用示例：
  python -m src.cli audit --entity fenoprofen --type drug
  python -m src.cli audit --entity PROK1 --type target
  python -m src.cli audit --entity DKK1 --type target --use-mcp
  python -m src.cli discover --top-n 5 --exclude-woi-core
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any, Sequence

from .agent.llm_client import LLMClient
from .agent.runner import run_audit_mode, run_discovery_mode

_GRADE_ICON = {
    "PASS": "🟢 PASS",
    "CAUTION": "🟡 CAUTION",
    "RED_LINE_BLOCK": "🔴 RED_LINE_BLOCK",
}


def build_parser() -> argparse.ArgumentParser:
    """构建标准 argparse 双子命令解析器（audit / discover）。"""
    parser = argparse.ArgumentParser(
        prog="python -m src.cli",
        description="EndoSafe-Agent｜育龄期子宫内膜异位症保生育药物重定位与靶点安全审计 CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # --- 子命令 1：audit（单点尽调） ---
    p_audit = sub.add_parser(
        "audit",
        help="Audit Mode：对单个药物或人源基因靶点执行 4 步确定性安全审计与引用硬核验",
    )
    p_audit.add_argument("--entity", required=True, help="药物名称或人源基因符号（如 fenoprofen、PROK1）")
    p_audit.add_argument(
        "--type",
        dest="entity_type",
        choices=("auto", "drug", "target"),
        default="auto",
        help="实体类型（默认 auto 自动判定）",
    )
    p_audit.add_argument(
        "--use-mcp",
        action="store_true",
        help="启用 FastMCP stdio 子进程协议调用工具（默认进程内直调高速运行）",
    )
    p_audit.add_argument(
        "--save-dir",
        default=None,
        help="Markdown 卡片与 JSON Trace 输出目录（默认 output/reports/）",
    )
    p_audit.add_argument(
        "--no-guardrail",
        action="store_true",
        help="关闭程序级引用硬核验（仅用于消融实验对比）",
    )
    p_audit.add_argument(
        "--refresh",
        action="store_true",
        help="忽略本地冻结快照缓存，强制重新请求外部 API",
    )

    # --- 子命令 2：discover（批量发现） ---
    p_disc = sub.add_parser(
        "discover",
        help="Discovery Mode：按 LINCS / 自定义 CSV 候选榜批量审计并按 FS3 等级分层输出",
    )
    p_disc.add_argument(
        "--top-n",
        type=int,
        default=5,
        help="从候选榜中选取前 N 个药物执行完整安全审计（默认 5）",
    )
    p_disc.add_argument(
        "--exclude-woi-core",
        action="store_true",
        help="预先过滤掉在 LINCS 下调谱中命中 Tier 1 核心着床窗基因的候选药物",
    )
    p_disc.add_argument(
        "--lincs-csv",
        default=None,
        help="可选自定义候选表 CSV 路径（便于迁移至腺肌症/肌瘤等其他适应症）",
    )
    p_disc.add_argument(
        "--use-mcp",
        action="store_true",
        help="启用 FastMCP stdio 子进程协议调用工具",
    )
    p_disc.add_argument(
        "--save-dir",
        default=None,
        help="批量汇总表与逐药报告输出目录（默认 output/reports/discovery/）",
    )
    p_disc.add_argument(
        "--refresh",
        action="store_true",
        help="忽略本地冻结快照缓存，强制重新请求外部 API",
    )
    return parser


def _print_audit_summary(res: dict[str, Any]) -> None:
    grade = str(res.get("fs3_grade") or "CAUTION")
    icon = _GRADE_ICON.get(grade, grade)
    usage = res.get("token_usage") or {}
    hallucinated = res.get("hallucinated_ids") or []
    passed = bool(res.get("verification_passed"))
    sanitized = bool(res.get("guardrail_sanitized"))
    seal = (
        f"✅ PASSED (假引用=0, 核验引用={res.get('verified_citation_count', 0)}, 重试={res.get('retry_count', 0)})"
        if (passed and not sanitized)
        else (f"🛡️ SANITIZED & PASSED (假引用={len(hallucinated)})" if passed else f"⚠️ UNVERIFIED ({len(hallucinated)})")
    )

    print("=" * 72)
    print(f"EndoSafe-Agent [Audit Mode] ｜ {res.get('entity_name')} ({res.get('entity_type')})")
    print("-" * 72)
    print(f"  综合评级     : {icon}")
    print(f"  锁死模态     : {res.get('recommended_modality')}")
    print(f"  Tier 1 红线  : {', '.join(res.get('tier1_triggers') or []) or '无'}")
    print(f"  Tier 2 审慎  : {', '.join(res.get('tier2_triggers') or []) or '无'}")
    print(f"  引用硬核验   : {seal}")
    print(
        f"  计量统计     : model={usage.get('model') or 'N/A'} | "
        f"tokens={usage.get('total_tokens', 0)} | "
        f"latency={usage.get('latency_sec', 0.0)}s | "
        f"est_cost=${usage.get('estimated_cost_usd', 0.0)}"
    )
    print(f"  Markdown 卡片: {res.get('markdown_path')}")
    print(f"  JSON Trace   : {res.get('trace_path')}")
    print("=" * 72)


def _print_discovery_summary(res: dict[str, Any]) -> None:
    strat = res.get("stratified") or {}
    usage = res.get("token_usage") or {}
    print("=" * 72)
    print(
        f"EndoSafe-Agent [Discovery Mode] ｜ 共审计 {res.get('count', 0)} 个候选药 | "
        f"🟢 PASS={len(strat.get('PASS', []))} / 🟡 CAUTION={len(strat.get('CAUTION', []))} / "
        f"🔴 RED_LINE_BLOCK={len(strat.get('RED_LINE_BLOCK', []))}"
    )
    print("-" * 72)
    for row in res.get("summary_rows") or []:
        icon = _GRADE_ICON.get(row["fs3_grade"], row["fs3_grade"])
        print(
            f"  [Rank {str(row.get('lincs_adjusted_rank')):>4}] {row['drug_name']:<16} | "
            f"{icon:<20} | 模态={row['recommended_modality']:<35} | "
            f"假引用={len(row['hallucinated_ids'])} | tokens={row['total_tokens']}"
        )
    print("-" * 72)
    print(
        f"  累计计量     : tokens={usage.get('total_tokens', 0)} | "
        f"latency={usage.get('latency_sec', 0.0)}s | est_cost=${usage.get('estimated_cost_usd', 0.0)}"
    )
    print(f"  汇总 Markdown: {res.get('summary_markdown_path')}")
    print(f"  汇总 JSON    : {res.get('summary_json_path')}")
    print("=" * 72)


def main(
    argv: Sequence[str] | None = None,
    *,
    llm_client: LLMClient | None = None,
) -> int:
    """CLI 主入口（支持测试通过 argv 与 llm_client 注入进行 0 费用离线验收）。"""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "audit":
        res = run_audit_mode(
            entity_name=args.entity,
            entity_type=args.entity_type,
            save_dir=args.save_dir,
            use_mcp=bool(args.use_mcp),
            llm_client=llm_client,
            enable_guardrail=not bool(args.no_guardrail),
            refresh=bool(args.refresh),
        )
        _print_audit_summary(res)
        return 0

    if args.command == "discover":
        res = run_discovery_mode(
            top_n=int(args.top_n),
            exclude_woi_core_hit=bool(args.exclude_woi_core),
            lincs_csv=args.lincs_csv,
            save_dir=args.save_dir,
            use_mcp=bool(args.use_mcp),
            llm_client=llm_client,
            refresh=bool(args.refresh),
        )
        _print_discovery_summary(res)
        return 0

    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
