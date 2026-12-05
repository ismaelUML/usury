from __future__ import annotations

import html
import importlib.resources as importlib_resources
import json
from pathlib import Path

from usury import __version__
from usury._core import PyCouplingPair
from usury.calibration import (
    PILLAR_NAMES,
    CalibrationReport,
    ScoredHotspot,
    effective_weights_for_role,
)
from usury.config import UsuryConfig
from usury.coverage import FileCoverage
from usury.diff import classify_coupling_kind


def _safe_json_for_script(obj: object) -> str:
    # Escapamos `</` para que ningun path pueda cerrar la etiqueta <script>
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def _load_asset(filename: str) -> str:
    return importlib_resources.files("usury.assets").joinpath(filename).read_text(encoding="utf-8")


def _recommended_action(
    item: ScoredHotspot,
    top_partner: tuple[str, float, int, bool] | None,
    cov_pct: float | None = None,
    low_cov_threshold: float = 0.50,
) -> tuple[str, str]:
    """
    Devuelve (diagnostico_estandarizado, accion_concreta) usando evidencia secundaria
    especifica del archivo (anidamiento, co-cambios, densidad de fixes, rework, cobertura,
    funcion exacta) para evitar repetir la misma frase generica en el Top 3.
    """
    f = item.snapshot
    p = item.dominant_pillar
    fn_name = getattr(f, "worst_func_name", "")
    fn_line = getattr(f, "worst_func_line", 0)
    fn_ref = f"{fn_name} (line {fn_line})" if fn_name and fn_line else "the worst function"
    low_cov_note = (
        f" Only {cov_pct*100:.0f}% line coverage -- add characterization tests before refactoring."
        if (cov_pct is not None and cov_pct < low_cov_threshold)
        else ""
    )

    if item.is_interface:
        if p == "social_friction":
            return (
                "Contested interface",
                (
                    f"Split this shared contract by domain boundary -- modified by {f.authors} "
                    f"authors across {f.commits} commits ({f.coupling_cochanges} co-changes)."
                ),
            )
        if top_partner:
            partner_path, conf, co, is_cross = top_partner
            scope = "cross-boundary " if is_cross else ""
            return (
                "Unstable interface",
                (
                    f"Stabilize or version this public contract: changing it forced {scope}edits "
                    f"in {partner_path} ({conf:.0f}% co-change, {co}x; {f.commits} total commits)."
                ),
            )
        return (
            "Unstable interface",
            (
                f"Stabilize or split this contract: touched in {f.commits} commits with "
                f"{f.fix_commits} fixes and {f.coupling_cochanges} co-changes across callers."
            ),
        )

    if p == "complexity_peak":
        details: list[str] = []
        if f.max_nesting >= 5:
            details.append(f"nesting depth {f.max_nesting}, heavily nested branching")
        elif f.max_func_lines >= 120:
            details.append(f"{f.max_func_lines} lines long")
        else:
            details.append(f"cog {f.max_func_cognitive} in {f.max_func_lines}L")

        if f.coupling_cochanges >= 40 and f.fix_commits >= 10:
            return (
                "Complex bottleneck",
                (
                    f"Refactor {fn_ref} ({details[0]}), but lock behavior with tests first -- "
                    f"this file carries {f.fix_commits} fixes ({f.fix_ratio*100:.0f}%) and "
                    f"{f.coupling_cochanges} co-changes.{low_cov_note}"
                ),
            )
        if top_partner and top_partner[3]:
            partner_path, conf, co, _ = top_partner
            return (
                "Complex bottleneck",
                (
                    f"Simplify {fn_ref} ({details[0]}) and isolate its cross-boundary link "
                    f"to {partner_path} ({conf:.0f}% co-change, {co}x).{low_cov_note}"
                ),
            )
        if f.fix_ratio >= 0.25:
            return (
                "Complex bottleneck",
                (
                    f"Split {fn_ref} ({details[0]}) into smaller pure helpers -- "
                    f"{f.fix_ratio*100:.0f}% of commits touching this file are bug fixes.{low_cov_note}"
                ),
            )
        return (
            "Complex bottleneck",
            (
                f"Flatten {fn_ref} ({details[0]}, cog {f.max_func_cognitive}) before adding "
                f"new branches; isolate edge-case paths into testable units.{low_cov_note}"
            ),
        )

    if p == "blast_radius":
        if top_partner:
            partner_path, conf, co, is_cross = top_partner
            scope = "cross-boundary " if is_cross else ""
            return (
                "Coupling hub",
                (
                    f"Narrow the {scope}interface shared with {partner_path} -- "
                    f"editing one required changing the other in {conf:.0f}% of commits ({co}x).{low_cov_note}"
                ),
            )
        return (
            "Coupling hub",
            (
                f"Stabilize this module's public contract: {f.in_coupled_partners} other files "
                f"regularly move with it ({f.coupling_cochanges} co-changes).{low_cov_note}"
            ),
        )

    if p == "social_friction":
        return (
            "Coordination hotspot",
            (
                f"Split responsibilities so parallel PRs stop colliding -- touched by {f.authors} "
                f"authors with {f.fix_commits} fixes and {f.early_rework_rate*100:.0f}% 14d rework.{low_cov_note}"
            ),
        )

    return (
        "High-churn hotspot",
        (
            f"Add characterization tests around {fn_ref} before refactoring -- "
            f"{f.commits} commits, {f.fix_commits} fixes ({f.fix_ratio*100:.0f}%), "
            f"and {f.early_rework_rate*100:.0f}% 14d rework.{low_cov_note}"
        ),
    )


