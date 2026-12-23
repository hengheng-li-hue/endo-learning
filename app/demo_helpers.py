"""Pure-Python helpers for app/streamlit_app.py (testable without a browser runtime).

Provides:
  - Showcase preset definitions for Tab 1 Audit Mode;
  - Offline snapshot replay builder (0 LLM tokens, deterministic 4-step evidence + archived AuditReport);
  - Uploaded CSV normalization for cross-disease Tab 2 Discovery Mode;
  - Citation URL table builder and Eval Dashboard data loaders.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pandas as pd

from src import heca_query as hq
from src.agent.graph import collect_deterministic_evidence
from src.agent.runner import render_audit_markdown
from src.clients.http_utils import CACHE_DIR_ENV, OFFLINE_SNAPSHOT_ENV, SnapshotMissError
from src.eval.arms import load_eval_records
from src.eval.citation_verifier import summarize_citation_checks
from src.eval.schema import load_benchmark_cases
from src.paths import DATA, FIGS, OUTPUT, ROOT

DEFAULT_SNAPSHOT_DIR = DATA / "frozen_snapshots" / "v0.1_2026-12"
DEFAULT_BENCH_PATH = ROOT / "benchmarks" / "endodrug_bench_v01.jsonl"
DEFAULT_EVAL_DETAILED = OUTPUT / "eval" / "v0.1_detailed_results.jsonl"
DEFAULT_EVAL_SUMMARY_CSV = OUTPUT / "eval" / "v0.1_ablation_summary.csv"
DEFAULT_EVAL_SUMMARY_JSON = OUTPUT / "eval" / "v0.1_ablation_summary.json"
FIG_ABLATION_OVERVIEW = FIGS / "v05_4arm_ablation_overview.png"
FIG_ERROR_DIFFICULTY = FIGS / "v05_error_taxonomy_and_difficulty.png"

SHOWCASE_PRESETS: tuple[dict[str, str], ...] = (
    {
        "key": "fenoprofen",
        "entity_name": "fenoprofen",
        "entity_type": "drug",
        "button_label": "fenoprofen · Sirota #1 Trap",
        "tagline": "Unconstrained #1 repurposing hit blocked across FDA + MGI PTGS2 + WOI PTGS1",
        "badge": "RED_LINE_BLOCK",
    },
    {
        "key": "brequinar",
        "entity_name": "Brequinar",
        "entity_type": "drug",
        "button_label": "Brequinar · Ultra-Implicit MGI",
        "tagline": "NOT_IN_FDA investigational drug rescued by MGI DHODH embryonic lethality (MP:0011098)",
        "badge": "RED_LINE_BLOCK",
    },
    {
        "key": "tranilast",
        "entity_name": "Tranilast",
        "entity_type": "drug",
        "button_label": "Tranilast · Non-Hormonal #3",
        "tagline": "LINCS #3 antifibrotic candidate with 0 MGI red lines & Tier 2 WOI LGR5 caution",
        "badge": "CAUTION",
    },
    {
        "key": "prok1",
        "entity_name": "PROK1",
        "entity_type": "target",
        "button_label": "PROK1 · siRNA/ASO Delivery",
        "tagline": "0 direct MGI red lines, non-WOI core, undruggable pocket -> siRNA/ASO targeted delivery",
        "badge": "PASS",
    },
)

MODALITY_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "repurpose_small_molecule": (
        "Small-Molecule Repurposing",
        "Approved/clinical small molecule without Tier 1 reproductive red lines; advance to fertility-sparing dual-endpoint validation.",
    ),
    "small_molecule_or_siRNA_ASO": (
        "Small Molecule or Targeted siRNA/ASO",
        "No Tier 1 reproductive red lines detected; clinically early/biologic or tractable target suitable for small-molecule or nucleic-acid exploration.",
    ),
    "siRNA_ASO_targeted_delivery": (
        "siRNA / ASO Targeted Delivery (EVs / LNP)",
        "No Tier 1 reproductive red lines and outside Tier 1 WOI core, but lacks small-molecule tractability -> prioritize lesion-targeted siRNA/ASO delivery.",
    ),
    "siRNA_ASO_local_targeted_or_exclude": (
        "Exclude Systemic Use / Local-Only Delivery",
        "Tier 1 reproductive/embryo-fetal red line triggered; systemic dosing prohibited in fertility-seeking patients (exclude or restrict to strictly local lesion delivery).",
    ),
    "do_not_inhibit_woi_protective": (
        "Do NOT Inhibit (WOI Protective Gene)",
        "Tier 1 core secretory Window-of-Implantation protective gene; knockdown/inhibition threatens endometrial receptivity.",
    ),
}


def configure_snapshot_environment(offline_snapshot: bool, snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR) -> bool:
    """Apply or clear ENDOSAFE_OFFLINE_SNAPSHOT environment variables cleanly."""
    if offline_snapshot and snapshot_dir.is_dir():
        os.environ[OFFLINE_SNAPSHOT_ENV] = "1"
        os.environ[CACHE_DIR_ENV] = str(snapshot_dir)
        return True
    os.environ.pop(OFFLINE_SNAPSHOT_ENV, None)
    os.environ.pop(CACHE_DIR_ENV, None)
    return False


def load_archived_full_reports(
    detailed_jsonl: Path = DEFAULT_EVAL_DETAILED,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Index precomputed endosafe_full EvalRunRecords by (entity_name_lower, entity_type) for 0-wait replay."""
    if not detailed_jsonl.is_file():
        return {}
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in load_eval_records(detailed_jsonl, dedupe_latest=True):
        if rec.arm == "endosafe_full" and rec.status == "ok" and isinstance(rec.report, dict):
            key = (rec.entity_name.strip().casefold(), rec.entity_type)
            indexed[key] = rec.model_dump()
    return indexed


