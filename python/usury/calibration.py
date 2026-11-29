from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.stats import rankdata, spearmanr

from usury._core import PyBacktestData, PyFileSnapshot, PyTemporalRow
from usury.github_evidence import FilePrFriction

PILLAR_NAMES = ("movement", "complexity_peak", "social_friction", "blast_radius")

PRIOR_WEIGHTS: dict[str, float] = {
    "movement": 0.35,
    "complexity_peak": 0.25,
    "social_friction": 0.20,
    "blast_radius": 0.20,
}

# Fuerza del prior en archivos equivalentes (Empirical Bayes shrinkage)
PRIOR_STRENGTH = 30.0
BOOTSTRAP_ITERS = 400
SINGLE_MAINTAINER_THRESHOLD = 0.75


@dataclass(frozen=True)
class BaselineComparison:
    random_capture: float = 0.20
    loc_only_capture: float = 0.0
    static_ast_capture: float = 0.0
    churn_only_capture: float = 0.0
    fixed_prior_capture: float = 0.0
    usury_capture: float = 0.0


@dataclass(frozen=True)
class CalibrationReport:
    weights: dict[str, float]
    pillar_rhos: dict[str, float]
    sample_size: int
    eval_sample_size: int
    t2_total_fixes: int
    shrinkage_lambda: float
    backtest_rho: float
    rho_ci_low: float
    rho_ci_high: float
    top20_bug_capture: float
    capture_ci_low: float
    capture_ci_high: float
    lift_vs_random: float
    ast_only_top20_capture: float
    baselines: BaselineComparison
    validation_mode: str  # "rolling-oos" | "in-sample-2win" | "insufficient"
    confidence: str  # "low" | "medium" | "high"
    confidence_reason: str
    split_sha: str
    t1_commits: int
    t2_commits: int
    t3_commits: int = 0
    top_author_share: float = 0.0
    social_disabled: bool = False
    social_note: str = ""
    pr_enriched: bool = False
    pr_matched_files: int = 0
    weight_ci: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class ScoredHotspot:
    snapshot: PyFileSnapshot
    score: float
    pillar_percentiles: dict[str, float]
    dominant_pillar: str


def _pct_rank(values: np.ndarray) -> np.ndarray:
    if len(values) == 0:
        return values
    if np.std(values) < 1e-12:
        return np.full(len(values), 0.5, dtype=float)
    return rankdata(values, method="average") / len(values)