def generate_html_report(
    repo_name: str,
    total_commits: int,
    elapsed_ms: float,
    cal: CalibrationReport,
    hotspots: list[ScoredHotspot],
    coupling_pairs: list[PyCouplingPair],
    config: UsuryConfig,
    output_path: Path,
    coverage_by_file: dict[str, FileCoverage] | None = None,
    coverage_source: str | None = None,
) -> Path:
    """
    Ensambla un unico HTML autocontenido (cero CDNs, 100% offline) a partir de los
    assets de `python/usury/assets/` e inyecta el JSON de telemetria del repositorio.
    """
    cov_map = coverage_by_file or {}
    cov_loaded = bool(cov_map)

    partners_by_file: dict[str, list[dict[str, object]]] = {}
    for pair in coupling_pairs:
        is_cross = bool(getattr(pair, "cross_boundary", False))
        partners_by_file.setdefault(pair.file_a, []).append(
            {
                "partner": pair.file_b,
                "coChanges": pair.co_changes,
                "conf": round(pair.confidence_a_to_b * 100, 1),
                "cross": is_cross,
            }
        )
        partners_by_file.setdefault(pair.file_b, []).append(
            {
                "partner": pair.file_a,
                "coChanges": pair.co_changes,
                "conf": round(pair.confidence_b_to_a * 100, 1),
                "cross": is_cross,
            }
        )
    for plist in partners_by_file.values():
        plist.sort(key=lambda x: float(x["conf"]) * int(x["coChanges"]), reverse=True)

    iface_paths = {
        item.snapshot.path
        for item in hotspots
        if item.is_interface
        or config.is_interface(
            item.snapshot.path,
            bool(getattr(item.snapshot, "is_interface", False)),
        )
    }

    files_payload = []
    blind_count = 0
    for rank, item in enumerate(hotspots, start=1):
        f = item.snapshot
        is_iface = f.path in iface_paths
        eff_w = item.effective_weights or effective_weights_for_role(cal.weights, is_iface)
        p_list = partners_by_file.get(f.path, [])
        top_p = (
            (
                str(p_list[0]["partner"]),
                float(p_list[0]["conf"]),
                int(p_list[0]["coChanges"]),
                bool(p_list[0]["cross"]),
            )
            if p_list
            else None
        )
        fcov = cov_map.get(f.path)
        cov_ratio = fcov.line_rate if fcov is not None else None
        is_blind = bool(
            cov_ratio is not None
            and not is_iface
            and item.score >= config.hotspot_score_threshold
            and cov_ratio < config.low_coverage_threshold
        )
        if is_blind:
            blind_count += 1

        diagnosis, action = _recommended_action(
            item,
            top_p,
            cov_pct=cov_ratio,
            low_cov_threshold=config.low_coverage_threshold,
        )
        contributions = {
            p: round(eff_w[p] * item.pillar_percentiles[p] * 100, 1)
            for p in PILLAR_NAMES
        }
        files_payload.append(
            {
                "rank": rank,
                "path": f.path,
                "lang": f.language,
                "role": "interface" if is_iface else "src",
                "score": round(item.score * 100, 1),
                "commits": f.commits,
                "churn": f.churn_lines,
                "authors": f.authors,
                "fixes": f.fix_commits,
                "fixRatio": round(f.fix_ratio * 100, 1),
                "reworkRate": round(f.early_rework_rate * 100, 1),
                "sloc": f.sloc,
                "maxFnCog": f.max_func_cognitive,
                "maxFnLines": f.max_func_lines,
                "worstFnName": getattr(f, "worst_func_name", ""),
                "worstFnLine": getattr(f, "worst_func_line", 0),
                "maxNesting": f.max_nesting,
                "inHubs": f.in_coupled_partners,
                "cochanges": f.coupling_cochanges,
                "crossCoChanges": getattr(f, "cross_boundary_cochanges", 0),
                "coverage": round(cov_ratio * 100, 1) if cov_ratio is not None else None,
                "blindHotspot": is_blind,
                "driver": item.dominant_pillar,
                "diagnosis": diagnosis,
                "action": action,
                "essential": config.is_essential(f.path),
                "effWeights": {p: round(eff_w[p] * 100, 1) for p in PILLAR_NAMES},
                "pillars": {p: round(item.pillar_percentiles[p] * 100, 1) for p in PILLAR_NAMES},
                "contributions": contributions,
                "partners": p_list[:6],
            }
        )

    b = cal.baselines
    payload = {
        "repo": repo_name,
        "version": __version__,
        "totalCommits": total_commits,
        "elapsedMs": round(elapsed_ms, 1),
        "coverageLoaded": cov_loaded,
        "coverageSource": coverage_source,
        "blindHotspots": blind_count,
        "lowCoverageThreshold": round(config.low_coverage_threshold * 100, 1),
        "calibration": {
            "weights": {p: round(cal.weights[p] * 100, 1) for p in PILLAR_NAMES},
            "rhos": {p: round(cal.pillar_rhos[p], 2) for p in PILLAR_NAMES},
            "backtestRho": round(cal.backtest_rho, 2),
            "rhoCiLow": round(cal.rho_ci_low, 2),
            "rhoCiHigh": round(cal.rho_ci_high, 2),
            "top20Capture": round(cal.top20_bug_capture * 100, 1),
            "capCiLow": round(cal.capture_ci_low * 100, 1),
            "capCiHigh": round(cal.capture_ci_high * 100, 1),
            "lift": round(cal.lift_vs_random, 2),
            "baselines": {
                "usury": round(b.usury_capture * 100, 1),
                "fixedPrior": round(b.fixed_prior_capture * 100, 1),
                "churnOnly": round(b.churn_only_capture * 100, 1),
                "staticAst": round(b.static_ast_capture * 100, 1),
                "locOnly": round(b.loc_only_capture * 100, 1),
                "random": round(b.random_capture * 100, 1),
            },
            "validationMode": cal.validation_mode,
            "confidence": cal.confidence,
            "confidenceReason": cal.confidence_reason,
            "sampleSize": cal.sample_size,
            "evalSampleSize": cal.eval_sample_size,
            "t2Fixes": cal.t2_total_fixes,
            "shrinkageLambda": round(cal.shrinkage_lambda, 2),
            "t1Commits": cal.t1_commits,
            "t2Commits": cal.t2_commits,
            "t3Commits": cal.t3_commits,
            "socialDisabled": cal.social_disabled,
            "socialNote": cal.social_note,
            "prEnriched": cal.pr_enriched,
        },
        "files": files_payload,
        "pairs": [
            {
                "a": p.file_a,
                "b": p.file_b,
                "coChanges": p.co_changes,
                "pBA": round(p.confidence_a_to_b * 100, 1),
                "pAB": round(p.confidence_b_to_a * 100, 1),
                "cross": bool(getattr(p, "cross_boundary", False)),
                "kind": classify_coupling_kind(p.file_a, p.file_b, iface_paths),
            }
            for p in coupling_pairs[:25]
        ],
    }

    template = _load_asset("report.html")
    css = _load_asset("report.css")
    script = _load_asset("report.js") + "\n" + _load_asset("codecity.js")

    html_doc = (
        template.replace("__TITLE__", html.escape(repo_name))
        .replace("__STYLE__", css)
        .replace("__DATA_JSON__", _safe_json_for_script(payload))
        .replace("__SCRIPT__", script)
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")
    return output_path
