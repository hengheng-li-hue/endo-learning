"""周四打包规范（pyproject.toml / endosafe CLI）与 3-Tab Streamlit Web Demo 离线自动化测试。"""
from __future__ import annotations

import importlib.metadata as md
import tomllib

import pandas as pd
import pytest

from app.demo_helpers import (
    DEFAULT_SNAPSHOT_DIR,
    SHOWCASE_PRESETS,
    build_citations_dataframe,
    build_instant_replay_audit,
    configure_snapshot_environment,
    load_eval_dashboard_assets,
    normalize_uploaded_candidates_df,
    run_deterministic_discovery_prescreen,
)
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


def test_showcase_presets_instant_replay_and_citations_table():
    assert len(SHOWCASE_PRESETS) == 4
    for preset in SHOWCASE_PRESETS:
        res = build_instant_replay_audit(preset["entity_name"], preset["entity_type"])
        assert res is not None, f"Preset {preset['entity_name']} replay returned None"
        assert res["fs3_grade"] == preset["badge"]
        assert res["verification_passed"] is True
        assert res["hallucinated_ids"] == []
        cite_df = build_citations_dataframe(res["report"])
        assert list(cite_df.columns) == ["Source", "Identifier", "Direct URL"]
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


def test_eval_dashboard_assets_and_streamlit_apptest():
    assets = load_eval_dashboard_assets()
    assert assets["summary_df"] is not None
    assert len(assets["summary_df"]) == 4
    assert assets["fig_ablation_exists"] is True
    assert assets["fig_error_exists"] is True

    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, f"Streamlit AppTest raised exception: {at.exception}"
    # 切换至 PROK1 预设按钮验证状态更新无报错
    prok1_btn = [b for b in at.button if "PROK1" in b.label][0]
    prok1_btn.click().run()
    assert not at.exception
    assert at.session_state["audit_result"]["entity_name"] == "PROK1"
    assert at.session_state["audit_result"]["recommended_modality"] == "siRNA_ASO_targeted_delivery"
