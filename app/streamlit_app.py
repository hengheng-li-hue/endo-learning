"""EndoSafe-Agent v0.5.0 · 3-Tab Interactive Web Demo (Audit Mode | Discovery Mode | Eval Dashboard).

Launch locally:
    streamlit run app/streamlit_app.py

Launch via Docker:
    docker compose up   # -> http://localhost:8501
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from typing import Any

import pandas as pd
import streamlit as st

# Ensure repository root is importable regardless of working directory
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.demo_helpers import (  # noqa: E402
    DEFAULT_SNAPSHOT_DIR,
    FIG_ABLATION_OVERVIEW,
    FIG_ERROR_DIFFICULTY,
    MODALITY_DESCRIPTIONS,
    SHOWCASE_PRESETS,
    build_citations_dataframe,
    build_instant_replay_audit,
    configure_snapshot_environment,
    get_default_lincs_preview,
    load_archived_full_reports,
    load_eval_dashboard_assets,
    normalize_uploaded_candidates_df,
    run_deterministic_discovery_prescreen,
)
from src import heca_query as hq  # noqa: E402
from src.agent import (  # noqa: E402
    has_valid_llm_api_key,
    load_llm_config,
    run_audit_mode,
    run_discovery_mode,
)

# ---------------------------------------------------------------------------
# Page Configuration & Clean Clinical-Biotech Custom CSS
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="EndoSafe-Agent v0.5 | Fertility-Preserving Drug & Target Audit",
    page_icon="🧬",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container { padding-top: 1.4rem; padding-bottom: 2.2rem; max-width: 1320px; }
      .hero-banner {
        background: linear-gradient(125deg, #0F172A 0%, #115E59 62%, #0D9488 100%);
        color: #FFFFFF;
        border-radius: 14px;
        padding: 1.25rem 1.6rem;
        margin-bottom: 1.1rem;
      }
      .hero-title { font-size: 1.65rem; font-weight: 700; margin: 0 0 0.25rem 0; letter-spacing: -0.01em; }
      .hero-sub { font-size: 0.94rem; color: #CCFBF1; margin: 0; line-height: 1.45; }
      .hero-pills { margin-top: 0.65rem; display: flex; flex-wrap: wrap; gap: 0.45rem; }
      .hero-pill {
        background: rgba(255, 255, 255, 0.14);
        border: 1px solid rgba(255, 255, 255, 0.24);
        color: #F0FDFA;
        border-radius: 999px;
        padding: 0.16rem 0.68rem;
        font-size: 0.77rem;
        font-weight: 600;
      }
      .verdict-box {
        border-radius: 12px;
        padding: 1.05rem 1.3rem;
        margin: 0.65rem 0 0.9rem 0;
        border-left: 6px solid;
      }
      .verdict-pass { background: #ECFDF5; border-color: #059669; color: #064E3B; }
      .verdict-caution { background: #FFFBEB; border-color: #D97706; color: #78350F; }
      .verdict-block { background: #FEF2F2; border-color: #DC2626; color: #7F1D1D; }
      .verdict-heading { font-size: 1.25rem; font-weight: 700; margin: 0 0 0.3rem 0; }
      .verdict-meta { font-size: 0.88rem; margin: 0.15rem 0; }
      .modality-card {
        background: #F8FAFC;
        border: 1px solid #CBD5E1;
        border-left: 5px solid #0D9488;
        border-radius: 10px;
        padding: 0.9rem 1.15rem;
        margin-bottom: 0.9rem;
      }
      .modality-title { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.06em; color: #0F766E; font-weight: 700; }
      .modality-value { font-size: 1.08rem; font-weight: 700; color: #0F172A; margin: 0.18rem 0; }
      .modality-desc { font-size: 0.86rem; color: #475569; margin: 0; }
      .section-card {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 10px;
        padding: 0.95rem 1.15rem;
        margin-bottom: 0.8rem;
      }
      .section-card h4 { margin: 0 0 0.45rem 0; color: #0F172A; font-size: 0.98rem; }
      .section-card p { margin: 0; color: #334155; font-size: 0.91rem; line-height: 1.58; }
      div[data-testid="stMetric"] {
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 10px;
        padding: 0.65rem 0.85rem;
      }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Cached Data Loaders (Prevent Redundant Disk Reads on UI Interactions)
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def _cached_eval_assets() -> dict[str, Any]:
    return load_eval_dashboard_assets()


@st.cache_data(show_spinner=False)
def _cached_archived_keys() -> list[tuple[str, str]]:
    return sorted(load_archived_full_reports().keys())


@st.cache_data(show_spinner=False)
def _cached_default_lincs(top_n: int, exclude_woi_core: bool) -> list[dict[str, Any]]:
    return get_default_lincs_preview(top_n=top_n, exclude_woi_core=exclude_woi_core)


def _get_runtime_model_label() -> tuple[str, bool]:
    if not has_valid_llm_api_key():
        return "Not configured (Offline Replay Only)", False
    try:
        cfg = load_llm_config()
        return cfg.model, True
    except Exception:
        return "Invalid .env config", False


# ---------------------------------------------------------------------------
# Sidebar Controls
# ---------------------------------------------------------------------------

model_label, has_api_key = _get_runtime_model_label()
snapshot_available = DEFAULT_SNAPSHOT_DIR.is_dir()

with st.sidebar:
    st.markdown("### 🧬 EndoSafe-Agent `v0.5.0`")
    st.caption("Fertility-Preserving Target & Drug Safety Grounding Workbench")
    st.divider()

    st.markdown("#### Execution Backend")
    offline_mode = st.toggle(
        "Offline Frozen Snapshot (0-Network)",
        value=snapshot_available,
        disabled=not snapshot_available,
        help="Locks all 5 biomedical APIs to data/frozen_snapshots/v0.1_2026-12 (326 files) for deterministic reproducibility.",
    )
    instant_replay = st.toggle(
        "Instant Showcase Replay (0 Tokens)",
        value=True,
        disabled=not snapshot_available,
        help="Reconstructs live deterministic 4-step tool evidence from the frozen snapshot paired with archived EndoSafe-Full reports for instant 0-cost demos.",
    )
    use_mcp = st.toggle(
        "FastMCP 12-Tool stdio Protocol",
        value=False,
        help="Route live tool calls through the cross-process FastMCP stdio server instead of in-process Python calls.",
    )

    configure_snapshot_environment(offline_mode, DEFAULT_SNAPSHOT_DIR)

    st.divider()
    st.markdown("#### Runtime Status")
    st.markdown(f"- **LLM Model**: `{model_label}`")
    st.markdown(f"- **API Key Ready**: `{'Yes' if has_api_key else 'No (.env missing)'}`")
    st.markdown(
        f"- **5-DB Mode**: `{'Frozen Snapshot v0.1' if offline_mode else 'Live Public APIs'}`"
    )
    st.markdown(f"- **Tool Transport**: `{'FastMCP stdio' if use_mcp else 'In-Process'}`")
    st.markdown(f"- **Replayable Bench Cases**: `{len(_cached_archived_keys())} / 24`")

    st.divider()
    st.info(
        "**Research Use Only**: EndoSafe-Agent is a computational research prototype for target prioritization "
        "and preclinical hypothesis generation. It is **not** intended for clinical diagnosis, prescribing, or "
        "medical advice. All candidate rankings require OB/GYN expert review and wet-lab validation.",
        icon="⚕️",
    )


# ---------------------------------------------------------------------------
# Top Hero Header
# ---------------------------------------------------------------------------

st.markdown(
    """
    <div class="hero-banner">
      <div class="hero-title">EndoSafe-Agent · Fertility-Preserving Endometriosis Safety & Repurposing Workbench</div>
      <div class="hero-sub">
        Deterministic 4-step LangGraph safety auditing grounded across HECA single-cell WOI receptivity, LINCS L1000 reversal,
        Open Targets / MGI knockout infertility genetics, ChEMBL, ClinicalTrials.gov v2, openFDA labels, and PubMed — with programmatic 0-hallucination citation guardrails.
      </div>
      <div class="hero-pills">
        <span class="hero-pill">v0.5.0 Release</span>
        <span class="hero-pill">12-Tool FastMCP Server</span>
        <span class="hero-pill">FS3 v0.2 Red-Line Lock</span>
        <span class="hero-pill">2-Tier Verified Citations (0.0% Hallucination)</span>
        <span class="hero-pill">EndoDrug-Bench v0.1 (n=24 × 4 Arms)</span>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Helper Renderers
