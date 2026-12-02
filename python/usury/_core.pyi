class PyFileSnapshot:
    path: str
    language: str
    commits: int
    churn_lines: int
    decayed_commits: float
    decayed_churn: float
    decayed_fixes: float
    decayed_cochanges: float
    authors: int
    fix_commits: int
    fix_ratio: float
    early_rework_rate: float
    early_rework_lines: int
    out_coupled_partners: int
    in_coupled_partners: int
    coupling_cochanges: int
    cross_boundary_cochanges: int
    coupling_max_in_conf: float
    sloc: int
    cognitive_complexity: int
    max_func_cognitive: int
    worst_func_name: str
    worst_func_line: int
    cog_density: float
    max_nesting: int
    max_func_lines: int
    func_count: int
    satd_count: int
    contract_decl_count: int
    is_interface: bool

class PyCouplingPair:
    file_a: str
    file_b: str
    co_changes: int
    confidence_a_to_b: float
    confidence_b_to_a: float
    cross_boundary: bool

class PyRepoSnapshot:
    total_commits: int
    top_author_share: float
    files: list[PyFileSnapshot]
    coupling_pairs: list[PyCouplingPair]
    elapsed_ms: float

class PyTemporalRow:
    t1: PyFileSnapshot
    t2_commits: int
    t2_fix_commits: int
    t2_rework_lines: int
    t2_churn_lines: int

class PyBacktestData:
    total_commits: int
    top_author_share: float
    t1_commits: int
    t2_commits: int
    t3_commits: int
    split_sha: str
    split_ts: int
    rows: list[PyTemporalRow]
    eval_rows: list[PyTemporalRow]
    eval_split_sha: str
    eval_split_ts: int
    elapsed_ms: float

class PyFullAnalysis:
    snapshot: PyRepoSnapshot
    backtest: PyBacktestData
    elapsed_ms: float

class PyAstDelta:
    path: str
    before_sloc: int | None
    after_sloc: int | None
    before_max_func_cog: int | None
    after_max_func_cog: int | None
    after_worst_func_name: str | None
    after_worst_func_line: int | None
    before_cog: int | None
    after_cog: int | None
    before_max_nesting: int | None
    after_max_nesting: int | None
    is_interface: bool

class PyDiffResult:
    changed_files: list[str]
    ast_deltas: list[PyAstDelta]
    elapsed_ms: float

def analyze_repo(
    repo_path: str,
    max_commits: int = 2500,
    min_commits: int = 3,
    rework_days: int = 14,
    min_co_changes: int = 3,
    half_life_days: float = 180.0,
    include_tests: bool = False,
) -> PyRepoSnapshot: ...

def backtest_repo(
    repo_path: str,
    max_commits: int = 2500,
    min_commits: int = 3,
    rework_days: int = 14,
    split_ratio: float = 0.55,
    min_co_changes: int = 3,
    half_life_days: float = 180.0,
    include_tests: bool = False,
) -> PyBacktestData: ...

def analyze_with_backtest(
    repo_path: str,
    max_commits: int = 2500,
    min_commits: int = 3,
    rework_days: int = 14,
    split_ratio: float = 0.55,
    min_co_changes: int = 3,
    half_life_days: float = 180.0,
    include_tests: bool = False,
) -> PyFullAnalysis: ...

def diff_repo_ast(
    repo_path: str,
    base_ref: str,
    head_ref: str | None = None,
    include_tests: bool = False,
) -> PyDiffResult: ...
