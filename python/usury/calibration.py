from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import rankdata, spearmanr

from usury._core import PyBacktestData, PyFileSnapshot
from usury.github_evidence import FilePrFriction

PILLAR_NAMES = ("movement", "complexity_peak", "social_friction", "blast_radius")

# Prior conservador basado en evidencia empirica de repos reales:
# cuando el historial es chico, nos quedamos cerca de esto en vez de sobreajustar ruido.
PRIOR_WEIGHTS: dict[str, float] = {
    "movement": 0.35,
    "complexity_peak": 0.25,
    "social_friction": 0.20,
    "blast_radius": 0.20,
}

# Fuerza del prior (en "archivos equivalentes"): con N=30 archivos la calibracion es 50/50
# entre la evidencia del repo y el prior; con N=100 domina el repo (77%).
PRIOR_STRENGTH = 30.0


@dataclass(frozen=True)
class CalibrationReport:
    weights: dict[str, float]
    pillar_rhos: dict[str, float]
    sample_size: int
    t2_total_fixes: int
    shrinkage_lambda: float
    backtest_rho: float
    top20_bug_capture: float
    ast_only_top20_capture: float
    confidence: str  # "low" | "medium" | "high"
    split_sha: str
    t1_commits: int
    t2_commits: int
    pr_enriched: bool = False
    pr_matched_files: int = 0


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
    Usa senales con decaimiento temporal exponencial cuando estan disponibles para que
    hotspots viejos ya refactorizados se enfrien naturalmente.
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


def calibrate_from_backtest(
    bt: PyBacktestData,
    t2_pr_friction: dict[str, FilePrFriction] | None = None,
) -> CalibrationReport:
    rows = bt.rows
    n = len(rows)
    if n < 8:
        return CalibrationReport(
            weights=dict(PRIOR_WEIGHTS),
            pillar_rhos={p: 0.0 for p in PILLAR_NAMES},
            sample_size=n,
            t2_total_fixes=sum(r.t2_fix_commits for r in rows),
            shrinkage_lambda=0.0,
            backtest_rho=0.0,
            top20_bug_capture=0.0,
            ast_only_top20_capture=0.0,
            confidence="low",
            split_sha=bt.split_sha,
            t1_commits=bt.t1_commits,
            t2_commits=bt.t2_commits,
        )

    t1_files = [r.t1 for r in rows]
    pillars = _compute_pillar_matrix(t1_files)

    y_fixes_raw = np.array([r.t2_fix_commits for r in rows], dtype=float)
    y_fixes = np.log1p(y_fixes_raw)
    y_rework = np.log1p([r.t2_rework_lines for r in rows])

    pr_enriched = False
    pr_matched = 0
    if t2_pr_friction:
        y_pr = np.array(
            [t2_pr_friction[r.t1.path].avg_friction if r.t1.path in t2_pr_friction else 0.0 for r in rows],
            dtype=float,
        )
        pr_matched = int(np.sum(y_pr > 0.0))
        # Solo mezclamos friccion de PR si al menos 5 archivos del backtest tienen PRs en T2;
        # si no, meter ceros por todos lados distorsionaria los percentiles.
        if pr_matched >= 5:
            pr_enriched = True
            y_future_pain = (
                0.35 * _pct_rank(y_fixes)
                + 0.35 * _pct_rank(y_rework)
                + 0.30 * _pct_rank(np.log1p(y_pr))
            )
        else:
            y_future_pain = 0.50 * _pct_rank(y_fixes) + 0.50 * _pct_rank(y_rework)
    else:
        y_future_pain = 0.50 * _pct_rank(y_fixes) + 0.50 * _pct_rank(y_rework)

    # Medimos cuanto predijo CADA pilar el dolor futuro real en T2
    pillar_rhos = {p: _safe_spearman(pillars[p], y_future_pain) for p in PILLAR_NAMES}

    # Pesos empiricos no-negativos (un pilar con correlacion negativa no recibe peso)
    pos_rhos = {p: max(0.0, r) for p, r in pillar_rhos.items()}
    pos_sum = sum(pos_rhos.values())

    # Shrinkage tipo Empirical Bayes: evita que un repo de 15 archivos aprenda ruido puro
    lam = n / (n + PRIOR_STRENGTH) if pos_sum > 1e-6 else 0.0
    if pos_sum > 1e-6:
        emp_weights = {p: pos_rhos[p] / pos_sum for p in PILLAR_NAMES}
    else:
        emp_weights = dict(PRIOR_WEIGHTS)

    weights = {
        p: (1.0 - lam) * PRIOR_WEIGHTS[p] + lam * emp_weights[p]
        for p in PILLAR_NAMES
    }
    # Normalizamos por seguridad numerica
    w_sum = sum(weights.values())
    weights = {p: v / w_sum for p, v in weights.items()}

    # Auto-auditoria honesta: como rankean estos pesos contra el futuro real T2
    combined_scores = sum(weights[p] * pillars[p] for p in PILLAR_NAMES)
    backtest_rho = _safe_spearman(combined_scores, y_future_pain)
    top20_capture = _top_k_capture(combined_scores, y_fixes_raw, frac=0.20)
    ast_only_capture = _top_k_capture(pillars["complexity_peak"], y_fixes_raw, frac=0.20)

    t2_total_fixes = int(y_fixes_raw.sum())
    if n >= 40 and t2_total_fixes >= 40 and backtest_rho >= 0.45:
        confidence = "high"
    elif n >= 15 and t2_total_fixes >= 15 and backtest_rho >= 0.30:
        confidence = "medium"
    else:
        confidence = "low"

    return CalibrationReport(
        weights=weights,
        pillar_rhos=pillar_rhos,
        sample_size=n,
        t2_total_fixes=t2_total_fixes,
        shrinkage_lambda=lam,
        backtest_rho=backtest_rho,
        top20_bug_capture=top20_capture,
        ast_only_top20_capture=ast_only_capture,
        confidence=confidence,
        split_sha=bt.split_sha,
        t1_commits=bt.t1_commits,
        t2_commits=bt.t2_commits,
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
    scored: list[ScoredHotspot] = []

    for i, f in enumerate(files):
        pcts = {p: float(pillars[p][i]) for p in PILLAR_NAMES}
        total = sum(weights[p] * pcts[p] for p in PILLAR_NAMES)
        # Elegimos el pilar donde ESTE archivo sobresale mas en percentil relativo al repo
        # (con desempate por peso). Si multiplicamos por peso aca, movement casi siempre gana
        # en el top 10 solo por tener mayor peso base.
        dominant = max(PILLAR_NAMES, key=lambda p: (round(pcts[p], 4), weights[p]))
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
