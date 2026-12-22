"""EndoSafe-Agent 双入口主调度器（Audit Mode 单点尽调 + Discovery Mode 批量发现）。

职责：
  1. run_audit_mode：对任意药物或基因靶点执行 4 步确定性状态机 + 程序级引用硬核验，
     自动渲染人类可读 Markdown 立项尽调卡片并同步落盘完整 JSON Trace 至 output/reports/；
  2. run_discovery_mode：读取 LINCS/自定义 CSV 候选榜（支持未来零改码迁移至腺肌症/肌瘤数据），
     批量执行保生育审计与引用硬核验，输出按 FS3 等级分层的总表与逐药卡片。
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Literal

from .. import heca_query as hq
from ..paths import ROOT
from .graph import run_audit_graph
from .llm_client import LLMClient, merge_usage
from .state import AuditState

DEFAULT_REPORTS_DIR = ROOT / "output" / "reports"

_GRADE_BADGE = {
    "PASS": "🟢 PASS（未触发 Tier 1/2 硬红线，可优先推进）",
    "CAUTION": "🟡 CAUTION（存在审慎警示或证据缺口，需湿实验定向核查）",
    "RED_LINE_BLOCK": "🔴 RED_LINE_BLOCK（命中 Tier 1 生殖/胚胎硬红线，禁止育龄期全身性推进）",
}


def _slugify(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "entity").strip()).strip("_")
    return clean.lower() or "entity"


def render_audit_markdown(state: AuditState) -> str:
    """将完整终态 AuditState 渲染为结构清晰、带真实超链接与核验印章的 Markdown 立项尽调卡片。"""
    rep = state.get("draft_report") or {}
    vrep = state.get("verification_report") or {}
    usage = state.get("token_usage") or {}
    traces = state.get("trace") or []

    entity = rep.get("entity_name") or state.get("entity_name") or "Unknown"
    etype = rep.get("entity_type") or state.get("entity_type") or "drug"
    grade = rep.get("fs3_grade") or state.get("locked_fs3_grade") or "CAUTION"
    modality = rep.get("recommended_modality") or state.get("locked_modality") or "unknown"
    badge = _GRADE_BADGE.get(grade, grade)

    sanitized = bool(state.get("guardrail_sanitized", False))
    passed = bool(state.get("verification_passed", False))
    hallucinated_n = len(vrep.get("hallucinated_ids") or [])
    retries_used = int(state.get("retry_count") or 0)
    if passed and not sanitized:
        seal = f"✅ **Programmatic Citation Guardrail PASSED**｜假引用数：`{hallucinated_n}`｜自愈重试：`{retries_used}` 次"
    elif passed and sanitized:
        seal = f"🛡️ **Guardrail Sanitized & Verified**｜已自动清洗未接地编号，最终假引用数：`{hallucinated_n}`"
    else:
        seal = f"⚠️ **Guardrail 未启用或待核验**｜当前假引用数：`{hallucinated_n}`"

    t1 = ", ".join(state.get("tier1_triggers") or []) or "无"
    t2 = ", ".join(state.get("tier2_triggers") or []) or "无"
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        f"# EndoSafe-Agent 保生育立项尽调卡片：{entity}",
        "",
        f"> **综合评级**：{badge}  ",
        f"> **实体类型**：`{etype}` ｜ **运行模式**：`{state.get('mode', 'audit')}` ｜ **后端**：`{'FastMCP stdio' if state.get('use_mcp') else 'In-Process'}` ｜ **生成时间**：{now_str}  ",
        f"> **确定性锁死模态**：`{modality}`  ",
        f"> **Tier 1 硬红线触发**：`{t1}` ｜ **Tier 2 审慎触发**：`{t2}`  ",
        f"> **引用硬核验印章**：{seal}",
        "",
        "---",
        "",
        "## 1. 作用机制、人源靶点与 HECA 单细胞/着床窗溯源",
        rep.get("mechanism_summary") or "（无）",
        "",
        "## 2. 历史及在研内异症临床试验进展",
        rep.get("clinical_trial_status") or "（无）",
        "",
        "## 3. 生殖与胚胎发育安全性评估（FS3 v0.2）",
        rep.get("repro_safety_assessment") or "（无）",
        "",
        "## 4. 模态分流与下一步可执行湿实验 / 递送方案",
        f"- **确定性锁死治疗模态**：`{modality}`",
        "",
        rep.get("wet_lab_recommendation") or "（无）",
        "",
        "---",
        "",
        "## 5. 经程序级白名单核验的外部证据溯源表（Verified Citations）",
        "",
        "| 证据源 | 经核验编号 | 官方直达链接 |",
        "| :--- | :--- | :--- |",
    ]

    cited_pmids = rep.get("cited_pmids") or []
    cited_ncts = rep.get("cited_ncts") or []
    cited_sets = rep.get("cited_fda_set_ids") or []

    if cited_pmids:
        for pmid in cited_pmids:
            lines.append(f"| PubMed | `PMID:{pmid}` | <https://pubmed.ncbi.nlm.nih.gov/{pmid}/> |")
    if cited_ncts:
        for nct in cited_ncts:
            lines.append(f"| ClinicalTrials.gov v2 | `{nct}` | <https://clinicaltrials.gov/study/{nct}> |")
    if cited_sets:
        for sid in cited_sets:
            lines.append(
                f"| openFDA SPL Label | `{sid}` | <https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={sid}> |"
            )
    if not (cited_pmids or cited_ncts or cited_sets):
        lines.append("| — | 本轮报告未引用外部编号（或对应库无记录） | — |")

    lines.extend(["", "## 6. 局限性与待湿实验确认的不确定项", ""])
    lims = rep.get("limitations_and_uncertainties") or []
    if lims:
        for item in lims:
            lines.append(f"- {item}")
    else:
        lines.append("- 无额外记录。")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 7. 全链路执行 Trace 与成本计量",
            "",
            f"- **模型**：`{usage.get('model') or 'N/A'}` ｜ **LLM 调用**：`{usage.get('calls', 0)}` 次 ｜ "
            f"**总 Tokens**：`{usage.get('total_tokens', 0)}`（prompt `{usage.get('prompt_tokens', 0)}` / completion `{usage.get('completion_tokens', 0)}`）｜ "
            f"**LLM 延迟**：`{usage.get('latency_sec', 0.0)}s` ｜ **估算费用**：`${usage.get('estimated_cost_usd', 0.0)}`",
            f"- **工具白名单总量**：PMIDs `{len(state.get('verified_pmids') or [])}` ｜ NCTs `{len(state.get('verified_ncts') or [])}` ｜ FDA set_ids `{len(state.get('verified_fda_set_ids') or [])}` ｜ ChEMBL IDs `{len(state.get('verified_chembl_ids') or [])}`",
            "",
            "| 步骤 | 工具 / 模块 | 状态 | 耗时(s) | 摘要 |",
            "| :--- | :--- | :---: | :---: | :--- |",
        ]
    )
    for tr in traces:
        summary_safe = str(tr.get("summary") or "").replace("|", "\\|")
        lines.append(
            f"| `{tr.get('step_name')}` | `{tr.get('tool_name')}` | `{tr.get('status')}` | "
            f"{tr.get('latency_sec', 0.0)} | {summary_safe} |"
        )

    return "\n".join(lines) + "\n"


def run_audit_mode(
    entity_name: str,
    entity_type: Literal["auto", "drug", "target"] = "auto",
    save_dir: str | None = None,
    *,
    mode: Literal["audit", "discovery"] = "audit",
    lincs_row: dict[str, Any] | None = None,
    use_mcp: bool = False,
    llm_client: LLMClient | None = None,
    enable_guardrail: bool = True,
    max_verification_retries: int = 2,
    save_outputs: bool = True,
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
    max_targets_to_audit: int = 3,
) -> dict[str, Any]:
    """Audit Mode 单点尽调入口：执行 4 步状态机 + 引用硬核验，自动生成 Markdown 卡片与 JSON Trace。"""
    state = run_audit_graph(
        entity_name=entity_name,
        entity_type=entity_type,
        mode=mode,
        lincs_row=lincs_row,
        use_mcp=use_mcp,
        llm_client=llm_client,
        enable_guardrail=enable_guardrail,
        max_verification_retries=max_verification_retries,
        refresh=refresh,
        max_pubmed=max_pubmed,
        max_trials=max_trials,
        max_targets_to_audit=max_targets_to_audit,
    )
    markdown = render_audit_markdown(state)
    rep = state.get("draft_report") or {}
    vrep = state.get("verification_report") or {}

    md_path_str: str | None = None
    json_path_str: str | None = None
    if save_outputs:
        out_dir = Path(save_dir) if save_dir is not None else DEFAULT_REPORTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        slug = _slugify(f"{state.get('entity_type', 'entity')}_{entity_name}")
        md_path = out_dir / f"{slug}_audit_card.md"
        json_path = out_dir / f"{slug}_trace.json"
        md_path.write_text(markdown, encoding="utf-8")
        json_path.write_text(
            json.dumps(dict(state), ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        md_path_str = str(md_path)
        json_path_str = str(json_path)

    return {
        "mode": mode,
        "entity_name": rep.get("entity_name") or state.get("entity_name"),
        "entity_type": state.get("entity_type"),
        "fs3_grade": rep.get("fs3_grade"),
        "locked_fs3_grade": state.get("locked_fs3_grade"),
        "recommended_modality": rep.get("recommended_modality"),
        "locked_modality": state.get("locked_modality"),
        "tier1_triggers": list(state.get("tier1_triggers") or []),
        "tier2_triggers": list(state.get("tier2_triggers") or []),
        "verification_passed": bool(state.get("verification_passed", False)),
        "guardrail_sanitized": bool(state.get("guardrail_sanitized", False)),
        "hallucinated_ids": list(vrep.get("hallucinated_ids") or []),
        "verified_citation_count": int(vrep.get("verified_citation_count") or 0),
        "retry_count": int(state.get("retry_count") or 0),
        "token_usage": dict(state.get("token_usage") or {}),
        "report": rep,
        "verification_report": vrep,
        "markdown": markdown,
        "markdown_path": md_path_str,
        "trace_path": json_path_str,
        "state": dict(state),
    }


def _render_discovery_summary_markdown(
    summary_rows: list[dict[str, Any]],
    stratified: dict[str, list[str]],
    total_usage: dict[str, Any],
) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# EndoSafe-Agent Discovery Mode 批量保生育安全筛查汇总",
        "",
        f"> **生成时间**：{now_str} ｜ **审计候选数**：`{len(summary_rows)}` ｜ "
        f"**分层统计**：🟢 PASS `{len(stratified['PASS'])}` / 🟡 CAUTION `{len(stratified['CAUTION'])}` / 🔴 RED_LINE_BLOCK `{len(stratified['RED_LINE_BLOCK'])}`  ",
        f"> **累计 Token**：`{total_usage.get('total_tokens', 0)}` ｜ **总 LLM 延迟**：`{total_usage.get('latency_sec', 0.0)}s`",
        "",
        "| LINCS 排名 | 候选药物 | FS3 评级 | 锁死治疗模态 | 假引用数 | 核验状态 | Tokens | 尽调卡片 |",
        "| :---: | :--- | :---: | :--- | :---: | :---: | :---: | :--- |",
    ]
    for r in summary_rows:
        card_name = Path(r["markdown_path"]).name if r.get("markdown_path") else "—"
        lines.append(
            f"| {r.get('lincs_adjusted_rank', '—')} | **{r['drug_name']}** | `{r['fs3_grade']}` | "
            f"`{r['recommended_modality']}` | {len(r['hallucinated_ids'])} | "
            f"{'✅ PASS' if r['verification_passed'] else '⚠️ FAIL'} | "
            f"{r['total_tokens']} | `{card_name}` |"
        )
    return "\n".join(lines) + "\n"


def run_discovery_mode(
    top_n: int = 5,
    exclude_woi_core_hit: bool = False,
    lincs_csv: str | None = None,
    save_dir: str | None = None,
    *,
    use_mcp: bool = False,
    llm_client: LLMClient | None = None,
    enable_guardrail: bool = True,
    max_verification_retries: int = 2,
    save_outputs: bool = True,
    refresh: bool = False,
    max_pubmed: int = 5,
    max_trials: int = 10,
) -> dict[str, Any]:
    """Discovery Mode 批量发现入口：读取 LINCS/自定义 CSV Top 候选，批量审计并按 FS3 等级分层输出。"""
    candidates = hq.get_top_lincs_candidates(
        top_n=int(top_n),
        exclude_woi_core_hit=bool(exclude_woi_core_hit),
        lincs_csv=lincs_csv,
    )
    out_dir = Path(save_dir) if save_dir is not None else (DEFAULT_REPORTS_DIR / "discovery")

    items: list[dict[str, Any]] = []
    summary_rows: list[dict[str, Any]] = []
    stratified: dict[str, list[str]] = {"PASS": [], "CAUTION": [], "RED_LINE_BLOCK": []}
    usages: list[dict[str, Any]] = []

    for row in candidates:
        drug = row["drug"]
        res = run_audit_mode(
            drug,
            entity_type="drug",
            save_dir=str(out_dir),
            mode="discovery",
            lincs_row=row,
            use_mcp=use_mcp,
            llm_client=llm_client,
            enable_guardrail=enable_guardrail,
            max_verification_retries=max_verification_retries,
            save_outputs=save_outputs,
            refresh=refresh,
            max_pubmed=max_pubmed,
            max_trials=max_trials,
        )
        items.append(res)
        usages.append(res["token_usage"])
        grade = res["fs3_grade"] or "CAUTION"
        stratified.setdefault(grade, []).append(drug)
        summary_rows.append(
            {
                "drug_name": drug,
                "lincs_adjusted_rank": row.get("adjusted_rank"),
                "lincs_reversal_score": row.get("reversal_score"),
                "woi_risk_flag": row.get("woi_risk_flag"),
                "fs3_grade": grade,
                "recommended_modality": res["recommended_modality"],
                "tier1_triggers": res["tier1_triggers"],
                "tier2_triggers": res["tier2_triggers"],
                "verification_passed": res["verification_passed"],
                "guardrail_sanitized": res["guardrail_sanitized"],
                "hallucinated_ids": res["hallucinated_ids"],
                "total_tokens": int(res["token_usage"].get("total_tokens") or 0),
                "markdown_path": res["markdown_path"],
                "trace_path": res["trace_path"],
            }
        )

    total_usage = merge_usage(*usages)
    summary_md = _render_discovery_summary_markdown(summary_rows, stratified, total_usage)

    summary_md_path: str | None = None
    summary_json_path: str | None = None
    if save_outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        md_p = out_dir / "discovery_summary.md"
        js_p = out_dir / "discovery_summary.json"
        md_p.write_text(summary_md, encoding="utf-8")
        js_p.write_text(
            json.dumps(
                {
                    "top_n": int(top_n),
                    "exclude_woi_core_hit": bool(exclude_woi_core_hit),
                    "lincs_csv": str(lincs_csv) if lincs_csv else None,
                    "stratified": stratified,
                    "summary_rows": summary_rows,
                    "token_usage": total_usage,
                },
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ),
            encoding="utf-8",
        )
        summary_md_path = str(md_p)
        summary_json_path = str(js_p)

    return {
        "mode": "discovery",
        "count": len(summary_rows),
        "stratified": stratified,
        "summary_rows": summary_rows,
        "token_usage": total_usage,
        "summary_markdown": summary_md,
        "summary_markdown_path": summary_md_path,
        "summary_json_path": summary_json_path,
        "items": items,
    }
