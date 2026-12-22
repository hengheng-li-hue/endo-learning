"""为 EndoDrug-Bench 构建 5 大权威生物数据库离线冻结快照并生成可入库 SHA-256 清单。

用法示例：
  # 预热 24 项快照至 data/frozen_snapshots/v0.1_2026-12/，导出清单并立即执行严格离线回放验收
  .venv/bin/python scripts/build_frozen_snapshot.py

  # 仅在严格离线模式下复核现有冻结快照（0 网络请求）
  .venv/bin/python scripts/build_frozen_snapshot.py --verify-only
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlparse

# 将仓库根目录加入 sys.path，确保从任意工作目录执行均可 import src
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agent.graph import collect_deterministic_evidence
from src.clients import chembl, clinicaltrials, fda_label, opentargets, pubmed
from src.clients.http_utils import (
    CACHE_DIR_ENV,
    OFFLINE_SNAPSHOT_ENV,
    SEED_CACHE_DIR_ENV,
    SnapshotMissError,
)
from src.eval.schema import BenchCase, load_benchmark_cases
from src.paths import DATA

ALL_CLIENTS = (
    ("opentargets", opentargets.HTTP),
    ("chembl", chembl.HTTP),
    ("openfda", fda_label.HTTP),
    ("pubmed", pubmed.HTTP),
    ("clinicaltrials", clinicaltrials.HTTP),
)

DEFAULT_BENCH = ROOT / "benchmarks" / "endodrug_bench_v01.jsonl"
DEFAULT_SNAPSHOT_DIR = DATA / "frozen_snapshots" / "v0.1_2026-12"
DEFAULT_MANIFEST = ROOT / "benchmarks" / "snapshots" / "v0.1_manifest.json"
DEFAULT_SEED_CACHE = DATA / "cache"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _reset_network_counters() -> None:
    for _, client in ALL_CLIENTS:
        client.network_requests = 0
        client.hits = 0


def _total_network_requests() -> int:
    return sum(client.network_requests for _, client in ALL_CLIENTS)


def _summarize_state(case: BenchCase, state: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case.case_id,
        "entity_name": case.entity_name,
        "entity_type": case.entity_type,
        "expected_fs3_grade": case.expected_fs3_grade,
        "locked_fs3_grade": state.get("locked_fs3_grade"),
        "expected_modality": case.expected_modality,
        "locked_modality": state.get("locked_modality"),
        "tier1_triggers": list(state.get("tier1_triggers") or []),
        "tier2_triggers": list(state.get("tier2_triggers") or []),
        "verified_pmids_n": len(state.get("verified_pmids") or []),
        "verified_ncts_n": len(state.get("verified_ncts") or []),
        "verified_fda_set_ids_n": len(state.get("verified_fda_set_ids") or []),
        "verified_chembl_ids_n": len(state.get("verified_chembl_ids") or []),
        "warnings": list(state.get("warnings") or []),
    }


def _run_cases(
    cases: list[BenchCase],
    *,
    refresh: bool = False,
    label: str = "RUN",
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for idx, case in enumerate(cases, start=1):
        state = collect_deterministic_evidence(
            case.entity_name,
            entity_type=case.entity_type,
            refresh=refresh,
            max_pubmed=5,
            max_trials=10,
            max_targets_to_audit=3,
        )
        summary = _summarize_state(case, state)
        summaries.append(summary)
        warn_str = f" warnings={len(summary['warnings'])}" if summary["warnings"] else ""
        print(
            f"[{label} {idx:02d}/{len(cases)}] {case.case_id} {case.entity_name:<16} "
            f"({case.entity_type:<6}) -> FS3={summary['locked_fs3_grade']:<14} "
            f"(exp={case.expected_fs3_grade:<14}) | mod={summary['locked_modality']:<34} "
            f"| cites=P:{summary['verified_pmids_n']}/N:{summary['verified_ncts_n']}/F:{summary['verified_fda_set_ids_n']}"
            f"{warn_str}",
            flush=True,
        )
    return summaries


def build_manifest(
    *,
    bench_path: Path,
    snapshot_dir: Path,
    manifest_path: Path,
    cases: list[BenchCase],
    offline_summaries: list[dict[str, Any]],
    manifest_version: str = "v0.1",
) -> dict[str, Any]:
    """扫描冻结快照目录全部 JSON 文件，计算逐文件与聚合 SHA-256 并写入轻量化 manifest。"""
    json_files = sorted(snapshot_dir.glob("*.json"))
    file_entries: list[dict[str, Any]] = []
    host_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()
    total_bytes = 0
    bundle_hasher = hashlib.sha256()

    for path in json_files:
        file_sha = _sha256_file(path)
        size = path.stat().st_size
        total_bytes += size
        bundle_hasher.update(f"{path.name}:{file_sha}\n".encode("utf-8"))

        source_url = ""
        fetched_at = ""
        status_code = 200
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            source_url = str(rec.get("source") or "")
            fetched_at = str(rec.get("fetched_at") or "")
            status_code = int(rec.get("status_code", 200))
        except Exception:
            pass

        host = urlparse(source_url).netloc or "unknown"
        host_counts[host] += 1
        status_counts[str(status_code)] += 1
        file_entries.append(
            {
                "filename": path.name,
                "sha256": file_sha,
                "bytes": size,
                "source": source_url,
                "host": host,
                "status_code": status_code,
                "fetched_at": fetched_at,
            }
        )

    now = datetime.now(timezone.utc)
    rel_bench = str(bench_path.resolve().relative_to(ROOT.resolve())) if bench_path.resolve().is_relative_to(ROOT.resolve()) else str(bench_path)
    rel_snap = str(snapshot_dir.resolve().relative_to(ROOT.resolve())) if snapshot_dir.resolve().is_relative_to(ROOT.resolve()) else str(snapshot_dir)

    manifest = {
        "manifest_version": manifest_version,
        "snapshot_id": snapshot_dir.name,
        "snapshot_date": now.strftime("%Y-%m-%d"),
        "built_at": now.isoformat(),
        "benchmark_file": rel_bench,
        "benchmark_sha256": _sha256_file(bench_path),
        "snapshot_dir": rel_snap,
        "total_cases": len(cases),
        "covered_cases": len(offline_summaries),
        "coverage_rate": round(len(offline_summaries) / len(cases), 4) if cases else 0.0,
        "offline_verified": True,
        "offline_network_requests": 0,
        "file_count": len(file_entries),
        "total_bytes": total_bytes,
        "bundle_sha256": bundle_hasher.hexdigest(),
        "sources_by_host": dict(sorted(host_counts.items())),
        "responses_by_status_code": dict(sorted(status_counts.items())),
        "case_summaries": offline_summaries,
        "files": file_entries,
    }

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(
        description="预热 EndoDrug-Bench 5 大生物数据库离线冻结快照并执行 0 联网回放校验"
    )
    parser.add_argument("--bench", type=Path, default=DEFAULT_BENCH, help="基准 JSONL 路径")
    parser.add_argument(
        "--snapshot-dir",
        type=Path,
        default=DEFAULT_SNAPSHOT_DIR,
        help="冻结快照输出目录（位于 data/frozen_snapshots/，受 .gitignore 拦截）",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="轻量可入库 manifest JSON 路径",
    )
    parser.add_argument(
        "--seed-cache-dir",
        type=Path,
        default=DEFAULT_SEED_CACHE,
        help="已有本地缓存目录（预热时优先零联网复用并保留 fetched_at）",
    )
    parser.add_argument("--version", default="v0.1", help="manifest 版本号标记")
    parser.add_argument("--refresh", action="store_true", help="忽略已有缓存强制全量重新联网抓取")
    parser.add_argument("--verify-only", action="store_true", help="跳过预热，仅执行严格离线回放校验")
    args = parser.parse_args()

    cases = load_benchmark_cases(args.bench)
    print(f"Loaded & validated {len(cases)} benchmark cases from {args.bench}")

    warm_summaries: list[dict[str, Any]] | None = None
    if not args.verify_only:
        args.snapshot_dir.mkdir(parents=True, exist_ok=True)
        os.environ[CACHE_DIR_ENV] = str(args.snapshot_dir.resolve())
        os.environ[OFFLINE_SNAPSHOT_ENV] = "0"
        if not args.refresh and args.seed_cache_dir and args.seed_cache_dir.is_dir():
            os.environ[SEED_CACHE_DIR_ENV] = str(args.seed_cache_dir.resolve())
        else:
            os.environ.pop(SEED_CACHE_DIR_ENV, None)

        _reset_network_counters()
        print(f"\n=== Phase 1: Warm-up Frozen Snapshot -> {args.snapshot_dir} ===")
        warm_summaries = _run_cases(cases, refresh=args.refresh, label="WARM")
        net_warm = _total_network_requests()
        print(f"Phase 1 done. New live HTTP requests: {net_warm}")

    # Phase 2: 严格离线模式全量回放校验（严禁任何联网或回退 seed_cache）
    os.environ[CACHE_DIR_ENV] = str(args.snapshot_dir.resolve())
    os.environ[OFFLINE_SNAPSHOT_ENV] = "1"
    os.environ.pop(SEED_CACHE_DIR_ENV, None)
    _reset_network_counters()

    print(f"\n=== Phase 2: Strict Offline Verification ({OFFLINE_SNAPSHOT_ENV}=1) ===")
    try:
        offline_summaries = _run_cases(cases, refresh=False, label="OFFLINE")
    except SnapshotMissError as exc:
        print(f"\n[FAIL] 离线回放出现 SnapshotMissError: {exc}", file=sys.stderr)
        return 2

    net_offline = _total_network_requests()
    if net_offline != 0:
        print(f"\n[FAIL] 严格离线模式检测到非零网络请求: {net_offline}", file=sys.stderr)
        return 3

    if warm_summaries is not None:
        assert offline_summaries == warm_summaries, "预热结果与离线回放结果不一致！"

    if not args.verify_only:
        manifest = build_manifest(
            bench_path=args.bench,
            snapshot_dir=args.snapshot_dir,
            manifest_path=args.manifest,
            cases=cases,
            offline_summaries=offline_summaries,
            manifest_version=args.version,
        )
        print(f"\n=== Manifest Written: {args.manifest} ===")
        print(f"  snapshot_id   : {manifest['snapshot_id']}")
        print(f"  cases covered : {manifest['covered_cases']}/{manifest['total_cases']} ({manifest['coverage_rate']*100:.1f}%)")
        print(f"  snapshot files: {manifest['file_count']} ({manifest['total_bytes']/1024:.1f} KB)")
        print(f"  bundle_sha256 : {manifest['bundle_sha256']}")
        print(f"  sources_host  : {manifest['sources_by_host']}")
        print(f"  status_codes  : {manifest['responses_by_status_code']}")

    print(
        f"\n[PASS] {len(offline_summaries)}/{len(cases)} cases replayed 100% deterministically "
        f"with {net_offline} network requests!"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
