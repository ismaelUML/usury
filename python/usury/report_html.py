from __future__ import annotations

import html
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
from usury.diff import classify_coupling_kind


def _safe_json_for_script(obj: object) -> str:
    # Escapamos `</` para que ningun path pueda cerrar la etiqueta <script>
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def _recommended_action(
    item: ScoredHotspot,
    top_partner: tuple[str, float, int, bool] | None,
) -> tuple[str, str]:
    """
    Devuelve (diagnostico_estandarizado, accion_concreta) usando evidencia secundaria
    especifica del archivo (anidamiento, co-cambios, densidad de fixes, rework, funcion
    exacta) para evitar repetir la misma frase generica en el Top 3.
    """
    f = item.snapshot
    p = item.dominant_pillar
    fn_name = getattr(f, "worst_func_name", "")
    fn_line = getattr(f, "worst_func_line", 0)
    fn_ref = f"{fn_name} (line {fn_line})" if fn_name and fn_line else "the worst function"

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
                    f"{f.coupling_cochanges} co-changes."
                ),
            )
        if top_partner and top_partner[3]:
            partner_path, conf, co, _ = top_partner
            return (
                "Complex bottleneck",
                (
                    f"Simplify {fn_ref} ({details[0]}) and isolate its cross-boundary link "
                    f"to {partner_path} ({conf:.0f}% co-change, {co}x)."
                ),
            )
        if f.fix_ratio >= 0.25:
            return (
                "Complex bottleneck",
                (
                    f"Split {fn_ref} ({details[0]}) into smaller pure helpers -- "
                    f"{f.fix_ratio*100:.0f}% of commits touching this file are bug fixes."
                ),
            )
        return (
            "Complex bottleneck",
            (
                f"Flatten {fn_ref} ({details[0]}, cog {f.max_func_cognitive}) before adding "
                "new branches; isolate edge-case paths into testable units."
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
                    f"editing one required changing the other in {conf:.0f}% of commits ({co}x)."
                ),
            )
        return (
            "Coupling hub",
            (
                f"Stabilize this module's public contract: {f.in_coupled_partners} other files "
                f"regularly move with it ({f.coupling_cochanges} co-changes)."
            ),
        )

    if p == "social_friction":
        return (
            "Coordination hotspot",
            (
                f"Split responsibilities so parallel PRs stop colliding -- touched by {f.authors} "
                f"authors with {f.fix_commits} fixes and {f.early_rework_rate*100:.0f}% 14d rework."
            ),
        )

    return (
        "High-churn hotspot",
        (
            f"Add characterization tests around {fn_ref} before refactoring -- "
            f"{f.commits} commits, {f.fix_commits} fixes ({f.fix_ratio*100:.0f}%), "
            f"and {f.early_rework_rate*100:.0f}% 14d rework."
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
) -> Path:
    """
    Genera un reporte HTML autocontenido (cero CDNs, 100% offline) con estetica
    de telemetria tecnica / mission readout (oscuro por defecto, tema claro opcional),
    manteniendo intactos los datos, el inspector de contribucion exacta y los baselines.
    """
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
        diagnosis, action = _recommended_action(item, top_p)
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

    data_json = _safe_json_for_script(payload)
    safe_title = html.escape(repo_name)

    html_doc = f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>USURY // {safe_title}</title>
<style>
  :root {{
    --bg: #05070a;
    --surface: #0b0f14;
    --surface-hover: #111720;
    --line: rgba(255, 255, 255, 0.14);
    --line-strong: rgba(255, 255, 255, 0.36);
    --text: #ffffff;
    --text-dim: #9aa4b2;
    --text-faint: #5d6773;
    --text-path: #7d8896;
    --accent: #4cc9f0;
    --warn: #ffb020;
    --risk: #ff4d4f;
    --risk-wash: rgba(255, 77, 79, 0.07);
    --ok: #3ddc97;
    /* Distinct chart pillar colors, all >= 5.5:1 contrast on #05070a */
    --p-move: #6ec1e4;
    --p-comp: #ff4d4f;
    --p-coord: #ffb020;
    --p-coup: #3ddc97;
    --dot-grid: rgba(255, 255, 255, 0.07);
    --display: "D-DIN", "Barlow", "Rajdhani", "Bahnschrift", "Segoe UI", system-ui, sans-serif;
    --mono: "JetBrains Mono", "Cascadia Mono", ui-monospace, monospace;
    --body: "Segoe UI", system-ui, -apple-system, sans-serif;
  }}
  [data-theme="light"] {{
    --bg: #f5f6f8;
    --surface: #ffffff;
    --surface-hover: #edf0f4;
    --line: rgba(10, 14, 20, 0.14);
    --line-strong: rgba(10, 14, 20, 0.42);
    --text: #0a0e14;
    --text-dim: #46505e;
    --text-faint: #6c7785;
    --text-path: #546070;
    --accent: #0077a8;
    --warn: #9a5b00;
    --risk: #c41d24;
    --risk-wash: rgba(196, 29, 36, 0.06);
    --ok: #0e7c52;
    --p-move: #0f5f8c;
    --p-comp: #c41d24;
    --p-coord: #9a5b00;
    --p-coup: #0e7c52;
    --dot-grid: rgba(10, 14, 20, 0.07);
  }}
  * {{ box-sizing: border-box; }}
  html {{ background: var(--bg); color: var(--text); }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--body);
    font-size: 15px;
    line-height: 1.6;
    -webkit-font-smoothing: antialiased;
  }}
  :focus-visible {{
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }}

  /* Telemetry Top Strip */
  .telemetry-bar {{
    border-bottom: 1px solid var(--line);
    background: var(--bg);
  }}
  .telemetry-inner {{
    max-width: 1280px;
    margin: 0 auto;
    padding: 0 24px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: stretch;
    gap: 0;
  }}
  .tele-cells {{
    display: flex;
    flex-wrap: wrap;
    align-items: stretch;
  }}
  .tele-cell {{
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 12px 16px 12px 0;
    margin-right: 16px;
    border-right: 1px solid var(--line);
    font-family: var(--mono);
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }}
  .tele-cell:last-child {{ border-right: none; }}
  .tele-k {{
    font-family: var(--display);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  .tele-v {{ color: var(--text); }}
  .tele-actions {{
    display: flex;
    align-items: center;
    padding: 8px 0;
  }}

  /* Ghost Buttons */
  .ghost-btn {{
    background: transparent;
    border: 1px solid var(--text);
    color: var(--text);
    border-radius: 0;
    padding: 6px 12px;
    font-family: var(--display);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    cursor: pointer;
    transition: background 150ms ease, color 150ms ease, border-color 150ms ease;
  }}
  .ghost-btn:hover {{
    background: var(--text);
    color: var(--bg);
  }}
  .ghost-btn.subtle {{
    border-color: var(--line-strong);
    color: var(--text-dim);
    padding: 4px 10px;
  }}
  .ghost-btn.subtle:hover {{
    background: var(--text);
    border-color: var(--text);
    color: var(--bg);
  }}
  .ghost-btn.active {{
    border-color: var(--accent);
    color: var(--accent);
  }}
  .ghost-btn.active:hover {{
    background: var(--accent);
    color: var(--bg);
  }}

  .page {{
    max-width: 1280px;
    margin: 0 auto;
    padding: 0 24px 120px;
  }}

  /* Subtle reveal motion */
  .reveal {{
    opacity: 0;
    transform: translateY(10px);
    transition: opacity 400ms ease-out, transform 400ms ease-out;
  }}
  .reveal.visible {{
    opacity: 1;
    transform: translateY(0);
  }}

  /* 12-Column Grid Helpers */
  .grid-12 {{
    display: grid;
    grid-template-columns: repeat(12, minmax(0, 1fr));
    gap: 24px;
  }}

  /* Labels */
  .label {{
    font-family: var(--display);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}

  /* Corner Tick Frame (1px border + L-shaped corner reticles, no rounded corners) */
  .frame {{
    position: relative;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: 0;
  }}
  .frame::before,
  .frame::after {{
    content: "";
    position: absolute;
    width: 8px;
    height: 8px;
    pointer-events: none;
  }}
  .frame::before {{
    top: -1px;
    left: -1px;
    border-top: 1px solid var(--text);
    border-left: 1px solid var(--text);
  }}
  .frame::after {{
    bottom: -1px;
    right: -1px;
    border-bottom: 1px solid var(--text);
    border-right: 1px solid var(--text);
  }}

  /* Hero Readout with static dot-matrix atmosphere */
  .hero-band {{
    position: relative;
    padding: 64px 0 48px;
    border-bottom: 1px solid var(--line);
    background-image: radial-gradient(var(--dot-grid) 1px, transparent 1px);
    background-size: 20px 20px;
  }}
  .guide-line {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding-bottom: 24px;
    margin-bottom: 36px;
    border-bottom: 1px solid var(--line);
    font-size: 13px;
    color: var(--text-dim);
  }}
  .pillar-legend {{
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    font-family: var(--display);
    font-size: 11px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
  }}
  .legend-dot {{
    display: inline-block;
    width: 7px;
    height: 7px;
    margin-right: 6px;
    vertical-align: 0;
  }}

  .hero-left {{ grid-column: span 7; }}
  .hero-right {{
    grid-column: span 5;
    border-left: 1px solid var(--line);
    padding-left: 28px;
    display: flex;
    flex-direction: column;
    justify-content: center;
  }}
  .hero-metric-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: 20px;
  }}
  .hero-num {{
    font-family: var(--mono);
    font-size: clamp(60px, 8vw, 88px);
    font-weight: 200;
    line-height: 0.94;
    letter-spacing: -0.04em;
    color: var(--text);
    font-variant-numeric: tabular-nums;
  }}
  .status-pill {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 11px;
    border: 1px solid var(--line-strong);
    background: var(--surface);
    color: var(--text);
    font-family: var(--display);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    cursor: pointer;
    margin-bottom: 8px;
    transition: border-color 150ms ease;
  }}
  .status-pill:hover {{ border-color: var(--accent); }}
  .status-dot {{
    width: 7px;
    height: 7px;
    display: inline-block;
    flex-shrink: 0;
  }}
  .hero-caption {{
    margin-top: 14px;
    font-family: var(--display);
    font-size: 12px;
    font-weight: 500;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  .hero-baselines-inline {{
    margin-top: 16px;
    font-family: var(--mono);
    font-size: 12px;
    letter-spacing: 0.06em;
    color: var(--text-dim);
    font-variant-numeric: tabular-nums;
  }}
  .hero-baselines-inline strong {{ color: var(--text); font-weight: 500; }}
  .hero-reason {{
    margin-top: 14px;
    font-size: 15px;
    color: var(--text-dim);
    max-width: 640px;
  }}
  .hero-caveat {{
    margin-top: 14px;
    padding-left: 12px;
    border-left: 1px solid var(--line-strong);
    font-size: 13px;
    color: var(--text-dim);
    max-width: 640px;
  }}

  /* Baseline Bars */
  .base-row {{
    display: grid;
    grid-template-columns: 128px 1fr 56px;
    align-items: center;
    gap: 12px;
    margin: 9px 0;
  }}
  .base-name {{
    font-family: var(--display);
    font-size: 11px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  .base-track {{
    position: relative;
    height: 6px;
    background: var(--line);
  }}
  .base-rand {{
    position: absolute;
    top: -4px;
    bottom: -4px;
    width: 1px;
    background: var(--text-dim);
    z-index: 2;
  }}
  .base-fill {{ height: 100%; }}
  .base-val {{
    font-family: var(--mono);
    font-size: 12px;
    text-align: right;
    font-variant-numeric: tabular-nums;
    color: var(--text-dim);
  }}

  /* Collapsible Methodology */
  details.cal-drawer {{
    margin-top: 32px;
    padding-top: 16px;
    border-top: 1px solid var(--line);
  }}
  details.cal-drawer summary {{
    cursor: pointer;
    font-family: var(--display);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  details.cal-drawer summary:hover {{ color: var(--accent); }}
  .cal-grid {{
    display: grid;
    grid-template-columns: repeat(12, minmax(0, 1fr));
    gap: 28px;
    margin-top: 20px;
  }}
  .cal-weights {{ grid-column: span 6; }}
  .cal-notes {{ grid-column: span 6; font-size: 14px; color: var(--text-dim); }}
  .w-row {{
    display: grid;
    grid-template-columns: 136px 1fr 120px;
    align-items: center;
    gap: 12px;
    margin: 10px 0;
  }}
  .w-track {{ height: 4px; background: var(--line); }}
  .w-fill {{ height: 100%; }}
  .w-val {{
    font-family: var(--mono);
    font-size: 12px;
    text-align: right;
    font-variant-numeric: tabular-nums;
    color: var(--text-dim);
  }}

  /* Section Headers (generous 96-112px rhythm) */
  .section {{
    margin-top: 104px;
  }}
  .sec-head {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
    padding-bottom: 14px;
    margin-bottom: 28px;
    border-bottom: 1px solid var(--line);
  }}
  .sec-title-wrap {{
    display: flex;
    align-items: baseline;
    gap: 14px;
  }}
  .sec-idx {{
    font-family: var(--mono);
    font-size: 12px;
    color: var(--accent);
    letter-spacing: 0.1em;
  }}
  .sec-head h2 {{
    margin: 0;
    font-family: var(--display);
    font-size: 24px;
    font-weight: 300;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--text);
  }}
  .sec-sub {{
    font-family: var(--display);
    font-size: 11px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}

  /* 01 / PRIORITY LEDGER Cards */
  .ledger-grid {{
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 20px;
  }}
  .ledger-card {{
    padding: 24px;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 20px;
    transition: border-color 150ms ease, background 150ms ease;
  }}
  .ledger-card:hover {{
    border-color: var(--line-strong);
    background: var(--surface-hover);
  }}
  .lc-top {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
    padding-bottom: 16px;
    border-bottom: 1px solid var(--line);
  }}
  .lc-rank {{
    font-family: var(--mono);
    font-size: 36px;
    font-weight: 200;
    line-height: 1;
    color: var(--text-dim);
    font-variant-numeric: tabular-nums;
  }}
  .lc-score-block {{ text-align: right; }}
  .lc-score {{
    font-family: var(--mono);
    font-size: 36px;
    font-weight: 300;
    line-height: 1;
    font-variant-numeric: tabular-nums;
  }}
  .lc-file {{
    margin-top: 14px;
    font-family: var(--mono);
    font-size: 15px;
    font-weight: 600;
    color: var(--text);
    word-break: break-all;
  }}
  .lc-path {{
    font-family: var(--mono);
    font-size: 12px;
    color: var(--text-path);
    margin-top: 2px;
    word-break: break-all;
  }}
  .lc-driver-line {{
    margin-top: 8px;
    font-family: var(--display);
    font-size: 11px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  .lc-action {{
    margin: 14px 0 0;
    font-size: 15px;
    line-height: 1.6;
    color: var(--text-dim);
  }}
  /* Mini 4-bar pillar breakdown on each card */
  .mini-pillars {{
    display: grid;
    gap: 7px;
    padding-top: 16px;
    border-top: 1px solid var(--line);
  }}
  .mp-row {{
    display: grid;
    grid-template-columns: 92px 1fr 44px;
    align-items: center;
    gap: 10px;
  }}
  .mp-label {{
    font-family: var(--display);
    font-size: 10.5px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  .mp-track {{ height: 3px; background: var(--line); }}
  .mp-fill {{ height: 100%; }}
  .mp-pts {{
    font-family: var(--mono);
    font-size: 11px;
    text-align: right;
    color: var(--text-dim);
    font-variant-numeric: tabular-nums;
  }}
  .lc-telemetry {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--text-dim);
    padding-top: 12px;
    border-top: 1px solid var(--line);
    font-variant-numeric: tabular-nums;
  }}
  .lc-telemetry b {{ color: var(--text); font-weight: 500; }}
  .lc-foot {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    margin-top: 12px;
  }}
  .inspect-link {{
    font-family: var(--display);
    font-size: 11px;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--accent);
  }}

  /* 02 / DIAGNOSTICS */
  .diag-head-right {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 14px;
  }}
  .diag-mode-switch {{
    display: inline-flex;
    gap: 6px;
  }}
  .diag-view {{ display: block; }}
  .diag-view.hidden {{ display: none; }}
  .diag-left {{ grid-column: span 7; padding: 24px; }}
  .diag-right {{ grid-column: span 5; padding: 24px; }}
  .city-panel {{ padding: 24px; }}
  .city-toolbar {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 14px;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--line);
  }}
  .city-ctrl-group {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }}
  .city-ctrl-label {{
    font-family: var(--display);
    font-size: 10.5px;
    font-weight: 500;
    letter-spacing: 0.15em;
    text-transform: uppercase;
    color: var(--text-dim);
    margin-right: 4px;
  }}
  .city-stage {{
    position: relative;
    width: 100%;
    height: 500px;
    background: var(--bg);
    border: 1px solid var(--line);
    cursor: grab;
    overflow: hidden;
    user-select: none;
    touch-action: none;
  }}
  .city-stage:active {{ cursor: grabbing; }}
  #cityCanvas {{
    width: 100%;
    height: 100%;
    display: block;
  }}
  .city-hud {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 8px 18px;
    margin-top: 12px;
    font-family: var(--mono);
    font-size: 11px;
    color: var(--text-dim);
  }}
  .city-hud strong {{ color: var(--text); font-weight: 500; }}
  .panel-title {{
    margin: 0 0 6px;
    font-family: var(--display);
    font-size: 13px;
    font-weight: 500;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--text);
  }}
  .panel-desc {{
    margin: 0 0 18px;
    font-size: 14px;
    color: var(--text-dim);
  }}
  svg.chart {{ width: 100%; height: 380px; display: block; }}
  .draw-line {{
    stroke-dasharray: 1000;
    stroke-dashoffset: 1000;
    animation: drawIn 650ms ease-out forwards;
  }}
  @keyframes drawIn {{
    to {{ stroke-dashoffset: 0; }}
  }}
  .bond-head {{
    display: flex;
    justify-content: space-between;
    padding: 10px 0 8px;
    margin-top: 14px;
    border-top: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
  }}
  .bond-row {{
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 10px;
    align-items: center;
    padding: 8px 0;
    border-bottom: 1px solid var(--line);
    font-family: var(--mono);
    font-size: 12px;
  }}
  .bond-row:last-child {{ border-bottom: none; }}
  .bond-files {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text); }}
  .bond-right {{ display: flex; align-items: center; gap: 10px; font-variant-numeric: tabular-nums; }}
  .bond-bar {{ width: 56px; height: 3px; background: var(--line); }}
  .bond-bar > div {{ height: 100%; background: var(--p-coup); }}
  .cross-tag {{
    font-family: var(--display);
    font-size: 10px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--warn);
    border: 1px solid var(--warn);
    padding: 0 4px;
    margin-left: 6px;
  }}

  /* 03 / MODULE INDEX TABLE */
  .toolbar {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
  }}
  .toolbar-left {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; flex: 1; }}
  input.search {{
    width: min(320px, 100%);
    background: var(--surface);
    border: 1px solid var(--line-strong);
    border-radius: 0;
    color: var(--text);
    padding: 7px 12px;
    font-family: var(--mono);
    font-size: 12.5px;
  }}
  input.search::placeholder {{ color: var(--text-dim); }}
  input.search:focus {{ outline: none; border-color: var(--accent); }}
  .filter-tabs {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .abbr-legend {{
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--text-dim);
    margin-bottom: 12px;
  }}
  .table-wrap {{
    background: var(--surface);
    border: 1px solid var(--line);
    overflow-x: auto;
    max-height: 600px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    min-width: 780px;
  }}
  thead th {{
    position: sticky;
    top: 0;
    z-index: 2;
    background: var(--bg);
    font-family: var(--display);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.15em;
    text-transform: uppercase;
    color: var(--text-dim);
    text-align: left;
    padding: 12px;
    border-bottom: 1px solid var(--line-strong);
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
  }}
  thead th:hover {{ color: var(--accent); }}
  td {{
    padding: 12px;
    border-bottom: 1px solid var(--line);
    font-size: 13px;
    color: var(--text);
  }}
  table.compact th, table.compact td {{ padding: 7px 10px; font-size: 12px; }}
  td.num, th.num {{
    text-align: right;
    font-family: var(--mono);
    font-variant-numeric: tabular-nums;
  }}
  tbody tr {{ cursor: pointer; transition: background 120ms ease; }}
  tbody tr:hover {{ background: var(--surface-hover); }}
  tbody tr:last-child td {{ border-bottom: none; }}
  .diag-filter-btn {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: transparent;
    border: 1px solid var(--line-strong);
    padding: 3px 8px;
    font-family: var(--display);
    font-size: 10.5px;
    font-weight: 500;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    cursor: pointer;
    white-space: nowrap;
    transition: border-color 150ms ease;
  }}
  .diag-filter-btn:hover {{ border-color: var(--accent); }}
  .score-cell {{ display: inline-flex; align-items: center; gap: 10px; }}
  .sbar {{ width: 52px; height: 3px; background: var(--line); }}
  .sbar > div {{ height: 100%; background: var(--text); }}
  .ess-tag {{
    display: inline-block;
    font-family: var(--display);
    font-size: 10px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    padding: 1px 5px;
    border: 1px solid var(--accent);
    color: var(--accent);
    margin-left: 8px;
  }}
  .iface-tag {{
    display: inline-block;
    font-family: var(--display);
    font-size: 10px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    padding: 1px 5px;
    border: 1px dashed var(--text-dim);
    color: var(--text-dim);
    margin-left: 8px;
  }}
  code {{ font-family: var(--mono); font-size: 12.5px; }}

  /* Inspector Drawer */
  .backdrop {{
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.68);
    opacity: 0; pointer-events: none; transition: opacity 180ms ease; z-index: 90;
  }}
  .backdrop.open {{ opacity: 1; pointer-events: auto; }}
  .drawer {{
    position: fixed; top: 0; right: 0; height: 100vh; width: min(520px, 95vw);
    background: var(--bg); border-left: 1px solid var(--line-strong);
    padding: 28px 26px; transform: translateX(100%); transition: transform 200ms ease;
    z-index: 100; overflow-y: auto;
  }}
  .drawer.open {{ transform: translateX(0); }}
  .drawer-head {{
    display: flex; justify-content: space-between; align-items: center;
    padding-bottom: 14px; margin-bottom: 18px; border-bottom: 1px solid var(--line);
  }}
  .equation-bar {{
    font-family: var(--mono); font-size: 12px; background: var(--surface);
    border: 1px solid var(--line); padding: 10px 12px; margin: 10px 0 14px;
    color: var(--text-dim); font-variant-numeric: tabular-nums;
  }}
  .d-kv {{
    display: grid; grid-template-columns: 1fr 1fr;
    border-top: 1px solid var(--line); border-left: 1px solid var(--line); margin: 18px 0;
  }}
  .d-kv > div {{
    padding: 12px; border-right: 1px solid var(--line); border-bottom: 1px solid var(--line);
    background: var(--surface);
  }}
  .d-kv .v {{
    font-family: var(--mono); font-size: 16px; font-weight: 500;
    margin-top: 4px; font-variant-numeric: tabular-nums;
  }}
  .pm-row {{ margin: 12px 0; }}
  .pm-head {{ display: flex; justify-content: space-between; font-size: 12.5px; margin-bottom: 5px; gap: 8px; }}
  .pm-track {{ height: 4px; background: var(--line); }}
  .pm-fill {{ height: 100%; }}

  /* Tooltip */
  .tooltip {{
    position: fixed; pointer-events: none; background: var(--bg);
    border: 1px solid var(--text); color: var(--text);
    padding: 10px 12px; font-family: var(--mono); font-size: 11.5px;
    line-height: 1.5; max-width: 340px; opacity: 0; transition: opacity 80ms ease; z-index: 120;
  }}

  @media (prefers-reduced-motion: reduce) {{
    *, *::before, *::after {{ transition: none !important; animation: none !important; }}
    .reveal {{ opacity: 1 !important; transform: none !important; }}
    .draw-line {{ stroke-dashoffset: 0 !important; }}
  }}
  @media (max-width: 1024px) {{
    .grid-12 {{ grid-template-columns: 1fr; gap: 20px; }}
    .hero-left, .hero-right, .diag-left, .diag-right, .cal-weights, .cal-notes {{ grid-column: auto; min-width: 0; }}
    .hero-right {{ border-left: none; border-top: 1px solid var(--line); padding-left: 0; padding-top: 24px; }}
    .ledger-grid {{ grid-template-columns: 1fr; }}
  }}
  @media (max-width: 640px) {{
    .page {{ padding: 0 14px 80px; }}
    .telemetry-inner {{ padding: 0 14px; }}
    .tele-cell {{ padding: 8px 10px 8px 0; margin-right: 10px; }}
    .section {{ margin-top: 64px; }}
    .hero-num {{ font-size: clamp(48px, 13vw, 72px); }}
    .status-pill {{ white-space: normal; text-align: left; }}
    .base-row {{ grid-template-columns: 98px 1fr 48px; gap: 8px; }}
    .w-row {{ grid-template-columns: 100px 1fr 94px; gap: 8px; }}
    .diag-left, .diag-right, .ledger-card, .city-panel {{ padding: 16px; }}
    .city-stage {{ height: 360px; }}
  }}
