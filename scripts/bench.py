from __future__ import annotations

import argparse
from pathlib import Path

from usury._core import analyze_with_backtest
from usury.calibration import calibrate_from_backtest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Reproducible timing and T1->T2 accuracy benchmark for Usury."
    )
    parser.add_argument("repos", nargs="+", type=Path, help="Local git repo paths to benchmark.")
    parser.add_argument("--max-commits", type=int, default=2500)
    args = parser.parse_args()

    print("| Repository | Commits | Files | Rust Core (ms) | T1->T2 rho | Top 20% Bug Capture | Median Rework |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for repo in args.repos:
        resolved = repo.resolve()
        full = analyze_with_backtest(str(resolved), max_commits=args.max_commits)
        cal = calibrate_from_backtest(full.backtest)
        reworks = sorted(f.early_rework_rate * 100.0 for f in full.snapshot.files)
        med_rework = reworks[len(reworks) // 2] if reworks else 0.0
        print(
            f"| {resolved.name} | {full.snapshot.total_commits} | {len(full.snapshot.files)} | "
            f"{full.elapsed_ms:.1f} | {cal.backtest_rho:+.2f} | "
            f"{cal.top20_bug_capture * 100:.1f}% | {med_rework:.1f}% |"
        )


if __name__ == "__main__":
    main()
