# Usury

> **Evidence-calibrated technical debt engine** — Rust core (`PyO3` + `tree-sitter` + `rayon`) + empirical self-backtesting in Python.

Most technical debt tools rely on static universal thresholds (SonarQube-style) or arbitrary remediation-hour formulas (SQALE). **Usury** calibrates itself against *your repository's actual history*:

1. **Zero-config, 100% offline**: runs directly on any local Git repo in ~1 second.
2. **Leak-free self-backtesting ($T_1 \to T_2$)**: splits your commit history, extracts historical AST snapshots at the split commit via `git cat-file --batch`, and measures which of 4 orthogonal pillars actually predicted future fixes and early rework in $T_2$:
   - **Movement** (`churn` + `commits`)
   - **Complexity Peak** (`max_func_cognitive` + `sloc` via `tree-sitter`)
   - **Social Friction** (author fragmentation)
   - **Blast Radius** (incoming temporal coupling + co-change load)
3. **Honest Empirical Bayes shrinkage**: small repos stay close to a conservative prior instead of overfitting noise, and Usury prints its own backtest accuracy (`Top 20% future bug capture`) on every run.
4. **PR / Diff companion (`usury diff`)**: detects touched hotspots, exact `max_func_cognitive` AST deltas (before vs after), and **forgotten temporal co-change partners** — with `--format markdown` ready for GitHub Actions PR comments.
5. **Offline static HTML report (`--html report.html`)**: single zero-dependency file with interactive Hotspot Scatter Plot, Change-Coupling Network, and searchable table.

## Supported Languages (AST)
- Python (`.py`)
- Rust (`.rs`)

*(Adding a language only requires implementing `LanguageSpec` under `rust/src/ast/`.)*

## Optional `.usury.toml`

Place `.usury.toml` at your repository root to ignore generated files or tag critical domain modules whose high review rigor is *essential*, not debt:

```toml
ignore = ["**/generated/**", "migrations/**"]
essential_modules = ["src/payments/**", "src/auth/**"]
hotspot_score_threshold = 0.75
min_missing_coupling_conf = 0.45
```

## Quickstart

```powershell
# 1. Create venv and install Python + dev dependencies
uv venv --python 3.13
uv pip install numpy rich scipy typer maturin pytest ruff

# 2. Run native Rust unit tests
cargo test

# 3. Compile Rust extension into the active venv (release mode)
.venv\Scripts\maturin.exe develop --release

# 4. Analyze + generate offline HTML report
.venv\Scripts\usury.exe analyze path\to\repo --html report.html

# 5. Inspect PR / branch diff impact (rich terminal or GitHub PR Markdown)
.venv\Scripts\usury.exe diff path\to\repo --base HEAD~10 --head HEAD
.venv\Scripts\usury.exe diff path\to\repo --base main --head HEAD --format markdown

# 6. Audit historical prediction accuracy (T1 -> T2)
.venv\Scripts\usury.exe backtest path\to\repo
```
