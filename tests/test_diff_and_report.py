from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from usury.calibration import BaselineComparison, CalibrationReport, ScoredHotspot
from usury.config import UsuryConfig, load_config
from usury.diff import evaluate_diff_impact, render_diff_markdown
from usury.report_html import generate_html_report


@dataclass
class _FakeSnap:
    path: str
    language: str = "python"
    commits: int = 50
    churn_lines: int = 1200
    authors: int = 8
    fix_commits: int = 12
    fix_ratio: float = 0.24
    early_rework_rate: float = 0.30
    early_rework_lines: int = 150
    out_coupled_partners: int = 1
    in_coupled_partners: int = 3
    coupling_cochanges: int = 45
    coupling_max_in_conf: float = 0.65
    sloc: int = 300
    cognitive_complexity: int = 80
    max_func_cognitive: int = 25
    worst_func_name: str = "compute_invoice"
    worst_func_line: int = 84
    cog_density: float = 0.26
    max_nesting: int = 4
    max_func_lines: int = 90
    func_count: int = 10
    satd_count: int = 1


@dataclass
class _FakeDelta:
    path: str
    before_sloc: int | None
    after_sloc: int | None
    before_max_func_cog: int | None
    after_max_func_cog: int | None
    before_cog: int | None = None
    after_cog: int | None = None
    before_max_nesting: int | None = None
    after_max_nesting: int | None = None


@dataclass
class _FakePair:
    file_a: str
    file_b: str
    co_changes: int
    confidence_a_to_b: float
    confidence_b_to_a: float


def _sample_cal() -> CalibrationReport:
    return CalibrationReport(
        weights={
            "movement": 0.30,
            "complexity_peak": 0.25,
            "social_friction": 0.20,
            "blast_radius": 0.25,
        },
        pillar_rhos={
            "movement": 0.70,
            "complexity_peak": 0.60,
            "social_friction": 0.50,
            "blast_radius": 0.80,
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
        confidence_reason="rolling out-of-sample validated (N=40, 95% CI strictly above 20% random)",
        split_sha="abc12345",
        t1_commits=400,
        t2_commits=300,
        t3_commits=300,
    )


def test_diff_detects_missing_partner_and_complexity_regression() -> None:
    hs = ScoredHotspot(
        snapshot=_FakeSnap(path="src/billing.py"),
        score=0.92,
        pillar_percentiles={
            "movement": 0.9,
            "complexity_peak": 0.95,
            "social_friction": 0.8,
            "blast_radius": 0.9,
        },
        dominant_pillar="complexity_peak",
    )
    delta = _FakeDelta(
        path="src/billing.py",
        before_sloc=300,
        after_sloc=340,
        before_max_func_cog=25,
        after_max_func_cog=33,
    )
    pair = _FakePair(
        file_a="src/billing.py",
        file_b="src/invoices.py",
        co_changes=12,
        confidence_a_to_b=0.75,
        confidence_b_to_a=0.40,
    )
    cfg = UsuryConfig()

    report = evaluate_diff_impact(
        base_ref="main",
        head_ref="feat/x",
        changed_files=["src/billing.py"],
        ast_deltas=[delta],
        ranked_hotspots=[hs],
        coupling_pairs=[pair],
        config=cfg,
    )

    assert report.critical_hotspot_hits == 1
    assert report.complexity_regressions == 1
    assert len(report.missing_partners) == 1
    assert report.missing_partners[0].missing_partner == "src/invoices.py"

    md = render_diff_markdown(report, _sample_cal())
    assert "src/billing.py" in md
    assert "25 -> 33 (+8)" in md
    assert "src/invoices.py" in md


def test_config_marks_essential_and_ignores_patterns(tmp_path: Path) -> None:
    (tmp_path / ".usury.toml").write_text(
        'ignore = ["generated/*"]\nessential_modules = ["src/payments/*"]\ninterfaces = ["src/ports/*"]\n',
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    assert cfg.is_ignored("generated/pb2.py")
    assert cfg.is_essential("src/payments/charge.py")
    assert not cfg.is_essential("src/ui/button.py")
    assert cfg.is_interface("src/ports/billing.py")
    assert cfg.is_interface("src/other.py", ast_is_interface=True)
    assert not cfg.is_interface("src/ui/button.py")


def test_diff_flags_contract_changes_and_interface_missing_partners() -> None:
    iface_hs = ScoredHotspot(
        snapshot=_FakeSnap(path="src/ports/billing.ts", max_func_cognitive=0),
        score=0.86,
        pillar_percentiles={
            "movement": 0.9,
            "complexity_peak": 0.0,
            "social_friction": 0.7,
            "blast_radius": 0.95,
        },
        dominant_pillar="blast_radius",
        is_interface=True,
    )
    pair = _FakePair(
        file_a="src/ports/billing.ts",
        file_b="src/adapters/stripe.ts",
        co_changes=14,
        confidence_a_to_b=0.82,
        confidence_b_to_a=0.50,
    )
    cfg = UsuryConfig(interfaces=("src/ports/*",))
    report = evaluate_diff_impact(
        base_ref="main",
        head_ref="feat/port",
        changed_files=["src/ports/billing.ts"],
        ast_deltas=[],
        ranked_hotspots=[iface_hs],
        coupling_pairs=[pair],
        config=cfg,
    )
    assert report.contract_changes == 1
    assert report.touched_files[0].is_interface is True
    assert report.missing_partners[0].changed_is_interface is True
    md = render_diff_markdown(report, _sample_cal())
    assert "`interface` (contract changed)" in md
    assert "[Contract change]" in md


def test_html_report_is_self_contained(tmp_path: Path) -> None:
    hs = ScoredHotspot(
        snapshot=_FakeSnap(path="src/core.py"),
        score=0.88,
        pillar_percentiles={
            "movement": 0.8,
            "complexity_peak": 0.9,
            "social_friction": 0.7,
            "blast_radius": 0.85,
        },
        dominant_pillar="complexity_peak",
    )
    iface_hs = ScoredHotspot(
        snapshot=_FakeSnap(path="src/ports/ledger.py", max_func_cognitive=0, worst_func_name=""),
        score=0.81,
        pillar_percentiles={
            "movement": 0.85,
            "complexity_peak": 0.0,
            "social_friction": 0.6,
            "blast_radius": 0.92,
        },
        dominant_pillar="blast_radius",
        is_interface=True,
    )
    out = generate_html_report(
        repo_name="demo-repo",
        total_commits=500,
        elapsed_ms=123.4,
        cal=_sample_cal(),
        hotspots=[hs, iface_hs],
        coupling_pairs=[],
        config=UsuryConfig(),
        output_path=tmp_path / "report.html",
    )
    html_text = out.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html_text
    assert "src/core.py" in html_text
    assert "demo-repo" in html_text
    assert "HIGH CHURN + COMPLEXITY" in html_text
    assert "Complex bottleneck" in html_text
    assert "Unstable interface" in html_text
    assert "compute_invoice" in html_text
    assert "line 84" in html_text
    assert "Exact Score Contribution" in html_text
    assert "Fixed global prior" in html_text
    assert "not SZZ defect tracing" in html_text
    assert "prefers-reduced-motion" in html_text
    assert "3D CodeCity" in html_text
    assert "cityCanvas" in html_text
    # Verificamos que no dependa de CDNs externos
    assert "https://" not in html_text
