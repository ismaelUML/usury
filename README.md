# Usury

[![CI](https://github.com/ismaelUML/usury/actions/workflows/ci.yml/badge.svg)](https://github.com/ismaelUML/usury/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Rust + Python](https://img.shields.io/badge/Core-Rust%20%2B%20PyO3%20%28abi3%29-orange.svg)](#architecture)

> **Evidence-calibrated technical debt engine.**  
> Rust core (`PyO3` + `tree-sitter` + `rayon`) + leak-free T1 -> T2 self-backtesting in Python.

![Usury offline HTML ledger report on BurntSushi/ripgrep](docs/assets/report-ripgrep.png)

---

## Why Usury Exists

Most technical debt tools fail developers for two reasons:
1. **Universal static thresholds** (SonarQube-style): an AST score alone does not predict where real bugs and rework happen.
2. **Metric theater** (invented "remediation hours" or "TDR predictions 6 months out"): fake precision destroys trust the first time it disagrees with reality.

**Usury** replaces static rules with **per-repository empirical calibration**:
- Runs **100% offline in ~1 second** on any local Git repository — no server, no database, no accounts.
- Automatically splits your commit history into **Past (T1) -> Future (T2)**, reads historical AST snapshots at the exact split commit via `git cat-file --batch` (**zero temporal leakage**), and measures which of **4 orthogonal pillars** actually predicted future bug fixes and early rework in *your* codebase:
  1. **Movement** (time-decayed `churn` + `commits`)
  2. **Complexity Peak** (pinpointed `worst_func_name:line` + `max_func_cognitive` + `sloc` via `tree-sitter`)
  3. **Social Friction** (author fragmentation)
  4. **Blast Radius** (incoming temporal change-coupling + cross-boundary co-change load)
- Tracks **exact hunk-level early rework** in Rust (`rust/src/git/rework.rs`): parses unified-0 diff hunks (`@@ -a,b +c,d @@`) and maintains line-interval coordinates across commits so deleting unrelated legacy lines elsewhere in a file produces zero false rework.
- Applies configurable **exponential time decay** (`--half-life-days 180`, `0` to disable) so old refactored modules cool down naturally while currently unstable files surface first.
- Uses **Empirical Bayes shrinkage** toward a conservative prior so small repos do not overfit noise — and **audits itself openly** on every run by printing its own `Top 20% future bug capture` rate.

---

## Real Empirical Benchmarks (Zero Configuration)

Reproducible via `python scripts/bench.py --half-life-days 180 <repo1> <repo2> ...` (Windows x64 MSVC release build, `--max-commits 2500`, exact hunk-level rework):

| Repository | Language | Commits | Tracked Files | Rust Core (ms) | Backtest T1 -> T2 (rho) | Top 20% Future Bug Capture | Median 14d Rework |
|---|---|---:|---:|---:|---:|---:|---:|
| **pallets/flask** | Python | 2,005 | 24 | **1,156.9 ms** | `+0.85` | **55.5%** | 7.7% |
| **pallets/werkzeug** | Python | 2,500 | 53 | **1,611.5 ms** | `+0.59` *(+0.73 at hl=0)* | **27.0%** | 6.7% |
| **BurntSushi/ripgrep** | Rust | 1,166 | 78 | **1,149.4 ms** | `+0.54` | **32.4%** | 0.4% |

Nobody configured weights for Flask vs. ripgrep: Usury learned from each repository's own commit history that coupling and multi-author coordination drive pain in Flask while peak function complexity (`tokens_to_regex:713`, `next:1218`, `matched_ignore:590`) drives pain in ripgrep.

<details>
<summary>Preview: Usury offline report on pallets/flask (Python)</summary>

![Usury offline HTML ledger report on pallets/flask](docs/assets/report-flask.png)

</details>

---

## Features

- **`usury analyze <repo>`**: auto-calibrates weights via T1 -> T2 backtest, pinpoints the exact worst function and line (`fn:line`), flags cross-boundary temporal coupling, and supports `--half-life-days`.
- **`usury analyze <repo> --html report.html`**: exports a single **100% offline HTML ledger report** (zero CDN links, light & dark modes) with action-first Priority Ledger, Risk Quadrants, force-relaxed Temporal Coupling graph, searchable module table, and click-to-inspect exact 4-pillar score math.
- **`usury analyze <repo> --github owner/repo`**: optionally ingests merged PR review friction (`CHANGES_REQUESTED` + review threads via GitHub GraphQL with 24h local cache) and blends T2 PR friction into the calibration without temporal leakage.
- **`usury diff <repo> --base main --head HEAD`**: PR / branch companion that reports touched hotspots, exact `max_func_cognitive` AST deltas (before vs after), and **forgotten temporal co-change partners** (`--format markdown` for GitHub Actions PR comments, `--fail-on-regression` for optional CI gating).
- **`usury backtest <repo>`**: full audit of how well T1 predictions matched actual T2 bug fixes and rework.
- **`.usury.toml`**: ignore generated files and tag `essential_modules` (e.g. `payments`, `auth`) whose strict review rigor is *essential domain risk*, not accidental debt.

---

## Architecture

```text
+----------------------------------------------------------------------+
| Rust Core (usury._core via PyO3 abi3-py310, GIL released)            |
|  |-- git/parser.rs   Single-pass git log -p -U0 + dynamic pathspecs  |
|  |-- git/rework.rs   Exact hunk-level line-interval rework tracker   |
|  |-- git/metrics.rs  Time-decayed churn, rework, cross-boundary coup |
|  +-- ast/            Parallel tree-sitter + rayon                    |
|      |-- LanguageSpec trait: Python, Rust, TS/TSX, JS/JSX, Go        |
|      |-- Worst-function pinpointing (name + 1-based start line)      |
|      +-- git cat-file --batch historical AST snapshots (no leakage)  |
+----------------------------------+-----------------------------------+
                                   | coarse-grained PyO3 structs
                                   v
+----------------------------------------------------------------------+
| Python Layer (usury)                                                 |
|  |-- calibration.py      4-pillar T1->T2 Empirical Bayes shrinkage   |
|  |-- github_evidence.py  Optional GraphQL PR review friction + cache |
|  |-- diff.py             PR impact, AST deltas, forgotten co-changes |
|  |-- report_html.py      Offline self-contained interactive ledger   |
|  +-- cli.py              Typer + Rich CLI                            |
+----------------------------------------------------------------------+
```

### Supported Languages (AST)
- **Python** (`.py`)
- **Rust** (`.rs`)
- **TypeScript / TSX** (`.ts`, `.mts`, `.cts`, `.tsx`)
- **JavaScript / JSX** (`.js`, `.jsx`, `.mjs`, `.cjs`)
- **Go** (`.go`)

*(Adding a new language only requires implementing `LanguageSpec` under `rust/src/ast/` and adding it to `ALL_SPECS`; both AST extraction and git pathspecs pick it up automatically.)*

---

## Installation & Quickstart

### From source (Rust + Python 3.10+)

```bash
git clone https://github.com/ismaelUML/usury.git
cd usury

uv venv --python 3.13
uv pip install numpy rich scipy typer maturin pytest ruff

# Run native Rust tests
cargo test

# Build native Rust extension (release mode)
uv run --no-sync maturin develop --release

# Run Python test suite
uv run --no-sync pytest -v
```

### Commands

```bash
# 1. Analyze any local repository + export offline interactive HTML report
usury analyze path/to/repo --html report.html

# 2. Tune recency decay (default: 180-day half-life; pass 0 to disable)
usury analyze path/to/repo --half-life-days 365

# 3. Enrich T1->T2 calibration with real GitHub PR review friction (set GITHUB_TOKEN for GraphQL)
usury analyze path/to/repo --github owner/repo --max-prs 150

# 4. Inspect a PR / branch diff (terminal table or GitHub Actions Markdown)
usury diff path/to/repo --base main --head HEAD
usury diff path/to/repo --base main --head HEAD --format markdown

# 5. Audit Usury's own historical prediction accuracy on your repo
usury backtest path/to/repo

# 6. Run reproducible speed and accuracy benchmarks across repos
python scripts/bench.py path/to/repo1 path/to/repo2
```

### Optional `.usury.toml`

Place `.usury.toml` at your repository root:

```toml
ignore = ["**/generated/**", "migrations/**"]
essential_modules = ["src/payments/**", "src/auth/**"]
hotspot_score_threshold = 0.75
min_missing_coupling_conf = 0.45
```

### GitHub Actions PR Comments & Releases

- Copy [`examples/usury-pr-comment.yml`](examples/usury-pr-comment.yml) into `.github/workflows/` to automatically post and update a single sticky PR impact table on every Pull Request.
- `.github/workflows/release.yml` builds multi-platform `abi3` wheels on `v*` tags and supports optional PyPI Trusted Publishing (set repository variable `PUBLISH_PYPI=true` after registering the publisher on PyPI).

---

## License

MIT — see [LICENSE](LICENSE).
