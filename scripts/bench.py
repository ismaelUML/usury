from __future__ import annotations

import argparse
from pathlib import Path

from usury._core import analyze_with_backtest
from usury.calibration import calibrate_from_backtest
from usury.config import load_config


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Reproducible rolling out-of-sample (T1->T2 fit, T2->T3 test) benchmark for Usury."
    )
    parser.add_argument("repos", nargs="+", type=Path, help="Local git repo paths to benchmark.")
    parser.add_argument("--max-commits", type=int, default=2500)
    parser.add_argument("--half-life-days", type=float, default=180.0)
    args = parser.parse_args()

    print(
        "| Repository | Core (ms) | N (T3) | OOS rho [95% CI] | Usury [95% CI] (Lift) | "
        "Fixed Prior | Churn | Static AST | LOC |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for repo in args.repos:
        resolved = repo.resolve()
        full = analyze_with_backtest(
            str(resolved),
            max_commits=args.max_commits,
            half_life_days=args.half_life_days,
        )
        cal = calibrate_from_backtest(full.backtest, config=load_config(resolved))
        b = cal.baselines
        print(
            f"| {resolved.name} | {full.elapsed_ms:.0f} | {cal.eval_sample_size} | "
            f"{cal.backtest_rho:+.2f} [{cal.rho_ci_low:+.2f},{cal.rho_ci_high:+.2f}] | "
            f"{b.usury_capture*100:.1f}% [{cal.capture_ci_low*100:.0f}-{cal.capture_ci_high*100:.0f}%] ({cal.lift_vs_random:.1f}x) | "
            f"{b.fixed_prior_capture*100:.1f}% | {b.churn_only_capture*100:.1f}% | "
            f"{b.static_ast_capture*100:.1f}% | {b.loc_only_capture*100:.1f}% |"
        )


if __name__ == "__main__":
    main()