</style>
</head>
<body>
<header class="telemetry-bar">
  <div class="telemetry-inner">
    <div class="tele-cells" id="telemetryCells"></div>
    <div class="tele-actions">
      <button class="ghost-btn" id="themeBtn" type="button">Light mode</button>
    </div>
  </div>
</header>

<main class="page">
  <section class="hero-band reveal" id="heroSection" aria-label="Out-of-sample self-audit readout"></section>

  <section class="section reveal" aria-label="Priority ledger">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <span class="sec-idx">01 /</span>
        <h2>Priority Ledger</h2>
      </div>
      <span class="sec-sub">Top 3 calibrated modules &middot; Click any card for full breakdown</span>
    </div>
    <div class="ledger-grid" id="ledgerGrid"></div>
  </section>

  <section class="section reveal" aria-label="Structural and temporal diagnostics">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <span class="sec-idx">02 /</span>
        <h2>Structural &amp; Temporal Diagnostics</h2>
      </div>
      <div class="diag-head-right">
        <span class="sec-sub">Churn vs. peak cognitive complexity &middot; Conditional co-change topology</span>
        <div class="diag-mode-switch" role="tablist" aria-label="Diagnostics view mode">
          <button type="button" class="ghost-btn subtle active" id="mode2dBtn" role="tab" aria-selected="true">2D Diagnostics</button>
          <button type="button" class="ghost-btn subtle" id="modeCityBtn" role="tab" aria-selected="false">3D CodeCity</button>
        </div>
      </div>
    </div>
    <div id="diag2dView" class="diag-view">
      <div class="grid-12">
        <div class="frame diag-left">
          <h3 class="panel-title">Risk Quadrants</h3>
          <p class="panel-desc">Total churn lines (log scale) vs. worst function cognitive complexity. Dot radius encodes temporal co-changes.</p>
          <svg id="scatterSvg" class="chart" viewBox="0 0 640 380" role="img" aria-label="Risk quadrants scatter plot"></svg>
        </div>
        <div class="frame diag-right">
          <h3 class="panel-title">Temporal Change-Coupling</h3>
          <p class="panel-desc">Percentages denote conditional co-change probability max(P(B|A), P(A|B)) -- how often editing one file forced edits to the other.</p>
          <svg id="graphSvg" class="chart" viewBox="0 0 540 250" style="height:245px;" role="img" aria-label="Temporal coupling network graph"></svg>
          <div class="bond-head">
            <span class="label">Coupled Pair (Co-Changes)</span>
            <span class="label">Conditional Prob.</span>
          </div>
          <div id="bondList"></div>
        </div>
      </div>
    </div>
    <div id="diagCityView" class="diag-view hidden">
      <div class="frame city-panel">
        <div class="city-toolbar">
          <div class="city-ctrl-group" role="group" aria-label="Building height metric">
            <span class="city-ctrl-label">Height</span>
            <button type="button" class="ghost-btn subtle active" data-city-metric="score">Score</button>
            <button type="button" class="ghost-btn subtle" data-city-metric="maxFnCog">Complexity</button>
            <button type="button" class="ghost-btn subtle" data-city-metric="churn">Churn</button>
            <button type="button" class="ghost-btn subtle" data-city-metric="reworkRate">Rework</button>
          </div>
          <div class="city-ctrl-group" role="group" aria-label="3D view controls">
            <button type="button" class="ghost-btn subtle active" id="cityArcsBtn" aria-pressed="true">Arcs: On</button>
            <button type="button" class="ghost-btn subtle" data-city-cam="iso">Iso</button>
            <button type="button" class="ghost-btn subtle" data-city-cam="top">Top</button>
            <button type="button" class="ghost-btn subtle" data-city-cam="side">Side</button>
            <button type="button" class="ghost-btn subtle" data-city-cam="reset">Reset</button>
          </div>
        </div>
        <div class="city-stage" id="cityStage">
          <canvas id="cityCanvas" tabindex="0" aria-label="Orthographic 3D CodeCity map of modules and temporal coupling arcs. Drag to orbit, scroll to zoom, click any building to inspect."></canvas>
        </div>
        <div class="city-hud">
          <span><strong>FOOTPRINT</strong> SLOC &middot; <strong>HEIGHT</strong> <span id="cityMetricReadout">RISK SCORE</span> &middot; <strong>WIREFRAME</strong> DOMINANT PILLAR</span>
          <span><strong>ARCS</strong> <span style="color:var(--p-coup)">LOCAL</span> / <span style="color:var(--warn)">CROSS-BOUNDARY</span> &middot; DRAG ORBIT &middot; SCROLL ZOOM &middot; CLICK BUILDING</span>
        </div>
      </div>
    </div>
  </section>

  <section class="section reveal" aria-label="Complete module index">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <span class="sec-idx">03 /</span>
        <h2>Module Index</h2>
      </div>
      <span class="sec-sub">Click headers to sort &middot; Click diagnosis to filter &middot; Click row to inspect</span>
    </div>
    <div class="toolbar">
      <div class="toolbar-left">
        <input id="searchInput" class="search" type="search" placeholder="Filter by path or diagnosis..." aria-label="Filter modules" />
        <div class="filter-tabs" id="filterTabs" role="tablist" aria-label="Filter by diagnosis"></div>
      </div>
      <button class="ghost-btn subtle" id="densityBtn" type="button">Compact rows</button>
    </div>
    <div class="abbr-legend">
      SCORE: 0-100 calibrated risk &middot; REWORK: % added lines deleted &le;14d (hunk-level) &middot; WORST FN: peak function cognitive complexity &middot; CO-CHG: temporal co-change count
    </div>
    <div class="table-wrap">
      <table id="moduleTable">
        <thead>
          <tr>
            <th data-col="rank" title="Priority rank ordered by calibrated risk score">#</th>
            <th data-col="path" title="Relative source path inside the repository">Module</th>
            <th data-col="driver" title="Dominant pain driver relative to this repo (click to filter)">Diagnosis</th>
            <th class="num" data-col="score" title="0-100 risk score = weighted sum of repo-calibrated pillar percentiles">Score</th>
            <th class="num" data-col="commits" title="Non-merge commits touching this file in the analysis window">Commits</th>
            <th class="num" data-col="fixes" title="Commits matching fix/bug/revert/regression keywords (not SZZ root-cause tracing)">Fixes</th>
            <th class="num" data-col="reworkRate" title="Exact hunk-level early rework: % of added lines rewritten or deleted within 14 days">Rework</th>
            <th class="num" data-col="maxFnCog" title="Peak cognitive complexity of the single hardest function in this file">Worst Fn</th>
            <th class="num" data-col="cochanges" title="Total co-change occurrences with strongly coupled modules (P >= 40%)">Co-chg</th>
          </tr>
        </thead>
        <tbody id="tableBody"></tbody>
      </table>
    </div>
  </section>
