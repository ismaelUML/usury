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
  1. **Movement** (`churn` + `commits`)
  2. **Complexity Peak** (`max_func_cognitive` + `sloc` via `tree-sitter`)
  3. **Social Friction** (author fragmentation)
  4. **Blast Radius** (incoming temporal change-coupling + co-change load)
- Tracks **exact hunk-level early rework** in Rust (`rust/src/git/rework.rs`): parses unified-0 diff hunks (`@@ -a,b +c,d @@`) and maintains line-interval coordinates across commits so deleting unrelated legacy lines elsewhere in a file produces zero false rework.
- Uses **Empirical Bayes shrinkage** toward a conservative prior so small repos do not overfit noise — and **audits itself openly** on every run by printing its own `Top 20% future bug capture` rate.

---

## Real Empirical Benchmarks (Zero Configuration)

Reproducible via `python scripts/bench.py <repo1> <repo2> ...` (Windows x64 MSVC release build, `--max-commits 2500`, exact hunk-level rework):

| Repository | Language | Commits | Tracked Files | Rust Core (ms) | Backtest T1 -> T2 (rho) | Top 20% Future Bug Capture | Median 14d Rework |
|---|---|---:|---:|---:|---:|---:|---:|
| **pallets/flask** | Python | 2,004 | 24 | **838.6 ms** | `+0.86` | **50.0%** | 7.7% |
| **pallets/werkzeug** | Python | 2,500 | 52 | **1,238.3 ms** | `+0.73` | **28.4%** | 6.9% |
| **BurntSushi/ripgrep** | Rust | 1,166 | 78 | **786.3 ms** | `+0.51` | **33.1%** | 0.4% |

Nobody configured weights for Flask vs. ripgrep: Usury learned from each repository's own commit history that coupling and multi-author coordination drive pain in Flask while peak function complexity drives pain in ripgrep.

<details>
<summary>Preview: Usury offline report on pallets/flask (Python)</summary>

![Usury offline HTML ledger report on pallets/flask](docs/assets/report-flask.png)

</details>

---

## Features

- **`usury analyze <repo>`**: auto-calibrates weights via T1 -> T2 backtest and prints Top Hotspots with verifiable facts, dominant driver, and temporal coupling pairs.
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
|  |-- git/parser.rs   Single-pass git log -p -U0 + rename unwinding   |
|  |-- git/rework.rs   Exact hunk-level line-interval rework tracker   |
|  |-- git/metrics.rs  Churn, exact 14d rework, in/out change coupling |
|  +-- ast/            Parallel tree-sitter + rayon (Python & Rust)    |
|      |-- LanguageSpec trait (open/closed for adding TS, Go, Java...) |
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

*(Adding a new language only requires implementing `LanguageSpec` in a new file under `rust/src/ast/` and registering its extension.)*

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

# 2. Enrich T1->T2 calibration with real GitHub PR review friction (set GITHUB_TOKEN for GraphQL)
usury analyze path/to/repo --github owner/repo --max-prs 150

# 3. Inspect a PR / branch diff (terminal table or GitHub Actions Markdown)
usury diff path/to/repo --base main --head HEAD
usury diff path/to/repo --base main --head HEAD --format markdown

# 4. Audit Usury's own historical prediction accuracy on your repo
usury backtest path/to/repo

# 5. Run reproducible speed and accuracy benchmarks across repos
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

### GitHub Actions PR Comments

Copy [`examples/usury-pr-comment.yml`](examples/usury-pr-comment.yml) into `.github/workflows/` to automatically post and update a single sticky PR impact table on every Pull Request.

---

## License

MIT — see [LICENSE](LICENSE).
