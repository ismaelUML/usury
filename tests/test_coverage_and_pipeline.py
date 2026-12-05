from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from usury.calibration import BaselineComparison, CalibrationReport, ScoredHotspot
from usury.config import UsuryConfig
from usury.coverage import (
    FileCoverage,
    align_coverage_paths,
    discover_coverage_file,
    load_coverage_file,
    parse_cobertura_text,
    parse_lcov_text,
)
from usury.diff import evaluate_diff_impact, render_diff_markdown
from usury.pipeline import AnalysisOptions, run_analysis
from usury.report_html import generate_html_report


@dataclass
class _Snap:
    path: str
    language: str = "python"
    commits: int = 30
    churn_lines: int = 600
    authors: int = 4
    fix_commits: int = 8
    fix_ratio: float = 0.27
    early_rework_rate: float = 0.20
    early_rework_lines: int = 50
    out_coupled_partners: int = 1
    in_coupled_partners: int = 2
    coupling_cochanges: int = 18
    coupling_max_in_conf: float = 0.65
    sloc: int = 320
    cognitive_complexity: int = 55
    max_func_cognitive: int = 25
    worst_func_name: str = "compute_invoice"
    worst_func_line: int = 84
    cog_density: float = 0.17
    max_nesting: int = 5
    max_func_lines: int = 110
    func_count: int = 10
    satd_count: int = 2


def _cal() -> CalibrationReport:
    return CalibrationReport(
        weights={
            "movement": 0.30,
            "complexity_peak": 0.35,
            "social_friction": 0.15,
            "blast_radius": 0.20,
        },
        pillar_rhos={
            "movement": 0.6,
            "complexity_peak": 0.7,
            "social_friction": 0.3,
            "blast_radius": 0.5,
        },
        sample_size=40,
        eval_sample_size=40,
        t2_total_fixes=60,
        shrinkage_lambda=0.57,
        backtest_rho=0.72,
        rho_ci_low=0.50,
        rho_ci_high=0.88,
        top20_bug_capture=0.48,
        capture_ci_low=0.31,
        capture_ci_high=0.64,
        lift_vs_random=2.4,
        ast_only_top20_capture=0.31,
        baselines=BaselineComparison(
            random_capture=0.20,
            loc_only_capture=0.28,
            static_ast_capture=0.31,
            churn_only_capture=0.42,
            fixed_prior_capture=0.44,
            usury_capture=0.48,
        ),
        validation_mode="rolling-oos",
        confidence="high",
        confidence_reason="rolling out-of-sample validated",
        split_sha="abc12345",
        t1_commits=400,
        t2_commits=300,
        t3_commits=300,
    )


def test_parse_lcov_merges_duplicate_records_and_falls_back_to_summary() -> None:
    lcov = """
TN:suite1
SF:/workspace/repo/src/billing.py
DA:1,1
DA:2,0
DA:3,0
LF:3
LH:1
end_of_record
TN:suite2
SF:/workspace/repo/src/billing.py
DA:1,0
DA:2,2
DA:3,0
LF:3
LH:1
end_of_record
TN:summary_only
SF:src/legacy.py
LF:10
LH:8
end_of_record
"""
    parsed = parse_lcov_text(lcov)
    # Line 1 hit in suite1, line 2 hit in suite2 -> 2 of 3 lines covered
    billing = parsed["/workspace/repo/src/billing.py"]
    assert billing.lines_found == 3
    assert billing.lines_hit == 2
    assert abs(billing.line_rate - (2.0 / 3.0)) < 1e-9

    legacy = parsed["src/legacy.py"]
    assert legacy.lines_found == 10
    assert legacy.lines_hit == 8
    assert abs(legacy.line_rate - 0.8) < 1e-9


def test_parse_cobertura_xml_merges_classes_in_same_file_and_rate_fallback() -> None:
    xml = """<?xml version="1.0" ?>
<coverage version="7.0">
  <packages>
    <package name="app">
      <classes>
        <class name="A" filename="src/core.py">
          <lines>
            <line number="10" hits="1"/>
            <line number="11" hits="0"/>
          </lines>
        </class>
        <class name="B" filename="src/core.py">
          <lines>
            <line number="11" hits="3"/>
            <line number="12" hits="0"/>
          </lines>
        </class>
        <class name="SummaryOnly" filename="src/summary.py" line-rate="0.25"/>
      </classes>
    </package>
  </packages>
</coverage>
"""
    parsed = parse_cobertura_text(xml)
    core = parsed["src/core.py"]
    assert core.lines_found == 3
    assert core.lines_hit == 2
    assert abs(core.line_rate - (2.0 / 3.0)) < 1e-9

    summary = parsed["src/summary.py"]
    assert abs(summary.line_rate - 0.25) < 1e-9