</main>

<div class="backdrop" id="backdrop"></div>
<aside class="drawer" id="drawer" role="dialog" aria-modal="true" aria-hidden="true" aria-label="Module inspector">
  <div class="drawer-head">
    <span class="label">Telemetry // Module Inspector</span>
    <button class="ghost-btn subtle" id="drawerClose" type="button" aria-label="Close inspector">Close [ESC]</button>
  </div>
  <div id="drawerContent"></div>
</aside>
<div class="tooltip" id="tooltip" role="tooltip"></div>

<script>
const DATA = {data_json};
const REDUCED_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const PILLARS = [
  {{ key: "movement", label: "High-churn hotspot", short: "Movement", cssVar: "--p-move", icon: "&#9650;" }},
  {{ key: "complexity_peak", label: "Complex bottleneck", short: "Complexity", cssVar: "--p-comp", icon: "&#9670;" }},
  {{ key: "social_friction", label: "Coordination hotspot", short: "Coordination", cssVar: "--p-coord", icon: "&#9679;" }},
  {{ key: "blast_radius", label: "Coupling hub", short: "Coupling", cssVar: "--p-coup", icon: "&#9632;" }},
];
const PILLAR_BY_KEY = Object.fromEntries(PILLARS.map(p => [p.key, p]));

function safeGet(key) {{ try {{ return localStorage.getItem(key); }} catch {{ return null; }} }}
function safeSet(key, val) {{ try {{ localStorage.setItem(key, val); }} catch {{}} }}
function cssColor(varName) {{ return getComputedStyle(document.documentElement).getPropertyValue(varName).trim(); }}
function splitPath(fullPath) {{
  const idx = fullPath.lastIndexOf("/");
  return idx === -1 ? {{ dir: ".", name: fullPath }} : {{ dir: fullPath.slice(0, idx), name: fullPath.slice(idx + 1) }};
}}

const tt = document.getElementById("tooltip");
function showTip(ev, content) {{
  tt.innerHTML = content;
  tt.style.opacity = "1";
  tt.style.left = Math.min(ev.clientX + 14, window.innerWidth - 355) + "px";
  tt.style.top = Math.min(ev.clientY + 14, window.innerHeight - 165) + "px";
}}
function hideTip() {{ tt.style.opacity = "0"; }}

async function copyText(text, btn) {{
  const orig = btn.textContent;
  try {{ await navigator.clipboard.writeText(text); btn.textContent = "COPIED"; }}
  catch {{ btn.textContent = "FAILED"; }}
  setTimeout(() => {{ btn.textContent = orig; }}, 1400);
}}

// Top Telemetry Strip
document.getElementById("telemetryCells").innerHTML = [
  ["REPO", DATA.repo],
  ["VERSION", "v" + DATA.version],
  ["COMMITS", DATA.totalCommits.toLocaleString()],
  ["MODULES", String(DATA.files.length)],
  ["RUNTIME", DATA.elapsedMs + " ms"],
].map(([k, v]) => `<div class="tele-cell"><span class="tele-k">${{k}}</span><span class="tele-v">${{v}}</span></div>`).join("");

// Hero Readout
const c = DATA.calibration;
const b = c.baselines;
const confColorVar = c.confidence === "high" ? "--ok" : (c.confidence === "medium" ? "--warn" : "--risk");
const modeLabel = c.validationMode === "rolling-oos"
  ? `Rolling out-of-sample (fit T1->T2, tested on unseen T3: ${{c.t3Commits}} commits)`
  : (c.validationMode === "in-sample-2win" ? "In-sample 2-window fallback (history < 60 commits)" : "Insufficient history");

const legendHtml = PILLARS.map(p =>
  `<span style="color:var(${{p.cssVar}});opacity:${{c.weights[p.key] === 0 ? "0.4" : "1"}}"><span class="legend-dot" style="background:var(${{p.cssVar}})"></span>${{p.short}}${{c.weights[p.key] === 0 ? " [OFF]" : ""}}</span>`
).join("");

const baselineDefs = [
  {{ label: "Usury calibrated", val: b.usury, color: "var(--text)", strong: true }},
  {{ label: "Fixed global prior", val: b.fixedPrior, color: "var(--p-move)", strong: false }},
  {{ label: "Churn only", val: b.churnOnly, color: "var(--p-coord)", strong: false }},
  {{ label: "Static AST only", val: b.staticAst, color: "var(--p-comp)", strong: false }},
  {{ label: "LOC only", val: b.locOnly, color: "var(--text-dim)", strong: false }},
];
const maxBase = Math.max(50, ...baselineDefs.map(x => x.val));
const baselineRowsHtml = baselineDefs.map(row => `
  <div class="base-row">
    <span class="base-name" style="color:${{row.strong ? "var(--text)" : "var(--text-dim)"}}">${{row.label}}</span>
    <div class="base-track" title="Vertical tick = 20% random baseline">
      <div class="base-rand" style="left:${{((20 / maxBase) * 100).toFixed(1)}}%"></div>
      <div class="base-fill" style="width:${{((row.val / maxBase) * 100).toFixed(1)}}%;background:${{row.color}}"></div>
    </div>
    <span class="base-val" style="color:${{row.strong ? "var(--text)" : "var(--text-dim)"}}">${{row.val.toFixed(1)}}%</span>
  </div>
`).join("");

const weightsRows = PILLARS.map(p => {{
  const rho = c.rhos[p.key];
  const off = c.weights[p.key] === 0;
  return `
    <div class="w-row" style="opacity:${{off ? "0.45" : "1"}}">
      <span class="label" style="color:var(${{p.cssVar}})">${{p.icon}} ${{p.short}}</span>
      <div class="w-track"><div class="w-fill" style="width:${{c.weights[p.key]}}%;background:var(${{p.cssVar}})"></div></div>
      <span class="w-val">${{c.weights[p.key]}}% &middot; ${{off ? "OFF" : `ρ=${{rho >= 0 ? "+" : ""}}${{rho.toFixed(2)}}`}}</span>
    </div>`;
}}).join("");

