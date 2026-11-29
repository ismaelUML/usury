from __future__ import annotations

from dataclasses import dataclass, field

from usury.calibration import (
    PILLAR_NAMES,
    PRIOR_WEIGHTS,
    calibrate_from_backtest,
    score_hotspots,
)


@dataclass
class _FakeFile:
    path: str
    language: str = "python"
    commits: int = 10
    churn_lines: int = 100
    decayed_commits: float = 0.0
    decayed_churn: float = 0.0
    decayed_fixes: float = 0.0
    decayed_cochanges: float = 0.0
    authors: int = 2
    fix_commits: int = 2
    fix_ratio: float = 0.2
    early_rework_rate: float = 0.1
    early_rework_lines: int = 10
    out_coupled_partners: int = 0
    in_coupled_partners: int = 0
    coupling_cochanges: int = 0
    cross_boundary_cochanges: int = 0
    coupling_max_in_conf: float = 0.0
    sloc: int = 100
    cognitive_complexity: int = 20
    max_func_cognitive: int = 5
    worst_func_name: str = "fn_a"
    worst_func_line: int = 10
    cog_density: float = 0.2
    max_nesting: int = 2
    max_func_lines: int = 30
    func_count: int = 4
    satd_count: int = 0


@dataclass
class _FakeRow:
    t1: _FakeFile
    t2_commits: int
    t2_fix_commits: int
    t2_rework_lines: int
    t2_churn_lines: int


@dataclass
class _FakeBacktest:
    total_commits: int
    t1_commits: int
    t2_commits: int
    split_sha: str
    rows: list[_FakeRow]
    eval_rows: list[_FakeRow] = field(default_factory=list)
    t3_commits: int = 0
    top_author_share: float = 0.25
    split_ts: int = 0
    eval_split_sha: str = ""
    eval_split_ts: int = 0
    elapsed_ms: float = 1.0


def test_small_sample_falls_back_to_prior() -> None:
    rows = [
        _FakeRow(
            t1=_FakeFile(path=f"f{i}.py"),
            t2_commits=1,
            t2_fix_commits=0,
            t2_rework_lines=0,
            t2_churn_lines=10,
        )
        for i in range(5)
    ]
    cal = calibrate_from_backtest(_FakeBacktest(100, 55, 45, "abc123", rows))
    assert cal.confidence == "low"
    assert cal.validation_mode == "insufficient"
    assert cal.shrinkage_lambda == 0.0
    assert cal.weights == PRIOR_WEIGHTS


def test_rolling_oos_calibration_shifts_weight_and_computes_baselines() -> None:
    fit_rows = []
    eval_rows = []
    for i in range(40):
        f = _FakeFile(
            path=f"mod_{i}.py",
            commits=20,
            churn_lines=200,
            authors=2 + (i % 5),
            sloc=150,
            max_func_cognitive=10,
            coupling_cochanges=i * 5,
            in_coupled_partners=i // 4,
        )
        row = _FakeRow(
            t1=f,
            t2_commits=5 + i,
            t2_fix_commits=i,
            t2_rework_lines=i * 20,
            t2_churn_lines=i * 30,
        )
        fit_rows.append(row)
        eval_rows.append(row)

    cal = calibrate_from_backtest(
        _FakeBacktest(
            total_commits=1000,
            t1_commits=400,
            t2_commits=300,
            t3_commits=300,
            split_sha="deadbeef",
            rows=fit_rows,
            eval_rows=eval_rows,
            top_author_share=0.30,
        )
    )
    assert cal.validation_mode == "rolling-oos"
    assert cal.pillar_rhos["blast_radius"] > 0.95
    assert cal.weights["blast_radius"] > PRIOR_WEIGHTS["blast_radius"]
    assert abs(sum(cal.weights[p] for p in PILLAR_NAMES) - 1.0) < 1e-9
    assert cal.lift_vs_random > 1.5
    assert cal.capture_ci_low > 0.20
    assert cal.baselines.random_capture == 0.20
    assert cal.confidence == "high"

    ranked = score_hotspots([r.t1 for r in eval_rows], cal.weights)
    assert ranked[0].snapshot.path == "mod_39.py"
    assert ranked[0].dominant_pillar == "blast_radius"


def test_single_maintainer_disables_degenerate_social_friction() -> None:
    rows = [
        _FakeRow(
            t1=_FakeFile(path=f"m{i}.rs", commits=10 + i, churn_lines=100 + i * 20, authors=1),
            t2_commits=5,
            t2_fix_commits=i % 4,
            t2_rework_lines=i * 5,
            t2_churn_lines=50,
        )
        for i in range(20)
    ]
    cal = calibrate_from_backtest(
        _FakeBacktest(
            total_commits=500,
            t1_commits=200,
            t2_commits=150,
            t3_commits=150,
            split_sha="1234",
            rows=rows,
            eval_rows=rows,
            top_author_share=0.88,
        )
    )
    assert cal.social_disabled is True
    assert cal.weights["social_friction"] == 0.0
    assert abs(sum(cal.weights[p] for p in PILLAR_NAMES) - 1.0) < 1e-9
    assert "Single-maintainer" in cal.social_note
