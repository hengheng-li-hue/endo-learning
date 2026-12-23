"""周四打包规范（pyproject.toml / endosafe CLI）与 3-Tab Streamlit Web Demo 离线自动化测试。

兼容两种运行形态：
  1. 本机完整环境（存在 output/eval/ 时同步校验真实 24 例回放与看板表）；
  2. 纯净 Docker 容器（仅挂载 ./data，不含 ./output 时通过 tmp_path 合成夹具 100% 全绿）。
"""
from __future__ import annotations

import importlib.metadata as md
import json
from pathlib import Path
import tomllib

import pandas as pd
import pytest

from app.demo_helpers import (
    DEFAULT_EVAL_DETAILED,
    DEFAULT_EVAL_SUMMARY_CSV,
    DEFAULT_SNAPSHOT_DIR,
    SHOWCASE_PRESETS,
    build_citations_dataframe,
    build_instant_replay_audit,
    load_eval_dashboard_assets,
    normalize_uploaded_candidates_df,
    run_deterministic_discovery_prescreen,
)
from src.eval.schema import CitationVerificationDetail, EvalRunRecord
from src.paths import ROOT


def test_pyproject_metadata_and_optional_groups():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    proj = cfg["project"]
    assert proj["name"] == "endosafe-agent"
    assert proj["version"] == "0.5.0"
    assert proj["scripts"]["endosafe"] == "src.cli:main"

    # 核心依赖与重型生信依赖解耦，确保轻量 Docker 镜像不包含 scanpy/pydeseq2/liana
    core_deps = " ".join(proj["dependencies"]).lower()
    for heavy in ("scanpy", "anndata", "pydeseq2", "liana"):
        assert heavy not in core_deps
    opt = proj["optional-dependencies"]
    assert {"web", "dev", "bio"}.issubset(set(opt.keys()))
    assert any("streamlit" in d.lower() for d in opt["web"])
    assert any("scanpy" in d.lower() for d in opt["bio"])

    # 验证当前环境可编辑安装元数据一致
    assert md.version("endosafe-agent") == "0.5.0"


def test_showcase_presets_instant_replay_and_citations_table(tmp_path: Path):
    assert len(SHOWCASE_PRESETS) == 4

    # 1. 自包含夹具测试：不依赖本地 output/eval/ 即可在纯净 Docker 容器中验证零 Token 回放引擎
    synthetic_jsonl = tmp_path / "synthetic_detailed.jsonl"
    rec = EvalRunRecord(
        case_id="EB-06",
        entity_name="PROK1",
        entity_type="target",
        arm="endosafe_full",
        model_name="mock-model",
        snapshot_manifest_version="v0.1_2026-12",
        offline_snapshot_mode=True,
        run_at="2026-12-30T00:00:00+00:00",
        status="ok",
        report={
            "entity_name": "PROK1",
            "entity_type": "target",
            "fs3_grade": "PASS",
            "mechanism_summary": "PROK1 非着床窗核心且无小分子成药口袋。",
            "clinical_trial_status": "尚无内异症临床试验。",
            "repro_safety_assessment": "0 项直接 MGI 雌性不孕红线。",
            "recommended_modality": "siRNA_ASO_targeted_delivery",
            "wet_lab_recommendation": "开展 EVs/LNP 局部靶向 siRNA 验证。",
            "cited_pmids": ["36991037"],
            "cited_ncts": [],
            "cited_fda_set_ids": [],
            "limitations_and_uncertainties": ["需开展在体生育力终点验证。"],
        },
        citation_checks=[
            CitationVerificationDetail(
                id_type="pmid",
                identifier="36991037",
                exists_externally=True,
                topic_relevant=True,
                status="verified_relevant",
            )
        ],
        guardrail_passed=True,
    )
    synthetic_jsonl.write_text(json.dumps(rec.model_dump(), ensure_ascii=False) + "\n", encoding="utf-8")

    res_syn = build_instant_replay_audit("PROK1", "target", detailed_jsonl=synthetic_jsonl)
    assert res_syn is not None
    assert res_syn["fs3_grade"] == "PASS"
    assert res_syn["recommended_modality"] == "siRNA_ASO_targeted_delivery"
    assert res_syn["verification_passed"] is True
    cite_df_syn = build_citations_dataframe(res_syn["report"])
    assert list(cite_df_syn.columns) == ["Source", "Identifier", "Direct URL"]
    assert len(cite_df_syn) == 1
    assert cite_df_syn.iloc[0]["Direct URL"].startswith("https://pubmed.ncbi.nlm.nih.gov/")

    # 2. 若本机或挂载卷存在完整 96 例评测明细，同步验证全部 4 个演示预设
    if DEFAULT_EVAL_DETAILED.is_file():
        for preset in SHOWCASE_PRESETS:
            res = build_instant_replay_audit(preset["entity_name"], preset["entity_type"])
            assert res is not None, f"Preset {preset['entity_name']} replay returned None"
            assert res["fs3_grade"] == preset["badge"]
            assert res["verification_passed"] is True
            assert res["hallucinated_ids"] == []
            cite_df = build_citations_dataframe(res["report"])
            assert len(cite_df) >= 1
            assert all(str(u).startswith("https://") for u in cite_df["Direct URL"])