document.getElementById("heroSection").innerHTML = `
  <div class="guide-line" role="note">
    <span>How to read: Scores (0-100) are weighted by this repo's history and audited out-of-sample. Click any card, dot, or row to inspect exact score math.</span>
    <div class="pillar-legend">${{legendHtml}}</div>
  </div>
  <div class="grid-12">
    <div class="hero-left">
      <div class="hero-metric-row">
        <div class="hero-num" id="heroNum">${{c.top20Capture.toFixed(1)}}%</div>
        <button type="button" class="status-pill" id="auditJumpBtn" aria-expanded="false" aria-controls="calDrawer">
          <span class="status-dot" style="background:var(${{confColorVar}})"></span>
          <span>${{c.confidence}} confidence &mdash; N=${{c.evalSampleSize}} files, rho ${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}}</span>
        </button>
      </div>
      <div class="hero-caption">Held-out future fix capture by top 20% modules &middot; ${{c.lift.toFixed(1)}}x lift vs random &middot; 95% CI ${{c.capCiLow}}%-${{c.capCiHigh}}%</div>
      <div class="hero-baselines-inline">
        STATIC AST <strong>${{b.staticAst.toFixed(1)}}%</strong> &nbsp;/&nbsp; FIXED PRIOR <strong>${{b.fixedPrior.toFixed(1)}}%</strong> &nbsp;/&nbsp; CHURN <strong>${{b.churnOnly.toFixed(1)}}%</strong> &nbsp;/&nbsp; LOC <strong>${{b.locOnly.toFixed(1)}}%</strong> &nbsp;/&nbsp; RANDOM <strong>20.0%</strong>
      </div>
      <p class="hero-reason">${{modeLabel}}. Status rationale: ${{c.confidenceReason}}.</p>
      <div class="hero-caveat">
        Label caveat: "Bug fixes" are inferred from commit-message keywords (<code>fix</code>, <code>bug</code>, <code>revert</code>, <code>regression</code>), not SZZ defect tracing. A fix touching a file signals repair proximity, not guaranteed defect origin.${{c.socialNote ? `<br/>Maintainer note: ${{c.socialNote}}` : ""}}
      </div>
    </div>
    <div class="hero-right">
      <div class="label" style="margin-bottom:12px;">Baseline Capture Comparison // Tick = 20% Random</div>
      ${{baselineRowsHtml}}
    </div>
  </div>
  <details class="cal-drawer" id="calDrawer">
    <summary>Calibration weights &amp; rolling T1 &rarr; T2 &rarr; T3 methodology</summary>
    <div class="cal-grid">
      <div class="cal-weights">
        <div class="label" style="margin-bottom:10px;">Learned 4-Pillar Weights (Fit on T1->T2, λ=${{c.shrinkageLambda}})</div>
        ${{weightsRows}}
      </div>
      <div class="cal-notes">
        <div class="label" style="margin-bottom:8px;">Rolling-Origin Out-of-Sample Protocol</div>
        Weights are fit on <strong>T1 (${{c.t1Commits}} commits) -> T2 (${{c.t2Commits}} commits)</strong> across <strong>N=${{c.sampleSize}}</strong> files, then frozen and evaluated strictly out-of-sample on unseen <strong>T3 (${{c.t3Commits}} commits, N=${{c.evalSampleSize}} files, ${{c.t2Fixes}} keyword-labeled fixes${{c.prEnriched ? " + GitHub PR friction" : ""}})</strong>.
        Historical AST snapshots at each boundary are read via <code>git cat-file --batch</code>.
        Out-of-sample Spearman rank correlation: <strong>ρ=${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}}</strong> (95% bootstrap CI: <strong>${{c.rhoCiLow >= 0 ? "+" : ""}}${{c.rhoCiLow.toFixed(2)}}..${{c.rhoCiHigh >= 0 ? "+" : ""}}${{c.rhoCiHigh.toFixed(2)}}</strong>).
      </div>
    </div>
  </details>
`;

const calDrawer = document.getElementById("calDrawer");
const auditBtn = document.getElementById("auditJumpBtn");
auditBtn.addEventListener("click", () => {{
  calDrawer.open = !calDrawer.open;
  auditBtn.setAttribute("aria-expanded", calDrawer.open ? "true" : "false");
}});
calDrawer.addEventListener("toggle", () => {{
  auditBtn.setAttribute("aria-expanded", calDrawer.open ? "true" : "false");
}});

// Subtle count-up on headline metric (skipped if prefers-reduced-motion)
if (!REDUCED_MOTION && c.top20Capture > 0) {{
  const el = document.getElementById("heroNum");
  const target = c.top20Capture;
  const dur = 480;
  const t0 = performance.now();
  function tick(now) {{
    const k = Math.min(1, (now - t0) / dur);
    const eased = 1 - Math.pow(1 - k, 3);
    el.textContent = (target * eased).toFixed(1) + "%";
    if (k < 1) requestAnimationFrame(tick);
  }}
  requestAnimationFrame(tick);
}}

// Inspector Drawer
const drawer = document.getElementById("drawer");
const backdrop = document.getElementById("backdrop");
let lastFocus = null;

function openDrawer(f) {{
  lastFocus = document.activeElement;
  const pMeta = PILLAR_BY_KEY[f.driver];
  const weightsMap = f.effWeights || c.weights;
  const activePillars = PILLARS.filter(p => (weightsMap[p.key] || 0) > 0);
  const terms = activePillars.map(p => f.contributions[p.key].toFixed(1)).join(" + ");

  const contribRows = PILLARS.map(p => {{
    const pct = Math.round(f.pillars[p.key]);
    const pts = f.contributions[p.key].toFixed(1);
    const w = weightsMap[p.key] || 0;
    const offLabel = f.role === "interface" && p.key === "complexity_peak" ? "[INTERFACE]" : "[OFF]";
    return `
      <div class="pm-row" style="opacity:${{w === 0 ? "0.4" : "1"}}">
        <div class="pm-head">
          <span class="label" style="color:var(${{p.cssVar}})">${{p.icon}} ${{p.short}} <span style="color:var(--text-dim);letter-spacing:0.04em">${{w === 0 ? offLabel : `(p${{pct}} x ${{w}}%)`}}</span></span>
          <span style="font-family:var(--mono);font-size:12px">+${{pts}} pts</span>
        </div>
        <div class="pm-track"><div class="pm-fill" style="width:${{pct}}%;background:var(${{p.cssVar}})"></div></div>
      </div>`;
  }}).join("");

  const partnersHtml = f.partners.length
    ? f.partners.map(pt => `
        <div class="bond-row">
          <span class="bond-files" title="${{pt.partner}}">${{pt.partner}}${{pt.cross ? '<span class="cross-tag">cross</span>' : ''}}</span>
          <span class="bond-right" style="color:var(--p-coup)">${{pt.conf}}% (${{pt.coChanges}}x)</span>
        </div>`).join("")
    : `<div style="font-size:13px;color:var(--text-dim)">No strong temporal coupling partners detected.</div>`;

  const scoreColor = f.score >= 85 ? "var(--risk)" : "var(--text)";

  document.getElementById("drawerContent").innerHTML = `
    <div class="label">Rank #${{String(f.rank).padStart(2, "0")}} // ${{f.lang}} // ${{f.role === "interface" ? "interface" : "src"}}${{f.role === "interface" ? '<span class="iface-tag">interface</span>' : ''}}${{f.essential ? '<span class="ess-tag">essential</span>' : ''}}</div>
    <h3 style="margin:8px 0 10px;font-family:var(--mono);font-size:15px;font-weight:500;word-break:break-all;">${{f.path}}</h3>
    <div style="display:flex;align-items:baseline;justify-content:space-between;gap:12px;padding-bottom:14px;border-bottom:1px solid var(--line);">
      <span class="label" style="color:var(${{pMeta.cssVar}})">${{pMeta.icon}} ${{f.diagnosis}}</span>
      <span style="font-family:var(--mono);font-size:24px;font-weight:300;color:${{scoreColor}}">${{f.score}} <span style="font-size:12px;color:var(--text-dim)">/ 100</span></span>
    </div>
    <div style="margin:16px 0;padding:14px;background:var(--surface);border:1px solid var(--line);border-left:2px solid var(${{pMeta.cssVar}});">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <span class="label">Recommended Action</span>
        <button type="button" class="ghost-btn subtle" id="drawerCopyBtn">Copy</button>
      </div>
      <div style="font-size:14.5px;line-height:1.55;color:var(--text);">${{f.action}}</div>
    </div>
    <div class="d-kv">
      <div><div class="label">Commits / Churn</div><div class="v">${{f.commits}} <span style="font-size:12px;color:var(--text-dim)">(${{f.churn.toLocaleString()}}L)</span></div></div>
      <div><div class="label">Fix Commits (KW)</div><div class="v">${{f.fixes}} <span style="font-size:12px;color:var(--text-dim)">(${{f.fixRatio}}%)</span></div></div>
      <div><div class="label">Hunk Rework (&le;14d)</div><div class="v">${{f.reworkRate}}%</div></div>
      <div><div class="label">${{f.role === "interface" ? "Module Role" : "Worst Function"}}</div><div class="v">${{f.role === "interface" ? "Contract" : `${{f.maxFnCog}} <span style="font-size:12px;color:var(--text-dim)">(${{f.maxFnLines}}L)</span>`}}</div>${{f.role !== "interface" && f.worstFnName ? `<div style="font-family:var(--mono);font-size:11px;color:var(--text-dim);margin-top:3px;word-break:break-all">${{f.worstFnName}}:${{f.worstFnLine}}</div>` : ""}}</div>
      <div><div class="label">Distinct Authors</div><div class="v">${{f.authors}}</div></div>
      <div><div class="label">SLOC / Nesting</div><div class="v">${{f.sloc}} <span style="font-size:12px;color:var(--text-dim)">(d${{f.maxNesting}})</span></div></div>
    </div>
    <div class="label" style="margin-top:20px;">Exact Score Contribution (No Black Box)</div>
    <div class="equation-bar">SCORE = ${{terms}} = <strong style="color:var(--text)">${{f.score}}</strong> / 100</div>
    ${{contribRows}}
    <div class="label" style="margin:22px 0 8px;">Co-Changing Partners (Conditional Prob.)</div>
    <div>${{partnersHtml}}</div>
  `;

  document.getElementById("drawerCopyBtn").addEventListener("click", (e) => {{
    const snippet = `[Usury #${{f.rank}}] ${{f.path}} (Score ${{f.score}}, ${{f.diagnosis}}): ${{f.action}}`;
    copyText(snippet, e.currentTarget);
  }});

  drawer.classList.add("open");
  backdrop.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");
  document.getElementById("drawerClose").focus();
}}
function closeDrawer() {{
  drawer.classList.remove("open");
  backdrop.classList.remove("open");
  drawer.setAttribute("aria-hidden", "true");
  if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
}}
document.getElementById("drawerClose").addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);
document.addEventListener("keydown", e => {{ if (e.key === "Escape") closeDrawer(); }});

// 01 / Priority Ledger Cards (no repeated red tags; large mono rank & score + 4-bar breakdown)
const ledger = document.getElementById("ledgerGrid");
DATA.files.slice(0, 3).forEach(f => {{
  const sp = splitPath(f.path);
  const pMeta = PILLAR_BY_KEY[f.driver];
  const scoreColor = f.score >= 85 ? "var(--risk)" : "var(--text)";

  const weightsMap = f.effWeights || c.weights;
  const pillarBarsHtml = PILLARS.map(p => {{
    const pct = Math.round(f.pillars[p.key]);
    const pts = f.contributions[p.key];
    const off = (weightsMap[p.key] || 0) === 0;
    return `
      <div class="mp-row" style="opacity:${{off ? "0.35" : "1"}}">
        <span class="mp-label">${{p.short}}</span>
        <div class="mp-track"><div class="mp-fill" style="width:${{pct}}%;background:var(${{p.cssVar}})"></div></div>
        <span class="mp-pts">${{off ? "--" : `+${{pts.toFixed(0)}}`}}</span>
      </div>`;
  }}).join("");

  const el = document.createElement("article");
  el.className = "frame ledger-card";
  el.tabIndex = 0;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `Inspect priority #${{f.rank}} ${{f.path}}, score ${{f.score}}, ${{f.diagnosis}}`);
  el.innerHTML = `
    <div>
      <div class="lc-top">
        <div class="lc-rank">${{String(f.rank).padStart(2, "0")}}</div>
        <div class="lc-score-block">
          <div class="lc-score" style="color:${{scoreColor}}">${{Math.round(f.score)}}</div>
          <div class="label" style="font-size:9.5px;margin-top:3px;">Risk Score</div>
        </div>
      </div>
      <div class="lc-file">${{sp.name}}${{f.role === "interface" ? '<span class="iface-tag">interface</span>' : ''}}${{f.essential ? '<span class="ess-tag">essential</span>' : ''}}</div>
      <div class="lc-path">${{sp.dir}}</div>
      <div class="lc-driver-line"><span style="color:var(${{pMeta.cssVar}})">${{pMeta.icon}}</span> ${{f.diagnosis}}</div>
      <p class="lc-action">${{f.action}}</p>
    </div>
    <div>
      <div class="mini-pillars" aria-label="Four-pillar score breakdown">
        ${{pillarBarsHtml}}
      </div>
      <div class="lc-telemetry" style="margin-top:14px;">
        <span><b>${{f.fixes}}</b> fixes (${{f.fixRatio}}%)</span>
        <span><b>${{f.reworkRate}}%</b> rework</span>
        <span>${{f.role === "interface" ? "<b>contract</b>" : `fn <b>${{f.maxFnCog}}</b>`}}</span>
        <span><b>${{f.cochanges}}</b> co-chg</span>
      </div>
      <div class="lc-foot">
        <span class="inspect-link">Inspect math &rarr;</span>
        <button type="button" class="ghost-btn subtle">Copy</button>
      </div>
    </div>
  `;
  const copyBtn = el.querySelector(".ghost-btn");
  copyBtn.addEventListener("click", (ev) => {{
    ev.stopPropagation();
    const snippet = `[Usury #${{f.rank}}] ${{f.path}} (Score ${{f.score}}, ${{f.diagnosis}}): ${{f.action}}`;
    copyText(snippet, copyBtn);
  }});
  el.addEventListener("click", () => openDrawer(f));
  el.addEventListener("keydown", (ev) => {{
    if (ev.key === "Enter" || ev.key === " ") {{ ev.preventDefault(); openDrawer(f); }}
  }});
  ledger.appendChild(el);
}});

