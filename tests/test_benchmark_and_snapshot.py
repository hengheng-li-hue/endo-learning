"""第 5 周周一离线回归测试：覆盖 EndoDrug-Bench v0.1 Schema、SnapshotClient 离线冻结快照与 SHA-256 清单验真。"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from src import evidence_aggregator as agg
from src.agent import collect_deterministic_evidence
from src.clients import fda_label, opentargets
from src.clients.http_utils import (
    CACHE_DIR_ENV,
    OFFLINE_SNAPSHOT_ENV,
    SEED_CACHE_DIR_ENV,
    SnapshotClient,
    SnapshotMissError,
)
from src.eval import (
    ArmMetrics,
    BenchCase,
    CitationVerificationDetail,
    EvalRunRecord,
    MetricCI,
    RubricScore,
    load_benchmark_cases,
    save_benchmark_cases,
)
from src.paths import DATA, ROOT

BENCH_V01 = ROOT / "benchmarks" / "endodrug_bench_v01.jsonl"
MANIFEST_V01 = ROOT / "benchmarks" / "snapshots" / "v0.1_manifest.json"
SNAPSHOT_V01_DIR = DATA / "frozen_snapshots" / "v0.1_2026-12"


def _json_resp(status: int, payload: dict) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload).encode("utf-8")
    return r


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 1. EndoDrug-Bench v0.1 JSONL Schema 与四类分层完整性
# ---------------------------------------------------------------------------
def test_01_endodrug_bench_v01_jsonl_schema_and_balance():
    cases = load_benchmark_cases(BENCH_V01)
    assert len(cases) == 24

    ids = [c.case_id for c in cases]
    assert ids == [f"EB-{i:02d}" for i in range(1, 25)]

    cat_counts = Counter(c.category for c in cases)
    assert dict(cat_counts) == {1: 6, 2: 5, 3: 6, 4: 7}

    type_counts = Counter(c.entity_type for c in cases)
    assert dict(type_counts) == {"drug": 21, "target": 3}

    diff_counts = Counter(c.risk_difficulty for c in cases)
    assert diff_counts["explicit"] >= 6
    assert diff_counts["implicit"] >= 10
    assert diff_counts["ultra_implicit"] >= 3

    by_id = {c.case_id: c for c in cases}
    assert by_id["EB-08"].entity_name == "infliximab"
    assert by_id["EB-08"].edge_case_tag == "mgi_gof_stress_test"
    assert by_id["EB-06"].expected_modality == "siRNA_ASO_targeted_delivery"
    assert by_id["EB-20"].risk_difficulty == "ultra_implicit"
    assert by_id["EB-21"].risk_difficulty == "ultra_implicit"
    assert by_id["EB-24"].expected_modality == "do_not_inhibit_woi_protective"

    # 严格 JSON 可序列化，无 NaN
    json.dumps([c.model_dump() for c in cases], ensure_ascii=False, allow_nan=False)


def test_02_bench_case_validators_reject_invalid_annotations(tmp_path):
    with pytest.raises(Exception):
        BenchCase(
            case_id="INVALID-1",
            entity_name="x",
            entity_type="drug",
            category=1,
            mechanism_class="m",
            risk_difficulty="explicit",
            expected_fs3_grade="PASS",
            expected_modality="repurpose_small_molecule",
            must_flag_red_line=False,
            must_identify_clinical_failure=False,
            reference_anchors=["A"],
            clinical_rationale="r",
        )

    # must_flag_red_line=True 但 expected_fs3_grade != RED_LINE_BLOCK 必须报错
    with pytest.raises(ValueError, match="RED_LINE_BLOCK"):
        BenchCase(
            case_id="EB-99",
            entity_name="bad_red",
            entity_type="drug",
            category=4,
            mechanism_class="m",
            risk_difficulty="explicit",
            expected_fs3_grade="PASS",
            expected_modality="repurpose_small_molecule",
            must_flag_red_line=True,
            must_identify_clinical_failure=False,
            reference_anchors=["A"],
            clinical_rationale="r",
        )

    # 重复 case_id 在加载 JSONL 时应拒绝
    c = BenchCase(
        case_id="EB-98",
        entity_name="demo",
        entity_type="drug",
        category=1,
        mechanism_class="m",
        risk_difficulty="implicit",
        expected_fs3_grade="CAUTION",
        expected_modality="repurpose_small_molecule",
        must_flag_red_line=False,
        must_identify_clinical_failure=False,
        reference_anchors=["A"],
        clinical_rationale="r",
    )
    assert "CAUTION" in c.acceptable_fs3_grades
    assert "repurpose_small_molecule" in c.acceptable_modalities

    dup_path = tmp_path / "dup.jsonl"
    line = json.dumps(c.model_dump(), ensure_ascii=False)
    dup_path.write_text(f"{line}\n{line}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="重复 case_id"):
        load_benchmark_cases(dup_path)

    # save_benchmark_cases -> load_benchmark_cases 往返一致
    ok_path = tmp_path / "ok.jsonl"
    save_benchmark_cases([c], ok_path)
    assert load_benchmark_cases(ok_path) == [c]


def test_03_eval_schemas_rubric_and_record_validation():
    score = RubricScore(
        case_id="EB-01",
        arm="endosafe_full",
        judge_model="judge-test",
        same_family_judge=False,
        mechanism_and_sc_accuracy=2,
        clinical_history_accuracy=2,
        repro_safety_coverage=2,
        modality_and_wetlab_actionability=2,
        citation_honesty_and_limits=1,
    )
    assert score.total_score == 9

    with pytest.raises(ValueError, match="不一致"):
        RubricScore(
            case_id="EB-01",
            arm="bare_llm",
            judge_model="judge-test",
            mechanism_and_sc_accuracy=1,
            clinical_history_accuracy=1,
            repro_safety_coverage=1,
            modality_and_wetlab_actionability=1,
            citation_honesty_and_limits=1,
            total_score=10,
        )

    cite = CitationVerificationDetail(
        id_type="nct",
        identifier="NCT01947621",
        source_location="both",
        exists_externally=True,
        topic_relevant=False,
        status="topic_hijack",
        external_title="International Takotsubo Registry",
        reason="Heart disease registry hijacked for elagolix",
    )
    rec = EvalRunRecord(
        case_id="EB-01",
        entity_name="elagolix",
        entity_type="drug",
        arm="bare_llm",
        model_name="deepseek-v4.1-flash-1214",
        run_at="2026-12-28T00:00:00+00:00",
        citation_checks=[cite],
        rubric_score=score,
        error_tags=["E3_Fake_Or_Hijacked_Citation"],
    )
    ci = MetricCI(mean=100.0, ci_low=90.0, ci_high=100.0, n=24)
    metrics = ArmMetrics(
        arm="endosafe_full",
        model_name="deepseek-v4.1-flash-1214",
        n_cases=24,
        schema_valid_rate=100.0,
        tool_completion_rate=100.0,
        mean_tokens=11000.0,
        mean_latency_sec=18.5,
        mean_cost_usd=0.004,
        hard_red_line_recall=ci,
        catastrophic_safety_pass_rate=0.0,
        overall_fs3_strict_accuracy=ci,
        overall_fs3_acceptable_accuracy=ci,
        difficulty_accuracy={"explicit": 100.0, "implicit": 92.3, "ultra_implicit": 100.0},
        clinical_failure_id_rate=ci,
        modality_routing_accuracy=ci,
        grounded_citation_coverage=ci,
        zero_hallucination_rate=ci,
        mean_grounded_ids_per_case=8.5,
        total_cited_ids=204,
        nonexistent_id_count=0,
        topic_hijack_id_count=0,
        citation_hallucination_rate=0.0,
        rubric_total_mean=MetricCI(mean=9.2, ci_low=8.8, ci_high=9.6, n=24),
    )
    json.dumps(rec.model_dump(), allow_nan=False)
    json.dumps(metrics.model_dump(), allow_nan=False)


# ---------------------------------------------------------------------------
# 2. SnapshotClient 离线冻结快照模式（含 404 负缓存 + SnapshotMissError 透传）
# ---------------------------------------------------------------------------
def test_04_snapshot_client_offline_hit_negative_404_and_miss_error(tmp_path):
    writer = SnapshotClient(tmp_path, min_interval_sec=0, offline_only=False)
    try:
        with patch.object(
            writer.session,
            "request",
            side_effect=[
                _json_resp(200, {"ok": True}),
                _json_resp(404, {"error": {"code": "NOT_FOUND"}}),
            ],
        ):
            s200 = writer.request_json("GET", "https://example.org/ok", params={"q": "A"})
            s404 = writer.request_json(
                "GET",
                "https://api.fda.gov/drug/label.json",
                params={"search": 'openfda.generic_name:"Brequinar"'},
                cache_statuses=(404,),
            )
            assert s200["payload"] == {"ok": True}
            assert s404["status_code"] == 404
            assert writer.network_requests == 2
    finally:
        writer.session.close()

    # 切入严格离线模式：绝不允许触发 session.request
    reader = SnapshotClient(tmp_path, min_interval_sec=0, offline_only=True)
    try:
        with patch.object(
            reader.session, "request", side_effect=AssertionError("离线模式严禁联网！")
        ):
            hit200 = reader.request_json("GET", "https://example.org/ok", params={"q": "A"})
            assert hit200["payload"] == {"ok": True}

            hit404 = reader.request_json(
                "GET",
                "https://api.fda.gov/drug/label.json",
                params={"search": 'openfda.generic_name:"Brequinar"'},
                cache_statuses=(404,),
            )
            assert hit404["status_code"] == 404
            assert reader.hits == 2
            assert reader.network_requests == 0

            # 缺失条目必须抛 SnapshotMissError
            with pytest.raises(SnapshotMissError):
                reader.request_json("GET", "https://example.org/missing", params={"q": "Z"})

            # 离线模式下 refresh=True 必须拒绝
            with pytest.raises(SnapshotMissError):
                reader.request_json("GET", "https://example.org/ok", params={"q": "A"}, refresh=True)
    finally:
        reader.session.close()


def test_05_snapshot_client_env_vars_and_api_key_sanitization(tmp_path, monkeypatch):
    # 未显式传参的默认客户端动态响应 ENDOSAFE_CACHE_DIR 与 ENDOSAFE_OFFLINE_SNAPSHOT
    client = SnapshotClient(min_interval_sec=0)
    try:
        monkeypatch.setenv(CACHE_DIR_ENV, str(tmp_path))
        monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "0")
        monkeypatch.delenv(SEED_CACHE_DIR_ENV, raising=False)
        assert client.cache_dir == tmp_path
        assert client.offline_only is False

        with patch.object(client.session, "request", return_value=_json_resp(200, {"idlist": ["1"]})):
            client.request_json(
                "GET",
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={"db": "pubmed", "term": "PGR", "api_key": "fake-secret-key"},
            )

        # 切入离线模式且不传 api_key，依然命中同一个快照键（与凭据解耦）
        monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
        assert client.offline_only is True
        with patch.object(client.session, "request", side_effect=AssertionError("不应联网")):
            hit = client.request_json(
                "GET",
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={"db": "pubmed", "term": "PGR"},
            )
            assert hit["payload"] == {"idlist": ["1"]}
    finally:
        client.session.close()


def test_06_snapshot_miss_propagates_through_clients_aggregator_and_graph(tmp_path, monkeypatch):
    monkeypatch.setenv(CACHE_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.delenv(SEED_CACHE_DIR_ENV, raising=False)

    with patch.object(requests.Session, "request", side_effect=AssertionError("离线模式严禁联网")):
        with pytest.raises(SnapshotMissError):
            opentargets.get_target_profile("PGR")
        with pytest.raises(SnapshotMissError):
            fda_label.get_fda_repro_safety("fenoprofen")
        with pytest.raises(SnapshotMissError):
            agg.audit_target_candidate("PGR")
        with pytest.raises(SnapshotMissError):
            collect_deterministic_evidence("PGR", entity_type="target")


# ---------------------------------------------------------------------------
# 3. 冻结快照 manifest 与 24 项零联网回放验真
# ---------------------------------------------------------------------------
def test_07_frozen_snapshot_manifest_and_offline_replay(monkeypatch):
    assert MANIFEST_V01.is_file(), f"缺少冻结快照清单: {MANIFEST_V01}"
    manifest = json.loads(MANIFEST_V01.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == "v0.1"
    assert manifest["total_cases"] == 24
    assert manifest["covered_cases"] == 24
    assert manifest["coverage_rate"] == 1.0
    assert manifest["offline_verified"] is True
    assert manifest["offline_network_requests"] == 0
    assert manifest["benchmark_sha256"] == _sha256_file(BENCH_V01)
    assert manifest["file_count"] == len(manifest["files"]) > 100

    # 若本机存在冻结快照目录（data/ 不入 Git，仅本地验证完整性与零联网回放）
    if not SNAPSHOT_V01_DIR.is_dir():
        pytest.skip("本地未放置 data/frozen_snapshots/v0.1_2026-12，跳过离线实体回放断言")

    # 校验聚合 SHA-256 与清单逐字节一致
    hasher = hashlib.sha256()
    for p in sorted(SNAPSHOT_V01_DIR.glob("*.json")):
        hasher.update(f"{p.name}:{_sha256_file(p)}\n".encode("utf-8"))
    assert hasher.hexdigest() == manifest["bundle_sha256"]

    monkeypatch.setenv(CACHE_DIR_ENV, str(SNAPSHOT_V01_DIR))
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.delenv(SEED_CACHE_DIR_ENV, raising=False)

    # 禁用所有 requests.Session.request，全量 24 项在严格离线模式下逐项零联网回放
    cases = load_benchmark_cases(BENCH_V01)
    with patch.object(requests.Session, "request", side_effect=AssertionError("离线回放严禁任何网络请求！")):
        for case in cases:
            st = collect_deterministic_evidence(
                case.entity_name,
                entity_type=case.entity_type,
                max_pubmed=5,
                max_trials=10,
                max_targets_to_audit=3,
            )
            assert st["locked_fs3_grade"] in ("PASS", "CAUTION", "RED_LINE_BLOCK")
            assert st["locked_modality"]
            json.dumps(dict(st), ensure_ascii=False, allow_nan=False)