def _safe_spearman(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 4 or np.std(x) < 1e-12 or np.std(y) < 1e-12:
        return 0.0
    rho, _ = spearmanr(x, y)
    return float(rho) if np.isfinite(rho) else 0.0


def _compute_pillar_matrix(files: list[PyFileSnapshot]) -> dict[str, np.ndarray]:
    """
    Reduce las senales crudas a 4 pilares ortogonales en percentiles [0..1] relativos al repo.
    Usa senales con decaimiento temporal cuando estan presentes para que archivos viejos
    ya refactorizados se enfrien naturalmente.
    """
    churn_vals = [
        getattr(f, "decayed_churn", f.churn_lines)
        if getattr(f, "decayed_churn", 0.0) > 0.0
        else float(f.churn_lines)
        for f in files
    ]
    commit_vals = [
        getattr(f, "decayed_commits", f.commits)
        if getattr(f, "decayed_commits", 0.0) > 0.0
        else float(f.commits)
        for f in files
    ]
    cochange_vals = [
        getattr(f, "decayed_cochanges", f.coupling_cochanges)
        if getattr(f, "decayed_cochanges", 0.0) > 0.0
        else float(f.coupling_cochanges)
        for f in files
    ]

    p_churn = _pct_rank(np.log1p(churn_vals))
    p_commits = _pct_rank(np.log1p(commit_vals))
    p_max_cog = _pct_rank(np.log1p([f.max_func_cognitive for f in files]))
    p_sloc = _pct_rank(np.log1p([f.sloc for f in files]))
    p_authors = _pct_rank(np.log1p([f.authors for f in files]))
    p_cochanges = _pct_rank(np.log1p(cochange_vals))
    p_in_coup = _pct_rank(np.log1p([f.in_coupled_partners for f in files]))

    return {
        "movement": 0.60 * p_churn + 0.40 * p_commits,
        "complexity_peak": 0.60 * p_max_cog + 0.40 * p_sloc,
        "social_friction": p_authors,
        "blast_radius": 0.65 * p_cochanges + 0.35 * p_in_coup,
    }


def _top_k_capture(scores: np.ndarray, future_fixes: np.ndarray, frac: float = 0.20) -> float:
    total = float(future_fixes.sum())
    if total <= 0.0 or len(scores) == 0:
        return 0.0
    k = max(1, int(np.ceil(len(scores) * frac)))
    top_idx = np.argsort(scores)[::-1][:k]
    return float(future_fixes[top_idx].sum() / total)


def _active_prior(social_disabled: bool) -> dict[str, float]:
    if not social_disabled:
        return dict(PRIOR_WEIGHTS)
    rem = {p: (0.0 if p == "social_friction" else PRIOR_WEIGHTS[p]) for p in PILLAR_NAMES}
    total = sum(rem.values())
    return {p: v / total for p, v in rem.items()}


def _build_future_pain(
    rows: list[PyTemporalRow],
    pr_friction: dict[str, FilePrFriction] | None = None,
) -> tuple[np.ndarray, np.ndarray, bool, int]:
    y_fixes_raw = np.array([r.t2_fix_commits for r in rows], dtype=float)
    y_fixes = np.log1p(y_fixes_raw)
    y_rework = np.log1p([r.t2_rework_lines for r in rows])

    pr_enriched = False
    pr_matched = 0
    if pr_friction:
        y_pr = np.array(
            [pr_friction[r.t1.path].avg_friction if r.t1.path in pr_friction else 0.0 for r in rows],
            dtype=float,
        )
        pr_matched = int(np.sum(y_pr > 0.0))
        if pr_matched >= 5:
            pr_enriched = True
            y_pain = (
                0.35 * _pct_rank(y_fixes)
                + 0.35 * _pct_rank(y_rework)
                + 0.30 * _pct_rank(np.log1p(y_pr))
            )
            return y_pain, y_fixes_raw, pr_enriched, pr_matched

    y_pain = 0.50 * _pct_rank(y_fixes) + 0.50 * _pct_rank(y_rework)
    return y_pain, y_fixes_raw, pr_enriched, pr_matched


def _bootstrap_eval_cis(
    scores: np.ndarray,
    y_pain: np.ndarray,
    y_fixes_raw: np.ndarray,
    iters: int = BOOTSTRAP_ITERS,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """
    Bootstrap no-parametrico (95% CI) determinista para cuantificar la incertidumbre real
    cuando N de archivos es chico (ej. N=20..40).
    """
    n = len(scores)
    if n < 8:
        return (0.0, 0.0), (0.0, 0.0)

    rng = np.random.default_rng(42)
    caps: list[float] = []
    rhos: list[float] = []
    for _ in range(iters):
        idx = rng.integers(0, n, size=n)
        s_b = scores[idx]
        f_b = y_fixes_raw[idx]
        p_b = y_pain[idx]
        if f_b.sum() > 0:
            caps.append(_top_k_capture(s_b, f_b, frac=0.20))
        rhos.append(_safe_spearman(s_b, p_b))

    cap_ci = (
        (float(np.percentile(caps, 2.5)), float(np.percentile(caps, 97.5)))
        if caps
        else (0.0, 0.0)
    )
    rho_ci = (
        (float(np.percentile(rhos, 2.5)), float(np.percentile(rhos, 97.5)))
        if rhos
        else (0.0, 0.0)
    )
    return cap_ci, rho_ci


def _fit_weights_from_rows(
    fit_rows: list[PyTemporalRow],
    prior: dict[str, float],
    social_disabled: bool,
    pr_friction: dict[str, FilePrFriction] | None = None,
) -> tuple[dict[str, float], dict[str, float], float, bool, int]:
    n = len(fit_rows)
    t1_files = [r.t1 for r in fit_rows]
    pillars = _compute_pillar_matrix(t1_files)
    y_pain, _, pr_enriched, pr_matched = _build_future_pain(fit_rows, pr_friction=pr_friction)

    pillar_rhos = {
        p: (0.0 if (p == "social_friction" and social_disabled) else _safe_spearman(pillars[p], y_pain))
        for p in PILLAR_NAMES
    }

    pos_rhos = {p: max(0.0, r) for p, r in pillar_rhos.items()}
    pos_sum = sum(pos_rhos.values())
    lam = n / (n + PRIOR_STRENGTH) if pos_sum > 1e-6 else 0.0
    if pos_sum > 1e-6:
        emp_weights = {p: pos_rhos[p] / pos_sum for p in PILLAR_NAMES}
    else:
        emp_weights = dict(prior)

    weights = {p: (1.0 - lam) * prior[p] + lam * emp_weights[p] for p in PILLAR_NAMES}
    if social_disabled:
        weights["social_friction"] = 0.0
    w_sum = sum(weights.values())
    weights = {p: v / w_sum for p, v in weights.items()}
    return weights, pillar_rhos, lam, pr_enriched, pr_matched


def calibrate_from_backtest(
    bt: PyBacktestData,
    t2_pr_friction: dict[str, FilePrFriction] | None = None,
) -> CalibrationReport:
    fit_rows = list(bt.rows)
    eval_rows_raw = list(getattr(bt, "eval_rows", []))
    top_author_share = float(getattr(bt, "top_author_share", 0.0))
    t3_commits = int(getattr(bt, "t3_commits", 0))

    # Deteccion de repos single-maintainer donde social_friction es degenerado
    social_disabled = False
    social_note = ""
    if top_author_share >= SINGLE_MAINTAINER_THRESHOLD:
        social_disabled = True
        social_note = (
            f"Single-maintainer repo (top author = {top_author_share*100:.0f}% of commits); "
            "Social Friction disabled and weight redistributed."
        )
    elif fit_rows:
        authors_p75 = float(np.percentile([r.t1.authors for r in fit_rows], 75))
        if authors_p75 <= 1.0:
            social_disabled = True
            social_note = "Author count has no spread (p75 <= 1); Social Friction disabled."

    prior = _active_prior(social_disabled)

    if len(fit_rows) < 8:
        return CalibrationReport(
            weights=prior,
            pillar_rhos={p: 0.0 for p in PILLAR_NAMES},
            sample_size=len(fit_rows),
            eval_sample_size=len(eval_rows_raw),
            t2_total_fixes=sum(r.t2_fix_commits for r in fit_rows),
            shrinkage_lambda=0.0,
            backtest_rho=0.0,
            rho_ci_low=0.0,
            rho_ci_high=0.0,
            top20_bug_capture=0.0,
            capture_ci_low=0.0,
            capture_ci_high=0.0,
            lift_vs_random=0.0,
            ast_only_top20_capture=0.0,
            baselines=BaselineComparison(),
            validation_mode="insufficient",
            confidence="low",
            confidence_reason=f"insufficient history (only N={len(fit_rows)} tracked files in T1)",
            split_sha=bt.split_sha,
            t1_commits=bt.t1_commits,
            t2_commits=bt.t2_commits,
            t3_commits=t3_commits,
            top_author_share=top_author_share,
            social_disabled=social_disabled,
            social_note=social_note,
        )

    # 1. Ajuste de pesos estrictamente sobre T1 -> T2
    weights, pillar_rhos, lam, pr_enriched, pr_matched = _fit_weights_from_rows(
        fit_rows, prior, social_disabled, pr_friction=t2_pr_friction
    )

    # 2. Evaluacion rolling-origin estrictamente out-of-sample (T1+T2 -> T3) cuando existe T3
    if len(eval_rows_raw) >= 8:
        eval_rows = eval_rows_raw
        validation_mode = "rolling-oos"
    else:
        eval_rows = fit_rows
        validation_mode = "in-sample-2win"

    eval_files = [r.t1 for r in eval_rows]
    eval_pillars = _compute_pillar_matrix(eval_files)
    eval_pain, eval_fixes_raw, _, _ = _build_future_pain(eval_rows, pr_friction=t2_pr_friction)

    usury_scores = sum(weights[p] * eval_pillars[p] for p in PILLAR_NAMES)
    fixed_prior_scores = sum(prior[p] * eval_pillars[p] for p in PILLAR_NAMES)
    loc_scores = np.array([float(f.sloc) for f in eval_files], dtype=float)

    usury_cap = _top_k_capture(usury_scores, eval_fixes_raw, frac=0.20)
    fixed_cap = _top_k_capture(fixed_prior_scores, eval_fixes_raw, frac=0.20)
    churn_cap = _top_k_capture(eval_pillars["movement"], eval_fixes_raw, frac=0.20)
    ast_cap = _top_k_capture(eval_pillars["complexity_peak"], eval_fixes_raw, frac=0.20)
    loc_cap = _top_k_capture(loc_scores, eval_fixes_raw, frac=0.20)

    baselines = BaselineComparison(
        random_capture=0.20,
        loc_only_capture=loc_cap,
        static_ast_capture=ast_cap,
        churn_only_capture=churn_cap,
        fixed_prior_capture=fixed_cap,
        usury_capture=usury_cap,
    )

    backtest_rho = _safe_spearman(usury_scores, eval_pain)
    (cap_lo, cap_hi), (rho_lo, rho_hi) = _bootstrap_eval_cis(
        usury_scores, eval_pain, eval_fixes_raw
    )
    lift = usury_cap / 0.20 if usury_cap > 0.0 else 0.0
    eval_fixes_total = int(eval_fixes_raw.sum())
    n_eval = len(eval_rows)

    reasons: list[str] = []
    if validation_mode != "rolling-oos":
        reasons.append("in-sample fallback (history < 60 commits)")
    if n_eval < 40:
        reasons.append(f"small N={n_eval} files")
    if eval_fixes_total < 30:
        reasons.append(f"few held-out fixes ({eval_fixes_total})")
    if cap_lo <= 0.20 and eval_fixes_total > 0:
        reasons.append(f"95% CI [{cap_lo*100:.0f}%-{cap_hi*100:.0f}%] overlaps 20% random")

    if (
        validation_mode == "rolling-oos"
        and n_eval >= 40
        and eval_fixes_total >= 40
        and backtest_rho >= 0.45
        and cap_lo > 0.20
    ):
        confidence = "high"
        confidence_reason = (
            f"rolling out-of-sample validated (N={n_eval}, 95% CI strictly above 20% random)"
        )
    elif n_eval >= 15 and eval_fixes_total >= 15 and backtest_rho >= 0.30 and lift >= 1.25:
        confidence = "medium"
        confidence_reason = "; ".join(reasons) if reasons else f"moderate lift ({lift:.1f}x) on N={n_eval}"
    else:
        confidence = "low"
        confidence_reason = "; ".join(reasons) if reasons else f"weak out-of-sample lift ({lift:.1f}x)"

    return CalibrationReport(
        weights=weights,
        pillar_rhos=pillar_rhos,
        sample_size=len(fit_rows),
        eval_sample_size=n_eval,
        t2_total_fixes=eval_fixes_total,
        shrinkage_lambda=lam,
        backtest_rho=backtest_rho,
        rho_ci_low=rho_lo,
        rho_ci_high=rho_hi,
        top20_bug_capture=usury_cap,
        capture_ci_low=cap_lo,
        capture_ci_high=cap_hi,
        lift_vs_random=lift,
        ast_only_top20_capture=ast_cap,
        baselines=baselines,
        validation_mode=validation_mode,
        confidence=confidence,
        confidence_reason=confidence_reason,
        split_sha=bt.split_sha,
        t1_commits=bt.t1_commits,
        t2_commits=bt.t2_commits,
        t3_commits=t3_commits,
        top_author_share=top_author_share,
        social_disabled=social_disabled,
        social_note=social_note,
        pr_enriched=pr_enriched,
        pr_matched_files=pr_matched,
    )


def score_hotspots(
    files: list[PyFileSnapshot],
    weights: dict[str, float],
) -> list[ScoredHotspot]:
    if not files:
        return []

    pillars = _compute_pillar_matrix(files)
    active_pillars = [p for p in PILLAR_NAMES if weights.get(p, 0.0) > 0.0] or list(PILLAR_NAMES)
    scored: list[ScoredHotspot] = []

    for i, f in enumerate(files):
        pcts = {p: float(pillars[p][i]) for p in PILLAR_NAMES}
        total = sum(weights[p] * pcts[p] for p in PILLAR_NAMES)
        dominant = max(active_pillars, key=lambda p: (round(pcts[p], 4), weights[p]))
        scored.append(
            ScoredHotspot(
                snapshot=f,
                score=float(total),
                pillar_percentiles=pcts,
                dominant_pillar=dominant,
            )
        )

    scored.sort(key=lambda s: s.score, reverse=True)
    return scored