// Greedy 8-slot label collision solver
function placeLabelBox(cx, cy, textLen, placed, dots, bounds) {{
  const w = textLen * 6.4 + 8;
  const h = 14;
  const candidates = [
    {{ dx: 10, dy: -8, anchor: "start" }},
    {{ dx: -10, dy: -8, anchor: "end" }},
    {{ dx: 10, dy: 14, anchor: "start" }},
    {{ dx: -10, dy: 14, anchor: "end" }},
    {{ dx: 0, dy: -13, anchor: "middle" }},
    {{ dx: 0, dy: 18, anchor: "middle" }},
    {{ dx: 14, dy: 4, anchor: "start" }},
    {{ dx: -14, dy: 4, anchor: "end" }},
  ];
  let best = null, bestCost = Infinity;

  for (const cand of candidates) {{
    const tx = cx + cand.dx, ty = cy + cand.dy;
    const x0 = cand.anchor === "start" ? tx : (cand.anchor === "end" ? tx - w : tx - w / 2);
    const x1 = x0 + w, y0 = ty - h + 3, y1 = ty + 3;

    let cost = 0;
    if (x0 < bounds.l || x1 > bounds.r || y0 < bounds.t || y1 > bounds.b) cost += 600;
    for (const box of placed) {{
      const ox = Math.max(0, Math.min(x1, box.x1) - Math.max(x0, box.x0));
      const oy = Math.max(0, Math.min(y1, box.y1) - Math.max(y0, box.y0));
      if (ox > 0 && oy > 0) cost += 250 + ox * oy;
    }}
    for (const d of dots) {{
      if (d.x >= x0 - d.r && d.x <= x1 + d.r && d.y >= y0 - d.r && d.y <= y1 + d.r) cost += 50;
    }}
    if (cost < bestCost) {{
      bestCost = cost;
      best = {{ x: tx, y: ty, anchor: cand.anchor, box: {{ x0, x1, y0, y1 }} }};
    }}
  }}
  if (best) placed.push(best.box);
  return best;
}}

