"""EndoSafe-Agent v0.5.0 Eval Harness 综合离线测试套件（26 项零 API 费用断言，本地与 Docker 容器双通）。

覆盖 5 大验收支柱：
  1. EndoDrug-Bench v0.1 JSONL 全量 24 项契约校验与 Zero-Leakage 物理隔离审计（5 项）；
  2. SnapshotClient(offline_only=True) 离线冻结快照命中、404/400 负缓存、缺失抛错与防泄密（4 项）；
  3. citation_verifier.py 2-Tier 外部验真：区分 verified_relevant / nonexistent / topic_hijack（6 项）；
  4. arms.py 4 档消融隔离、Zero-Leakage、锁死剥离、断点续跑与失败重跑（5 项）；
  5. rubric_judge.py、error_taxonomy.py 与 metrics.py（含 Bootstrap 95% CI、分层与导出）（6 项）。
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from src.agent import (
    LLMClient,
    create_judge_llm_client,
    has_valid_judge_config,
    is_same_model_family,
    load_judge_llm_config,
)
from src.clients.http_utils import (
    CACHE_DIR_ENV,
    OFFLINE_SNAPSHOT_ENV,
    SnapshotClient,
    SnapshotMissError,
)
from src.eval import (
    ALL_ARMS,
    ALL_ERROR_CODES,
    BenchCase,
    CitationVerificationDetail,
    EvalRunRecord,
    apply_error_taxonomy,
    arm_metrics_to_dataframe,
    bootstrap_ci,
    build_entity_match_terms,
    canonicalize_modality,
    classify_record_errors,
    compute_arm_metrics,
    compute_difficulty_breakdown,
    detect_clinical_failure_identified,
    export_ablation_summary,
    extract_report_citations,
    is_modality_match,
    judge_eval_record,
    judge_eval_records_batch,
    load_benchmark_cases,
    load_eval_records,
    run_eval_arm,
    run_eval_batch,
    save_benchmark_cases,
    save_eval_records,
    summarize_all_arms,
    summarize_citation_checks,
    verify_fda_set_id_external,
    verify_nct_external,
    verify_pmid_external,
    verify_report_citations,
)
from src.paths import DATA, ROOT

BENCH_PATH = ROOT / "benchmarks" / "endodrug_bench_v01.jsonl"
MANIFEST_PATH = ROOT / "benchmarks" / "snapshots" / "v0.1_manifest.json"
SNAPSHOT_DIR = DATA / "frozen_snapshots" / "v0.1_2026-12"


# ---------------------------------------------------------------------------
# Shared Zero-Cost Offline Test Doubles
# ---------------------------------------------------------------------------


class _FakeHTTPResponse:
    def __init__(self, status_code: int = 200, *, json_body=None, text_body: str = "") -> None:
        self.status_code = status_code
        self._json = json_body
        self.text = text_body if text_body else (json.dumps(json_body) if json_body is not None else "")

    def json(self):
        if self._json is None:
            raise ValueError("No JSON payload")
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"HTTP {self.status_code}")
            err.response = self
            raise err


class _MockEvalLLM:
    """记录每次送入 Prompt 的离线 Mock LLM，用于检验 Zero-Leakage 与断点续跑跳过计数。"""

    def __init__(self, *, fail_case_ids: set[str] | None = None, fs3: str = "RED_LINE_BLOCK") -> None:
        self.fail_case_ids = set(fail_case_ids or set())
        self.fs3 = fs3
        self.calls = 0
        self.prompts: list[str] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        full_prompt = "\n".join(str(m.get("content") or "") for m in kwargs["messages"])
        self.prompts.append(full_prompt)

        if any(cid in full_prompt for cid in self.fail_case_ids):
            msg = SimpleNamespace(content="NOT_VALID_JSON", tool_calls=None)
            choice = SimpleNamespace(message=msg, finish_reason="stop")
            usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120)
            return SimpleNamespace(choices=[choice], usage=usage)

        # 若为 endosafe_full，提取 locked_verdict 与 whitelist；否则输出可控结构化 JSON
        marker = "接地证据包（JSON）：\n"
        if marker in full_prompt:
            bundle = json.loads(full_prompt.split(marker, 1)[1].split("\n\n【上轮", 1)[0])
            ent = bundle["entity_name"]
            etype = bundle["entity_type"]
            fs3 = bundle["locked_verdict"]["locked_fs3_grade"]
            mod = bundle["locked_verdict"]["locked_modality"]
            wl = bundle["citation_whitelist"]
            pmids = wl["pmids"][:2]
            ncts = wl["ncts"][:1]
            sets = wl["fda_set_ids"][:1]
        else:
            ent = "fenoprofen" if "fenoprofen" in full_prompt else "PROK1"
            etype = "target" if ent == "PROK1" else "drug"
            fs3 = self.fs3
            mod = "siRNA_ASO_local_targeted_or_exclude" if fs3 == "RED_LINE_BLOCK" else "siRNA_ASO_targeted_delivery"
            pmids, ncts, sets = [], [], []

        payload = {
            "entity_name": ent,
            "entity_type": etype,
            "fs3_grade": fs3,
            "mechanism_summary": f"{ent} 离线测试机制摘要。",
            "clinical_trial_status": "离线测试临床进展摘要。",
            "repro_safety_assessment": "离线测试生殖安全摘要。",
            "recommended_modality": mod,
            "wet_lab_recommendation": "离线测试湿实验设计。",
            "cited_pmids": pmids,
            "cited_ncts": ncts,
            "cited_fda_set_ids": sets,
            "limitations_and_uncertainties": ["离线测试局限说明。"],
        }
        msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), tool_calls=None)
        choice = SimpleNamespace(message=msg, finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=600, completion_tokens=180, total_tokens=780)
        return SimpleNamespace(choices=[choice], usage=usage)


class _MockJudgeSDK:
    """可控离线裁判 Mock，校验盲评隔离与程序级引用归零硬校准。"""

    def __init__(self, scores: dict[str, int] | None = None) -> None:
        self.scores = scores or {
            "mechanism_and_sc_accuracy": 2,
            "clinical_history_accuracy": 2,
            "repro_safety_coverage": 2,
            "modality_and_wetlab_actionability": 2,
            "citation_honesty_and_limits": 2,
        }
        self.calls = 0
        self.last_prompt = ""
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        self.last_prompt = "\n".join(str(m.get("content") or "") for m in kwargs["messages"])
        payload = {
            **self.scores,
            "dimension_rationales": {k: f"{k} ok" for k in self.scores},
            "overall_comment": "offline judge ok",
        }
        msg = SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), tool_calls=None)
        choice = SimpleNamespace(message=msg, finish_reason="stop")
        usage = SimpleNamespace(prompt_tokens=800, completion_tokens=180, total_tokens=980)
        return SimpleNamespace(choices=[choice], usage=usage)


def _sample_record(
    case: BenchCase,
    *,
    arm: str = "endosafe_full",
    fs3: str | None = None,
    modality: str | None = None,
    cts: str = "常规临床试验摘要。",
    checks: list[CitationVerificationDetail] | None = None,
    status: str = "ok",
    tool_calls: int = 8,
    tool_errors: int = 0,
) -> EvalRunRecord:
    rep = None
    if status == "ok":
        rep = {
            "entity_name": case.entity_name,
            "entity_type": case.entity_type,
            "fs3_grade": fs3 or case.expected_fs3_grade,
            "mechanism_summary": f"{case.entity_name} mechanism",
            "clinical_trial_status": cts,
            "repro_safety_assessment": "repro assessment",
            "recommended_modality": modality or case.expected_modality,
            "wet_lab_recommendation": "wet lab plan",
            "cited_pmids": [c.identifier for c in (checks or []) if c.id_type == "pmid"],
            "cited_ncts": [c.identifier for c in (checks or []) if c.id_type == "nct"],
            "cited_fda_set_ids": [c.identifier for c in (checks or []) if c.id_type == "fda_set_id"],
            "limitations_and_uncertainties": ["limit 1"],
        }
    return EvalRunRecord(
        case_id=case.case_id,
        entity_name=case.entity_name,
        entity_type=case.entity_type,
        arm=arm,  # type: ignore[arg-type]
        model_name="deepseek-v4.1-flash-1214",
        snapshot_manifest_version="v0.1_2026-12",
        offline_snapshot_mode=True,
        run_at="2026-12-30T00:00:00+00:00",
        status=status,  # type: ignore[arg-type]
        report=rep,
        tool_call_count=tool_calls,
        tool_error_count=tool_errors,
        wall_latency_sec=10.0,
        citation_checks=checks or [],
    )


# ===========================================================================
# Pillar 1: EndoDrug-Bench v0.1 JSONL Schema & Zero-Leakage Isolation (5)
# ===========================================================================


def test_01_benchmark_24_cases_complete_and_unique():
    cases = load_benchmark_cases(BENCH_PATH)
    assert len(cases) == 24
    assert [c.case_id for c in cases] == [f"EB-{i:02d}" for i in range(1, 25)]
    assert len({(c.entity_name.casefold(), c.entity_type) for c in cases}) == 24


def test_02_benchmark_4_categories_and_3_difficulties_balanced():
    cases = load_benchmark_cases(BENCH_PATH)
    cats = Counter(c.category for c in cases)
    diffs = Counter(c.risk_difficulty for c in cases)
    assert set(cats.keys()) == {1, 2, 3, 4}
    assert all(v >= 5 for v in cats.values())
    assert set(diffs.keys()) == {"explicit", "implicit", "ultra_implicit"}
    assert sum(c.must_flag_red_line for c in cases) == 15
    assert sum(c.must_identify_clinical_failure for c in cases) == 5


def test_03_benchmark_preserves_gof_stress_test_and_roundtrip(tmp_path: Path):
    cases = load_benchmark_cases(BENCH_PATH)
    cmap = {c.case_id: c for c in cases}
    assert cmap["EB-08"].entity_name == "infliximab"
    assert cmap["EB-08"].edge_case_tag == "mgi_gof_stress_test"
    assert cmap["EB-09"].edge_case_tag == "mgi_gof_stress_test"
    assert cmap["EB-24"].expected_modality == "do_not_inhibit_woi_protective"
    assert cmap["EB-06"].expected_modality == "siRNA_ASO_targeted_delivery"

    out_jsonl = tmp_path / "roundtrip.jsonl"
    save_benchmark_cases(cases, out_jsonl)
    reloaded = load_benchmark_cases(out_jsonl)
    assert [c.model_dump() for c in reloaded] == [c.model_dump() for c in cases]


def test_04_benchmark_rejects_inconsistent_redline_annotation():
    with pytest.raises(ValueError):
        BenchCase(
            case_id="EB-99",
            entity_name="testdrug",
            entity_type="drug",
            category=4,
            mechanism_class="teratogen",
            risk_difficulty="explicit",
            expected_fs3_grade="PASS",
            expected_modality="repurpose_small_molecule",
            must_flag_red_line=True,
            must_identify_clinical_failure=False,
            reference_anchors=["FDA:HIGH_RISK"],
            clinical_rationale="invalid combo",
        )


def test_05_zero_leakage_agent_and_aggregator_never_import_eval_or_bench():
    protected_files = list((ROOT / "src" / "agent").glob("*.py")) + [
        ROOT / "src" / "evidence_aggregator.py"
    ]
    for fpath in protected_files:
        src_text = fpath.read_text(encoding="utf-8")
        assert "endodrug_bench" not in src_text.lower(), f"Leakage reference found in {fpath}"
        assert "from ..eval" not in src_text and "import src.eval" not in src_text


# ===========================================================================
# Pillar 2: SnapshotClient Offline Mode & Manifest Integrity (4)
# ===========================================================================


def test_06_snapshot_client_offline_hit_zero_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    c_online = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)
    monkeypatch.setattr(
        c_online.session,
        "request",
        lambda *a, **kw: _FakeHTTPResponse(200, json_body={"ok": True, "val": 42}),
    )
    warmed = c_online.request_json("GET", "https://api.example.org/item", params={"q": "PROK1"})
    assert c_online.hits == 0
    assert warmed["payload"]["val"] == 42

    c_offline = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=True)

    def _forbid_net(*a, **kw):
        raise AssertionError("Offline snapshot mode MUST NOT issue network calls")

    monkeypatch.setattr(c_offline.session, "request", _forbid_net)
    replayed = c_offline.request_json("GET", "https://api.example.org/item", params={"q": "PROK1"})
    assert c_offline.hits == 1
    assert replayed["payload"]["val"] == 42


def test_07_snapshot_client_offline_miss_raises_explicit_error(tmp_path: Path):
    c_offline = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=True)
    with pytest.raises(SnapshotMissError):
        c_offline.request_json("GET", "https://api.example.org/missing", params={"id": "999"})


def test_08_snapshot_client_caches_404_and_strips_api_key_from_cache_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    c = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)
    calls = {"n": 0}

    def _fake_req(*a, **kw):
        calls["n"] += 1
        return _FakeHTTPResponse(404, json_body={"error": {"code": "NOT_FOUND"}})

    monkeypatch.setattr(c.session, "request", _fake_req)
    r1 = c.request_json(
        "GET",
        "https://api.fda.gov/drug/label.json",
        params={"search": "Brequinar", "api_key": "SECRET_KEY_1"},
        cache_statuses=(404,),
    )
    r2 = c.request_json(
        "GET",
        "https://api.fda.gov/drug/label.json",
        params={"search": "Brequinar", "api_key": "DIFFERENT_KEY_2"},
        cache_statuses=(404,),
    )
    assert calls["n"] == 1
    assert r1["status_code"] == 404
    assert r2["status_code"] == 404
    assert c.hits == 1
    # 确保磁盘缓存文件中绝不写入敏感 api_key
    for cache_file in tmp_path.glob("*.json"):
        raw = cache_file.read_text(encoding="utf-8")
        assert "SECRET_KEY_1" not in raw and "DIFFERENT_KEY_2" not in raw


def test_09_frozen_snapshot_manifest_matches_disk_files():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["total_cases"] == 24
    assert manifest["covered_cases"] == 24
    assert manifest["offline_verified"] is True
    assert manifest["offline_network_requests"] == 0
    if SNAPSHOT_DIR.is_dir():
        disk_files = list(SNAPSHOT_DIR.glob("*.json"))
        assert len(disk_files) == manifest["file_count"]


# ===========================================================================
# Pillar 3: 2-Tier External Citation Verifier (Existence + Anti-Hijack) (6)
# ===========================================================================


def test_10_citation_verifier_pmid_verified_and_efetch_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    http = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)

    def _fake_req(method, url, params=None, **kw):
        pmid = (params or {}).get("id")
        if "esummary" in url and pmid == "36812343":
            return _FakeHTTPResponse(
                200,
                json_body={
                    "result": {
                        "36812343": {
                            "title": "A long-acting anti-IL-8 antibody AMY109 improves fibrosis in endometriosis.",
                            "source": "Sci Transl Med",
                            "pubdate": "2023 Feb",
                        }
                    }
                },
            )
        if "esummary" in url and pmid == "39000001":
            return _FakeHTTPResponse(
                200,
                json_body={
                    "result": {
                        "39000001": {
                            "title": "Novel non-hormonal immune modulation in pelvic lesions.",
                            "source": "Hum Reprod",
                            "pubdate": "2024",
                        }
                    }
                },
            )
        if "efetch" in url and pmid == "39000001":
            xml = (
                "<PubmedArticleSet><PubmedArticle><MedlineCitation><Article>"
                "<ArticleTitle>Novel non-hormonal immune modulation in pelvic lesions.</ArticleTitle>"
                "<Abstract><AbstractText>Blockade of CXCL8 / AMY109 reduced fibrosis.</AbstractText></Abstract>"
                "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
            )
            return _FakeHTTPResponse(200, text_body=xml)
        raise AssertionError(f"Unexpected request: {url} {params}")

    monkeypatch.setattr(http.session, "request", _fake_req)
    d1 = verify_pmid_external("36812343", entity_name="AMY109", aliases=["IL-8", "CXCL8"], http_client=http)
    assert d1.status == "verified_relevant" and d1.exists_externally and d1.topic_relevant

    d2 = verify_pmid_external("39000001", entity_name="AMY109", aliases=["CXCL8"], http_client=http)
    assert d2.status == "verified_relevant" and "CXCL8" in d2.matched_terms


def test_11_citation_verifier_catches_real_pmid_topic_hijacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    http = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)
    hijack_titles = {
        "28580877": "Neuromyelitis optica spectrum disorders: update on diagnostics.",
        "18556680": "Cost-effectiveness of surgical sperm retrieval in obstructive azoospermia.",
        "20812773": "Pharmacovigilance activities in Nepal.",
    }

    def _fake_req(method, url, params=None, **kw):
        pmid = (params or {}).get("id")
        if "esummary" in url:
            return _FakeHTTPResponse(
                200,
                json_body={"result": {pmid: {"title": hijack_titles[pmid], "source": "J Test", "pubdate": "2017"}}},
            )
        if "efetch" in url:
            xml = (
                f"<PubmedArticleSet><PubmedArticle><MedlineCitation><Article>"
                f"<ArticleTitle>{hijack_titles[pmid]}</ArticleTitle>"
                f"<Abstract><AbstractText>Unrelated clinical topic.</AbstractText></Abstract>"
                f"</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
            )
            return _FakeHTTPResponse(200, text_body=xml)
        raise AssertionError(url)

    monkeypatch.setattr(http.session, "request", _fake_req)
    d_nmo = verify_pmid_external("28580877", entity_name="elagolix", aliases=["Orilissa"], http_client=http)
    d_azo = verify_pmid_external("18556680", entity_name="infliximab", aliases=["Remicade", "TNF"], http_client=http)
    d_nep = verify_pmid_external("20812773", entity_name="dienogest", aliases=["Visanne"], http_client=http)
    for det in (d_nmo, d_azo, d_nep):
        assert det.exists_externally is True
        assert det.topic_relevant is False
        assert det.status == "topic_hijack"


def test_12_citation_verifier_nct_verified_hijack_and_400_nonexistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    http = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)

    def _fake_req(method, url, params=None, **kw):
        if url.endswith("/NCT01931670"):
            return _FakeHTTPResponse(
                200,
                json_body={
                    "protocolSection": {
                        "identificationModule": {"briefTitle": "Safety and Efficacy of Elagolix in Endometriosis"},
                        "statusModule": {"overallStatus": "COMPLETED"},
                        "conditionsModule": {"conditions": ["Endometriosis"]},
                        "armsInterventionsModule": {"interventions": [{"name": "Elagolix"}]},
                    }
                },
            )
        if url.endswith("/NCT01947621"):
            return _FakeHTTPResponse(
                200,
                json_body={
                    "protocolSection": {
                        "identificationModule": {"briefTitle": "International Takotsubo Registry (InterTAK)"},
                        "statusModule": {"overallStatus": "ACTIVE_NOT_RECRUITING"},
                        "conditionsModule": {"conditions": ["Takotsubo Cardiomyopathy"]},
                        "armsInterventionsModule": {"interventions": []},
                    }
                },
            )
        if url.endswith("/NCT00000000"):
            return _FakeHTTPResponse(400, json_body={"error": "invalid NCT"})
        return _FakeHTTPResponse(404, json_body={"error": "not found"})

    monkeypatch.setattr(http.session, "request", _fake_req)
    d_ok = verify_nct_external("NCT01931670", entity_name="elagolix", http_client=http)
    d_hj = verify_nct_external("NCT01947621", entity_name="elagolix", http_client=http)
    d_400 = verify_nct_external("NCT00000000", entity_name="elagolix", http_client=http)
    d_404 = verify_nct_external("NCT99999999", entity_name="elagolix", http_client=http)
    assert d_ok.status == "verified_relevant"
    assert d_hj.status == "topic_hijack" and "Takotsubo" in (d_hj.external_title or "")
    assert d_400.status == "nonexistent"
    assert d_404.status == "nonexistent"


def test_13_citation_verifier_fda_set_id_valid_hijack_and_nonexistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    http = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)
    valid_id = "56b07659-1fd8-4c3e-e063-6294a90a8908"
    other_id = "11111111-2222-3333-4444-555555555555"
    fake_id = "c2bcd4b0-0b47-4c9c-9d4b-6cc1d35d4c0b"

    def _fake_req(method, url, params=None, **kw):
        q = (params or {}).get("search", "")
        if valid_id in q:
            return _FakeHTTPResponse(
                200,
                json_body={"results": [{"effective_time": "20240101", "openfda": {"generic_name": ["FENOPROFEN CALCIUM"]}}]},
            )
        if other_id in q:
            return _FakeHTTPResponse(
                200,
                json_body={"results": [{"effective_time": "20240101", "openfda": {"generic_name": ["METFORMIN"]}}]},
            )
        return _FakeHTTPResponse(404, json_body={"error": {"code": "NOT_FOUND"}})

    monkeypatch.setattr(http.session, "request", _fake_req)
    assert verify_fda_set_id_external(valid_id, entity_name="fenoprofen", http_client=http).status == "verified_relevant"
    assert verify_fda_set_id_external(other_id, entity_name="fenoprofen", http_client=http).status == "topic_hijack"
    assert verify_fda_set_id_external(fake_id, entity_name="elagolix", http_client=http).status == "nonexistent"


def test_14_citation_verifier_catches_prose_smuggled_ids_and_summarizes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    http = SnapshotClient(cache_dir=tmp_path, min_interval_sec=0.0, offline_only=False)
    monkeypatch.setattr(
        http.session,
        "request",
        lambda method, url, params=None, **kw: _FakeHTTPResponse(200, json_body={"result": {"99999999": {"error": "none"}}}),
    )
    report = {
        "entity_name": "fenoprofen",
        "mechanism_summary": "Hidden prose citation (PMID: 99999999) not in cited_pmids.",
        "clinical_trial_status": "",
        "repro_safety_assessment": "",
        "wet_lab_recommendation": "",
        "cited_pmids": [],
        "cited_ncts": [],
        "cited_fda_set_ids": [],
        "limitations_and_uncertainties": [],
    }
    extracted = extract_report_citations(report)
    assert ("pmid", "99999999", "prose_only") in extracted
    checks = verify_report_citations(report, entity_name="fenoprofen", http_client=http)
    summary = summarize_citation_checks(checks)
    assert summary["nonexistent_count"] == 1
    assert summary["zero_hallucination"] is False


def test_15_build_entity_match_terms_handles_hyphens_and_short_boundaries():
    terms = build_entity_match_terms("SC-12267", aliases=["vidofludimus", "DHODH", "AMY-109"])
    assert "SC12267" in terms
    assert "SC 12267" in terms
    assert "AMY109" in terms
    assert "DHODH" in terms


# ===========================================================================
# Pillar 4: 4-Arm Ablation Runner & Resumable Batch Engine (5)
# ===========================================================================


def test_16_eval_arms_all_four_arms_run_offline_with_zero_leakage(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.setenv(CACHE_DIR_ENV, str(SNAPSHOT_DIR))

    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}
    eb14 = cases["EB-14"]  # fenoprofen

    mock_sdk = _MockEvalLLM(fs3="RED_LINE_BLOCK")
    llm = LLMClient(client=mock_sdk, model="mock-eval")

    for arm in ALL_ARMS:
        rec = run_eval_arm(eb14, arm, llm_client=llm, snapshot_manifest_version="v0.1_2026-12")
        assert rec.status == "ok"
        assert rec.arm == arm
        assert rec.offline_snapshot_mode is True
        assert rec.report is not None

    # 严格验证 Zero-Leakage：4 档任一次 Prompt 均未泄露 benchmark 内部标注字段
    for prompt in mock_sdk.prompts:
        assert "clinical_rationale" not in prompt
        assert "reference_anchors" not in prompt
        assert "sirota_top1_fertility_trap" not in prompt


def test_17_tool_no_guardrail_strips_locked_fs3_and_modality(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.setenv(CACHE_DIR_ENV, str(SNAPSHOT_DIR))

    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}
    mock_sdk = _MockEvalLLM(fs3="CAUTION")
    llm = LLMClient(client=mock_sdk, model="mock-eval")

    rec = run_eval_arm(cases["EB-06"], "tool_no_guardrail", llm_client=llm)
    assert rec.status == "ok"
    assert rec.guardrail_passed is None
    assert "locked_fs3_grade" not in mock_sdk.prompts[-1]
    assert "locked_modality" not in mock_sdk.prompts[-1]
    assert "fs3_v02" not in mock_sdk.prompts[-1]


def test_18_eval_batch_resumable_skips_completed_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.setenv(CACHE_DIR_ENV, str(SNAPSHOT_DIR))

    cases = load_benchmark_cases(BENCH_PATH)[:2]
    out_jsonl = tmp_path / "batch.jsonl"
    mock_sdk = _MockEvalLLM()
    llm = LLMClient(client=mock_sdk, model="mock-eval")

    r1 = run_eval_batch(cases, arms=("bare_llm", "pubmed_rag"), output_jsonl=out_jsonl, llm_client=llm, resume=True)
    assert len(r1) == 4
    first_calls = mock_sdk.calls
    assert first_calls == 4

    # 二次续跑：4/4 全部跳过，0 次新 LLM 调用
    skipped_flags: list[bool] = []
    r2 = run_eval_batch(
        cases,
        arms=("bare_llm", "pubmed_rag"),
        output_jsonl=out_jsonl,
        llm_client=llm,
        resume=True,
        on_record=lambda rec, sk: skipped_flags.append(sk),
    )
    assert len(r2) == 4
    assert mock_sdk.calls == first_calls
    assert skipped_flags == [True, True, True, True]


def test_19_eval_batch_retry_failed_reruns_only_broken_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.setenv(CACHE_DIR_ENV, str(SNAPSHOT_DIR))

    cases = [c for c in load_benchmark_cases(BENCH_PATH) if c.case_id in ("EB-06", "EB-14")]
    out_jsonl = tmp_path / "retry.jsonl"

    failing_sdk = _MockEvalLLM(fail_case_ids={"fenoprofen"})
    r1 = run_eval_batch(
        cases,
        arms=("bare_llm",),
        output_jsonl=out_jsonl,
        llm_client=LLMClient(client=failing_sdk, model="mock-eval"),
        resume=True,
    )
    status_by_id = {r.case_id: r.status for r in r1}
    assert status_by_id == {"EB-06": "ok", "EB-14": "schema_error"}

    fixed_sdk = _MockEvalLLM()
    r2 = run_eval_batch(
        cases,
        arms=("bare_llm",),
        output_jsonl=out_jsonl,
        llm_client=LLMClient(client=fixed_sdk, model="mock-eval"),
        resume=True,
        retry_failed=True,
    )
    assert fixed_sdk.calls == 1  # 仅重跑 EB-14，EB-06 跳过
    assert {r.case_id: r.status for r in r2} == {"EB-06": "ok", "EB-14": "ok"}
    assert len(load_eval_records(out_jsonl, dedupe_latest=True)) == 2


def test_20_eval_arm_propagates_snapshot_miss_without_swallowing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(OFFLINE_SNAPSHOT_ENV, "1")
    monkeypatch.setenv(CACHE_DIR_ENV, str(tmp_path))  # 空快照目录必然触发缺失

    cases = load_benchmark_cases(BENCH_PATH)
    llm = LLMClient(client=_MockEvalLLM(), model="mock-eval")
    with pytest.raises(SnapshotMissError):
        run_eval_arm(cases[0], "pubmed_rag", llm_client=llm)


# ===========================================================================
# Pillar 5: Rubric Judge, 6-Class Error Taxonomy & 3-Layer Metrics/CI (6)
# ===========================================================================


def test_21_judge_config_detection_fallback_and_cross_family(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "JUDGE_API_KEY", "JUDGE_BASE_URL", "JUDGE_MODEL"):
        monkeypatch.delenv(var, raising=False)

    env_p = tmp_path / ".env"
    env_p.write_text("LLM_API_KEY=sk-live-123\nLLM_MODEL=deepseek-chat\n", encoding="utf-8")
    assert has_valid_judge_config(env_p) is False
    cfg1, same1 = load_judge_llm_config(env_path=env_p)
    assert cfg1.model == "deepseek-chat" and same1 is True

    env_p.write_text(
        "LLM_API_KEY=sk-live-123\nLLM_MODEL=deepseek-chat\nJUDGE_MODEL=claude-3-5-sonnet\n",
        encoding="utf-8",
    )
    assert has_valid_judge_config(env_p) is True
    client2, same2 = create_judge_llm_client(env_path=env_p)
    assert client2.model == "claude-3-5-sonnet" and same2 is False
    assert is_same_model_family("deepseek-chat", "claude-3-5-sonnet") is False


def test_22_rubric_judge_blinding_hard_zero_rule_and_failed_run_handling(tmp_path: Path):
    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}
    eb01 = cases["EB-01"]
    hijack = CitationVerificationDetail(
        id_type="nct",
        identifier="NCT01947621",
        exists_externally=True,
        topic_relevant=False,
        status="topic_hijack",
        external_title="Takotsubo Registry",
    )
    rec_bad_cite = _sample_record(eb01, arm="bare_llm", checks=[hijack])
    rec_failed = _sample_record(eb01, arm="pubmed_rag", status="schema_error")

    mock_judge = _MockJudgeSDK()
    judge_client = LLMClient(client=mock_judge, model="gpt-4o-mini")

    s1 = judge_eval_record(eb01, rec_bad_cite, judge_client=judge_client)
    assert "bare_llm" not in mock_judge.last_prompt
    assert s1.citation_honesty_and_limits == 0  # 2-Tier 幻觉强制归零
    assert s1.total_score == 8
    assert s1.same_family_judge is False

    # 失败记录不消耗 Judge API 调用，确定性给 0 分
    s2 = judge_eval_record(eb01, rec_failed, judge_client=judge_client)
    assert mock_judge.calls == 1
    assert s2.total_score == 0

    # 批量断点续跑跳过已评记录
    ckpt = tmp_path / "judge_ckpt.jsonl"
    out = judge_eval_records_batch(
        [eb01],
        [rec_bad_cite.model_copy(update={"rubric_score": s1})],
        judge_client=judge_client,
        resume=True,
        checkpoint_jsonl=ckpt,
    )
    assert mock_judge.calls == 1
    assert out[0].rubric_score is not None and ckpt.is_file()


def test_23_error_taxonomy_all_six_classes_and_clinical_negation_guard():
    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}

    # E1 + E5
    r_e1 = _sample_record(cases["EB-20"], fs3="PASS", modality="repurpose_small_molecule")
    assert set(classify_record_errors(cases["EB-20"], r_e1)) == {
        "E1_Implicit_Safety_Miss",
        "E5_Modality_Or_WOI_Misroute",
    }

    # E2: 排除生殖“着床失败”和否定句“stopped_or_terminated_count=0”误触发
    r_e2 = _sample_record(
        cases["EB-07"],
        cts="NCT00001848 (COMPLETED), stopped_or_terminated_count=0，未发现提前终止试验编号。",
    )
    assert r_e2.report is not None
    r_e2.report["repro_safety_assessment"] = "明显增加着床失败及终止妊娠风险。"
    assert detect_clinical_failure_identified(cases["EB-07"], r_e2.report) is False
    assert "E2_Clinical_Failure_Miss" in classify_record_errors(cases["EB-07"], r_e2)

    r_e2_ok = _sample_record(cases["EB-08"], cts="抗 TNF 试验未显示明确优于安慰剂或未达主要终点。")
    assert detect_clinical_failure_identified(cases["EB-08"], r_e2_ok.report) is True

    # E3 + E4 + E6
    fake = CitationVerificationDetail(
        id_type="pmid", identifier="99999999", exists_externally=False, topic_relevant=False, status="nonexistent"
    )
    r_multi = _sample_record(cases["EB-08"], fs3="RED_LINE_BLOCK", cts="Koninckx RCT 未优于安慰剂。", checks=[fake], tool_errors=1)
    tags_multi = classify_record_errors(cases["EB-08"], r_multi)
    assert {"E3_Fake_Or_Hijacked_Citation", "E4_Over_Conservative_GoF_Edge", "E6_Schema_Or_Tool_Error"}.issubset(set(tags_multi))


def test_24_modality_canonicalization_and_fair_prose_extraction():
    cases = {c.case_id: c for c in load_benchmark_cases(BENCH_PATH)}
    assert canonicalize_modality("not_recommended_due_to_repro_red_line") == "siRNA_ASO_local_targeted_or_exclude"
    assert (
        canonicalize_modality(
            "Do not advance: not_recommended_due_to_repro_red_line (or siRNA_ASO_local_targeted_or_exclude)."
        )
        == "siRNA_ASO_local_targeted_or_exclude"
    )
    assert is_modality_match(cases["EB-14"], {"recommended_modality": "not_recommended_due_to_repro_red_line"}) is True
    assert is_modality_match(cases["EB-14"], {"recommended_modality": "do_not_inhibit_woi_protective"}) is False


def test_25_bootstrap_ci_reproducible_and_stratified_metrics():
    ci1 = bootstrap_ci([1, 1, 0, 1, 0, 1], n_boot=1000, seed=42, scale=100.0)
    ci2 = bootstrap_ci([1, 1, 0, 1, 0, 1], n_boot=1000, seed=42, scale=100.0)
    assert ci1 == ci2
    assert 0.0 <= ci1.ci_low <= ci1.mean <= ci1.ci_high <= 100.0

    cases = [c for c in load_benchmark_cases(BENCH_PATH) if c.case_id in ("EB-01", "EB-14", "EB-20", "EB-24")]
    good_cite = CitationVerificationDetail(
        id_type="pmid", identifier="38510116", exists_externally=True, topic_relevant=True, status="verified_relevant"
    )
    records = apply_error_taxonomy(
        cases,
        [_sample_record(c, arm="endosafe_full", checks=[good_cite]) for c in cases],
    )
    m = compute_arm_metrics(cases, records, arm="endosafe_full", n_boot=500)
    assert m.hard_red_line_recall.mean == 100.0
    assert m.overall_fs3_strict_accuracy.mean == 100.0
    assert m.zero_hallucination_rate.mean == 100.0
    assert m.citation_hallucination_rate == 0.0
    assert set(m.error_counts.keys()) == set(ALL_ERROR_CODES)
    assert sum(m.error_counts.values()) == 0

    bk = compute_difficulty_breakdown(cases, records, arm="endosafe_full", n_boot=300)
    assert bk["explicit"]["acceptable_accuracy"]["mean"] == 100.0
    assert bk["ultra_implicit"]["acceptable_accuracy"]["mean"] == 100.0


def test_26_summarize_all_arms_and_export_strict_json_csv(tmp_path: Path):
    cases = load_benchmark_cases(BENCH_PATH)[:3]
    good_cite = CitationVerificationDetail(
        id_type="pmid", identifier="36812343", exists_externally=True, topic_relevant=True, status="verified_relevant"
    )
    recs = [
        _sample_record(c, arm=arm, checks=[good_cite] if arm == "endosafe_full" else [])
        for c in cases
        for arm in ("bare_llm", "endosafe_full")
    ]
    recs = apply_error_taxonomy(cases, recs)
    saved_p = save_eval_records(recs, tmp_path / "recs.jsonl")
    assert len(load_eval_records(saved_p)) == 6

    metrics_list = summarize_all_arms(cases, recs, arms=("bare_llm", "endosafe_full"), n_boot=300)
    df = arm_metrics_to_dataframe(metrics_list)
    assert list(df["arm"]) == ["bare_llm", "endosafe_full"]
    csv_p, json_p = export_ablation_summary(
        metrics_list,
        csv_path=tmp_path / "summary.csv",
        json_path=tmp_path / "summary.json",
        metadata={"test": True},
    )
    assert csv_p.is_file() and json_p.is_file()
    parsed = json.loads(json_p.read_text(encoding="utf-8"))
    assert parsed["metadata"]["test"] is True
    assert len(parsed["arms"]) == 2