def test_uploaded_csv_normalization_for_cross_disease_transfer():
    minimal = pd.DataFrame(
        {
            "compound": ["Tranilast", "acetylcysteine"],
            "reversal_score": [-9.5, -6.2],
            "woi_core_hits": ["LGR5", ""],
        }
    )
    norm = normalize_uploaded_candidates_df(minimal)
    assert list(norm["drug"]) == ["Tranilast", "acetylcysteine"]
    assert list(norm["woi_risk_flag"]) == ["CORE_HIT", "CLEAN"]
    assert list(norm["adjusted_rank"]) == [1, 2]

    with pytest.raises(ValueError):
        normalize_uploaded_candidates_df(pd.DataFrame({"foo": [1, 2]}))


def test_deterministic_discovery_prescreen_stratifies_in_offline_snapshot(monkeypatch):
    monkeypatch.setenv("ENDOSAFE_OFFLINE_SNAPSHOT", "1")
    monkeypatch.setenv("ENDOSAFE_CACHE_DIR", str(DEFAULT_SNAPSHOT_DIR))
    sample_candidates = [
        {"drug": "Carvedilol", "adjusted_rank": 1, "reversal_score": -11.0, "woi_risk_flag": "OTHER_HIT", "woi_core_hits": []},
        {"drug": "Tranilast", "adjusted_rank": 3, "reversal_score": -10.0, "woi_risk_flag": "CORE_HIT", "woi_core_hits": ["LGR5"]},
        {"drug": "Bosutinib", "adjusted_rank": 5, "reversal_score": -8.5, "woi_risk_flag": "OTHER_HIT", "woi_core_hits": []},
    ]
    res = run_deterministic_discovery_prescreen(sample_candidates)
    assert res["count"] == 3
    assert all(r["Status"] == "ok" for r in res["rows"])
    assert set(res["stratified"]["RED_LINE_BLOCK"]) == {"Carvedilol", "Bosutinib"}
    assert res["stratified"]["CAUTION"] == ["Tranilast"]


def test_eval_dashboard_assets_and_streamlit_apptest(tmp_path: Path):
    # 无 output 目录时的优雅降级验证（纯净容器安全）
    missing_assets = load_eval_dashboard_assets(
        summary_csv=tmp_path / "missing.csv",
        summary_json=tmp_path / "missing.json",
        detailed_jsonl=tmp_path / "missing.jsonl",
    )
    assert missing_assets["summary_df"] is None
    assert missing_assets["fig_ablation_exists"] is True
    assert missing_assets["fig_error_exists"] is True

    if DEFAULT_EVAL_SUMMARY_CSV.is_file():
        assets = load_eval_dashboard_assets()
        assert assets["summary_df"] is not None
        assert len(assets["summary_df"]) == 4

    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, f"Streamlit AppTest raised exception: {at.exception}"

    if DEFAULT_EVAL_DETAILED.is_file():
        prok1_btn = [b for b in at.button if "PROK1" in b.label][0]
        prok1_btn.click().run()
        assert not at.exception
        assert at.session_state["audit_result"]["entity_name"] == "PROK1"
        assert at.session_state["audit_result"]["recommended_modality"] == "siRNA_ASO_targeted_delivery"