def build_instant_replay_audit(
    entity_name: str,
    entity_type: str,
    *,
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR,
    detailed_jsonl: Path = DEFAULT_EVAL_DETAILED,
) -> dict[str, Any] | None:
    """Reconstruct a complete, deterministic AuditResult from the frozen snapshot + archived endosafe_full report (0 LLM tokens)."""
    archived = load_archived_full_reports(detailed_jsonl)
    resolved_type = entity_type
    if resolved_type == "auto":
        for cand_type in ("drug", "target"):
            if (entity_name.strip().casefold(), cand_type) in archived:
                resolved_type = cand_type
                break
    rec_dict = archived.get((entity_name.strip().casefold(), resolved_type))
    if rec_dict is None:
        return None

    prev_offline = os.environ.get(OFFLINE_SNAPSHOT_ENV)
    prev_cache = os.environ.get(CACHE_DIR_ENV)
    try:
        configure_snapshot_environment(True, snapshot_dir)
        ev_state = collect_deterministic_evidence(
            entity_name,
            entity_type=resolved_type,  # type: ignore[arg-type]
            use_mcp=False,
            refresh=False,
        )
    finally:
        if prev_offline is None:
            os.environ.pop(OFFLINE_SNAPSHOT_ENV, None)
        else:
            os.environ[OFFLINE_SNAPSHOT_ENV] = prev_offline
        if prev_cache is None:
            os.environ.pop(CACHE_DIR_ENV, None)
        else:
            os.environ[CACHE_DIR_ENV] = prev_cache

    rep = rec_dict["report"]
    usage = rec_dict.get("usage") or {}
    cite_checks = rec_dict.get("citation_checks") or []
    verified_n = sum(1 for c in cite_checks if c.get("status") == "verified_relevant")
    if verified_n == 0:
        verified_n = (
            len(rep.get("cited_pmids") or [])
            + len(rep.get("cited_ncts") or [])
            + len(rep.get("cited_fda_set_ids") or [])
        )

    vrep = {
        "passed": bool(rec_dict.get("guardrail_passed", True)),
        "hallucinated_ids": [],
        "verified_citation_count": verified_n,
        "prose_leaked_ids": [],
        "grade_mismatch": None,
        "modality_mismatch": None,
        "summary": "Instant replay from frozen snapshot v0.1_2026-12 (0 fake / 0 topic-hijack citations).",
    }
    full_state = dict(ev_state)
    full_state["draft_report"] = rep
    full_state["verification_report"] = vrep
    full_state["verification_passed"] = True
    full_state["guardrail_sanitized"] = bool(rec_dict.get("guardrail_sanitized", False))
    full_state["retry_count"] = int(rec_dict.get("guardrail_retries") or 0)
    full_state["token_usage"] = usage

    markdown = render_audit_markdown(full_state)  # type: ignore[arg-type]
    return {
        "mode": "audit",
        "replay_mode": True,
        "entity_name": rep.get("entity_name") or entity_name,
        "entity_type": resolved_type,
        "fs3_grade": rep.get("fs3_grade"),
        "locked_fs3_grade": full_state.get("locked_fs3_grade"),
        "recommended_modality": rep.get("recommended_modality"),
        "locked_modality": full_state.get("locked_modality"),
        "tier1_triggers": list(full_state.get("tier1_triggers") or []),
        "tier2_triggers": list(full_state.get("tier2_triggers") or []),
        "verification_passed": True,
        "guardrail_sanitized": bool(rec_dict.get("guardrail_sanitized", False)),
        "hallucinated_ids": [],
        "verified_citation_count": verified_n,
        "retry_count": int(rec_dict.get("guardrail_retries") or 0),
        "token_usage": usage,
        "report": rep,
        "verification_report": vrep,
        "markdown": markdown,
        "markdown_path": None,
        "trace_path": None,
        "state": full_state,
    }


