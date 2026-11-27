from __future__ import annotations

from dataclasses import dataclass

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
    authors: int = 2
    fix_commits: int = 2
    fix_ratio: float = 0.2
    early_rework_rate: float = 0.1
    early_rework_lines: int = 10
    out_coupled_partners: int = 0
    in_coupled_partners: int = 0
    coupling_cochanges: int = 0
    coupling_max_in_conf: float = 0.0
    sloc: int = 100
    cognitive_complexity: int = 20
    max_func_cognitive: int = 5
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
    elapsed_ms: float = 1.0


def test_small_sample_falls_back_to_prior() -> None:
    rows = [_FakeRow(t1=_FakeFile(path=f"f{i}.py"), t2_commits=1, t2_fix_commits=0, t2_rework_lines=0, t2_churn_lines=10) for i in range(5)]
    cal = calibrate_from_backtest(_FakeBacktest(100, 55, 45, "abc123", rows))
    assert cal.confidence == "low"
    assert cal.shrinkage_lambda == 0.0
    assert cal.weights == PRIOR_WEIGHTS


def test_calibration_shifts_weight_toward_true_pain_driver() -> None:
    # Construimos un repo sintetico donde SOLO blast_radius (cochanges + in_coupled)
    # predice los bugs futuros en T2; el resto de pilares son constantes o ruido invertido.
    rows = []
    for i in range(40):
        f = _FakeFile(
            path=f"mod_{i}.py",
            commits=20,
            churn_lines=200,
            authors=3,
            sloc=150,
            max_func_cognitive=10,
            coupling_cochanges=i * 5,
            in_coupled_partners=i // 4,
        )
        rows.append(
            _FakeRow(
                t1=f,
                t2_commits=5 + i,
                t2_fix_commits=i,
                t2_rework_lines=i * 20,
                t2_churn_lines=i * 30,
            )
        )

    cal = calibrate_from_backtest(_FakeBacktest(1000, 550, 450, "deadbeef", rows))
    assert cal.pillar_rhos["blast_radius"] > 0.95
    assert cal.weights["blast_radius"] > PRIOR_WEIGHTS["blast_radius"]
    assert abs(sum(cal.weights[p] for p in PILLAR_NAMES) - 1.0) < 1e-9

    ranked = score_hotspots([r.t1 for r in rows], cal.weights)
    assert ranked[0].snapshot.path == "mod_39.py"
    assert ranked[0].dominant_pillar == "blast_radius"