// 02 / Charts
function renderCharts() {{
  const textCol = cssColor("--text");
  const dimCol = cssColor("--text-dim");
  const lineCol = cssColor("--line-strong");
  const riskCol = cssColor("--risk");
  const riskWash = cssColor("--risk-wash");
  const coupCol = cssColor("--p-coup");
  const surface = cssColor("--surface");

  // Risk Quadrants Scatter
  const svg = document.getElementById("scatterSvg");
  const W = 640, H = 380, pad = {{ l: 48, r: 20, t: 32, b: 52 }};
  const files = DATA.files;
  if (files.length) {{
    const logCh = files.map(f => Math.log10(Math.max(10, f.churn)));
    const minX = Math.floor(Math.min(...logCh));
    const maxX = Math.max(minX + 1, Math.ceil(Math.max(...logCh)));
    const maxY = Math.max(20, Math.ceil(Math.max(...files.map(f => f.maxFnCog)) / 10) * 10);
    const maxCo = Math.max(...files.map(f => f.cochanges), 1);

    const sx = ch => pad.l + ((Math.log10(Math.max(10, ch)) - minX) / (maxX - minX)) * (W - pad.l - pad.r);
    const sy = cg => H - pad.b - (cg / maxY) * (H - pad.t - pad.b);

    const sCh = files.map(f => f.churn).sort((a, b) => a - b);
    const sCg = files.map(f => f.maxFnCog).sort((a, b) => a - b);
    const medX = sx(sCh[Math.floor(sCh.length * 0.6)] || 100);
    const medY = sy(sCg[Math.floor(sCg.length * 0.6)] || 10);

    let parts = [
      `<text x="${{pad.l}}" y="15" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="9.5" letter-spacing="1.1" text-anchor="start">COMPLEX / STABLE</text>`,
      `<text x="${{W - pad.r}}" y="15" fill="${{riskCol}}" font-family="ui-monospace,monospace" font-size="10" font-weight="600" letter-spacing="1.1" text-anchor="end">HIGH CHURN + COMPLEXITY — PRIORITIZE</text>`,
      `<rect x="${{medX.toFixed(1)}}" y="${{pad.t}}" width="${{(W - pad.r - medX).toFixed(1)}}" height="${{(medY - pad.t).toFixed(1)}}" fill="${{riskWash}}"/>`,
      `<line class="draw-line" x1="${{medX.toFixed(1)}}" y1="${{pad.t}}" x2="${{medX.toFixed(1)}}" y2="${{H - pad.b}}" stroke="${{lineCol}}" stroke-width="1" stroke-dasharray="3 3"/>`,
      `<line class="draw-line" x1="${{pad.l}}" y1="${{medY.toFixed(1)}}" x2="${{W - pad.r}}" y2="${{medY.toFixed(1)}}" stroke="${{lineCol}}" stroke-width="1" stroke-dasharray="3 3"/>`,
      `<line class="draw-line" x1="${{pad.l}}" y1="${{H - pad.b}}" x2="${{W - pad.r}}" y2="${{H - pad.b}}" stroke="${{textCol}}" stroke-width="1"/>`,
      `<line class="draw-line" x1="${{pad.l}}" y1="${{pad.t}}" x2="${{pad.l}}" y2="${{H - pad.b}}" stroke="${{textCol}}" stroke-width="1"/>`,
      `<text x="${{W - pad.r}}" y="${{H - 6}}" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="9.5" letter-spacing="1" text-anchor="end">BOTTOM-RIGHT: ACTIVE / LOW COMPLEXITY</text>`,
    ];

    for (let exp = minX; exp <= maxX; exp++) {{
      const val = Math.pow(10, exp);
      const x = sx(val);
      const lbl = val >= 1000 ? `${{val / 1000}}k` : `${{val}}`;
      parts.push(`<line x1="${{x.toFixed(1)}}" y1="${{H - pad.b}}" x2="${{x.toFixed(1)}}" y2="${{H - pad.b + 4}}" stroke="${{textCol}}" stroke-width="1"/>`);
      parts.push(`<text x="${{x.toFixed(1)}}" y="${{H - pad.b + 16}}" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="middle">${{lbl}}</text>`);
    }}
    for (let i = 0; i <= 4; i++) {{
      const v = Math.round((maxY * i) / 4);
      const y = sy(v);
      parts.push(`<line x1="${{pad.l - 4}}" y1="${{y.toFixed(1)}}" x2="${{pad.l}}" y2="${{y.toFixed(1)}}" stroke="${{textCol}}" stroke-width="1"/>`);
      parts.push(`<text x="${{pad.l - 8}}" y="${{(y + 3).toFixed(1)}}" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="end">${{v}}</text>`);
    }}
    parts.push(
      `<text x="${{pad.l}}" y="${{H - 6}}" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="10" letter-spacing="1" text-anchor="start">TOTAL CHURN LINES (LOG) &rarr;</text>`,
      `<text x="13" y="${{(pad.t + H - pad.b) / 2}}" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="10" letter-spacing="1" text-anchor="middle" transform="rotate(-90 13 ${{(pad.t + H - pad.b) / 2}})">WORST FUNCTION COGNITIVE</text>`
    );

    const dotCoords = files.map(f => ({{
      rank: f.rank,
      x: sx(f.churn),
      y: sy(f.maxFnCog),
      r: 4 + 9 * Math.sqrt(f.cochanges / maxCo),
    }}));
    const dotByRank = Object.fromEntries(dotCoords.map(d => [d.rank, d]));

    [...files].reverse().forEach(f => {{
      const d = dotByRank[f.rank];
      const strokeCol = cssColor(PILLAR_BY_KEY[f.driver].cssVar);
      if (f.role === "interface") {{
        const r = Math.max(4.5, d.r * 0.85);
        const pts = `${{d.x.toFixed(1)}},${{(d.y - r).toFixed(1)}} ${{(d.x + r).toFixed(1)}},${{d.y.toFixed(1)}} ${{d.x.toFixed(1)}},${{(d.y + r).toFixed(1)}} ${{(d.x - r).toFixed(1)}},${{d.y.toFixed(1)}}`;
        parts.push(`<polygon class="sdot" tabindex="0" role="button" aria-label="#${{f.rank}} ${{f.path}} (interface), score ${{f.score}}, ${{f.diagnosis}}" data-rank="${{f.rank}}" points="${{pts}}" fill="${{surface}}" stroke="${{strokeCol}}" stroke-width="1.3" style="cursor:pointer"/>`);
      }} else {{
        parts.push(`<circle class="sdot" tabindex="0" role="button" aria-label="#${{f.rank}} ${{f.path}}, score ${{f.score}}, ${{f.diagnosis}}" data-rank="${{f.rank}}" cx="${{d.x.toFixed(1)}}" cy="${{d.y.toFixed(1)}}" r="${{d.r.toFixed(1)}}" fill="${{strokeCol}}" fill-opacity="0.22" stroke="${{strokeCol}}" stroke-width="1.2" style="cursor:pointer"/>`);
      }}
    }});

    const placedBoxes = [];
    const bounds = {{ l: pad.l + 2, r: W - pad.r - 2, t: pad.t + 2, b: H - pad.b - 2 }};
    const labelTargets = [...files.slice(0, 4)];
    const peakCog = files.reduce((a, b) => (b.maxFnCog > a.maxFnCog ? b : a), files[0]);
    if (peakCog && !labelTargets.some(f => f.rank === peakCog.rank)) labelTargets.push(peakCog);
    labelTargets.forEach(f => {{
      const d = dotByRank[f.rank];
      const lbl = splitPath(f.path).name;
      const slot = placeLabelBox(d.x, d.y, lbl.length, placedBoxes, dotCoords, bounds);
      if (slot) {{
        parts.push(`<text x="${{slot.x.toFixed(1)}}" y="${{slot.y.toFixed(1)}}" fill="${{textCol}}" stroke="${{surface}}" stroke-width="3.5" paint-order="stroke" font-family="ui-monospace,monospace" font-size="10" text-anchor="${{slot.anchor}}" style="pointer-events:none">${{lbl}}</text>`);
      }}
    }});

    svg.innerHTML = parts.join("");
    const byRank = Object.fromEntries(files.map(f => [f.rank, f]));
    svg.querySelectorAll(".sdot").forEach(el => {{
      const f = byRank[Number(el.dataset.rank)];
      el.addEventListener("mousemove", ev => showTip(ev,
        `#${{f.rank}} ${{f.path}}<br/>SCORE ${{f.score}} // ${{f.diagnosis.toUpperCase()}}<br/>` +
        `CHURN ${{f.churn.toLocaleString()}}L (${{f.commits}} commits) &middot; FIXES ${{f.fixes}} (${{f.fixRatio}}%)<br/>` +
        `WORST FN ${{f.worstFnName ? `${{f.worstFnName}}:${{f.worstFnLine}} ` : ""}}(cog ${{f.maxFnCog}}) &middot; CO-CHG ${{f.cochanges}}`
      ));
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("click", () => openDrawer(f));
      el.addEventListener("keydown", ev => {{
        if (ev.key === "Enter" || ev.key === " ") {{ ev.preventDefault(); openDrawer(f); }}
      }});
    }});
  }}

  // Coupling Graph: thin 1px edges, small crisp nodes, label EVERY node that has an edge above threshold
  const gsvg = document.getElementById("graphSvg");
  const bondList = document.getElementById("bondList");
  const visPairs = DATA.pairs.slice(0, 6);
  if (!visPairs.length) {{
    gsvg.innerHTML = `<text x="270" y="125" fill="${{dimCol}}" font-family="ui-monospace,monospace" font-size="11" letter-spacing="1" text-anchor="middle">NO STRONG TEMPORAL COUPLING BONDS DETECTED</text>`;
    return;
  }}

  const deg = {{}};
  visPairs.forEach(p => {{
    deg[p.a] = (deg[p.a] || 0) + p.coChanges;
    deg[p.b] = (deg[p.b] || 0) + p.coChanges;
  }});
  const nodes = Object.keys(deg).sort((a, b) => deg[b] - deg[a]);

  // Disambiguate colliding basenames (e.g. globset/lib.rs vs ignore/lib.rs)
  const baseCounts = {{}};
  nodes.forEach(n => {{ const b = splitPath(n).name; baseCounts[b] = (baseCounts[b] || 0) + 1; }});
  const shortOf = (fullPath) => {{
    const segs = fullPath.split("/");
    const base = segs[segs.length - 1];
    if ((baseCounts[base] || 0) <= 1 || segs.length < 2) return base;
    const parent = segs[segs.length - 2] === "src" && segs.length >= 3 ? segs[segs.length - 3] : segs[segs.length - 2];
    return `${{parent}}/${{base}}`;
  }};

  const cx = 270, cy = 125;
  const pos = {{}};
  nodes.forEach((n, i) => {{
    const ang = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    pos[n] = {{ x: cx + 170 * Math.cos(ang), y: cy + 84 * Math.sin(ang), short: shortOf(n) }};
  }});
  for (let iter = 0; iter < 40; iter++) {{
    for (let i = 0; i < nodes.length; i++) {{
      for (let j = i + 1; j < nodes.length; j++) {{
        const a = pos[nodes[i]], b = pos[nodes[j]];
        const dx = b.x - a.x, dy = b.y - a.y;
        const d = Math.hypot(dx, dy) || 1;
        if (d < 98) {{
          const push = (98 - d) * 0.14;
          const ux = dx / d, uy = dy / d;
          a.x -= ux * push; a.y -= uy * push;
          b.x += ux * push; b.y += uy * push;
        }}
      }}
    }}
    visPairs.forEach(p => {{
      const a = pos[p.a], b = pos[p.b];
      const dx = b.x - a.x, dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      if (d > 155) {{
        const pull = (d - 155) * 0.04;
        const ux = dx / d, uy = dy / d;
        a.x += ux * pull; a.y += uy * pull;
        b.x -= ux * pull; b.y -= uy * pull;
      }}
    }});
    nodes.forEach(n => {{
      pos[n].x = Math.max(76, Math.min(464, pos[n].x));
      pos[n].y = Math.max(28, Math.min(222, pos[n].y));
    }});
  }}

  const gDots = nodes.map(n => ({{ x: pos[n].x, y: pos[n].y, r: 6 }}));
  const gPlaced = [];
  const gBounds = {{ l: 6, r: 534, t: 8, b: 244 }};

  let gparts = [];
  visPairs.forEach((p, idx) => {{
    const a = pos[p.a], b = pos[p.b];
    gparts.push(`<line class="edge draw-line" data-a="${{p.a}}" data-b="${{p.b}}" data-pidx="${{idx}}" x1="${{a.x.toFixed(1)}}" y1="${{a.y.toFixed(1)}}" x2="${{b.x.toFixed(1)}}" y2="${{b.y.toFixed(1)}}" stroke="${{coupCol}}" stroke-opacity="0.58" stroke-width="1" style="cursor:pointer;transition:opacity 120ms ease"/>`);
  }});
  // Label EVERY connected node cleanly with collision-avoiding placement
  nodes.forEach(n => {{
    const p = pos[n];
    gparts.push(`<circle class="gnode" tabindex="0" role="button" aria-label="Coupled module ${{n}}" data-node="${{n}}" cx="${{p.x.toFixed(1)}}" cy="${{p.y.toFixed(1)}}" r="3.5" fill="${{surface}}" stroke="${{coupCol}}" stroke-width="1.4" style="cursor:pointer;transition:opacity 120ms ease"/>`);
    const slot = placeLabelBox(p.x, p.y, p.short.length, gPlaced, gDots, gBounds);
    const lx = slot ? slot.x : p.x + 8;
    const ly = slot ? slot.y : p.y - 6;
    const anchor = slot ? slot.anchor : "start";
    gparts.push(`<text class="glabel" data-node="${{n}}" x="${{lx.toFixed(1)}}" y="${{ly.toFixed(1)}}" fill="${{textCol}}" stroke="${{surface}}" stroke-width="3.5" paint-order="stroke" font-family="ui-monospace,monospace" font-size="10" text-anchor="${{anchor}}" style="pointer-events:none;transition:opacity 120ms ease">${{p.short}}</text>`);
  }});
  gsvg.innerHTML = gparts.join("");

  const edges = gsvg.querySelectorAll(".edge");
  const gnodes = gsvg.querySelectorAll(".gnode");
  const glabels = gsvg.querySelectorAll(".glabel");
  const fileByPath = Object.fromEntries(DATA.files.map(f => [f.path, f]));

  function focusCluster(name) {{
    const conn = new Set([name]);
    edges.forEach(e => {{
      const hit = e.dataset.a === name || e.dataset.b === name;
      e.style.opacity = hit ? "1" : "0.1";
      if (hit) {{ conn.add(e.dataset.a); conn.add(e.dataset.b); }}
    }});
    gnodes.forEach(n => {{ n.style.opacity = conn.has(n.dataset.node) ? "1" : "0.18"; }});
    glabels.forEach(l => {{ l.style.opacity = conn.has(l.dataset.node) ? "1" : "0.14"; }});
  }}
  function clearCluster() {{
    edges.forEach(e => {{ e.style.opacity = "0.58"; }});
    gnodes.forEach(n => {{ n.style.opacity = "1"; }});
    glabels.forEach(l => {{ l.style.opacity = "1"; }});
  }}

  edges.forEach(el => {{
    const p = visPairs[Number(el.dataset.pidx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `${{p.a}} <-> ${{p.b}}<br/>CO-CHANGES: ${{p.coChanges}}<br/>P(B|A) ${{p.pBA}}% &middot; P(A|B) ${{p.pAB}}%`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
  gnodes.forEach(el => {{
    const name = el.dataset.node;
    el.addEventListener("mouseenter", () => focusCluster(name));
    el.addEventListener("focus", () => focusCluster(name));
    el.addEventListener("mousemove", ev => showTip(ev, `${{name}}<br/>Click or press Enter to inspect`));
    el.addEventListener("mouseleave", () => {{ clearCluster(); hideTip(); }});
    el.addEventListener("blur", clearCluster);
    el.addEventListener("click", () => {{ if (fileByPath[name]) openDrawer(fileByPath[name]); }});
    el.addEventListener("keydown", ev => {{
      if ((ev.key === "Enter" || ev.key === " ") && fileByPath[name]) {{ ev.preventDefault(); openDrawer(fileByPath[name]); }}
    }});
  }});

  bondList.innerHTML = visPairs.map(p => {{
    const maxConf = Math.max(p.pBA, p.pAB);
    const crossTag = p.cross ? '<span class="cross-tag">cross</span>' : '';
    const ifaceTag = p.kind && p.kind !== "src-src" ? '<span class="iface-tag">iface</span>' : '';
    return `
      <div class="bond-row" title="Conditional co-change probability: P(B|A)=${{p.pBA}}%, P(A|B)=${{p.pAB}}% (${{p.kind || "src-src"}})">
        <div class="bond-files">${{shortOf(p.a)}} &harr; ${{shortOf(p.b)}} <span style="color:var(--text-dim)">(${{p.coChanges}}x)</span>${{crossTag}}${{ifaceTag}}</div>
        <div class="bond-right">
          <div class="bond-bar"><div style="width:${{maxConf}}%"></div></div>
          <span style="color:${{maxConf >= 50 ? "var(--p-coup)" : "var(--text-dim)"}};min-width:34px;text-align:right">${{maxConf.toFixed(0)}}%</span>
        </div>
      </div>`;
  }}).join("");
}}

// 02b / Orthographic 3D CodeCity + Cross-Boundary Coupling Arcs (pure offline Canvas)
const CITY_METRICS = {{
  score: {{ label: "RISK SCORE", fmt: f => `${{f.score}} / 100` }},
  maxFnCog: {{ label: "WORST FN COMPLEXITY", fmt: f => `cog ${{f.maxFnCog}}` }},
  churn: {{ label: "TOTAL CHURN (LOG)", fmt: f => `${{f.churn.toLocaleString()}}L` }},
  reworkRate: {{ label: "EARLY REWORK (<=14D)", fmt: f => `${{f.reworkRate}}%` }},
}};

function hexWithAlpha(color, alpha) {{
  const c = color.trim();
  if (c.startsWith("#")) {{
    const full = c.length === 4 ? c[1] + c[1] + c[2] + c[2] + c[3] + c[3] : c.slice(1, 7);
    const n = parseInt(full, 16);
    if (!Number.isNaN(n)) return `rgba(${{(n >> 16) & 255}},${{(n >> 8) & 255}},${{n & 255}},${{alpha}})`;
  }}
  return c;
}}

function splitTreemap(items, x, z, w, d) {{
  if (!items.length) return [];
  if (items.length === 1) return [{{ ...items[0], x, z, w, d }}];
  const total = items.reduce((s, it) => s + it.weight, 0) || 1;
  let acc = 0, cut = 1;
  for (let i = 0; i < items.length - 1; i++) {{
    acc += items[i].weight;
    cut = i + 1;
    if (acc >= total * 0.5) break;
  }}
  const left = items.slice(0, cut), right = items.slice(cut);
  const ratio = Math.max(0.08, Math.min(0.92, left.reduce((s, it) => s + it.weight, 0) / total));
  if (w >= d) {{
    const w1 = w * ratio;
    return [
      ...splitTreemap(left, x, z, w1, d),
      ...splitTreemap(right, x + w1, z, w - w1, d),
    ];
  }}
  const d1 = d * ratio;
  return [
    ...splitTreemap(left, x, z, w, d1),
    ...splitTreemap(right, x, z + d1, w, d - d1),
  ];
}}

function buildCityLayout(files) {{
  if (!files.length) return {{ districts: [], buildings: [], byPath: {{}} }};
  // Strip shared leading folders across nested files so one root file (e.g. build.rs)
  // doesn't collapse every crate/package into a single district.
  const nestedDirs = files.map(f => f.path.split("/").slice(0, -1)).filter(s => s.length > 0);
  let prefixLen = 0;
  if (nestedDirs.length > 1) {{
    while (nestedDirs.every(s => s.length > prefixLen && s[prefixLen] === nestedDirs[0][prefixLen])) {{
      prefixLen++;
    }}
  }}
  const containers = new Set(["src", "crates", "packages", "apps", "libs", "modules", "services"]);
  const groups = {{}};
  files.forEach(f => {{
    const raw = f.path.split("/").slice(0, -1);
    let key = "root";
    if (raw.length) {{
      const stripped = raw.slice(prefixLen);
      if (stripped.length >= 2 && containers.has(stripped[0])) key = stripped[1];
      else if (stripped.length >= 1) key = stripped[0];
      else key = raw[raw.length - 1];
    }}
    (groups[key] = groups[key] || []).push(f);
  }});

  const distItems = Object.entries(groups)
    .map(([name, list]) => ({{
      name,
      files: list,
      weight: list.reduce((s, f) => s + Math.max(f.sloc || 20, 20), 0),
    }}))
    .sort((a, b) => b.weight - a.weight);

  const rawDistricts = splitTreemap(distItems, -1.0, -1.0, 2.0, 2.0);
  const districts = [];
  const buildings = [];

  rawDistricts.forEach(dist => {{
    const dPad = Math.min(0.036, Math.min(dist.w, dist.d) * 0.12);
    const dx = dist.x + dPad, dz = dist.z + dPad;
    const dw = Math.max(0.04, dist.w - dPad * 2), dd = Math.max(0.04, dist.d - dPad * 2);
    districts.push({{ name: dist.name, x0: dx, z0: dz, x1: dx + dw, z1: dz + dd, count: dist.files.length }});

    const bItems = dist.files
      .map(f => ({{ file: f, weight: Math.max(f.sloc || 20, 20) }}))
      .sort((a, b) => b.weight - a.weight);
    const innerPad = Math.min(0.02, Math.min(dw, dd) * 0.08);
    const bPlots = splitTreemap(bItems, dx + innerPad, dz + innerPad, Math.max(0.02, dw - innerPad * 2), Math.max(0.02, dd - innerPad * 2));
    bPlots.forEach(bp => {{
      const aPad = Math.min(0.012, Math.min(bp.w, bp.d) * 0.16);
      const x0 = bp.x + aPad, z0 = bp.z + aPad;
      const x1 = Math.max(x0 + 0.008, bp.x + bp.w - aPad);
      const z1 = Math.max(z0 + 0.008, bp.z + bp.d - aPad);
      buildings.push({{
        file: bp.file,
        district: dist.name,
        x0, z0, x1, z1,
        cx: (x0 + x1) * 0.5,
        cz: (z0 + z1) * 0.5,
      }});
    }});
  }});

  const byPath = Object.fromEntries(buildings.map(b => [b.file.path, b]));
  return {{ districts, buildings, byPath }};
}}

function pointInPoly(px, py, pts) {{
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {{
    const xi = pts[i][0], yi = pts[i][1], xj = pts[j][0], yj = pts[j][1];
    if (((yi > py) !== (yj > py)) && (px < ((xj - xi) * (py - yi)) / ((yj - yi) || 1e-9) + xi)) {{
      inside = !inside;
    }}
  }}
  return inside;
}}

const cityLayout = buildCityLayout(DATA.files);
const cityState = {{
  active: false,
  metric: "score",
  showArcs: true,
  yaw: 0.62,
  pitch: 0.56,
  zoom: 1.0,
  hoveredPath: null,
  hitPolys: [],
  dragging: false,
  dragDist: 0,
  lastX: 0,
  lastY: 0,
}};

function buildingHeight(f, metric) {{
  const files = DATA.files;
  if (metric === "score") return 0.04 + (Math.max(0, Math.min(100, f.score)) / 100) * 0.92;
  if (metric === "churn") {{
    const maxLog = Math.max(...files.map(x => Math.log1p(x.churn)), 1);
    return 0.04 + (Math.log1p(f.churn) / maxLog) * 0.92;
  }}
  const maxVal = Math.max(...files.map(x => x[metric] || 0), 1);
  return 0.04 + ((f[metric] || 0) / maxVal) * 0.92;
}}

function renderCodeCity() {{
  const canvas = document.getElementById("cityCanvas");
  const stage = document.getElementById("cityStage");
  if (!canvas || !stage || !cityState.active) return;

  const rect = stage.getBoundingClientRect();
  const W = Math.max(300, Math.floor(rect.width));
  const H = Math.max(260, Math.floor(rect.height));
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== Math.floor(W * dpr) || canvas.height !== Math.floor(H * dpr)) {{
    canvas.width = Math.floor(W * dpr);
    canvas.height = Math.floor(H * dpr);
  }}
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const bgCol = cssColor("--bg");
  const surfCol = cssColor("--surface");
  const textCol = cssColor("--text");
  const dimCol = cssColor("--text-dim");
  const lineCol = cssColor("--line");
  const lineStrong = cssColor("--line-strong");
  const accentCol = cssColor("--accent");
  const riskCol = cssColor("--risk");
  const warnCol = cssColor("--warn");
  const coupCol = cssColor("--p-coup");
  const isDark = document.documentElement.getAttribute("data-theme") !== "light";

  ctx.fillStyle = bgCol;
  ctx.fillRect(0, 0, W, H);

  if (!cityLayout.buildings.length) {{
    ctx.fillStyle = dimCol;
    ctx.font = "12px ui-monospace, monospace";
    ctx.textAlign = "center";
    ctx.fillText("NO MODULES TO PROJECT", W / 2, H / 2);
    return;
  }}

  const cosY = Math.cos(cityState.yaw), sinY = Math.sin(cityState.yaw);
  const cosP = Math.cos(cityState.pitch), sinP = Math.sin(cityState.pitch);
  const baseScale = Math.min(W * 0.34, H * 0.44) * cityState.zoom;
  const ox = W * 0.5;
  const oy = H * 0.62;

  const proj = (x, y, z) => {{
    const x1 = x * cosY - z * sinY;
    const z1 = x * sinY + z * cosY;
    const y2 = y * cosP - z1 * sinP;
    const z2 = y * sinP + z1 * cosP;
    return [ox + x1 * baseScale, oy - y2 * baseScale, z2];
  }};

  // Ground telemetry grid
  ctx.strokeStyle = lineCol;
  ctx.lineWidth = 1;
  for (let i = -5; i <= 5; i++) {{
    const t = i / 5;
    const a = proj(t, 0, -1.04), b = proj(t, 0, 1.04);
    ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    const c = proj(-1.04, 0, t), d = proj(1.04, 0, t);
    ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.lineTo(d[0], d[1]); ctx.stroke();
  }}

  // District footprints + collision-checked labels
  const usedDistLabels = [];
  cityLayout.districts.forEach(dist => {{
    const corners = [
      proj(dist.x0, 0, dist.z0),
      proj(dist.x1, 0, dist.z0),
      proj(dist.x1, 0, dist.z1),
      proj(dist.x0, 0, dist.z1),
    ];
    ctx.beginPath();
    ctx.moveTo(corners[0][0], corners[0][1]);
    for (let i = 1; i < 4; i++) ctx.lineTo(corners[i][0], corners[i][1]);
    ctx.closePath();
    ctx.fillStyle = isDark ? "rgba(255,255,255,0.025)" : "rgba(10,13,18,0.032)";
    ctx.fill();
    ctx.strokeStyle = lineStrong;
    ctx.lineWidth = 1;
    ctx.stroke();

    const front = corners.reduce((best, p) => (p[1] > best[1] ? p : best), corners[0]);
    const txt = dist.name.toUpperCase();
    ctx.font = "500 10px ui-monospace, monospace";
    const tw = ctx.measureText(txt).width + 6;
    const x0 = front[0] - tw / 2, x1 = front[0] + tw / 2, y0 = front[1] + 2, y1 = front[1] + 14;
    const collides = usedDistLabels.some(b => x0 < b.x1 && x1 > b.x0 && y0 < b.y1 && y1 > b.y0);
    if (!collides) {{
      usedDistLabels.push({{ x0, x1, y0, y1 }});
      ctx.fillStyle = dimCol;
      ctx.textAlign = "center";
      ctx.fillText(txt, front[0], front[1] + 12);
    }}
  }});

  // Exact orthographic painter's sort along camera horizontal view vector (sinY, cosY)
  const ordered = cityLayout.buildings
    .map(b => ({{ b, h: buildingHeight(b.file, cityState.metric), depth: b.cx * sinY + b.cz * cosY }}))
    .sort((a, b) => a.depth - b.depth);

  const showPosX = sinY >= 0;
  const showPosZ = cosY >= 0;
  const hitPolys = [];
  const roofPos = {{}};

  ordered.forEach(({{ b, h }}) => {{
    const f = b.file;
    const isIface = f.role === "interface";
    const effH = isIface && cityState.metric === "maxFnCog" ? 0.03 : h;
    const isHover = cityState.hoveredPath === f.path;
    const isHigh = f.score >= 85;
    const pillarCol = cssColor(PILLAR_BY_KEY[f.driver].cssVar);
    const edgeCol = isHover ? accentCol : (isHigh ? riskCol : (isIface ? accentCol : pillarCol));

    const p000 = proj(b.x0, 0, b.z0), p100 = proj(b.x1, 0, b.z0);
    const p101 = proj(b.x1, 0, b.z1), p001 = proj(b.x0, 0, b.z1);
    const p010 = proj(b.x0, effH, b.z0), p110 = proj(b.x1, effH, b.z0);
    const p111 = proj(b.x1, effH, b.z1), p011 = proj(b.x0, effH, b.z1);

    const faceX = showPosX ? [p100, p101, p111, p110] : [p001, p000, p010, p011];
    const faceZ = showPosZ ? [p001, p101, p111, p011] : [p100, p000, p010, p110];
    const faceTop = [p010, p110, p111, p011];

    const drawFace = (pts, fillStyle, strokeStyle, lw, dashed = false) => {{
      ctx.save();
      if (dashed) ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.closePath();
      ctx.fillStyle = fillStyle;
      ctx.fill();
      ctx.strokeStyle = strokeStyle;
      ctx.lineWidth = lw;
      ctx.stroke();
      ctx.restore();
    }};

    const lw = isHover ? 1.6 : (isHigh ? 1.15 : 0.85);
    const sideStroke = hexWithAlpha(edgeCol, isHover ? 1 : (isHigh ? 0.85 : 0.58));
    // Opaque body prevents wireframe spaghetti; dashed edges visually separate interface contracts from src towers
    drawFace(faceX, surfCol, sideStroke, lw, isIface);
    drawFace(faceX, hexWithAlpha(edgeCol, isHover ? 0.24 : (isDark ? 0.08 : 0.11)), sideStroke, lw, isIface);
    drawFace(faceZ, surfCol, sideStroke, lw, isIface);
    drawFace(faceZ, hexWithAlpha(edgeCol, isHover ? 0.16 : (isDark ? 0.04 : 0.06)), sideStroke, lw, isIface);
    drawFace(faceTop, surfCol, hexWithAlpha(edgeCol, isHover ? 1 : 0.92), lw, isIface);
    drawFace(faceTop, hexWithAlpha(edgeCol, isHover ? 0.45 : (isHigh ? 0.28 : 0.16)), hexWithAlpha(edgeCol, isHover ? 1 : 0.92), lw, isIface);

    roofPos[f.path] = {{ x: b.cx, y: effH, z: b.cz, screen: proj(b.cx, effH, b.cz) }};
    hitPolys.push({{ file: f, faces: [faceTop, faceX, faceZ] }});
  }});

  // Reverse so hit testing resolves frontmost building first
  cityState.hitPolys = hitPolys.reverse();

  // Elevated 3D parabolic coupling arcs
  if (cityState.showArcs && DATA.pairs.length) {{
    const arcs = DATA.pairs.slice(0, 12);
    arcs.forEach(p => {{
      const ra = roofPos[p.a], rb = roofPos[p.b];
      if (!ra || !rb) return;
      const connected = cityState.hoveredPath && (p.a === cityState.hoveredPath || p.b === cityState.hoveredPath);
      const dimmed = cityState.hoveredPath && !connected;
      const apex = Math.max(ra.y, rb.y) + (p.cross ? 0.36 : 0.18);
      const col = p.cross ? warnCol : coupCol;

      ctx.save();
      ctx.strokeStyle = hexWithAlpha(col, dimmed ? 0.1 : (connected ? 1 : (p.cross ? 0.88 : 0.55)));
      ctx.lineWidth = connected ? 1.8 : (p.cross ? 1.3 : 1.0);
      if (p.cross) ctx.setLineDash([4, 3]);
      ctx.beginPath();
      const steps = 18;
      let midPt = null;
      for (let i = 0; i <= steps; i++) {{
        const t = i / steps;
        const x = ra.x + (rb.x - ra.x) * t;
        const z = ra.z + (rb.z - ra.z) * t;
        const baseH = ra.y + (rb.y - ra.y) * t;
        const lift = 4 * t * (1 - t) * (apex - (ra.y + rb.y) * 0.5);
        const pt = proj(x, baseH + Math.max(0.05, lift), z);
        if (i === 0) ctx.moveTo(pt[0], pt[1]);
        else ctx.lineTo(pt[0], pt[1]);
        if (i === steps / 2) midPt = pt;
      }}
      ctx.stroke();
      ctx.setLineDash([]);
      if (midPt && p.cross && !dimmed) {{
        ctx.fillStyle = warnCol;
        ctx.fillRect(midPt[0] - 2, midPt[1] - 2, 4, 4);
      }}
      ctx.restore();
    }});
  }}

  // Collision-checked skyline callouts for top 3 priority modules + hovered module
  const callouts = [...DATA.files.slice(0, 3)];
  if (cityState.hoveredPath && !callouts.some(f => f.path === cityState.hoveredPath)) {{
    const hf = DATA.files.find(f => f.path === cityState.hoveredPath);
    if (hf) callouts.push(hf);
  }}
  const usedLabels = [];
  ctx.font = "500 10.5px ui-monospace, monospace";
  callouts.forEach(f => {{
    const rp = roofPos[f.path];
    if (!rp) return;
    const isHover = cityState.hoveredPath === f.path;
    const txt = `${{String(f.rank).padStart(2, "0")}} ${{splitPath(f.path).name}}`;
    const tw = ctx.measureText(txt).width + 10;
    const th = 16;
    let lx = Math.max(8, Math.min(W - tw - 8, rp.screen[0] - tw / 2));
    let ly = Math.max(8, rp.screen[1] - 24);
    for (const box of usedLabels) {{
      if (lx < box.x1 && lx + tw > box.x0 && ly < box.y1 && ly + th > box.y0) {{
        ly = Math.max(6, box.y0 - th - 4);
      }}
    }}
    usedLabels.push({{ x0: lx, x1: lx + tw, y0: ly, y1: ly + th }});

    ctx.strokeStyle = isHover ? accentCol : lineStrong;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(rp.screen[0], rp.screen[1]);
    ctx.lineTo(lx + tw / 2, ly + th);
    ctx.stroke();

    ctx.fillStyle = bgCol;
    ctx.fillRect(lx, ly, tw, th);
    ctx.strokeStyle = isHover ? accentCol : (f.score >= 85 ? riskCol : lineStrong);
    ctx.strokeRect(lx, ly, tw, th);
    ctx.fillStyle = textCol;
    ctx.textAlign = "left";
    ctx.fillText(txt, lx + 5, ly + 11.5);
  }});
}}

// CodeCity mode switch + camera & metric controls
const mode2dBtn = document.getElementById("mode2dBtn");
const modeCityBtn = document.getElementById("modeCityBtn");
const diag2dView = document.getElementById("diag2dView");
const diagCityView = document.getElementById("diagCityView");

function setDiagMode(mode) {{
  const isCity = mode === "3d";
  cityState.active = isCity;
  diag2dView.classList.toggle("hidden", isCity);
  diagCityView.classList.toggle("hidden", !isCity);
  mode2dBtn.classList.toggle("active", !isCity);
  modeCityBtn.classList.toggle("active", isCity);
  mode2dBtn.setAttribute("aria-selected", !isCity ? "true" : "false");
  modeCityBtn.setAttribute("aria-selected", isCity ? "true" : "false");
  if (isCity) requestAnimationFrame(renderCodeCity);
}}
mode2dBtn.addEventListener("click", () => setDiagMode("2d"));
modeCityBtn.addEventListener("click", () => setDiagMode("3d"));

document.querySelectorAll("[data-city-metric]").forEach(btn => {{
  btn.addEventListener("click", () => {{
    cityState.metric = btn.dataset.cityMetric;
    document.querySelectorAll("[data-city-metric]").forEach(b => b.classList.toggle("active", b === btn));
    document.getElementById("cityMetricReadout").textContent = CITY_METRICS[cityState.metric].label;
    renderCodeCity();
  }});
}});

const cityArcsBtn = document.getElementById("cityArcsBtn");
cityArcsBtn.addEventListener("click", () => {{
  cityState.showArcs = !cityState.showArcs;
  cityArcsBtn.textContent = cityState.showArcs ? "Arcs: On" : "Arcs: Off";
  cityArcsBtn.classList.toggle("active", cityState.showArcs);
  cityArcsBtn.setAttribute("aria-pressed", cityState.showArcs ? "true" : "false");
  renderCodeCity();
}});

document.querySelectorAll("[data-city-cam]").forEach(btn => {{
  btn.addEventListener("click", () => {{
    const preset = btn.dataset.cityCam;
    if (preset === "iso" || preset === "reset") {{ cityState.yaw = 0.62; cityState.pitch = 0.56; cityState.zoom = 1.0; }}
    else if (preset === "top") {{ cityState.yaw = 0.0; cityState.pitch = 1.48; cityState.zoom = 1.05; }}
    else if (preset === "side") {{ cityState.yaw = 0.78; cityState.pitch = 0.16; cityState.zoom = 1.0; }}
    renderCodeCity();
  }});
}});

const cityCanvas = document.getElementById("cityCanvas");
function hitTestCity(ev) {{
  const rect = cityCanvas.getBoundingClientRect();
  const px = ev.clientX - rect.left, py = ev.clientY - rect.top;
  for (const item of cityState.hitPolys) {{
    if (item.faces.some(face => pointInPoly(px, py, face))) return item.file;
  }}
  return null;
}}

cityCanvas.addEventListener("pointerdown", ev => {{
  cityState.dragging = true;
  cityState.dragDist = 0;
  cityState.lastX = ev.clientX;
  cityState.lastY = ev.clientY;
  cityCanvas.setPointerCapture(ev.pointerId);
}});
cityCanvas.addEventListener("pointermove", ev => {{
  if (cityState.dragging) {{
    const dx = ev.clientX - cityState.lastX;
    const dy = ev.clientY - cityState.lastY;
    cityState.lastX = ev.clientX;
    cityState.lastY = ev.clientY;
    cityState.dragDist += Math.hypot(dx, dy);
    cityState.yaw += dx * 0.008;
    cityState.pitch = Math.max(0.14, Math.min(1.48, cityState.pitch + dy * 0.007));
    hideTip();
    renderCodeCity();
    return;
  }}
  const hit = hitTestCity(ev);
  const nextPath = hit ? hit.path : null;
  if (nextPath !== cityState.hoveredPath) {{
    cityState.hoveredPath = nextPath;
    renderCodeCity();
  }}
  if (hit) {{
    const mDef = CITY_METRICS[cityState.metric];
    showTip(ev,
      `#${{hit.rank}} ${{hit.path}}<br/>SCORE ${{hit.score}} // ${{hit.diagnosis.toUpperCase()}}<br/>` +
      `HEIGHT (${{mDef.label}}): ${{mDef.fmt(hit)}}<br/>` +
      `SLOC ${{hit.sloc}} &middot; FIXES ${{hit.fixes}} (${{hit.fixRatio}}%) &middot; CO-CHG ${{hit.cochanges}}`
    );
  }} else {{
    hideTip();
  }}
}});
cityCanvas.addEventListener("pointerup", ev => {{
  if (cityState.dragging && cityState.dragDist < 5) {{
    const hit = hitTestCity(ev);
    if (hit) openDrawer(hit);
  }}
  cityState.dragging = false;
}});
cityCanvas.addEventListener("pointerleave", () => {{
  cityState.dragging = false;
  if (cityState.hoveredPath) {{
    cityState.hoveredPath = null;
    renderCodeCity();
  }}
  hideTip();
}});
cityCanvas.addEventListener("wheel", ev => {{
  ev.preventDefault();
  const factor = ev.deltaY < 0 ? 1.09 : 0.92;
  cityState.zoom = Math.max(0.55, Math.min(2.4, cityState.zoom * factor));
  renderCodeCity();
}}, {{ passive: false }});
cityCanvas.addEventListener("keydown", ev => {{
  if (ev.key === "ArrowLeft") {{ cityState.yaw -= 0.12; renderCodeCity(); ev.preventDefault(); }}
  else if (ev.key === "ArrowRight") {{ cityState.yaw += 0.12; renderCodeCity(); ev.preventDefault(); }}
  else if (ev.key === "ArrowUp") {{ cityState.pitch = Math.min(1.48, cityState.pitch + 0.08); renderCodeCity(); ev.preventDefault(); }}
  else if (ev.key === "ArrowDown") {{ cityState.pitch = Math.max(0.14, cityState.pitch - 0.08); renderCodeCity(); ev.preventDefault(); }}
}});
window.addEventListener("resize", () => {{ if (cityState.active) renderCodeCity(); }});
if (new URLSearchParams(window.location.search).get("view") === "3d") setDiagMode("3d");

// Theme & Density toggles (dark default, light optional)
const themeBtn = document.getElementById("themeBtn");
function applyTheme(mode) {{
  document.documentElement.setAttribute("data-theme", mode);
  themeBtn.textContent = mode === "dark" ? "Light mode" : "Dark mode";
  safeSet("usury_theme_v2", mode);
}}
const savedTheme = safeGet("usury_theme_v2");
if (savedTheme === "dark" || savedTheme === "light") applyTheme(savedTheme);
themeBtn.addEventListener("click", () => {{
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "dark" ? "light" : "dark");
  renderCharts();
  if (cityState.active) renderCodeCity();
}});

const densityBtn = document.getElementById("densityBtn");
const modTable = document.getElementById("moduleTable");
function applyDensity(compact) {{
  modTable.classList.toggle("compact", compact);
  densityBtn.textContent = compact ? "Comfortable rows" : "Compact rows";
  safeSet("usury_compact", compact ? "1" : "0");
}}
if (safeGet("usury_compact") === "1") applyDensity(true);
densityBtn.addEventListener("click", () => applyDensity(!modTable.classList.contains("compact")));

// 03 / Module Table + Filters
let activeDriver = "all", activeRole = "all", sortCol = "score", sortAsc = false;
const ifaceCount = DATA.files.filter(f => f.role === "interface").length;
const srcCount = DATA.files.length - ifaceCount;
const tabDefs = [
  {{ id: "all", label: "All (" + DATA.files.length + ")" }},
  ...PILLARS.map(p => ({{
    id: p.key,
    label: p.short + " (" + DATA.files.filter(f => f.driver === p.key).length + ")",
  }})),
];
const tabsEl = document.getElementById("filterTabs");

function setActiveDriver(id) {{
  activeDriver = id;
  tabsEl.querySelectorAll(".ghost-btn[data-id]").forEach(btn => {{
    const on = btn.dataset.id === id;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  }});
  renderTable();
}}

function setActiveRole(role) {{
  activeRole = role;
  tabsEl.querySelectorAll(".ghost-btn[data-role]").forEach(btn => {{
    const on = btn.dataset.role === role;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
  }});
  renderTable();
}}

tabDefs.forEach(def => {{
  const b = document.createElement("button");
  b.type = "button";
  b.role = "tab";
  b.dataset.id = def.id;
  b.className = "ghost-btn subtle" + (def.id === "all" ? " active" : "");
  b.setAttribute("aria-selected", def.id === "all" ? "true" : "false");
  b.textContent = def.label;
  b.addEventListener("click", () => setActiveDriver(def.id));
  tabsEl.appendChild(b);
}});

if (ifaceCount > 0) {{
  [
    {{ role: "src", label: `Src (${{srcCount}})` }},
    {{ role: "interface", label: `Interfaces (${{ifaceCount}})` }},
  ].forEach(def => {{
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.role = def.role;
    b.className = "ghost-btn subtle";
    b.setAttribute("aria-pressed", "false");
    b.textContent = def.label;
    b.addEventListener("click", () => setActiveRole(activeRole === def.role ? "all" : def.role));
    tabsEl.appendChild(b);
  }});
}}

function renderTable() {{
  const q = document.getElementById("searchInput").value.trim().toLowerCase();
  const rows = DATA.files
    .filter(f => activeDriver === "all" || f.driver === activeDriver)
    .filter(f => activeRole === "all" || f.role === activeRole)
    .filter(f => !q || f.path.toLowerCase().includes(q) || f.diagnosis.toLowerCase().includes(q) || (f.role || "").includes(q))
    .slice()
    .sort((a, b) => {{
      const va = a[sortCol], vb = b[sortCol];
      if (typeof va === "string") return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
      return sortAsc ? va - vb : vb - va;
    }});

  const tbody = document.getElementById("tableBody");
  tbody.innerHTML = rows.map(f => {{
    const pMeta = PILLAR_BY_KEY[f.driver];
    const numColor = f.score >= 85 ? "var(--risk)" : "var(--text)";
    return `
      <tr tabindex="0" data-rank="${{f.rank}}" aria-label="Row #${{f.rank}} ${{f.path}}, ${{f.diagnosis}}, score ${{f.score}}">
        <td style="font-family:var(--mono);color:var(--text-dim)">${{String(f.rank).padStart(2, "0")}}</td>
        <td><code>${{f.path}}</code>${{f.role === "interface" ? '<span class="iface-tag">interface</span>' : ''}}${{f.essential ? '<span class="ess-tag">essential</span>' : ''}}</td>
        <td>
          <button type="button" class="diag-filter-btn" data-filter="${{f.driver}}" style="color:var(${{pMeta.cssVar}})" title="Filter table by ${{f.diagnosis}}">
            ${{pMeta.icon}} ${{f.diagnosis}}
          </button>
        </td>
        <td class="num">
          <span class="score-cell">
            <span class="sbar"><div style="width:${{f.score}}%;background:${{f.score >= 85 ? "var(--risk)" : "var(--text)"}}"></div></span>
            <span style="color:${{numColor}};min-width:32px;">${{f.score}}</span>
          </span>
        </td>
        <td class="num">${{f.commits}}</td>
        <td class="num">${{f.fixes}} <span style="color:var(--text-dim)">(${{f.fixRatio}}%)</span></td>
        <td class="num">${{f.reworkRate}}%</td>
        <td class="num">${{f.role === "interface" ? '<span style="color:var(--text-dim)">contract</span>' : f.maxFnCog}}</td>
        <td class="num">${{f.cochanges}}</td>
      </tr>`;
  }}).join("");

  const byRank = Object.fromEntries(DATA.files.map(f => [f.rank, f]));
  tbody.querySelectorAll("tr").forEach(tr => {{
    const f = byRank[Number(tr.dataset.rank)];
    tr.addEventListener("click", () => openDrawer(f));
    tr.addEventListener("keydown", ev => {{
      if (ev.key === "Enter" || ev.key === " ") {{ ev.preventDefault(); openDrawer(f); }}
    }});
  }});
  tbody.querySelectorAll(".diag-filter-btn").forEach(btn => {{
    btn.addEventListener("click", ev => {{
      ev.stopPropagation();
      const target = btn.dataset.filter;
      setActiveDriver(activeDriver === target ? "all" : target);
    }});
  }});
}}

document.getElementById("searchInput").addEventListener("input", renderTable);
document.querySelectorAll("th[data-col]").forEach(th => {{
  th.addEventListener("click", () => {{
    const col = th.dataset.col;
    if (sortCol === col) sortAsc = !sortAsc; else {{ sortCol = col; sortAsc = col === "path" || col === "rank"; }}
    renderTable();
  }});
}});

// Subtle section reveal observer (no-op when reduced motion)
const sections = document.querySelectorAll(".reveal");
if (REDUCED_MOTION || !("IntersectionObserver" in window)) {{
  sections.forEach(s => s.classList.add("visible"));
}} else {{
  const io = new IntersectionObserver(entries => {{
    entries.forEach(e => {{
      if (e.isIntersecting) {{ e.target.classList.add("visible"); io.unobserve(e.target); }}
    }});
  }}, {{ threshold: 0.05 }});
  sections.forEach(s => io.observe(s));
}}

renderCharts();
renderTable();
</script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")
    return output_path