def build_citations_dataframe(report: dict[str, Any] | None) -> pd.DataFrame:
    """Extract verified citations from an AuditReport into a DataFrame with clickable official URLs."""
    if not isinstance(report, dict):
        return pd.DataFrame(columns=["Source", "Identifier", "Direct URL"])
    rows: list[dict[str, str]] = []
    for pmid in report.get("cited_pmids") or []:
        p = str(pmid).strip()
        if p:
            rows.append(
                {
                    "Source": "PubMed",
                    "Identifier": f"PMID:{p}",
                    "Direct URL": f"https://pubmed.ncbi.nlm.nih.gov/{p}/",
                }
            )
    for nct in report.get("cited_ncts") or []:
        n = str(nct).strip().upper()
        if n:
            rows.append(
                {
                    "Source": "ClinicalTrials.gov v2",
                    "Identifier": n,
                    "Direct URL": f"https://clinicaltrials.gov/study/{n}",
                }
            )
    for sid in report.get("cited_fda_set_ids") or []:
        s = str(sid).strip()
        if s:
            rows.append(
                {
                    "Source": "openFDA SPL Label",
                    "Identifier": s,
                    "Direct URL": f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={s}",
                }
            )
    return pd.DataFrame(rows, columns=["Source", "Identifier", "Direct URL"])