def test_align_coverage_paths_handles_ci_prefixes_and_avoids_ambiguous_suffixes() -> None:
    raw = {
        "/github/workspace/myrepo/src/app.py": FileCoverage("/github/workspace/myrepo/src/app.py", 10, 9, 0.9),
        "util.py": FileCoverage("util.py", 10, 2, 0.2),
        "billing/charge.py": FileCoverage("billing/charge.py", 10, 3, 0.3),
    }
    known = [
        "src/app.py",
        "src/a/util.py",
        "src/b/util.py",
        "src/billing/charge.py",
    ]
    aligned = align_coverage_paths(raw, known_paths=known)
    assert aligned["src/app.py"].line_rate == 0.9
    assert aligned["src/billing/charge.py"].line_rate == 0.3
    # Ambiguous basename `util.py` matches two repo files -> must NOT cross-contaminate
    assert "src/a/util.py" not in aligned
    assert "src/b/util.py" not in aligned


def test_discover_and_load_coverage_file(tmp_path: Path) -> None:
    cov_dir = tmp_path / "coverage"
    cov_dir.mkdir()
    lcov_file = cov_dir / "lcov.info"
    lcov_file.write_text("SF:src/core.py\nDA:1,1\nDA:2,0\nend_of_record\n", encoding="utf-8")

    found = discover_coverage_file(tmp_path)
    assert found == lcov_file
    loaded = load_coverage_file(lcov_file, repo_path=tmp_path, known_paths=["src/core.py"])
    assert loaded["src/core.py"].line_rate == 0.5

    with pytest.raises(FileNotFoundError):
        load_coverage_file(tmp_path / "missing.info")


def test_diff_and_html_surface_blind_hotspots_when_coverage_provided(tmp_path: Path) -> None:
    hs = ScoredHotspot(
        snapshot=_Snap(path="src/core.py"),
        score=0.91,
        pillar_percentiles={
            "movement": 0.9,
            "complexity_peak": 0.95,
            "social_friction": 0.8,
            "blast_radius": 0.9,
        },
        dominant_pillar="complexity_peak",
    )
    cov_map = {"src/core.py": FileCoverage("src/core.py", lines_found=100, lines_hit=18, line_rate=0.18)}
    cfg = UsuryConfig(hotspot_score_threshold=0.75, low_coverage_threshold=0.50)

    diff_rep = evaluate_diff_impact(
        base_ref="main",
        head_ref="feat/x",
        changed_files=["src/core.py"],
        ast_deltas=[],
        ranked_hotspots=[hs],
        coupling_pairs=[],
        config=cfg,
        coverage_by_file=cov_map,
    )
    assert diff_rep.blind_hotspot_hits == 1
    assert diff_rep.touched_files[0].is_blind_hotspot is True
    md = render_diff_markdown(diff_rep, _cal())
    assert "`blind-hotspot`" in md
    assert "18%" in md

    out = generate_html_report(
        repo_name="demo-repo",
        total_commits=200,
        elapsed_ms=50.0,
        cal=_cal(),
        hotspots=[hs],
        coupling_pairs=[],
        config=cfg,
        output_path=tmp_path / "report.html",
        coverage_by_file=cov_map,
        coverage_source="coverage/lcov.info",
    )
    html_text = out.read_text(encoding="utf-8")
    assert '"coverageLoaded": true' in html_text
    assert '"blindHotspot": true' in html_text
    assert "Only 18% line coverage" in html_text
    assert "https://" not in html_text


def test_pipeline_runs_end_to_end_on_this_repo() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    res = run_analysis(repo_root, AnalysisOptions(min_commits=1, auto_coverage=False))
    assert res.total_commits > 0
    assert len(res.hotspots) > 0
    assert res.coverage_by_file == {}
