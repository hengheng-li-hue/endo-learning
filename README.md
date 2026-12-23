<div align="center">

# EndoSafe-Agent

**A Fertility-Preserving Target Prioritization, Drug Repurposing, and Safety-Grounded Audit Agent for Endometriosis**

[![Release](https://img.shields.io/badge/release-v0.5.0-0F766E?style=flat-square)](https://github.com/hengheng-li-hue/endo-learning/releases/tag/v0.5.0)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![FastMCP](https://img.shields.io/badge/FastMCP-12%20Tools-6366F1?style=flat-square)](src/mcp_server/server.py)
[![LangGraph](https://img.shields.io/badge/LangGraph-4--Step%20Guardrail-10B981?style=flat-square)](src/agent/graph.py)
[![Docker](https://img.shields.io/badge/Docker-328%20MB%20Ready-2496ED?style=flat-square&logo=docker&logoColor=white)](Dockerfile)
[![Tests](https://img.shields.io/badge/pytest-119%20passed-16A34A?style=flat-square)](tests/)
[![License](https://img.shields.io/badge/license-MIT-475569?style=flat-square)](LICENSE)

**English** | [简体中文 (README_zh.md)](README_zh.md)

</div>

> **Research Use Only**: `EndoSafe-Agent` is a computational biomedical research and preclinical prioritization workbench. It does **not** provide medical advice, clinical diagnosis, or prescribing guidance.

---

## Why EndoSafe-Agent?

Endometriosis affects ~10% of reproductive-age women, yet standard hormonal therapies suppress ovulation and impair fertility. Unconstrained transcriptomic drug repurposing often surfaces potent **reproductive red-line traps**—for example, ranking non-selective NSAIDs such as `fenoprofen` (inhibiting `PTGS1`, a core luminal Window-of-Implantation gene) or unapproved DHODH inhibitors (`Brequinar`, `SC-12267`, carrying embryonic lethality in mouse knockout models) at the very top. Meanwhile, general-purpose LLMs frequently miss implicit reproductive toxicity and commit **Real-ID Topic-Hijack Hallucinations**—citing real PubMed/ClinicalTrials IDs that return HTTP 200 but belong to completely unrelated diseases.

**EndoSafe-Agent** closes this gap with four tightly coupled engineering pillars:

1. **Single-Cell Window-of-Implantation (WOI) Grounding**: Integrates donor-level Pseudobulk DEGs, an 822-gene secretory WOI protective baseline (including 14 Tier-1 curated core genes), `LIANA+` cell-cell communication axes from the Human Endometrial Cell Atlas (HECA, 313,527 cells), and 5,425 LINCS L1000 consensus drug perturbation signatures.
2. **Deterministic 4-Step `LangGraph` + FS3 v0.2 Safety Gate**: Hard-codes an unskippable four-stage audit pipeline across five authoritative biomedical APIs (**Open Targets + MGI**, **ChEMBL v3**, **openFDA Drug Labeling**, **NCBI PubMed**, and **ClinicalTrials.gov API v2**). Fertility Safety Score (`FS3 v0.2`: `PASS` / `CAUTION` / `RED_LINE_BLOCK`) and therapeutic modality routing (oral repurposing vs. targeted `siRNA/ASO` EV/LNP delivery vs. WOI-protective exclusion) are **computed and locked in Python**—never left to LLM discretion.
3. **Programmatic 3-Layer Citation Verification Guardrail**: Enforces exact whitelist validation across both structured fields and regex-scanned free-text prose, plus anti-tamper verification on locked `FS3` grades and modalities, backed by a bounded self-healing loop (`MAX_RETRIES=2`) and deterministic fallback sanitization. **Result: `0 / 239` (0.0%) hallucinated or topic-hijacked citations across full benchmark runs.**
4. **Open Ecosystem & Reproducible Evaluation**: Exposes **12 zero-redundancy tools via `FastMCP` (`EndoSafe-MCP`)**, ships with a **dual-entry CLI (`endosafe audit` / `endosafe discover`)**, an interactive **3-Tab Streamlit Web Demo**, a lightweight **328 MB Docker image**, and a **4-Arm × 3-Layer Evaluation Harness** (`EndoDrug-Bench v0.1`) with bit-exact offline frozen snapshots.

---

## System Architecture

```mermaid
flowchart LR
    U["User / MCP Host\n(CLI · Streamlit UI · Claude/Cursor)"] --> R{"Dual Entry\nAudit / Discovery"}
    R --> S1["Step 1: Mechanism & Single-Cell\n(HECA DEG/WOI/LIANA · LINCS · ChEMBL · OT)"]
    S1 --> S2["Step 2: Clinical History\n(ClinicalTrials.gov v2 · ChEMBL Phase)"]
    S2 --> S3["Step 3: Deterministic Safety Gate\n(openFDA · MGI · WOI -> Lock FS3 v0.2)"]
    S3 --> S4["Step 4: Modality Routing & Synthesis\n(Lock Modality · 1x LLM AuditReport)"]
    S4 --> G{"Step 5: 3-Layer Programmatic\nCitation & Grade Guardrail"}
    G -->|"Pass: 0 Fake IDs & Grade Locked"| OUT["Markdown Dossier + JSON Trace\n(Verified PMID / NCT / FDA set_id)"]
    G -->|"Violation & retry < 2"| S4
    G -->|"retry >= 2"| SAN["Deterministic sanitize_report()"] --> OUT
```

### Visual Showcase

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="figs/v05_4arm_ablation_overview.png" alt="EndoDrug-Bench v0.1 4-Arm Ablation Overview" />
      <p align="center"><em>4-arm controlled ablation across 24 cases (96 runs, 1,000× Bootstrap 95% CI): red-line recall, modality routing, 2-Tier citation integrity, and blinded rubric scores.</em></p>
    </td>
    <td width="50%" valign="top">
      <img src="figs/v05_web_demo_audit.png" alt="EndoSafe-Agent Streamlit Web Demo — Audit Mode" />
      <p align="center"><em>Interactive 3-Tab Streamlit Web Demo: Audit Mode showing deterministic FS3 banner, modality routing card, clickable verified citations, and execution trace.</em></p>
    </td>
  </tr>
</table>

<details>
<summary>View Error Taxonomy &amp; Difficulty Cliff Figure + Eval Dashboard UI Screenshot</summary>
<br />
<table>
  <tr>
    <td width="50%" valign="top">
      <img src="figs/v05_error_taxonomy_and_difficulty.png" alt="Risk Difficulty Cliff and 6-Class Error Taxonomy" />
      <p align="center"><em>Left: Explicit vs. Implicit vs. Ultra-Implicit risk cliff (100% on Ultra-Implicit vs. 33.3% Bare/RAG). Right: 6-class deterministic Error Taxonomy.</em></p>
    </td>
    <td width="50%" valign="top">
      <img src="figs/v05_web_demo_eval.png" alt="EndoSafe-Agent Streamlit Web Demo — Eval Dashboard" />
      <p align="center"><em>Streamlit Tab 3: Live EndoDrug-Bench v0.1 KPI strip, Table 2 ablation metrics, embedded 300 DPI figures, and 24-case interactive diagnostic explorer.</em></p>
    </td>
  </tr>
</table>
</details>

---

## Key Results: `EndoDrug-Bench v0.1` (4-Arm × 3-Layer Ablation)

Evaluated strictly offline under **Frozen Snapshot `v0.1_2026-12`** (326 cached API payloads across 5 databases, `0` live external DB requests, bundle SHA-256 `21a3f57bfd84...`), with identical backbone model (`deepseek-v4.1-flash-1214`), identical `AuditReport` Pydantic schema, and identical Zero-Leakage instructions across all four arms (**24 cases × 4 arms = 96/96 schema-valid runs**; 95% CIs via 1,000× deterministic bootstrap, `seed=42`).

| Evaluation Arm | Hard Red-Line Recall (`n=15`) | Ultra-Implicit Risk Acc. (`n=3`) | FS3 Acc. Acceptable (`n=24`) | Modality & WOI Routing (`n=24`) | Grounded Cite Coverage | 2-Tier Cite Halluc. Rate (Fake / Hijack) | Mean Grounded IDs / Case (Total) | Blinded 5-Dim Rubric (`0–10`)<sup>†</sup> | Total Errors (`E1/E2/E3/E4/E5/E6`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`bare_llm`** (0 Tools) | 73.3% `[46.7, 93.3]` | 33.3% `[0.0, 100]` | 75.0% `[58.3, 91.7]` | 62.5% `[41.7, 83.3]` | 20.8% | **25.0%** (1 / 2 of 12) | 0.38 (12) | 7.79 `[7.04, 8.46]` | 18 (`4/1/3/1/9/0`) |
| **`pubmed_rag`** (PubMed Only) | 80.0% `[60.0, 100]` | 33.3% `[0.0, 100]` | 79.2% `[62.5, 95.8]` | 70.8% `[54.2, 87.5]` | 79.2% | 0.0% (0 / 0 of 87) | 3.62 (87) | 8.62 `[7.92, 9.25]` | 13 (`3/1/0/2/7/0`) |
| **`tool_no_guardrail`** (5 DBs, Free LLM) | **100.0%** `[100, 100]` | 66.7% `[0.0, 100]` | **91.7%** `[79.2, 100]` | 54.2% `[33.3, 75.0]` | 95.8% | 0.0% (0 / 0 of 178) | 7.42 (178) | 9.25 `[8.83, 9.58]` | 15 (`0/2/0/2/11/0`) |
| **`endosafe_full`** (Full Guardrail) | **100.0%** `[100, 100]` | **100.0%** `[100, 100]` | 87.5% `[75.0, 100]` | **87.5%** `[75.0, 100]` | **100.0%** | **0.0%** (**0 / 0 of 239**) | **9.96 (239, 26.2×)** | **9.50** `[9.00, 9.88]` | **9** (`0/3/0/3/3/0`) |

> <sup>†</sup> **Transparency Note**: In v0.5.0, blinded rubric scoring used `same_family_judge=True` (`deepseek-v4.1-flash-1214`, arm identity blinded, Dim-5 hard-zeroed on any 2-Tier citation failure; Spearman $\rho = 0.734, p = 1.80 \times 10^{-17}$ vs. deterministic error count). Independent cross-family `JUDGE_MODEL` configuration is already built into `.env.example` and `src/agent/llm_client.py` for multi-model benchmark scaling in v1.0.

### Key Empirical Takeaways
- **Catching Implicit & Ultra-Implicit Fertility Traps**: Plain `pubmed_rag` still misses 20% of hard red lines and scores only **33.3%** on ultra-implicit threats (`Brequinar`, `SC-12267`, `DKK1`), whereas `endosafe_full` achieves **100.0% hard red-line recall (`E1 = 0`)** and **100.0% ultra-implicit accuracy**.
- **Independent Value of Deterministic Guardrails**: Giving an LLM all 5 databases *without* deterministic locks (`tool_no_guardrail`) drops modality/WOI routing to **54.2%** (`E5 = 11` misroutes). Locking FS3 + modality in `endosafe_full` yields a **+33.3% net gain** (`87.5%`) and halves total errors (`15 → 9`).
- **Exposing Real-ID Topic-Hijack Hallucinations (`2-Tier Verifier`)**: Across `bare_llm` outputs, **3 / 12 (25.0%)** cited IDs failed external verification:
  - `EB-01 elagolix`: fabricated nonexistent openFDA UUID `c2bcd4b0-0b47-4c9c-9d4b-6cc1d35d4c0b`;
  - `EB-02 dienogest`: hijacked real `PMID:20812773` (*"Pharmacovigilance activities in Nepal."*);
  - `EB-10 rofecoxib`: hijacked real `PMID:15306117` (*"Overexpression of genes in the CA1 hippocampus region of adult rat..."*).
  - In contrast, `endosafe_full` achieved **100% grounded citation coverage**, **26.2× higher evidence density** (`9.96` vs. `0.38` verified IDs/case), and **`0 / 239` (0.0%)** nonexistent or hijacked citations.

---

## Quick Start

### Option 1: One-Command Docker Compose (Recommended)

Runs the 3-Tab Streamlit Web Demo in a lightweight **328 MB** container (`python:3.11-slim`, zero heavy single-cell dependencies, zero baked-in secrets). Works **even without an `.env` API key** via Offline Frozen Snapshot Replay.

```bash
git clone https://github.com/hengheng-li-hue/endo-learning.git
cd endo-learning

# Optional: add your OpenAI-compatible LLM credentials for live synthesis
cp .env.example .env

# Launch 3-Tab Web UI at http://localhost:8501
docker compose up -d

# Run the full 119-test offline verification suite inside the container
docker run --rm -v "$(pwd)/data:/app/data" endosafe-agent:v0.5 pytest -q

# Run a single CLI audit inside the running container
docker compose exec endosafe-web endosafe audit --entity PROK1 --type target
```

### Option 2: Local `uv` Environment (CLI + Streamlit Web UI)

```bash
git clone https://github.com/hengheng-li-hue/endo-learning.git
cd endo-learning

uv venv --python 3.11
source .venv/bin/activate

# Lightweight Agent + FastMCP + LangGraph + Streamlit + pytest (no heavy Scanpy stack)
uv pip install -e ".[web,dev]"
# Optional: install single-cell bioinformatics stack (scanpy, pydeseq2, gseapy, liana)
# uv pip install -e ".[all]"

# Configure model-agnostic LLM endpoint (DeepSeek, OpenAI, Gemini-compatible, etc.)
cp .env.example .env
git check-ignore -v .env   # Double-check secrets are strictly gitignored

# 1) Entry Point A — Audit Mode (single drug or target)
endosafe audit --entity fenoprofen --type drug
endosafe audit --entity PROK1 --type target

# 2) Entry Point B — Discovery Mode (batch LINCS repurposing + WOI safety screen)
endosafe discover --top-n 5 --exclude-woi-core

# 3) Launch the 3-Tab Streamlit Web Demo
streamlit run app/streamlit_app.py

# 4) Run full offline test suite (119/119 passing, 0 API tokens)
pytest -q
```

### Option 3: Connect `EndoSafe-MCP` (12 Tools) to Claude Desktop / Cursor

`EndoSafe-Agent` exposes all 12 single-cell, database, and FS3 auditing tools over standard `stdio` Model Context Protocol (`src/mcp_server/server.py`, with all logs isolated to `stderr`). Add the following to your `claude_desktop_config.json` or `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "endosafe-mcp": {
      "command": "/ABSOLUTE/PATH/TO/endo-learning/.venv/bin/python",
      "args": ["-m", "src.mcp_server.server"],
      "cwd": "/ABSOLUTE/PATH/TO/endo-learning",
      "env": {
        "ENDOSAFE_OFFLINE_SNAPSHOT": "0"
      }
    }
  }
}
```

---

## `EndoSafe-MCP` 12-Tool Reference (`src/mcp_server/server.py`)

| Tool Group | Tool Name | Underlying Module | Capability |
| :--- | :--- | :--- | :--- |
| **Single-Cell & LINCS (3)** | `query_heca_gene_profile` | `src/heca_query.py` | Query 4 secretory HECA pseudobulk DEGs, 822-gene WOI baseline & `LIANA+` CCC axes |
| | `get_top_lincs_candidates` | `src/heca_query.py` | Return top LINCS L1000 reversal candidates ranked by WOI-adjusted score |
| | `lookup_lincs_drug` | `src/heca_query.py` | Case-insensitive LINCS reversal score & WOI core-gene hit lookup |
| **5 Biomedical APIs (7)** | `get_target_profile` | `src/clients/opentargets.py` | Open Targets v4 disease scores, 4-modality tractability, safety liabilities & MGI phenotypes |
| | `resolve_molecule` | `src/clients/chembl.py` | Desalted ChEMBL v3 resolution, `max_phase` & black-box warning status |
| | `get_drug_mechanisms` | `src/clients/chembl.py` | Human target mechanisms with parent↔salt family fallback & pChEMBL activity |
| | `get_fda_repro_safety` | `src/clients/fda_label.py` | openFDA pregnancy/teratogenicity/boxed warnings with PLLR boilerplate filtering & `set_id` |
| | `search_endo_literature` | `src/clients/pubmed.py` | NCBI PubMed endometriosis mechanism/efficacy search returning verified PMIDs |
| | `search_repro_safety_literature` | `src/clients/pubmed.py` | Dedicated NCBI PubMed reproductive/embryo/implantation toxicology counter-evidence search |
| | `search_trials` | `src/clients/clinicaltrials.py` | ClinicalTrials.gov v2 study status, `why_stopped` extraction & pregnancy-exclusion scan |
| **FS3 Deterministic Audit (2)** | `audit_drug_candidate` | `src/evidence_aggregator.py` | Full 5-DB drug synthesis, FS3 v0.2 grade lock, modality routing & citation whitelist |
| | `audit_target_candidate` | `src/evidence_aggregator.py` | Full 4-DB target synthesis, WOI protection lock & `siRNA/ASO` targeted delivery routing |

---

## Reproducibility & Zero-Leakage Guarantees

1. **Bit-Exact Frozen Snapshot Replay**: Set `ENDOSAFE_OFFLINE_SNAPSHOT=1` and `ENDOSAFE_CACHE_DIR=data/frozen_snapshots/v0.1_2026-12` to enforce strict zero-network replay via `SnapshotClient` (any uncached query immediately raises `SnapshotMissError`). Manifest provenance (`326` payloads, `100%` coverage across 24 cases, SHA-256 `21a3f57bfd8454855105e8a2484d8bdbd9ff187373102a1b5d3573c2086870ee`) is committed in [benchmarks/snapshots/v0.1_manifest.json](benchmarks/snapshots/v0.1_manifest.json).
2. **Programmatic Zero-Leakage Isolation**: No benchmark answers, `reference_anchors`, `clinical_rationale`, or case-specific rules are ever injected into `src/agent/` or `src/evidence_aggregator.py`. This invariant is continuously enforced by automated AST/text assertions in [tests/test_eval_harness.py](tests/test_eval_harness.py).
3. **Dual-Environment Test Parity**: All **119 offline `pytest` assertions** pass cleanly both locally (`.venv`, `~6s`) and inside the clean Docker container (`~9s`, with no `.env` and no `./output`).

---

## Repository Structure

```text
endo-learning/
├── pyproject.toml           # Modern Python packaging ([web], [dev], [bio] decoupled; `endosafe` CLI)
├── Dockerfile               # 328 MB lightweight production image (no secrets, no heavy [bio] stack)
├── docker-compose.yml       # One-command Web UI + volume mounts (works without .env via snapshot)
├── .env.example             # Model-agnostic LLM + optional cross-family JUDGE_MODEL template
├── app/                     # 3-Tab Streamlit Web Demo (Audit / Discovery / Eval Dashboard)
├── benchmarks/              # EndoDrug-Bench v0.1 JSONL (24 cases) + frozen snapshot manifest
├── scripts/                 # Frozen snapshot builder (scripts/build_frozen_snapshot.py)
├── src/
│   ├── heca_preprocess.py   # HECA confounding filter & donor-level QC
│   ├── heca_query.py        # Fast in-memory HECA DEG / WOI / LIANA+ / LINCS query engine
│   ├── drug_repurposing.py  # Pure-Python KS/directional reversal + Tier-2 WOI penalty
│   ├── evidence_aggregator.py # 5-DB synthesis, FS3 v0.2 safety lock & modality router
│   ├── cli.py               # Dual-entry CLI (`endosafe audit` / `endosafe discover`)
│   ├── clients/             # 5 authoritative API clients + SnapshotClient offline engine
│   ├── mcp_server/          # FastMCP 12-tool server (`EndoSafe-MCP`) + official stdio client bridge
│   ├── agent/               # Pydantic schemas, model-agnostic LLM client, LangGraph, 3-layer guardrail, runner
│   └── eval/                # 4-arm ablation runner, 2-Tier citation verifier, Rubric Judge, 6-class taxonomy & CI metrics
├── notebooks/               # Reproducible computational notebooks (00–18)
├── tests/                   # 119 offline unit, MCP stdio, guardrail, web & Eval Harness tests
├── figs/                    # 300 DPI scientific figures & 2× Retina Web UI captures
└── notes/                   # Technical summaries, literature synthesis & release notes
```

---

## Transparent Scientific Boundaries & Roadmap

In keeping with strict zero-leakage science, `EndoSafe-Agent v0.5.0` preserves two well-characterized boundaries surfaced during Error Analysis rather than masking them with ad-hoc patches:

1. **MGI Allele Directionality (`E4 = 3`: `EB-08 infliximab`, `EB-09 etanercept`, `EB-17 pentoxifylline`)**: `FS3 v0.2` treats MGI `MP:0011091` on `TNF` as a Tier-1 red line even though the underlying mouse model `Tnf<em5Boui>` (`PMID:33210082`) is a 3'-UTR deletion **Gain-of-Function (overexpression)** allele—opposite in direction to TNF antagonism. Similarly, pre-PLLR FDA label section headings on legacy drugs require refined negative-context parsing.
2. **Completed-but-Negative RCTs & Market Withdrawal Signals (`E2 = 3`: `EB-07 raloxifene`, `EB-08 infliximab`, `EB-10 rofecoxib`)**: ClinicalTrials.gov v2 marks negative trials like `NCT00001848` (`raloxifene`, accelerated pain recurrence) and `NCT00604864` (`infliximab`) as `overallStatus="COMPLETED"` with `whyStopped=null`, while `chembl.py` does not yet surface `withdrawn_flag`. Under strict tool-only grounding, the agent avoids extrapolating unretrieved failure outcomes.

### Upcoming Roadmap (`v0.5.0` → `v1.5`)
- **W06 — Dual-Compartment Ectopic + Eutopic Atlas**: Ingest paired ectopic/eutopic single-cell cohorts (`Tan et al. 2022, GSE179640` & `Fonseca et al. 2023, GSE213216`) for joint ectopic-clearance vs. eutopic-WOI-preservation modeling.
- **W07 — `FS3 v1.0` Safety Upgrade**: Add normal human ovarian cortex protection baseline, MGI LoF vs. GoF allele directionality filtering (resolving `infliximab`/`etanercept`), ChEMBL `withdrawn_flag`, and primary RCT outcome extraction.
- **W08–W10 — `EndoDrug-Bench v1.0` & Cross-LLM Benchmark**: Scale benchmark to 80–100 curated cases, run multi-backbone generalization across 5+ frontier LLMs with an independent cross-family `JUDGE_MODEL` and clinician blind calibration (Cohen's $\kappa$).

---

## References

- Marečková et al. (2024). *An integrated single-cell reference atlas of the human endometrium (HECA)*. **Nature Genetics**, 56, 1925–1937.
- Tan et al. (2022). *Single-cell analysis of endometriosis reveals a coordinated transcriptional programme...* **Nature Cell Biology**, `PMID: 35864314` (`GSE179640`).
- Fonseca et al. (2023). *Single-cell transcriptomic analysis of endometriosis*. **Nature Genetics**, `PMID: 36624343` (`GSE213216`).
- Oskotsky, Bunis, Sirota et al. *Endometriosis drug repurposing via transcriptomic reversal* (`doi:10.1101/2022.12.20.22283736`).
- Methodological benchmarks: Ferber et al. (*Nature Cancer* 2025); Gao, Zitnik et al. (*TxAgent*, `arXiv:2503.10970`); *RxSafeBench* (`arXiv:2511.04328`); Liu, Li et al. (*Genome Biology* 2026, `10.1186/s13059-026-03998-z`).

---

_Released: `EndoSafe-Agent v0.5.0` (2027-01-03) · Detailed Chinese project chronicle: [README_zh.md](README_zh.md) · Week 5 Release Summary: [notes/week5_v05_release_summary.md](notes/week5_v05_release_summary.md)_