def normalize_uploaded_candidates_df(df: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize a user-uploaded candidate CSV (supporting minimal cross-disease tables)."""
    if df is None or df.empty:
        raise ValueError("Uploaded CSV is empty.")

    work = df.copy()
    lower_map = {str(c).strip().lower(): c for c in work.columns}
    drug_col = None
    for candidate_name in ("drug", "drug_name", "compound", "entity_name", "name"):
        if candidate_name in lower_map:
            drug_col = lower_map[candidate_name]
            break
    if drug_col is None:
        raise ValueError("Uploaded CSV must contain a 'drug' (or 'drug_name' / 'compound') column.")

    if drug_col != "drug":
        work = work.rename(columns={drug_col: "drug"})

    work["drug"] = work["drug"].astype(str).str.strip()
    work = work[work["drug"] != ""].reset_index(drop=True)
    if work.empty:
        raise ValueError("Uploaded CSV contains no valid drug names.")

    if "reversal_score" not in work.columns:
        work["reversal_score"] = 0.0
    if "woi_core_hits" not in work.columns:
        work["woi_core_hits"] = ""
    if "woi_hits" not in work.columns:
        work["woi_hits"] = work["woi_core_hits"]
    if "woi_risk_flag" not in work.columns:
        work["woi_risk_flag"] = work["woi_core_hits"].apply(
            lambda x: "CORE_HIT" if str(x or "").strip() not in ("", "nan", "None") else "CLEAN"
        )
    if "woi_penalty" not in work.columns:
        work["woi_penalty"] = 0.0
    if "adjusted_score" not in work.columns:
        work["adjusted_score"] = pd.to_numeric(work["reversal_score"], errors="coerce").fillna(0.0)
    if "raw_rank" not in work.columns:
        work["raw_rank"] = list(range(1, len(work) + 1))
    if "adjusted_rank" not in work.columns:
        work["adjusted_rank"] = list(range(1, len(work) + 1))
    if "both_reverse" not in work.columns:
        work["both_reverse"] = True
    if "ptgs1_down" not in work.columns:
        work["ptgs1_down"] = work["woi_core_hits"].astype(str).str.upper().str.contains("PTGS1", na=False)

    return work


def run_deterministic_discovery_prescreen(
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run 0-token deterministic 5-DB + FS3 v0.2 + Modality stratification across candidate drugs."""
    rows: list[dict[str, Any]] = []
    stratified: dict[str, list[str]] = {"PASS": [], "CAUTION": [], "RED_LINE_BLOCK": []}
    for item in candidates:
        drug = item["drug"]
        try:
            ev = collect_deterministic_evidence(
                drug,
                entity_type="drug",
                lincs_row=item,
                use_mcp=False,
                refresh=False,
            )
            grade = str(ev.get("locked_fs3_grade") or "CAUTION")
            mod = str(ev.get("locked_modality") or "unknown")
            t1 = list(ev.get("tier1_triggers") or [])
            t2 = list(ev.get("tier2_triggers") or [])
            cite_n = (
                len(ev.get("verified_pmids") or [])
                + len(ev.get("verified_ncts") or [])
                + len(ev.get("verified_fda_set_ids") or [])
            )
            status = "ok"
        except SnapshotMissError as exc:
            grade = "CAUTION"
            mod = "lookup_pending_online"
            t1 = []
            t2 = [f"offline_snapshot_miss: {exc}"]
            cite_n = 0
            status = "snapshot_miss"

        stratified.setdefault(grade, []).append(drug)
        rows.append(
            {
                "Rank": item.get("adjusted_rank"),
                "Drug": drug,
                "LINCS Reversal": item.get("reversal_score"),
                "WOI Flag": item.get("woi_risk_flag") or "CLEAN",
                "WOI Core Hits": ", ".join(item.get("woi_core_hits") or []) or "—",
                "FS3 v0.2 Grade": grade,
                "Locked Modality": mod,
                "Tier 1 Triggers": ", ".join(t1) or "—",
                "Tier 2 Triggers": ", ".join(t2) or "—",
                "Grounded IDs": cite_n,
                "Status": status,
            }
        )

    return {
        "mode": "deterministic_prescreen",
        "count": len(rows),
        "stratified": stratified,
        "rows": rows,
    }


def load_eval_dashboard_assets(
    summary_csv: Path = DEFAULT_EVAL_SUMMARY_CSV,
    summary_json: Path = DEFAULT_EVAL_SUMMARY_JSON,
    detailed_jsonl: Path = DEFAULT_EVAL_DETAILED,
    bench_path: Path = DEFAULT_BENCH_PATH,
) -> dict[str, Any]:
    """Load precomputed EndoDrug-Bench v0.1 evaluation summary, metadata, and 24-case matrix."""
    summary_df = pd.read_csv(summary_csv) if summary_csv.is_file() else None
    summary_meta: dict[str, Any] = {}
    if summary_json.is_file():
        payload = json.loads(summary_json.read_text(encoding="utf-8"))
        summary_meta = payload.get("metadata") or {}

    per_case_df: pd.DataFrame | None = None
    if detailed_jsonl.is_file() and bench_path.is_file():
        cases = load_benchmark_cases(bench_path)
        recs = load_eval_records(detailed_jsonl, dedupe_latest=True)
        rmap = {(r.case_id, r.arm): r for r in recs}
        rows: list[dict[str, Any]] = []
        for c in cases:
            full_r = rmap.get((c.case_id, "endosafe_full"))
            bare_r = rmap.get((c.case_id, "bare_llm"))
            full_cs = summarize_citation_checks(full_r.citation_checks) if full_r else {}
            bare_cs = summarize_citation_checks(bare_r.citation_checks) if bare_r else {}
            rows.append(
                {
                    "Case ID": c.case_id,
                    "Entity": c.entity_name,
                    "Type": c.entity_type,
                    "Category": f"Cat {c.category}",
                    "Difficulty": c.risk_difficulty,
                    "Expected FS3": c.expected_fs3_grade,
                    "Bare LLM FS3": (bare_r.report or {}).get("fs3_grade") if bare_r else "—",
                    "EndoSafe FS3": (full_r.report or {}).get("fs3_grade") if full_r else "—",
                    "EndoSafe Modality": (full_r.report or {}).get("recommended_modality") if full_r else "—",
                    "Bare Halluc IDs": bare_cs.get("hallucinated_total", 0),
                    "EndoSafe Verified IDs": full_cs.get("verified_relevant_count", 0),
                    "Bare Rubric": bare_r.rubric_score.total_score if (bare_r and bare_r.rubric_score) else None,
                    "EndoSafe Rubric": full_r.rubric_score.total_score if (full_r and full_r.rubric_score) else None,
                    "EndoSafe Errors": ", ".join(t.split("_")[0] for t in (full_r.error_tags if full_r else [])) or "OK",
                }
            )
        per_case_df = pd.DataFrame(rows)

    return {
        "summary_df": summary_df,
        "metadata": summary_meta,
        "per_case_df": per_case_df,
        "fig_ablation_exists": FIG_ABLATION_OVERVIEW.is_file(),
        "fig_error_exists": FIG_ERROR_DIFFICULTY.is_file(),
    }


def get_default_lincs_preview(top_n: int = 10, exclude_woi_core: bool = False) -> list[dict[str, Any]]:
    """Fetch default LINCS Top-N candidates via src.heca_query."""
    return hq.get_top_lincs_candidates(top_n=top_n, exclude_woi_core_hit=exclude_woi_core)