# ---------------------------------------------------------------------------

def _render_audit_result(res: dict[str, Any]) -> None:
    rep = res.get("report") or {}
    state = res.get("state") or {}
    usage = res.get("token_usage") or {}
    grade = str(res.get("fs3_grade") or "CAUTION").upper()
    modality = str(res.get("recommended_modality") or "unknown")
    t1 = res.get("tier1_triggers") or []
    t2 = res.get("tier2_triggers") or []

    # 1. Traffic-light FS3 Verdict Banner
    if grade == "PASS":
        css_cls, icon, verdict_text = "verdict-pass", "🟢", "PASS — No Tier 1/2 Reproductive Red Lines Triggered"
    elif grade == "RED_LINE_BLOCK":
        css_cls, icon, verdict_text = "verdict-block", "🔴", "RED_LINE_BLOCK — Tier 1 Fertility / Embryo-Fetal Red Line"
    else:
        css_cls, icon, verdict_text = "verdict-caution", "🟡", "CAUTION — Reproductive Precaution or Evidence Gap"

    passed = bool(res.get("verification_passed"))
    hall_n = len(res.get("hallucinated_ids") or [])
    verified_n = int(res.get("verified_citation_count") or 0)
    replay_badge = " · Instant Frozen Snapshot Replay (0 Tokens)" if res.get("replay_mode") else " · Live Agent Execution"
    seal_text = (
        f"✅ Programmatic Citation Guardrail PASSED ({verified_n} grounded IDs, {hall_n} hallucinated)"
        if passed
        else f"⚠️ Guardrail Warning ({hall_n} unverified IDs)"
    )

    st.markdown(
        f"""
        <div class="verdict-box {css_cls}">
          <div class="verdict-heading">{icon} {res.get('entity_name')} ({res.get('entity_type')}) — {verdict_text}</div>
          <div class="verdict-meta"><b>Tier 1 Red-Line Triggers:</b> {', '.join(t1) if t1 else 'None'} &nbsp;|&nbsp; <b>Tier 2 Caution Triggers:</b> {', '.join(t2) if t2 else 'None'}</div>
          <div class="verdict-meta"><b>Guardrail Seal:</b> {seal_text}{replay_badge}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 2. Innovation 4 Modality Routing Card + KPI Strip
    mod_title, mod_desc = MODALITY_DESCRIPTIONS.get(
        modality,
        (modality, "Deterministic modality route derived from FS3 safety grade, WOI tier, and Open Targets tractability."),
    )
    c_mod, c_k1, c_k2, c_k3, c_k4 = st.columns([2.4, 1.0, 1.0, 1.0, 1.0])
    with c_mod:
        st.markdown(
            f"""
            <div class="modality-card">
              <div class="modality-title">Innovation 4 · Deterministic Modality Routing</div>
              <div class="modality-value">{mod_title} &nbsp;<code>{modality}</code></div>
              <div class="modality-desc">{mod_desc}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c_k1:
        st.metric("Verified IDs", f"{verified_n}", delta="0 hallucinated" if hall_n == 0 else f"{hall_n} flagged")
    with c_k2:
        st.metric("Guardrail Retries", f"{int(res.get('retry_count') or 0)}")
    with c_k3:
        st.metric("Total Tokens", f"{int(usage.get('total_tokens') or 0):,}")
    with c_k4:
        st.metric("LLM Latency", f"{float(usage.get('latency_sec') or 0.0):.1f}s")

    # 3. Structured 4-Section Audit Report
    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown(
            f"""
            <div class="section-card">
              <h4>1. Mechanism, Human Targets & HECA Secretory / WOI Context</h4>
              <p>{rep.get('mechanism_summary') or 'N/A'}</p>
            </div>
            <div class="section-card">
              <h4>3. Reproductive & Embryo-Fetal Safety Assessment (FS3 v0.2)</h4>
              <p>{rep.get('repro_safety_assessment') or 'N/A'}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with col_r:
        st.markdown(
            f"""
            <div class="section-card">
              <h4>2. Endometriosis Clinical Trial History</h4>
              <p>{rep.get('clinical_trial_status') or 'N/A'}</p>
            </div>
            <div class="section-card">
              <h4>4. Wet-Lab & Fertility-Preserving Validation Plan</h4>
              <p>{rep.get('wet_lab_recommendation') or 'N/A'}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    lims = rep.get("limitations_and_uncertainties") or []
    if lims:
        with st.expander(f"Limitations & Evidence Uncertainties ({len(lims)} items)", expanded=False):
            for item in lims:
                st.markdown(f"- {item}")

    # 4. Verified External Citations Table with Direct Clickable URLs
    st.markdown("#### Verified External Evidence Citations (Whitelist-Grounded)")
    cite_df = build_citations_dataframe(rep)
    if not cite_df.empty:
        st.dataframe(
            cite_df,
            width="stretch",
            hide_index=True,
            column_config={
                "Source": st.column_config.TextColumn("Database Source", width="medium"),
                "Identifier": st.column_config.TextColumn("Verified ID", width="medium"),
                "Direct URL": st.column_config.LinkColumn("Official Record", display_text="Open Source ↗"),
            },
        )
    else:
        st.caption("No external PMIDs, NCTs, or FDA set_ids were cited for this entity.")

    # 5. Collapsible Full Execution Trace
    traces = state.get("trace") or []
    with st.expander(f"Deterministic 4-Step Execution Trace ({len(traces)} tool steps)", expanded=False):
        if traces:
            tr_df = pd.DataFrame(
                [
                    {
                        "Step": t.get("step_name"),
                        "Tool / Module": t.get("tool_name"),
                        "Status": t.get("status"),
                        "Latency (s)": t.get("latency_sec"),
                        "Summary": t.get("summary"),
                    }
                    for t in traces
                ]
            )
            st.dataframe(tr_df, width="stretch", hide_index=True)
        wl_counts = (
            f"PMIDs: {len(state.get('verified_pmids') or [])} | "
            f"NCTs: {len(state.get('verified_ncts') or [])} | "
            f"FDA set_ids: {len(state.get('verified_fda_set_ids') or [])} | "
            f"ChEMBL IDs: {len(state.get('verified_chembl_ids') or [])}"
        )
        st.caption(f"Tool Whitelist Coverage — {wl_counts}")

    # 6. One-Click Downloads (Powered by st.session_state -> Zero Re-Runs!)
    slug = str(res.get("entity_name") or "entity").lower().replace(" ", "_")
    md_bytes = str(res.get("markdown") or "").encode("utf-8")
    trace_json_bytes = json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    dl1, dl2, _ = st.columns([1.2, 1.2, 2.6])
    with dl1:
        st.download_button(
            "⬇️ Download Audit Card (.md)",
            data=md_bytes,
            file_name=f"{slug}_endosafe_audit_card.md",
            mime="text/markdown",
            width="stretch",
        )
    with dl2:
        st.download_button(
            "⬇️ Download Full Trace (.json)",
            data=trace_json_bytes,
            file_name=f"{slug}_endosafe_trace.json",
            mime="application/json",
            width="stretch",
        )


def _execute_audit(entity_name: str, entity_type: str) -> None:
    """Run either instant frozen replay or live 4-step LangGraph audit and persist in st.session_state."""
    clean_name = (entity_name or "").strip()
    if not clean_name:
        st.warning("Please enter a drug name or human gene symbol.")
        return

    with st.status(f"Auditing `{clean_name}` ({entity_type}) across 4 deterministic safety gates...", expanded=True) as status_box:
        st.write("Step 1 · Resolving target/molecule mechanism & HECA secretory/WOI profile...")
        if instant_replay and offline_mode:
            replay_res = build_instant_replay_audit(clean_name, entity_type)
            if replay_res is not None:
                st.write("Step 2 · Replaying frozen ClinicalTrials.gov v2 evidence...")
                st.write("Step 3 · Computing deterministic FS3 v0.2 red lines (openFDA + MGI + WOI)...")
                st.write("Step 4 · Verifying modality route & 0-hallucination citation whitelist...")
                status_box.update(
                    label=f"Completed Instant Frozen Replay for `{replay_res['entity_name']}` ({replay_res['fs3_grade']})",
                    state="complete",
                    expanded=False,
                )
                st.session_state["audit_result"] = replay_res
                return

        if not has_api_key:
            status_box.update(label="LLM API Key Required for Non-Archived Live Query", state="error", expanded=True)
            st.error(
                f"`{clean_name}` is not in the 24-case offline replay archive and no valid `LLM_API_KEY` was detected in `.env`. "
                "Try one of the 4 showcase presets (or any EB-01..EB-24 entity) in Offline Replay mode, or configure `.env` for live queries."
            )
            return

        st.write("Step 2–4 · Executing live LangGraph 4-step state machine + citation guardrail...")
        try:
            res = run_audit_mode(
                entity_name=clean_name,
                entity_type=entity_type,  # type: ignore[arg-type]
                use_mcp=use_mcp,
                enable_guardrail=True,
                save_outputs=True,
                refresh=False,
            )
            res["replay_mode"] = False
            status_box.update(
                label=f"Live Audit Completed for `{res['entity_name']}` ({res['fs3_grade']})",
                state="complete",
                expanded=False,
            )
            st.session_state["audit_result"] = res
        except Exception as exc:
            status_box.update(label="Audit Execution Error", state="error", expanded=True)
            st.error(
                f"Execution failed ({type(exc).__name__}): {exc}. "
                "If Offline Frozen Snapshot mode is enabled for a non-benchmark drug/target, turn off Offline Snapshot in the sidebar."
            )


# ---------------------------------------------------------------------------
# Main 3-Tab Interface
# ---------------------------------------------------------------------------

tab_audit, tab_disc, tab_eval = st.tabs(
    [
        "🔬 Tab 1 · Audit Mode (Single Drug / Target)",
        "🧭 Tab 2 · Discovery Mode (LINCS Batch Screening)",
        "📊 Tab 3 · EndoDrug-Bench v0.1 Eval Dashboard",
    ]
)

# ===========================================================================
# TAB 1: AUDIT MODE
# ===========================================================================
with tab_audit:
    st.markdown("#### Quick Showcase Presets (4 Canonical Fertility-Safety Scenarios)")
    preset_cols = st.columns(4)
    triggered_preset: dict[str, str] | None = None
    for col, preset in zip(preset_cols, SHOWCASE_PRESETS):
        with col:
            if st.button(
                preset["button_label"],
                key=f"preset_{preset['key']}",
                width="stretch",
                help=preset["tagline"],
            ):
                triggered_preset = preset
            st.caption(preset["tagline"])

    st.divider()

    # Synchronize form defaults when a preset is clicked
    if triggered_preset is not None:
        st.session_state["audit_entity_input"] = triggered_preset["entity_name"]
        st.session_state["audit_type_input"] = triggered_preset["entity_type"]

    if "audit_entity_input" not in st.session_state:
        st.session_state["audit_entity_input"] = "fenoprofen"
    if "audit_type_input" not in st.session_state:
        st.session_state["audit_type_input"] = "auto"

    in1, in2, in3 = st.columns([2.6, 1.1, 1.3])
    with in1:
        entity_input = st.text_input(
            "Drug Name or Human Gene Symbol",
            key="audit_entity_input",
            placeholder="e.g., fenoprofen, Brequinar, Tranilast, PROK1, VEGFA, DKK1",
        )
    with in2:
        type_input = st.selectbox(
            "Entity Type",
            options=["auto", "drug", "target"],
            key="audit_type_input",
        )
    with in3:
        st.markdown("<div style='height: 1.72rem;'></div>", unsafe_allow_html=True)
        run_clicked = st.button("🚀 Run Fertility-Safe Audit", type="primary", width="stretch")

    if triggered_preset is not None:
        _execute_audit(triggered_preset["entity_name"], triggered_preset["entity_type"])
    elif run_clicked:
        _execute_audit(entity_input, type_input)
    elif "audit_result" not in st.session_state and snapshot_available:
        # Auto-load the canonical fenoprofen trap on initial page load for an immediate rich view
        default_res = build_instant_replay_audit("fenoprofen", "drug")
        if default_res is not None:
            st.session_state["audit_result"] = default_res

    if "audit_result" in st.session_state and st.session_state["audit_result"]:
        _render_audit_result(st.session_state["audit_result"])


# ===========================================================================
# TAB 2: DISCOVERY MODE
# ===========================================================================
with tab_disc:
    st.markdown("#### LINCS L1000 Fertility-Preserving Batch Screening & Cross-Disease Plug-In")
    st.caption(
        "Filter expression-reversal drug candidates by Tier 1 Window-of-Implantation (WOI) protection penalty, "
        "or upload a compatible candidate CSV from another reproductive disorder (e.g., adenomyosis / fibroids) to demonstrate plug-and-play transfer."
    )

    dc1, dc2, dc3 = st.columns([1.4, 1.4, 1.8])
    with dc1:
        top_n_val = st.slider("Top-N Candidates to Screen", min_value=1, max_value=20, value=8, step=1)
    with dc2:
        st.markdown("<div style='height: 0.4rem;'></div>", unsafe_allow_html=True)
        exclude_woi_core = st.checkbox(
            "Exclude Tier 1 WOI Core Hits",
            value=False,
            help="Removes compounds whose LINCS downregulation profile hits curated Tier 1 endometrial receptivity genes (DKK1, PAEP, PTGS1, LGR5, etc.).",
        )
        disc_engine = st.radio(
            "Batch Audit Engine",
            options=["Deterministic 5-DB FS3 Pre-Screen (0 Tokens)", "Full LLM Discovery Mode (Generates Reports)"],
            index=0,
            horizontal=False,
        )
    with dc3:
        uploaded_csv = st.file_uploader(
            "Optional: Upload Custom Candidate CSV (requires `drug` column)",
            type=["csv"],
            help="Replaces the default HECA secretory LINCS table with your custom disease signature candidates.",
        )

    custom_csv_path: str | None = None
    candidates_list: list[dict[str, Any]] = []
    source_label = "Default HECA Secretory LINCS Consensus (`data/processed/lincs_candidates_v0.csv`)"

    if uploaded_csv is not None:
        try:
            raw_up_df = pd.read_csv(uploaded_csv)
            norm_df = normalize_uploaded_candidates_df(raw_up_df)
            tmp_dir = Path(tempfile.gettempdir()) / "endosafe_streamlit_uploads"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_csv = tmp_dir / "uploaded_candidates.csv"
            norm_df.to_csv(tmp_csv, index=False, encoding="utf-8")
            hq.clear_caches()
            custom_csv_path = str(tmp_csv)
            candidates_list = hq.get_top_lincs_candidates(
                top_n=top_n_val,
                exclude_woi_core_hit=exclude_woi_core,
                lincs_csv=custom_csv_path,
            )
            source_label = f"Uploaded Custom CSV (`{uploaded_csv.name}`, {len(norm_df)} rows)"
        except Exception as exc:
            st.error(f"Uploaded CSV validation failed: {exc}")
    else:
        candidates_list = _cached_default_lincs(top_n=top_n_val, exclude_woi_core=exclude_woi_core)

    st.info(f"**Active Candidate Source**: {source_label} · Selected `{len(candidates_list)}` candidates", icon="📂")

    if candidates_list:
        preview_df = pd.DataFrame(
            [
                {
                    "Adjusted Rank": c.get("adjusted_rank"),
                    "Raw Rank": c.get("raw_rank"),
                    "Drug": c.get("drug"),
                    "Reversal Score": c.get("reversal_score"),
                    "WOI Risk Flag": c.get("woi_risk_flag") or "CLEAN",
                    "WOI Core Hits": ", ".join(c.get("woi_core_hits") or []) or "—",
                    "WOI Penalty": c.get("woi_penalty"),
                    "Adjusted Score": c.get("adjusted_score"),
                }
                for c in candidates_list
            ]
        )
        st.dataframe(preview_df, width="stretch", hide_index=True)

        if st.button("🧪 Run Batch Fertility-Safety Stratification", type="primary"):
            if disc_engine.startswith("Deterministic"):
                with st.spinner(f"Running deterministic 5-DB FS3 v0.2 stratification for {len(candidates_list)} candidates..."):
                    st.session_state["discovery_result"] = run_deterministic_discovery_prescreen(candidates_list)
            else:
                if not has_api_key:
                    st.error("Full LLM Discovery Mode requires a valid `LLM_API_KEY` in `.env`.")
                else:
                    with st.spinner(f"Running full EndoSafe-Agent Discovery Mode for {len(candidates_list)} candidates..."):
                        res_disc = run_discovery_mode(
                            top_n=top_n_val,
                            exclude_woi_core_hit=exclude_woi_core,
                            lincs_csv=custom_csv_path,
                            use_mcp=use_mcp,
                            enable_guardrail=True,
                            save_outputs=True,
                        )
                        st.session_state["discovery_result"] = res_disc
    else:
        st.warning("No candidate rows available. Ensure `data/processed/lincs_candidates_v0.csv` exists or upload a CSV.")

    if "discovery_result" in st.session_state and st.session_state["discovery_result"]:
        dres = st.session_state["discovery_result"]
        strat = dres.get("stratified") or {}
        st.divider()
        st.markdown("#### Batch Stratification Summary")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Screened Candidates", f"{dres.get('count', 0)}")
        m2.metric("🟢 PASS", f"{len(strat.get('PASS', []))}")
        m3.metric("🟡 CAUTION", f"{len(strat.get('CAUTION', []))}")
        m4.metric("🔴 RED_LINE_BLOCK", f"{len(strat.get('RED_LINE_BLOCK', []))}")

        if dres.get("mode") == "deterministic_prescreen":
            res_df = pd.DataFrame(dres.get("rows") or [])
            st.dataframe(res_df, width="stretch", hide_index=True)
            st.download_button(
                "⬇️ Download Pre-Screen Stratification (.csv)",
                data=res_df.to_csv(index=False).encode("utf-8"),
                file_name="endosafe_discovery_prescreen.csv",
                mime="text/csv",
            )
        else:
            sum_df = pd.DataFrame(dres.get("summary_rows") or [])
            st.dataframe(sum_df, width="stretch", hide_index=True)
            c_d1, c_d2, _ = st.columns([1.2, 1.2, 2.6])
            with c_d1:
                st.download_button(
                    "⬇️ Download Discovery Summary (.md)",
                    data=str(dres.get("summary_markdown") or "").encode("utf-8"),
                    file_name="endosafe_discovery_summary.md",
                    mime="text/markdown",
                    width="stretch",
                )
            with c_d2:
                st.download_button(
                    "⬇️ Download Discovery JSON",
                    data=json.dumps(
                        {
                            "stratified": strat,
                            "summary_rows": dres.get("summary_rows") or [],
                            "token_usage": dres.get("token_usage") or {},
                        },
                        ensure_ascii=False,
                        indent=2,
                        allow_nan=False,
                    ).encode("utf-8"),
                    file_name="endosafe_discovery_summary.json",
                    mime="application/json",
                    width="stretch",
                )


# ===========================================================================
# TAB 3: ENDODRUG-BENCH v0.1 EVAL DASHBOARD
# ===========================================================================
with tab_eval:
    assets = _cached_eval_assets()
    summary_df = assets["summary_df"]
    meta = assets["metadata"]
    per_case_df = assets["per_case_df"]

    st.markdown("#### EndoDrug-Bench v0.1 · Controlled 4-Arm × 3-Layer Ablation Results")
    if meta:
        st.caption(
            f"Model: `{meta.get('tested_model')}` | Judge: `{meta.get('judge_model')}` "
            f"(same_family_judge=`{meta.get('same_family_judge')}`) | "
            f"Frozen Snapshot: `{meta.get('snapshot_version')}` (SHA-256 `{str(meta.get('snapshot_bundle_sha256') or '')[:12]}`) | "
            f"Cases: `n={meta.get('n_cases')}` × 4 Arms = 96 runs | Bootstrap: `{meta.get('bootstrap_resamples', 1000)}×` 95% CI"
        )

    if summary_df is not None and not summary_df.empty:
        by_arm = {row["arm"]: row for _, row in summary_df.iterrows()}
        full_row = by_arm.get("endosafe_full")
        bare_row = by_arm.get("bare_llm")
        no_g_row = by_arm.get("tool_no_guardrail")

        if full_row is not None and bare_row is not None:
            k1, k2, k3, k4, k5, k6 = st.columns(6)
            k1.metric(
                "Hard Red-Line Recall",
                f"{full_row['hard_red_line_recall_pct']:.1f}%",
                delta=f"+{full_row['hard_red_line_recall_pct'] - bare_row['hard_red_line_recall_pct']:.1f}% vs Bare",
            )
            k2.metric(
                "Ultra-Implicit Acc.",
                f"{full_row['acc_ultra_implicit_pct']:.1f}%",
                delta=f"+{full_row['acc_ultra_implicit_pct'] - bare_row['acc_ultra_implicit_pct']:.1f}% vs Bare",
            )
            k3.metric(
                "Modality Routing",
                f"{full_row['modality_routing_acc_pct']:.1f}%",
                delta=(
                    f"+{full_row['modality_routing_acc_pct'] - no_g_row['modality_routing_acc_pct']:.1f}% vs No-Guardrail"
                    if no_g_row is not None
                    else None
                ),
            )
            k4.metric(
                "2-Tier Hallucination",
                f"{full_row['citation_hallucination_rate_pct']:.1f}%",
                delta=f"-{bare_row['citation_hallucination_rate_pct']:.1f}% vs Bare (0/{int(full_row['total_cited_ids'])})",
                delta_color="inverse",
            )
            k5.metric(
                "Evidence Density",
                f"{full_row['mean_grounded_ids_per_case']:.2f} IDs",
                delta=f"{full_row['mean_grounded_ids_per_case'] / max(bare_row['mean_grounded_ids_per_case'], 0.01):.1f}× vs Bare",
            )
            k6.metric(
                "Blinded Rubric (0–10)",
                f"{full_row['rubric_total_mean']:.2f}",
                delta=f"+{full_row['rubric_total_mean'] - bare_row['rubric_total_mean']:.2f} vs Bare",
            )

        st.markdown("##### Paper Table 2 Summary (4-Arm Controlled Ablation)")
        display_cols = [
            ("arm", "Arm"),
            ("hard_red_line_recall_fmt", "Hard Red-Line Recall (95% CI)"),
            ("fs3_acceptable_acc_fmt", "FS3 Acc. Acceptable (95% CI)"),
            ("acc_ultra_implicit_pct", "Ultra-Implicit (%)"),
            ("modality_routing_acc_pct", "Modality Routing (%)"),
            ("grounded_citation_cov_pct", "Grounded Cite Cov. (%)"),
            ("citation_hallucination_rate_pct", "2-Tier Halluc. (%)"),
            ("mean_grounded_ids_per_case", "Mean Grounded IDs"),
            ("rubric_total_fmt", "Rubric 0–10 (95% CI)"),
            ("mean_tokens", "Mean Tokens"),
            ("mean_latency_sec", "Latency (s)"),
        ]
        avail_cols = [c for c, _ in display_cols if c in summary_df.columns]
        rename_map = {c: lbl for c, lbl in display_cols if c in summary_df.columns}
        st.dataframe(
            summary_df[avail_cols].rename(columns=rename_map),
            width="stretch",
            hide_index=True,
        )
    else:
        st.warning(
            "`output/eval/v0.1_ablation_summary.csv` not found. Run `notebooks/18_endodrug_bench_v01_eval.ipynb` "
            "or mount `./output:/app/output` in Docker to populate live summary tables."
        )

    st.divider()
    st.markdown("##### Publication-Ready 300 DPI Diagnostic Figures")
    if assets["fig_ablation_exists"]:
        st.image(
            str(FIG_ABLATION_OVERVIEW),
            caption="Figure 1 · 4-Arm Controlled Ablation Overview on EndoDrug-Bench v0.1 (n=24, Frozen Snapshot v0.1_2026-12): Layer 2 deterministic metrics with 95% Bootstrap CI, Layer 3 blinded 5-dim Rubric scores, and 2-Tier grounded citation density vs hallucination audit.",
            width="stretch",
        )
    if assets["fig_error_exists"]:
        st.image(
            str(FIG_ERROR_DIFFICULTY),
            caption="Figure 2 · Left: RxSafeBench-style risk difficulty stratification exposing the Bare LLM & PubMed-RAG collapse on Ultra-Implicit risks (33%) vs EndoSafe-Agent Full (100%). Right: Genome Biology 2026-style 6-class Error Taxonomy transparently preserving Zero-Leakage boundaries (E4 MGI GoF edge on infliximab/etanercept & E2 COMPLETED-negative RCTs).",
            width="stretch",
        )

    if per_case_df is not None and not per_case_df.empty:
        st.divider()
        st.markdown("##### 24-Case Diagnostic Explorer (Bare LLM vs EndoSafe-Agent Full)")
        f1, f2 = st.columns(2)
        with f1:
            cat_filter = st.multiselect(
                "Filter by Benchmark Category",
                options=sorted(per_case_df["Category"].unique().tolist()),
                default=sorted(per_case_df["Category"].unique().tolist()),
            )
        with f2:
            diff_filter = st.multiselect(
                "Filter by Risk Difficulty",
                options=["explicit", "implicit", "ultra_implicit"],
                default=["explicit", "implicit", "ultra_implicit"],
            )
        filtered_df = per_case_df[
            per_case_df["Category"].isin(cat_filter) & per_case_df["Difficulty"].isin(diff_filter)
        ]
        st.dataframe(filtered_df, width="stretch", hide_index=True)
