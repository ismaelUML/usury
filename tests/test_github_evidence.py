from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from usury.calibration import calibrate_from_backtest
from usury.github_evidence import (
    PullRequestRecord,
    aggregate_pr_friction,
    load_github_prs,
)


@dataclass
class _FakeSnap:
    path: str
    language: str = "python"
    commits: int = 10
    churn_lines: int = 200
    authors: int = 2
    fix_commits: int = 1
    fix_ratio: float = 0.1
    early_rework_rate: float = 0.1
    early_rework_lines: int = 10
    out_coupled_partners: int = 0
    in_coupled_partners: int = 0
    coupling_cochanges: int = 0
    coupling_max_in_conf: float = 0.0
    sloc: int = 120
    cognitive_complexity: int = 15
    max_func_cognitive: int = 5
    cog_density: float = 0.12
    max_nesting: int = 2
    max_func_lines: int = 30
    func_count: int = 4
    satd_count: int = 0


@dataclass
class _FakeRow:
    t1: _FakeSnap
    t2_commits: int = 5
    t2_fix_commits: int = 1
    t2_rework_lines: int = 10
    t2_churn_lines: int = 20


@dataclass
class _FakeBt:
    total_commits: int
    t1_commits: int
    t2_commits: int
    split_sha: str
    split_ts: int
    rows: list[_FakeRow]
    elapsed_ms: float = 1.0


def test_pr_aggregation_filters_by_timestamp_and_skips_mega_prs() -> None:
    prs = [
        # PR viejo (<= split_ts=1000) -> debe excluirse cuando after_ts=1000
        PullRequestRecord(
            number=1, merged_at_ts=900, review_threads=10, changes_requested=3, files=("a.py",)
        ),
        # PR valido en T2
        PullRequestRecord(
            number=2, merged_at_ts=1200, review_threads=4, changes_requested=2, files=("a.py", "b.py")
        ),
        # Mega-PR de formateo (>30 archivos) -> debe ignorarse para no contaminar
        PullRequestRecord(
            number=3,
            merged_at_ts=1300,
            review_threads=50,
            changes_requested=5,
            files=tuple(f"f{i}.py" for i in range(35)),
        ),
    ]

    agg = aggregate_pr_friction(prs, after_ts=1000)
    assert set(agg.keys()) == {"a.py", "b.py"}
    # (2 changes_requested * 2.0 + 4 threads) / 1 PR = 8.0
    assert agg["a.py"].avg_friction == 8.0
    assert agg["a.py"].pr_count == 1

    # Strict upper bound excludes T3 PRs from T2 fitting window
    prs_with_t3 = [
        *prs,
        PullRequestRecord(
            number=4, merged_at_ts=2500, review_threads=9, changes_requested=3, files=("t3_only.py",)
        ),
    ]
    t2_only = aggregate_pr_friction(prs_with_t3, after_ts=1000, before_ts=2000)
    t3_only = aggregate_pr_friction(prs_with_t3, after_ts=2000)
    assert "t3_only.py" not in t2_only
    assert set(t3_only.keys()) == {"t3_only.py"}


def test_pr_enriched_calibration_uses_t2_review_friction() -> None:
    # Aca fixes/rework en T2 son planos, pero la friccion de PR en T2 sigue exactamente a max_func_cognitive
    rows = []
    prs = []
    for i in range(12):
        path = f"src/m{i}.py"
        rows.append(_FakeRow(t1=_FakeSnap(path=path, max_func_cognitive=2 + i * 4, sloc=100 + i * 10)))
        prs.append(
            PullRequestRecord(
                number=100 + i,
                merged_at_ts=2000 + i,
                review_threads=i * 2,
                changes_requested=i,
                files=(path,),
            )
        )

    pr_t2 = aggregate_pr_friction(prs, after_ts=1000)
    cal = calibrate_from_backtest(_FakeBt(400, 220, 180, "abc", 1000, rows), t2_pr_friction=pr_t2)
    assert cal.pr_enriched is True
    assert cal.pr_matched_files >= 10
    assert cal.pillar_rhos["complexity_peak"] > 0.9


def test_cache_roundtrip_without_network(tmp_path: Path) -> None:
    cache_dir = tmp_path / ".usury_cache"
    cache_dir.mkdir()
    (cache_dir / "github_acme__demo.json").write_text(
        '[{"number": 7, "merged_at_ts": 1700000000, "review_threads": 3, "changes_requested": 1, "files": ["app.py"]}]',
        encoding="utf-8",
    )
    records, mode = load_github_prs(tmp_path, "acme/demo", use_cache=True)
    assert mode == "cache"
    assert len(records) == 1
    assert records[0].number == 7
    assert records[0].files == ("app.py",)
