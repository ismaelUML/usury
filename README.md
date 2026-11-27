# Usury

[![CI](https://github.com/ismaelUML/usury/actions/workflows/ci.yml/badge.svg)](https://github.com/ismaelUML/usury/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Rust + Python](https://img.shields.io/badge/Core-Rust%20%2B%20PyO3%20%28abi3%29-orange.svg)](#architecture)

> **Evidence-calibrated technical debt engine.**  
> Rust core (`PyO3` + `tree-sitter` + `rayon`) + leak-free $T_1 \to T_2$ self-backtesting in Python.

---

## Why Usury Exists

Most technical debt tools fail developers for two reasons:
1. **Universal static thresholds** (SonarQube-style): an AST score alone does not predict where real bugs and rework happen.
2. **Metric theater** (invented "remediation hours" or "TDR predictions 6 months out"): fake precision destroys trust the first time it disagrees with reality.

**Usury** replaces static rules with **per-repository empirical calibration**:
- Runs **100% offline in ~1 second** on any local Git repository — no server, no database, no accounts.
- Automatically splits your commit history into **Past ($T_1$) -> Future ($T_2$)**, reads historical AST snapshots at the exact split commit via `git cat-file --batch` (**zero temporal leakage**), and measures which of **4 orthogonal pillars** actually predicted future bug fixes and early rework in *your* codebase:
  1. **Movement** (`churn` + `commits`)
  2. **Complexity Peak** (`max_func_cognitive` + `sloc` via `tree-sitter`)
  3. **Social Friction** (author fragmentation)
  4. **Blast Radius** (incoming temporal change-coupling + co-change load)
- Uses **Empirical Bayes shrinkage** toward a conservative prior so small repos don't overfit noise — and **audits itself openly** on every run by printing its own `Top 20% future bug capture` rate.

---

## Real Empirical Benchmarks (Zero Configuration)

Measured on real open-source repositories (2,300–2,500 commits each, single-command `usury analyze`, Windows x64 MSVC release build):

| Repository | Language | Rust Core Time | Backtest $T_1 \to T_2$ ($\rho$) | Auto-Calibrated Weights (Learned from History) | Top Finding |
|---|---|---:|---:|---|---|
| **pallets/flask** *(2,496 commits)* | Python | **934 ms** | `+0.88` *(Top 20% captures 47% of future fixes)* | `movement 31%`, `complexity 24%`, **`social 22% (ρ=+0.89)`**, **`blast_radius 22% (ρ=+0.90)`** | Tightly coupled core (`sansio/app.py`: 7 incoming hubs, 422 co-changes; `helpers.py`: 60 authors) |
| **pallets/werkzeug** *(2,499 commits)* | Python | **~1.0 s** | `+0.62` *(Top 20% captures 34% of future fixes)* | Dominated by `churn` + `sloc` + `max_func_cognitive` | Modular toolkit (`http.py`: max fn cog `58`, 326 co-changes; `utils.py`: max fn cog `70`) |
| **BurntSushi/ripgrep** *(2,315 commits)* | Rust | **1,019 ms** | `+0.54` *(Top 20% captures 33% of future fixes)* | `movement 32%`, **`complexity 31% (ρ=+0.62)`**, `social 21%`, **`blast_radius 16% (ρ=+0.21)`** | Algorithmic solo-maintained codebase: Usury automatically shifted weight toward peak function complexity (`glob.rs` max fn cog `98`, `walk.rs` 27% fixes) and down-weighted coupling |

Notice that **nobody configured weights for Flask vs. ripgrep**: Usury discovered from each repo's own history that coupling/coordination drive pain in Flask while peak algorithmic complexity drives pain in ripgrep.

---

## Features

- **`usury analyze <repo>`**: auto-calibrates weights via $T_1 \to T_2$ backtest and prints Top Hotspots with verifiable facts + dominant driver + temporal coupling pairs.
- **`usury analyze <repo> --html report.html`**: exports a single **100% offline HTML report** (zero CDN links) with interactive Hotspot Scatter Plot, Change-Coupling Network graph, and searchable/sortable table.
- **`usury analyze <repo> --github owner/repo`**: optionally ingests merged PR review friction (`CHANGES_REQUESTED` + review threads via GitHub GraphQL with 24h local cache) and blends $T_2$ PR friction into the calibration without temporal leakage.
- **`usury diff <repo> --base main --head HEAD`**: PR / branch companion that reports touched hotspots, exact `max_func_cognitive` AST deltas (before vs after), and **forgotten temporal co-change partners** (`--format markdown` for GitHub Actions PR comments, `--fail-on-regression` for optional CI gating).
- **`usury backtest <repo>`**: full audit of how well $T_1$ predictions matched actual $T_2$ bug fixes and rework.
- **`.usury.toml`**: ignore generated files and tag `essential_modules` (e.g. `payments`, `auth`) whose strict review rigor is *essential domain risk*, not accidental debt.

---

## Architecture

```text
┌──────────────────────────────────────────────────────────────────────┐
│ Rust Core (usury._core via PyO3 abi3-py310, GIL released)            │
│  ├── git/parser.rs   Single-pass git log --find-renames + unwind     │
│  ├── git/metrics.rs  Churn, 14d early rework, in/out change coupling │
│  └── ast/            Parallel tree-sitter + rayon (Python & Rust)    │
│      ├── LanguageSpec trait (open/closed for adding TS, Go, Java...) │
│      └── git cat-file --batch historical AST snapshots (no leakage)  │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ coarse-grained PyO3 structs
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│ Python Layer (usury)                                                 │
│  ├── calibration.py      4-pillar T1->T2 Empirical Bayes shrinkage   │
│  ├── github_evidence.py  Optional GraphQL PR review friction + cache │
│  ├── diff.py             PR impact, AST deltas, forgotten co-changes │
│  ├── report_html.py      Offline self-contained interactive report   │
│  └── cli.py              Typer + Rich CLI                            │
└──────────────────────────────────────────────────────────────────────┘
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
