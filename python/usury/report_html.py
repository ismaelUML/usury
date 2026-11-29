from __future__ import annotations

import html
import json
from pathlib import Path

from usury import __version__
from usury._core import PyCouplingPair
from usury.calibration import PILLAR_NAMES, CalibrationReport, ScoredHotspot
from usury.config import UsuryConfig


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
                    f"Refactor {fn_ref} ({details[0]}), but lock behavior with tests first — "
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
                    f"Split {fn_ref} ({details[0]}) into smaller pure helpers — "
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
                    f"Narrow the {scope}interface shared with {partner_path} — "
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
                f"Split responsibilities so parallel PRs stop colliding — touched by {f.authors} "
                f"authors with {f.fix_commits} fixes and {f.early_rework_rate*100:.0f}% 14d rework."
            ),
        )

    return (
        "High-churn hotspot",
        (
            f"Add characterization tests around {fn_ref} before refactoring — "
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
    Genera un reporte HTML autocontenido (cero CDNs, 100% offline) con auditoria
    out-of-sample transparente (baselines + lift + IC 95% bootstrap), cards con
    mini-barra de 4 pilares, y graficos con colocacion de etiquetas sin colisiones.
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

    files_payload = []
    for rank, item in enumerate(hotspots, start=1):
        f = item.snapshot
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
            p: round(cal.weights[p] * item.pillar_percentiles[p] * 100, 1)
            for p in PILLAR_NAMES
        }
        files_payload.append(
            {
                "rank": rank,
                "path": f.path,
                "lang": f.language,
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
            }
            for p in coupling_pairs[:25]
        ],
    }

    data_json = _safe_json_for_script(payload)
    safe_title = html.escape(repo_name)

    html_doc = f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Usury — {safe_title}</title>
<style>
  :root {{
    --bg: #f7f5f0;
    --surface: #ffffff;
    --surface-alt: #f0ede6;
    --surface-hover: #ebe7de;
    --rule: #d8d2c5;
    --rule-strong: #1c1a17;
    --ink: #161411;
    --ink-2: #3d3932;
    --muted: #666055;
    --bar-ink: #3a352e;
    --oxblood: #b42318;
    --oxblood-tint: rgba(180, 35, 24, 0.045);
    --petrol: #16597a;
    --ochre: #9a5508;
    --pine: #166534;
    --focus: #16597a;
    --serif: Georgia, "Iowan Old Style", "Palatino Linotype", "Times New Roman", serif;
    --sans: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    --mono: "Cascadia Mono", "SFMono-Regular", Consolas, ui-monospace, monospace;
  }}
  [data-theme="dark"] {{
    --bg: #141311;
    --surface: #1b1917;
    --surface-alt: #24211e;
    --surface-hover: #2c2824;
    --rule: #35302a;
    --rule-strong: #e8e3d9;
    --ink: #efebe3;
    --ink-2: #c5beb1;
    --muted: #989083;
    --bar-ink: #c9c2b5;
    --oxblood: #f06a5b;
    --oxblood-tint: rgba(240, 106, 91, 0.07);
    --petrol: #64b5dc;
    --ochre: #e5a94c;
    --pine: #5ec492;
    --focus: #64b5dc;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font-family: var(--sans);
    font-size: 14px;
    line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }}
  :focus-visible {{ outline: 2px solid var(--focus); outline-offset: 2px; }}
  .page {{ max-width: 1320px; margin: 0 auto; padding: 36px 28px 104px; }}

  /* Masthead */
  .masthead {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end;
    gap: 16px; padding-bottom: 16px; border-bottom: 2px solid var(--rule-strong); margin-bottom: 18px;
  }}
  .kicker {{
    font-family: var(--mono); font-size: 11px; letter-spacing: 0.11em;
    text-transform: uppercase; color: var(--muted);
  }}
  .masthead h1 {{
    margin: 4px 0 0; font-family: var(--serif); font-weight: 400;
    font-size: 32px; line-height: 1.1; letter-spacing: -0.02em;
  }}
  .masthead-right {{ display: flex; flex-direction: column; align-items: flex-end; gap: 8px; }}
  .meta-line {{ font-family: var(--mono); font-size: 12px; color: var(--muted); }}
  .ctrl-btn {{
    background: transparent; border: 1px solid var(--rule); color: var(--ink-2);
    font-family: var(--mono); font-size: 11px; padding: 5px 10px; border-radius: 3px;
    cursor: pointer; letter-spacing: 0.04em; text-transform: uppercase;
  }}
  .ctrl-btn:hover {{ border-color: var(--ink); color: var(--ink); background: var(--surface-alt); }}

  /* Guide Strip */
  .guide-strip {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 12px; font-size: 12.5px; color: var(--ink-2); padding: 9px 14px;
    background: var(--surface-alt); border: 1px solid var(--rule); margin-bottom: 20px;
  }}
  .legend-inline {{ display: flex; flex-wrap: wrap; gap: 14px; font-family: var(--mono); font-size: 11px; }}

  /* Executive Self-Audit Box */
  .exec-box {{
    background: var(--surface); border: 1px solid var(--rule); padding: 22px 24px;
  }}
  .exec-grid {{
    display: grid; grid-template-columns: 1.25fr 1fr; gap: 28px; align-items: start;
  }}
  .hero-row {{ display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; }}
  /* Neutral ink for self-audit headline; reserve red strictly for risk */
  .hero-stat {{
    font-family: var(--serif); font-size: 38px; line-height: 1;
    color: var(--ink); letter-spacing: -0.02em; white-space: nowrap;
  }}
  .hero-lift {{
    font-family: var(--mono); font-size: 13px; font-weight: 700; color: var(--ink-2);
    padding: 3px 8px; background: var(--surface-alt); border: 1px solid var(--rule); border-radius: 2px;
  }}
  .conf-pill {{
    display: inline-flex; align-items: center; gap: 6px;
    font-family: var(--mono); font-size: 11px; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.06em; padding: 3px 9px; border: 1px solid currentColor;
    border-radius: 2px; background: transparent; cursor: pointer;
  }}
  .conf-high {{ color: var(--pine); }}
  .conf-medium {{ color: var(--ochre); }}
  .conf-low {{ color: var(--oxblood); }}
  .exec-primary {{ margin: 10px 0 4px; font-size: 15px; font-weight: 600; color: var(--ink); }}
  .exec-sub {{ margin: 0; font-size: 12.5px; color: var(--muted); }}
  .caveat-line {{
    margin-top: 10px; font-size: 11.5px; color: var(--muted);
    border-left: 2px solid var(--rule); padding-left: 10px;
  }}

  /* Inline Baseline Comparison Bars */
  .base-col {{ border-left: 1px solid var(--rule); padding-left: 24px; }}
  .base-row {{
    display: grid; grid-template-columns: 122px 1fr 56px; align-items: center;
    gap: 10px; margin: 6px 0; font-size: 12px;
  }}
  .base-track {{
    position: relative; height: 9px; background: var(--surface-alt);
  }}
  .base-rand-mark {{
    position: absolute; top: -2px; bottom: -2px; width: 1px;
    background: var(--muted); z-index: 2;
  }}
  .base-fill {{ height: 100%; }}
  .base-val {{ font-family: var(--mono); font-size: 11.5px; text-align: right; color: var(--ink-2); }}

  details.cal-drawer {{ margin-top: 16px; border-top: 1px solid var(--rule); padding-top: 12px; }}
  details.cal-drawer summary {{
    cursor: pointer; font-family: var(--mono); font-size: 11px;
    text-transform: uppercase; letter-spacing: 0.06em; color: var(--ink-2); font-weight: 600;
  }}
  .cal-body {{
    display: grid; grid-template-columns: 1.15fr 1fr; gap: 28px; margin-top: 14px; align-items: start;
  }}
  .w-row {{
    display: grid; grid-template-columns: 132px 1fr 122px; align-items: center;
    gap: 10px; margin: 7px 0; font-size: 12.5px;
  }}
  .w-track {{ height: 7px; background: var(--surface-alt); overflow: hidden; }}
  .w-fill {{ height: 100%; }}
  .w-val {{ font-family: var(--mono); font-size: 11.5px; text-align: right; color: var(--ink-2); white-space: nowrap; }}
  .cal-notes {{ font-size: 12.5px; color: var(--ink-2); line-height: 1.6; }}

  /* Section Header */
  .sec-bar {{
    display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap;
    gap: 10px; margin: 56px 0 20px; padding-bottom: 8px; border-bottom: 1px solid var(--rule);
  }}
  .sec-bar h2 {{ margin: 0; font-family: var(--serif); font-weight: 400; font-size: 22px; }}
  .sec-num {{ font-family: var(--mono); font-size: 11px; color: var(--oxblood); margin-right: 8px; letter-spacing: 0.08em; }}
  .sec-note {{ font-size: 12.5px; color: var(--muted); }}

  /* 01. Priority Ledger */
  .ledger-3 {{
    display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
    background: var(--surface); border: 1px solid var(--rule);
  }}
  .ledger-item {{
    padding: 18px 20px 16px; cursor: pointer; display: flex; flex-direction: column;
    justify-content: space-between; gap: 12px; transition: background .12s;
  }}
  .ledger-item + .ledger-item {{ border-left: 1px solid var(--rule); }}
  .ledger-item:hover {{ background: var(--surface-hover); }}
  .li-meta {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
  .diag-tag {{
    display: inline-flex; align-items: center; gap: 5px; font-family: var(--mono);
    font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 2px; border: 1px solid currentColor;
  }}
  .rank-muted {{ font-family: var(--mono); font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }}
  .li-file {{ font-family: var(--mono); font-size: 13.5px; font-weight: 700; margin-top: 9px; word-break: break-all; }}
  .li-dir {{ font-family: var(--mono); font-size: 11px; color: var(--muted); }}
  .li-action-lead {{ margin-top: 9px; font-size: 13.5px; line-height: 1.48; color: var(--ink); }}

  /* Mini 4-pillar composition bar on each card (shows WHY it scored high) */
  .mini-stack-wrap {{ margin-top: 10px; }}
  .mini-stack {{
    display: flex; height: 6px; width: 100%; background: var(--surface-alt);
    overflow: hidden; gap: 1px;
  }}
  .mini-stack-labels {{
    display: flex; justify-content: space-between; font-family: var(--mono);
    font-size: 10px; color: var(--muted); margin-top: 4px; flex-wrap: wrap; gap: 4px;
  }}

  .li-statline {{
    font-family: var(--mono); font-size: 11px; color: var(--muted);
    padding-top: 10px; border-top: 1px solid var(--rule);
    display: flex; flex-wrap: wrap; gap: 4px 10px;
  }}
  .li-statline b {{ color: var(--ink-2); font-weight: 600; }}
  .li-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: 10px; }}
  .link-subtle {{ font-family: var(--mono); font-size: 11px; color: var(--petrol); text-decoration: underline; text-underline-offset: 3px; }}
  .copy-btn {{
    background: transparent; border: 1px solid var(--rule); color: var(--muted);
    font-family: var(--mono); font-size: 10.5px; padding: 3px 8px; border-radius: 2px; cursor: pointer;
  }}
  .copy-btn:hover {{ border-color: var(--ink); color: var(--ink); background: var(--surface); }}

  /* 02. Diagnostics */
  .diag-grid {{ display: grid; grid-template-columns: 1.2fr 1fr; gap: 24px; }}
  .panel {{ background: var(--surface); border: 1px solid var(--rule); padding: 22px 24px; }}
  .panel h3 {{ margin: 0 0 4px; font-size: 15.5px; font-weight: 700; }}
  .panel .p-sub {{ margin: 0 0 14px; font-size: 12.5px; color: var(--muted); }}
  svg.chart {{ width: 100%; height: 375px; display: block; }}
  .bond-head {{
    display: flex; justify-content: space-between; font-family: var(--mono); font-size: 10.5px;
    text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted);
    margin-top: 12px; padding: 6px 0; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule);
  }}
  .bond-list {{ margin-top: 0; }}
  .bond-row {{
    display: grid; grid-template-columns: 1fr auto; gap: 10px; align-items: center;
    padding: 7px 0; border-bottom: 1px solid var(--rule); font-size: 12px;
  }}
  .bond-row:last-child {{ border-bottom: none; }}
  .bond-files {{ font-family: var(--mono); font-size: 11.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .bond-right {{ display: flex; align-items: center; gap: 8px; font-family: var(--mono); font-size: 11.5px; }}
  .bond-bar {{ width: 62px; height: 6px; background: var(--surface-alt); }}
  .bond-bar > div {{ height: 100%; background: var(--pine); }}

  /* 03. Module Index Table */
  .toolbar {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 10px; }}
  .toolbar-left {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; flex: 1; }}
  input.search {{
    width: min(320px, 100%); background: var(--surface); border: 1px solid var(--rule);
    color: var(--ink); padding: 7px 11px; font-family: var(--mono); font-size: 12.5px; border-radius: 3px;
  }}
  input.search:focus {{ outline: none; border-color: var(--ink); }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 4px; }}
  .tab {{
    background: transparent; border: 1px solid var(--rule); color: var(--ink-2);
    padding: 6px 10px; font-family: var(--mono); font-size: 11px; cursor: pointer; border-radius: 2px;
  }}
  .tab:hover {{ border-color: var(--ink); color: var(--ink); }}
  .tab.active {{ background: var(--ink); border-color: var(--ink); color: var(--surface); }}
  .abbr-legend {{ font-family: var(--mono); font-size: 11px; color: var(--muted); margin-bottom: 10px; }}
  .table-wrap {{ background: var(--surface); border: 1px solid var(--rule); overflow: auto; max-height: 580px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--rule); }}
  table.compact th, table.compact td {{ padding: 6px 10px; font-size: 12.5px; }}
  thead th {{
    position: sticky; top: 0; z-index: 2; font-family: var(--mono); font-size: 11px;
    text-transform: uppercase; letter-spacing: 0.05em; color: var(--ink-2);
    background: var(--surface-alt); cursor: pointer; user-select: none; white-space: nowrap;
    border-bottom: 2px solid var(--rule);
  }}
  thead th:hover {{ color: var(--ink); }}
  td.num, th.num {{ text-align: right; font-family: var(--mono); font-variant-numeric: tabular-nums; }}
  tbody tr {{ cursor: pointer; }}
  tbody tr:hover {{ background: var(--surface-hover); }}
  tbody tr:last-child td {{ border-bottom: none; }}
  .diag-btn {{
    display: inline-flex; align-items: center; gap: 5px; background: transparent;
    border: 1px solid currentColor; padding: 2px 7px; border-radius: 2px;
    font-family: var(--mono); font-size: 11px; font-weight: 600; cursor: pointer; white-space: nowrap;
  }}
  .diag-btn:hover {{ background: var(--surface-alt); }}
  .score-inline {{ display: inline-flex; align-items: center; gap: 8px; }}
  .sbar {{ width: 52px; height: 6px; background: var(--surface-alt); border: 1px solid var(--rule); }}
  .sbar > div {{ height: 100%; background: var(--bar-ink); }}
  .tag-ess {{
    display: inline-block; font-family: var(--mono); font-size: 10px; text-transform: uppercase;
    letter-spacing: 0.06em; padding: 1px 5px; border: 1px solid var(--petrol); color: var(--petrol);
    border-radius: 2px; margin-left: 6px;
  }}
  code {{ font-family: var(--mono); font-size: 12px; }}

  /* Inspector Drawer */
  .backdrop {{
    position: fixed; inset: 0; background: rgba(15, 14, 12, 0.45);
    opacity: 0; pointer-events: none; transition: opacity .18s; z-index: 90;
  }}
  .backdrop.open {{ opacity: 1; pointer-events: auto; }}
  .drawer {{
    position: fixed; top: 0; right: 0; height: 100vh; width: min(500px, 94vw);
    background: var(--surface); border-left: 2px solid var(--rule-strong);
    padding: 26px 24px; transform: translateX(100%); transition: transform .2s ease;
    z-index: 100; overflow-y: auto;
  }}
  .drawer.open {{ transform: translateX(0); }}
  .drawer-close {{
    float: right; background: transparent; border: 1px solid var(--rule);
    color: var(--ink); width: 32px; height: 32px; cursor: pointer; font-family: var(--mono); font-size: 16px;
  }}
  .equation-bar {{
    font-family: var(--mono); font-size: 11.5px; background: var(--surface-alt);
    border: 1px solid var(--rule); padding: 8px 10px; margin: 8px 0 12px; color: var(--ink-2);
  }}
  .d-kv {{
    display: grid; grid-template-columns: 1fr 1fr; border-top: 1px solid var(--rule);
    border-left: 1px solid var(--rule); margin: 16px 0;
  }}
  .d-kv > div {{ padding: 10px 12px; border-right: 1px solid var(--rule); border-bottom: 1px solid var(--rule); }}
  .d-kv .k {{ font-family: var(--mono); font-size: 10px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; }}
  .d-kv .v {{ font-family: var(--mono); font-size: 15px; font-weight: 700; margin-top: 2px; }}
  .pm-row {{ margin: 11px 0; }}
  .pm-head {{ display: flex; justify-content: space-between; font-size: 12.5px; margin-bottom: 4px; gap: 8px; }}
  .pm-track {{ height: 7px; background: var(--surface-alt); }}
  .pm-fill {{ height: 100%; }}

  .tooltip {{
    position: fixed; pointer-events: none; background: var(--surface);
    border: 1px solid var(--rule-strong); color: var(--ink);
    padding: 9px 11px; font-size: 12px; max-width: 340px;
    opacity: 0; transition: opacity .08s; z-index: 120;
  }}

  @media (prefers-reduced-motion: reduce) {{
    *, *::before, *::after {{ transition: none !important; animation: none !important; }}
  }}
  @media (max-width: 1020px) {{
    .exec-grid, .cal-body, .ledger-3, .diag-grid {{ grid-template-columns: 1fr; }}
    .base-col {{ border-left: none; border-top: 1px solid var(--rule); padding-left: 0; padding-top: 16px; }}
    .ledger-item + .ledger-item {{ border-left: none; border-top: 1px solid var(--rule); }}
  }}
</style>
</head>
<body>
<main class="page">
  <header class="masthead">
    <div>
      <div class="kicker">Usury Technical Debt Audit</div>
      <h1>{safe_title}</h1>
    </div>
    <div class="masthead-right">
      <div class="meta-line" id="headerMeta"></div>
      <button class="ctrl-btn" id="themeBtn" type="button">Dark mode</button>
    </div>
  </header>

  <div class="guide-strip" role="note" aria-label="How to read this report">
    <span><strong>How to read:</strong> Scores (0–100) are weighted by this repo's history and audited out-of-sample against naive baselines. Click any card, dot, or row to inspect exact math.</span>
    <div class="legend-inline" id="globalLegend"></div>
  </div>

  <section class="exec-box" id="execBox" aria-label="Executive out-of-sample self-audit"></section>

  <div class="sec-bar">
    <h2><span class="sec-num">01</span>Priority Ledger — Start Here</h2>
    <span class="sec-note">Top 3 modules with tailored actions and 4-pillar score composition</span>
  </div>
  <section class="ledger-3" id="ledgerGrid" aria-label="Top priority hotspots"></section>

  <div class="sec-bar">
    <h2><span class="sec-num">02</span>Structural &amp; Temporal Diagnostics</h2>
    <span class="sec-note">Where churn intersects complexity, and which modules move together</span>
  </div>
  <section class="diag-grid">
    <div class="panel">
      <h3>Risk Quadrants</h3>
      <p class="p-sub">Churn (log lines) vs. peak function cognitive complexity. Dot radius = co-change count.</p>
      <svg id="scatterSvg" class="chart" viewBox="0 0 640 375" role="img" aria-label="Risk quadrants scatter plot"></svg>
    </div>
    <div class="panel">
      <h3>Temporal Change-Coupling</h3>
      <p class="p-sub">Files that repeatedly change in the same commits. Percentages show conditional co-change probability max(P(B|A), P(A|B)).</p>
      <svg id="graphSvg" class="chart" viewBox="0 0 540 250" style="height:245px;" role="img" aria-label="Temporal coupling network graph"></svg>
      <div class="bond-head"><span>Coupled pair (co-changes)</span><span>Conditional prob.</span></div>
      <div class="bond-list" id="bondList"></div>
    </div>
  </section>

  <div class="sec-bar">
    <h2><span class="sec-num">03</span>Complete Module Index</h2>
    <span class="sec-note">Click any diagnosis badge to filter &bull; Click any row for exact 4-pillar score breakdown</span>
  </div>
  <div class="toolbar">
    <div class="toolbar-left">
      <input id="searchInput" class="search" type="search" placeholder="Filter by path or diagnosis..." aria-label="Filter modules" />
      <div class="tabs" id="filterTabs" role="tablist" aria-label="Filter by diagnosis"></div>
    </div>
    <button class="ctrl-btn" id="densityBtn" type="button">Compact rows</button>
  </div>
  <div class="abbr-legend">
    Columns: <strong>Score</strong> (0–100 calibrated risk) &middot; <strong>Rework</strong> (% added lines deleted &le;14d) &middot; <strong>Worst Fn</strong> (peak function cognitive complexity) &middot; <strong>Co-chg</strong> (temporal co-change count)
  </div>
  <div class="table-wrap">
    <table id="moduleTable">
      <thead>
        <tr>
          <th data-col="rank" title="Priority rank ordered by calibrated risk score">#</th>
          <th data-col="path" title="Relative source path inside the repository">Module</th>
          <th data-col="driver" title="Dominant pain driver relative to this repo (click any badge to filter)">Diagnosis</th>
          <th class="num" data-col="score" title="0-100 risk score = weighted sum of repo-calibrated pillar percentiles">Score</th>
          <th class="num" data-col="commits" title="Non-merge commits touching this file in the analysis window">Commits</th>
          <th class="num" data-col="fixes" title="Commits mentioning fix/bug/revert/regression keywords (not SZZ root-cause tracing)">Fixes</th>
          <th class="num" data-col="reworkRate" title="Exact hunk-level early rework: % of added lines rewritten or deleted within 14 days">Rework</th>
          <th class="num" data-col="maxFnCog" title="Peak cognitive complexity of the single hardest function in this file">Worst Fn</th>
          <th class="num" data-col="cochanges" title="Total co-change occurrences with strongly coupled modules (P >= 40%)">Co-chg</th>
        </tr>
      </thead>
      <tbody id="tableBody"></tbody>
    </table>
  </div>
</main>

<div class="backdrop" id="backdrop"></div>
<aside class="drawer" id="drawer" role="dialog" aria-modal="true" aria-hidden="true" aria-label="Module inspector">
  <button class="drawer-close" id="drawerClose" type="button" aria-label="Close inspector">&times;</button>
  <div id="drawerContent"></div>
</aside>
<div class="tooltip" id="tooltip" role="tooltip"></div>

<script>
const DATA = {data_json};
const PILLARS = [
  {{ key: "movement", label: "High-churn hotspot", short: "Movement", cssVar: "--petrol", icon: "&#9650;" }},
  {{ key: "complexity_peak", label: "Complex bottleneck", short: "Complexity", cssVar: "--oxblood", icon: "&#9670;" }},
  {{ key: "social_friction", label: "Coordination hotspot", short: "Coordination", cssVar: "--ochre", icon: "&#9679;" }},
  {{ key: "blast_radius", label: "Coupling hub", short: "Coupling", cssVar: "--pine", icon: "&#10070;" }},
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
  try {{ await navigator.clipboard.writeText(text); btn.textContent = "Copied"; }}
  catch {{ btn.textContent = "Copy failed"; }}
  setTimeout(() => {{ btn.textContent = orig; }}, 1400);
}}

// Header & Legend
const c = DATA.calibration;
document.getElementById("headerMeta").textContent =
  `v${{DATA.version}} / ${{DATA.totalCommits.toLocaleString()}} commits / ${{DATA.files.length}} modules / ${{DATA.elapsedMs}} ms`;

document.getElementById("globalLegend").innerHTML = PILLARS.map(p =>
  `<span style="color:var(${{p.cssVar}});font-weight:600;opacity:${{c.weights[p.key] === 0 ? "0.4" : "1"}}">${{p.icon}} ${{p.short}}${{c.weights[p.key] === 0 ? " (off)" : ""}}</span>`
).join("");

// Executive Self-Audit Box with Baselines + Lift + Bootstrap CI + Honest Caveats
const b = c.baselines;
const modeLabel = c.validationMode === "rolling-oos"
  ? `Rolling out-of-sample (fit T1&rarr;T2, tested on unseen T3: ${{c.t3Commits}} commits)`
  : (c.validationMode === "in-sample-2win" ? "In-sample 2-window fallback (history < 60 commits)" : "Insufficient history");

const baselineDefs = [
  {{ label: "Usury calibrated", val: b.usury, color: "var(--ink)", bold: true }},
  {{ label: "Fixed global prior", val: b.fixedPrior, color: "var(--petrol)", bold: false }},
  {{ label: "Churn only", val: b.churnOnly, color: "var(--ochre)", bold: false }},
  {{ label: "Static AST only", val: b.staticAst, color: "var(--oxblood)", bold: false }},
  {{ label: "LOC only", val: b.locOnly, color: "var(--muted)", bold: false }},
];
const maxBase = Math.max(50, ...baselineDefs.map(x => x.val));
const baselineRowsHtml = baselineDefs.map(row => `
  <div class="base-row">
    <span style="font-weight:${{row.bold ? "700" : "400"}};color:${{row.bold ? "var(--ink)" : "var(--ink-2)"}}">${{row.label}}</span>
    <div class="base-track" title="Dashed mark = 20% random baseline">
      <div class="base-rand-mark" style="left:${{((20 / maxBase) * 100).toFixed(1)}}%"></div>
      <div class="base-fill" style="width:${{((row.val / maxBase) * 100).toFixed(1)}}%;background:${{row.color}}"></div>
    </div>
    <span class="base-val" style="font-weight:${{row.bold ? "700" : "400"}}">${{row.val.toFixed(1)}}%</span>
  </div>
`).join("");

const weightsRows = PILLARS.map(p => {{
  const rho = c.rhos[p.key];
  const off = c.weights[p.key] === 0;
  return `
    <div class="w-row" style="opacity:${{off ? "0.48" : "1"}}">
      <span style="color:var(${{p.cssVar}});font-weight:600">${{p.icon}} ${{p.short}}</span>
      <div class="w-track"><div class="w-fill" style="width:${{c.weights[p.key]}}%;background:var(${{p.cssVar}})"></div></div>
      <span class="w-val"><b>${{c.weights[p.key]}}%</b> <span style="color:var(--muted);margin-left:4px">${{off ? "disabled" : `ρ=${{rho >= 0 ? "+" : ""}}${{rho.toFixed(2)}}`}}</span></span>
    </div>`;
}}).join("");

document.getElementById("execBox").innerHTML = `
  <div class="exec-grid">
    <div>
      <div class="hero-row">
        <div class="hero-stat">${{c.top20Capture}}%</div>
        <span class="hero-lift">${{c.lift.toFixed(1)}}x vs 20% random</span>
        <button type="button" class="conf-pill conf-${{c.confidence}}" id="auditJumpBtn" aria-expanded="false" aria-controls="calDrawer">
          Self-Audit: ${{c.confidence}} confidence &#9662;
        </button>
      </div>
      <p class="exec-primary">of held-out future bug fixes captured by Usury's top 20% modules (95% CI: ${{c.capCiLow}}%–${{c.capCiHigh}}%).</p>
      <p class="exec-sub">${{modeLabel}} &middot; Why ${{c.confidence}}: ${{c.confidenceReason}}.</p>
      <div class="caveat-line">
        <strong>Label caveat:</strong> "Bug fixes" are inferred from commit-message keywords (<code>fix</code>, <code>bug</code>, <code>revert</code>, <code>regression</code>), not SZZ defect tracing. A fix touching a file signals repair proximity, not guaranteed defect origin.${{c.socialNote ? ` <br/><strong>Maintainer note:</strong> ${{c.socialNote}}` : ""}}
      </div>
    </div>
    <div class="base-col">
      <div class="kicker" style="margin-bottom:8px;">Top-20% Future Fix Capture vs. Baselines (Mark = 20% Random)</div>
      ${{baselineRowsHtml}}
    </div>
  </div>
  <details class="cal-drawer" id="calDrawer">
    <summary>Calibration weights &amp; rolling T1 &rarr; T2 &rarr; T3 methodology</summary>
    <div class="cal-body">
      <div>
        <div class="kicker" style="margin-bottom:8px;">Learned 4-Pillar Weights (Fit on T1 &rarr; T2, λ=${{c.shrinkageLambda}})</div>
        ${{weightsRows}}
      </div>
      <div class="cal-notes">
        <div class="kicker" style="margin-bottom:6px;">Rolling-Origin Out-of-Sample Protocol</div>
        Weights are fit on <b>T1 (${{c.t1Commits}} commits) &rarr; T2 (${{c.t2Commits}} commits)</b> across <b>N=${{c.sampleSize}}</b> files, then frozen and evaluated strictly out-of-sample on unseen <b>T3 (${{c.t3Commits}} commits, N=${{c.evalSampleSize}} files, ${{c.t2Fixes}} keyword-labeled fixes${{c.prEnriched ? " + GitHub PR friction" : ""}})</b>.
        Historical ASTs at each boundary are extracted via <code>git cat-file --batch</code>.
        Out-of-sample rank correlation: <b>ρ=${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}}</b> (95% bootstrap CI: <b>${{c.rhoCiLow >= 0 ? "+" : ""}}${{c.rhoCiLow.toFixed(2)}}..${{c.rhoCiHigh >= 0 ? "+" : ""}}${{c.rhoCiHigh.toFixed(2)}}</b>).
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

// Inspector Drawer
const drawer = document.getElementById("drawer");
const backdrop = document.getElementById("backdrop");
let lastFocus = null;

function openDrawer(f) {{
  lastFocus = document.activeElement;
  const pMeta = PILLAR_BY_KEY[f.driver];
  const activePillars = PILLARS.filter(p => c.weights[p.key] > 0);
  const terms = activePillars.map(p => `${{f.contributions[p.key].toFixed(1)}}`).join(" + ");

  const contribRows = PILLARS.map(p => {{
    const pct = Math.round(f.pillars[p.key]);
    const pts = f.contributions[p.key].toFixed(1);
    const w = c.weights[p.key];
    return `
      <div class="pm-row" style="opacity:${{w === 0 ? "0.45" : "1"}}">
        <div class="pm-head">
          <span><span style="color:var(${{p.cssVar}});font-weight:700">${{p.icon}} ${{p.short}}</span> <span style="color:var(--muted);font-family:var(--mono);font-size:11px">${{w === 0 ? "(disabled)" : `(p${{pct}} &times; ${{w}}%)`}}</span></span>
          <b style="font-family:var(--mono)">+${{pts}} pts</b>
        </div>
        <div class="pm-track"><div class="pm-fill" style="width:${{pct}}%;background:var(${{p.cssVar}})"></div></div>
      </div>`;
  }}).join("");

  const partnersHtml = f.partners.length
    ? f.partners.map(pt => `
        <div class="bond-row">
          <span class="bond-files" title="${{pt.partner}}">${{pt.partner}}${{pt.cross ? ' <span style="color:var(--ochre);font-size:10px">[cross]</span>' : ''}}</span>
          <span class="bond-right" style="color:var(--pine)"><b>${{pt.conf}}%</b> (${{pt.coChanges}}x)</span>
        </div>`).join("")
    : `<div style="font-size:12.5px;color:var(--muted)">No strong temporal coupling partners detected.</div>`;

  document.getElementById("drawerContent").innerHTML = `
    <div class="kicker">Rank #${{f.rank}} / ${{f.lang}} ${{f.essential ? '<span class="tag-ess">essential</span>' : ''}}</div>
    <h3 style="margin:6px 0 8px;font-family:var(--mono);font-size:14.5px;word-break:break-all;">${{f.path}}</h3>
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px;">
      <span class="diag-tag" style="color:var(${{pMeta.cssVar}})">${{pMeta.icon}} ${{f.diagnosis}}</span>
      <span class="rank-muted">Score <b style="color:var(--ink)">${{f.score}}</b> / 100</span>
    </div>
    <div style="background:var(--surface-alt);border-left:3px solid var(${{pMeta.cssVar}});padding:12px 14px;font-size:13px;color:var(--ink);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
        <span class="kicker" style="color:var(--ink)">Recommended Action</span>
        <button type="button" class="copy-btn" id="drawerCopyBtn">Copy action</button>
      </div>
      ${{f.action}}
    </div>
    <div class="d-kv">
      <div><div class="k">Commits / Churn</div><div class="v">${{f.commits}} <span style="font-size:11.5px;color:var(--muted)">(${{f.churn.toLocaleString()}}L)</span></div></div>
      <div><div class="k">Fix Commits (kw)</div><div class="v">${{f.fixes}} <span style="font-size:11.5px;color:var(--muted)">(${{f.fixRatio}}%)</span></div></div>
      <div><div class="k">Hunk Rework (&le;14d)</div><div class="v">${{f.reworkRate}}%</div></div>
      <div><div class="k">Worst Function</div><div class="v">${{f.maxFnCog}} <span style="font-size:11.5px;color:var(--muted)">(${{f.maxFnLines}}L)</span></div>${{f.worstFnName ? `<div style="font-family:var(--mono);font-size:10.5px;color:var(--muted);margin-top:2px;word-break:break-all">${{f.worstFnName}}:${{f.worstFnLine}}</div>` : ""}}</div>
      <div><div class="k">Distinct Authors</div><div class="v">${{f.authors}}</div></div>
      <div><div class="k">SLOC / Nesting</div><div class="v">${{f.sloc}} <span style="font-size:11.5px;color:var(--muted)">(d${{f.maxNesting}})</span></div></div>
    </div>
    <div class="kicker" style="margin:18px 0 4px;">Exact Score Contribution (No Black Box)</div>
    <div class="equation-bar">Score = ${{terms}} = <b>${{f.score}}</b> / 100</div>
    ${{contribRows}}
    <div class="kicker" style="margin:20px 0 6px;">Co-Changing Partners (Conditional Prob.)</div>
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

// 01. Priority Ledger — differentiated with mini 4-pillar contribution bar
const ledger = document.getElementById("ledgerGrid");
DATA.files.slice(0, 3).forEach(f => {{
  const sp = splitPath(f.path);
  const pMeta = PILLAR_BY_KEY[f.driver];
  const totalPts = Math.max(1, f.score);
  const stackSegs = PILLARS.filter(p => f.contributions[p.key] > 0).map(p => {{
    const pctW = (f.contributions[p.key] / totalPts) * 100;
    return `<div style="width:${{pctW.toFixed(1)}}%;background:var(${{p.cssVar}})" title="${{p.short}}: +${{f.contributions[p.key]}} pts"></div>`;
  }}).join("");
  const topContribs = PILLARS
    .filter(p => f.contributions[p.key] > 0)
    .sort((a, b) => f.contributions[b.key] - f.contributions[a.key])
    .slice(0, 3)
    .map(p => `<span style="color:var(${{p.cssVar}})">${{p.short}} +${{Math.round(f.contributions[p.key])}}</span>`)
    .join("");

  const el = document.createElement("article");
  el.className = "ledger-item";
  el.tabIndex = 0;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `Inspect priority #${{f.rank}} ${{f.path}}, score ${{f.score}}, ${{f.diagnosis}}`);
  el.innerHTML = `
    <div>
      <div class="li-meta">
        <span class="diag-tag" style="color:var(${{pMeta.cssVar}})">${{pMeta.icon}} ${{f.diagnosis}}</span>
        <span class="rank-muted">#${{f.rank}} &middot; score ${{Math.round(f.score)}}</span>
      </div>
      <div class="li-file">${{sp.name}}${{f.essential ? '<span class="tag-ess">essential</span>' : ''}}</div>
      <div class="li-dir">${{sp.dir}}</div>
      <div class="li-action-lead">${{f.action}}</div>
      <div class="mini-stack-wrap" title="Score breakdown by pillar">
        <div class="mini-stack">${{stackSegs}}</div>
        <div class="mini-stack-labels">${{topContribs}}</div>
      </div>
    </div>
    <div>
      <div class="li-statline">
        <span><b>${{f.fixes}}</b> fixes (${{f.fixRatio}}%)</span>
        <span><b>${{f.reworkRate}}%</b> rework</span>
        <span>fn <b>${{f.maxFnCog}}</b></span>
        <span><b>${{f.cochanges}}</b> co-chg</span>
      </div>
      <div class="li-foot">
        <span class="link-subtle">Inspect math &rarr;</span>
        <button type="button" class="copy-btn">Copy</button>
      </div>
    </div>
  `;
  const copyBtn = el.querySelector(".copy-btn");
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

// Greedy 8-slot label placement to prevent overlapping dots or other labels
function placeLabelBox(cx, cy, textLen, placed, dots, bounds) {{
  const w = textLen * 6.2 + 8;
  const h = 14;
  const candidates = [
    {{ dx: 10, dy: -8, anchor: "start" }},
    {{ dx: -10, dy: -8, anchor: "end" }},
    {{ dx: 10, dy: 14, anchor: "start" }},
    {{ dx: -10, dy: 14, anchor: "end" }},
    {{ dx: 0, dy: -14, anchor: "middle" }},
    {{ dx: 0, dy: 18, anchor: "middle" }},
    {{ dx: 14, dy: 4, anchor: "start" }},
    {{ dx: -14, dy: 4, anchor: "end" }},
  ];
  let best = null;
  let bestCost = Infinity;

  for (const cand of candidates) {{
    const tx = cx + cand.dx;
    const ty = cy + cand.dy;
    const x0 = cand.anchor === "start" ? tx : (cand.anchor === "end" ? tx - w : tx - w / 2);
    const x1 = x0 + w;
    const y0 = ty - h + 3;
    const y1 = ty + 3;

    let cost = 0;
    if (x0 < bounds.l || x1 > bounds.r || y0 < bounds.t || y1 > bounds.b) cost += 500;
    for (const box of placed) {{
      const ox = Math.max(0, Math.min(x1, box.x1) - Math.max(x0, box.x0));
      const oy = Math.max(0, Math.min(y1, box.y1) - Math.max(y0, box.y0));
      if (ox > 0 && oy > 0) cost += 200 + ox * oy;
    }}
    for (const d of dots) {{
      if (d.x >= x0 - d.r && d.x <= x1 + d.r && d.y >= y0 - d.r && d.y <= y1 + d.r) {{
        cost += 45;
      }}
    }}
    if (cost < bestCost) {{
      bestCost = cost;
      best = {{ x: tx, y: ty, anchor: cand.anchor, box: {{ x0, x1, y0, y1 }} }};
    }}
  }}
  if (best) placed.push(best.box);
  return best;
}}

// 02. Charts
function renderCharts() {{
  const ink = cssColor("--ink");
  const muted = cssColor("--muted");
  const rule = cssColor("--rule");
  const oxblood = cssColor("--oxblood");
  const oxTint = cssColor("--oxblood-tint");
  const pine = cssColor("--pine");
  const petrol = cssColor("--petrol");
  const surface = cssColor("--surface");

  // Risk Quadrants Scatter (quadrant titles live in dedicated outer header/footer margins -> zero collisions)
  const svg = document.getElementById("scatterSvg");
  const W = 640, H = 375, pad = {{ l: 48, r: 20, t: 30, b: 50 }};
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
      // Dedicated margin headers outside the data plotting area
      `<text x="${{pad.l}}" y="15" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="9.5" text-anchor="start">COMPLEX / STABLE</text>`,
      `<text x="${{W - pad.r}}" y="15" fill="${{oxblood}}" font-family="ui-monospace,monospace" font-size="10" font-weight="700" text-anchor="end">HIGH CHURN + COMPLEXITY — PRIORITIZE</text>`,
      `<rect x="${{medX.toFixed(1)}}" y="${{pad.t}}" width="${{(W - pad.r - medX).toFixed(1)}}" height="${{(medY - pad.t).toFixed(1)}}" fill="${{oxTint}}"/>`,
      `<line x1="${{medX.toFixed(1)}}" y1="${{pad.t}}" x2="${{medX.toFixed(1)}}" y2="${{H - pad.b}}" stroke="${{rule}}" stroke-dasharray="3 3"/>`,
      `<line x1="${{pad.l}}" y1="${{medY.toFixed(1)}}" x2="${{W - pad.r}}" y2="${{medY.toFixed(1)}}" stroke="${{rule}}" stroke-dasharray="3 3"/>`,
      `<line x1="${{pad.l}}" y1="${{H - pad.b}}" x2="${{W - pad.r}}" y2="${{H - pad.b}}" stroke="${{ink}}" stroke-width="1"/>`,
      `<line x1="${{pad.l}}" y1="${{pad.t}}" x2="${{pad.l}}" y2="${{H - pad.b}}" stroke="${{ink}}" stroke-width="1"/>`,
      `<text x="${{W - pad.r}}" y="${{H - 6}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="9.5" text-anchor="end">BOTTOM-RIGHT: ACTIVE / LOW COMPLEXITY</text>`,
    ];

    for (let exp = minX; exp <= maxX; exp++) {{
      const val = Math.pow(10, exp);
      const x = sx(val);
      const lbl = val >= 1000 ? `${{val / 1000}}k` : `${{val}}`;
      parts.push(`<line x1="${{x.toFixed(1)}}" y1="${{H - pad.b}}" x2="${{x.toFixed(1)}}" y2="${{H - pad.b + 4}}" stroke="${{ink}}"/>`);
      parts.push(`<text x="${{x.toFixed(1)}}" y="${{H - pad.b + 16}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="middle">${{lbl}}</text>`);
    }}
    for (let i = 0; i <= 4; i++) {{
      const v = Math.round((maxY * i) / 4);
      const y = sy(v);
      parts.push(`<line x1="${{pad.l - 4}}" y1="${{y.toFixed(1)}}" x2="${{pad.l}}" y2="${{y.toFixed(1)}}" stroke="${{ink}}"/>`);
      parts.push(`<text x="${{pad.l - 8}}" y="${{(y + 3).toFixed(1)}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="end">${{v}}</text>`);
    }}
    parts.push(
      `<text x="${{pad.l}}" y="${{H - 6}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="start">TOTAL CHURN LINES (LOG) &rarr;</text>`,
      `<text x="13" y="${{(pad.t + H - pad.b) / 2}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="middle" transform="rotate(-90 13 ${{(pad.t + H - pad.b) / 2}})">WORST FUNCTION COGNITIVE</text>`
    );

    const dotCoords = files.map(f => ({{
      rank: f.rank,
      x: sx(f.churn),
      y: sy(f.maxFnCog),
      r: 4.5 + 10 * Math.sqrt(f.cochanges / maxCo),
    }}));
    const dotByRank = Object.fromEntries(dotCoords.map(d => [d.rank, d]));

    [...files].reverse().forEach(f => {{
      const d = dotByRank[f.rank];
      const fill = cssColor(PILLAR_BY_KEY[f.driver].cssVar);
      parts.push(`<circle tabindex="0" role="button" aria-label="#${{f.rank}} ${{f.path}}, score ${{f.score}}, ${{f.diagnosis}}" data-rank="${{f.rank}}" cx="${{d.x.toFixed(1)}}" cy="${{d.y.toFixed(1)}}" r="${{d.r.toFixed(1)}}" fill="${{fill}}" fill-opacity="0.82" stroke="${{surface}}" stroke-width="1.3" style="cursor:pointer"/>`);
    }});

    const placedBoxes = [];
    const bounds = {{ l: pad.l + 2, r: W - pad.r - 2, t: pad.t + 2, b: H - pad.b - 2 }};
    files.slice(0, 4).forEach(f => {{
      const d = dotByRank[f.rank];
      const lbl = splitPath(f.path).name;
      const slot = placeLabelBox(d.x, d.y, lbl.length, placedBoxes, dotCoords, bounds);
      if (slot) {{
        parts.push(`<text x="${{slot.x.toFixed(1)}}" y="${{slot.y.toFixed(1)}}" fill="${{ink}}" stroke="${{surface}}" stroke-width="3.5" paint-order="stroke" font-family="ui-monospace,monospace" font-size="10" font-weight="600" text-anchor="${{slot.anchor}}" style="pointer-events:none">${{lbl}}</text>`);
      }}
    }});

    svg.innerHTML = parts.join("");
    const byRank = Object.fromEntries(files.map(f => [f.rank, f]));
    svg.querySelectorAll("circle").forEach(el => {{
      const f = byRank[Number(el.dataset.rank)];
      el.addEventListener("mousemove", ev => showTip(ev,
        `<b>#${{f.rank}} ${{f.path}}</b><br/>Score ${{f.score}} &middot; ${{f.diagnosis}}<br/>` +
        `Churn ${{f.churn.toLocaleString()}}L (${{f.commits}} commits) &middot; Fixes ${{f.fixes}} (${{f.fixRatio}}%)<br/>` +
        `Worst fn ${{f.worstFnName ? `${{f.worstFnName}}:${{f.worstFnLine}} ` : ""}}(cog ${{f.maxFnCog}}) &middot; Co-changes ${{f.cochanges}}`
      ));
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("click", () => openDrawer(f));
      el.addEventListener("keydown", ev => {{
        if (ev.key === "Enter" || ev.key === " ") {{ ev.preventDefault(); openDrawer(f); }}
      }});
    }});
  }}

  // Coupling Graph: label Top 6 hubs with collision-aware placement; reveal full cluster on hover/focus
  const gsvg = document.getElementById("graphSvg");
  const bondList = document.getElementById("bondList");
  const pairs = DATA.pairs.slice(0, 12);
  if (!pairs.length) {{
    gsvg.innerHTML = `<text x="270" y="125" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="12" text-anchor="middle">No strong temporal coupling bonds detected.</text>`;
    return;
  }}

  const deg = {{}};
  pairs.forEach(p => {{
    deg[p.a] = (deg[p.a] || 0) + p.coChanges;
    deg[p.b] = (deg[p.b] || 0) + p.coChanges;
  }});
  const nodes = Object.keys(deg).sort((a, b) => deg[b] - deg[a]).slice(0, 10);
  const activeSet = new Set(nodes);
  const visPairs = pairs.filter(p => activeSet.has(p.a) && activeSet.has(p.b));

  const cx = 270, cy = 125;
  const pos = {{}};
  nodes.forEach((n, i) => {{
    const ang = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    pos[n] = {{ x: cx + 165 * Math.cos(ang), y: cy + 84 * Math.sin(ang), short: splitPath(n).name }};
  }});
  for (let iter = 0; iter < 40; iter++) {{
    for (let i = 0; i < nodes.length; i++) {{
      for (let j = i + 1; j < nodes.length; j++) {{
        const a = pos[nodes[i]], b = pos[nodes[j]];
        const dx = b.x - a.x, dy = b.y - a.y;
        const d = Math.hypot(dx, dy) || 1;
        if (d < 92) {{
          const push = (92 - d) * 0.13;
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
      if (d > 150) {{
        const pull = (d - 150) * 0.04;
        const ux = dx / d, uy = dy / d;
        a.x += ux * pull; a.y += uy * pull;
        b.x -= ux * pull; b.y -= uy * pull;
      }}
    }});
    nodes.forEach(n => {{
      pos[n].x = Math.max(76, Math.min(464, pos[n].x));
      pos[n].y = Math.max(30, Math.min(220, pos[n].y));
    }});
  }}

  const maxCo = Math.max(...visPairs.map(p => p.coChanges), 1);
  const topHubNodes = new Set(nodes.slice(0, 6));
  const gDots = nodes.map(n => ({{ x: pos[n].x, y: pos[n].y, r: 7 }}));
  const gPlaced = [];
  const gBounds = {{ l: 8, r: 532, t: 10, b: 242 }};

  let gparts = [];
  visPairs.forEach((p, idx) => {{
    const a = pos[p.a], b = pos[p.b];
    const w = 1.3 + 4.0 * (p.coChanges / maxCo);
    gparts.push(`<line class="edge" data-a="${{p.a}}" data-b="${{p.b}}" data-pidx="${{idx}}" x1="${{a.x.toFixed(1)}}" y1="${{a.y.toFixed(1)}}" x2="${{b.x.toFixed(1)}}" y2="${{b.y.toFixed(1)}}" stroke="${{pine}}" stroke-opacity="0.48" stroke-width="${{w.toFixed(1)}}" style="cursor:pointer;transition:opacity .12s"/>`);
  }});
  nodes.forEach(n => {{
    const p = pos[n];
    const isHub = topHubNodes.has(n);
    gparts.push(`<circle class="gnode" tabindex="0" role="button" aria-label="Coupled module ${{n}}" data-node="${{n}}" cx="${{p.x.toFixed(1)}}" cy="${{p.y.toFixed(1)}}" r="${{isHub ? 6 : 4.8}}" fill="${{isHub ? pine : petrol}}" stroke="${{surface}}" stroke-width="1.5" style="cursor:pointer;transition:opacity .12s"/>`);
    const slot = placeLabelBox(p.x, p.y, p.short.length, gPlaced, gDots, gBounds);
    const lx = slot ? slot.x : p.x + 10;
    const ly = slot ? slot.y : p.y - 8;
    const anchor = slot ? slot.anchor : "start";
    const baseOp = isHub ? "0.95" : "0";
    gparts.push(`<text class="glabel" data-node="${{n}}" data-base-op="${{baseOp}}" x="${{lx.toFixed(1)}}" y="${{ly.toFixed(1)}}" fill="${{ink}}" stroke="${{surface}}" stroke-width="3.5" paint-order="stroke" opacity="${{baseOp}}" font-family="ui-monospace,monospace" font-size="10" font-weight="${{isHub ? "600" : "400"}}" text-anchor="${{anchor}}" style="pointer-events:none;transition:opacity .12s">${{p.short}}</text>`);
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
      e.style.opacity = hit ? "0.95" : "0.08";
      if (hit) {{ conn.add(e.dataset.a); conn.add(e.dataset.b); }}
    }});
    gnodes.forEach(n => {{ n.style.opacity = conn.has(n.dataset.node) ? "1" : "0.18"; }});
    glabels.forEach(l => {{ l.style.opacity = conn.has(l.dataset.node) ? "1" : "0"; }});
  }}
  function clearCluster() {{
    edges.forEach(e => {{ e.style.opacity = "0.48"; }});
    gnodes.forEach(n => {{ n.style.opacity = "1"; }});
    glabels.forEach(l => {{ l.style.opacity = l.dataset.baseOp; }});
  }}

  edges.forEach(el => {{
    const p = visPairs[Number(el.dataset.pidx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>${{p.a}}</b> &harr; <b>${{p.b}}</b><br/>Co-changes: <b>${{p.coChanges}}</b><br/>P(B|A) ${{p.pBA}}% &middot; P(A|B) ${{p.pAB}}%`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
  gnodes.forEach(el => {{
    const name = el.dataset.node;
    el.addEventListener("mouseenter", () => focusCluster(name));
    el.addEventListener("focus", () => focusCluster(name));
    el.addEventListener("mousemove", ev => showTip(ev, `<b>${{name}}</b><br/>Click or press Enter to inspect`));
    el.addEventListener("mouseleave", () => {{ clearCluster(); hideTip(); }});
    el.addEventListener("blur", clearCluster);
    el.addEventListener("click", () => {{ if (fileByPath[name]) openDrawer(fileByPath[name]); }});
    el.addEventListener("keydown", ev => {{
      if ((ev.key === "Enter" || ev.key === " ") && fileByPath[name]) {{ ev.preventDefault(); openDrawer(fileByPath[name]); }}
    }});
  }});

  bondList.innerHTML = DATA.pairs.slice(0, 6).map(p => {{
    const maxConf = Math.max(p.pBA, p.pAB);
    const strong = maxConf >= 50;
    const crossTag = p.cross ? ` <span style="color:var(--ochre);font-size:10px;border:1px solid var(--ochre);padding:0 4px;border-radius:2px">cross</span>` : "";
    return `
      <div class="bond-row" title="When one file changed, the other changed in ${{maxConf.toFixed(0)}}% of commits (P(B|A)=${{p.pBA}}%, P(A|B)=${{p.pAB}}%)">
        <div class="bond-files" style="font-weight:${{strong ? "700" : "400"}}">${{splitPath(p.a).name}} &harr; ${{splitPath(p.b).name}} <span style="color:var(--muted);font-weight:400">(${{p.coChanges}}x)</span>${{crossTag}}</div>
        <div class="bond-right">
          <div class="bond-bar"><div style="width:${{maxConf}}%;opacity:${{strong ? "1" : "0.65"}}"></div></div>
          <b style="color:${{strong ? "var(--pine)" : "var(--ink-2)"}};min-width:34px;text-align:right">${{maxConf.toFixed(0)}}%</b>
        </div>
      </div>`;
  }}).join("");
}}

// Theme & Density toggles
const themeBtn = document.getElementById("themeBtn");
function applyTheme(mode) {{
  document.documentElement.setAttribute("data-theme", mode);
  themeBtn.textContent = mode === "light" ? "Dark mode" : "Light mode";
  safeSet("usury_theme", mode);
}}
const savedTheme = safeGet("usury_theme");
if (savedTheme === "dark" || savedTheme === "light") applyTheme(savedTheme);
themeBtn.addEventListener("click", () => {{
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "light" ? "dark" : "light");
  renderCharts();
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

// 03. Table + Filters
let activeDriver = "all", sortCol = "score", sortAsc = false;
const tabDefs = [
  {{ id: "all", label: "All (" + DATA.files.length + ")" }},
  ...PILLARS.map(p => ({{
    id: p.key,
    label: p.label + " (" + DATA.files.filter(f => f.driver === p.key).length + ")",
  }})),
];
const tabsEl = document.getElementById("filterTabs");

function setActiveDriver(id) {{
  activeDriver = id;
  tabsEl.querySelectorAll(".tab").forEach(btn => {{
    const on = btn.dataset.id === id;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  }});
  renderTable();
}}

tabDefs.forEach(def => {{
  const b = document.createElement("button");
  b.type = "button";
  b.role = "tab";
  b.dataset.id = def.id;
  b.className = "tab" + (def.id === "all" ? " active" : "");
  b.setAttribute("aria-selected", def.id === "all" ? "true" : "false");
  b.textContent = def.label;
  b.addEventListener("click", () => setActiveDriver(def.id));
  tabsEl.appendChild(b);
}});

function renderTable() {{
  const q = document.getElementById("searchInput").value.trim().toLowerCase();
  const rows = DATA.files
    .filter(f => activeDriver === "all" || f.driver === activeDriver)
    .filter(f => !q || f.path.toLowerCase().includes(q) || f.diagnosis.toLowerCase().includes(q))
    .slice()
    .sort((a, b) => {{
      const va = a[sortCol], vb = b[sortCol];
      if (typeof va === "string") return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
      return sortAsc ? va - vb : vb - va;
    }});

  const tbody = document.getElementById("tableBody");
  tbody.innerHTML = rows.map(f => {{
    const pMeta = PILLAR_BY_KEY[f.driver];
    const numColor = f.score >= 85 ? "var(--oxblood)" : "var(--ink)";
    return `
      <tr tabindex="0" data-rank="${{f.rank}}" aria-label="Row #${{f.rank}} ${{f.path}}, ${{f.diagnosis}}, score ${{f.score}}">
        <td style="font-family:var(--mono);color:var(--muted)">${{String(f.rank).padStart(2, "0")}}</td>
        <td><code>${{f.path}}</code>${{f.essential ? '<span class="tag-ess">essential</span>' : ''}}</td>
        <td>
          <button type="button" class="diag-btn" data-filter="${{f.driver}}" style="color:var(${{pMeta.cssVar}})" title="Filter table by ${{f.diagnosis}}">
            ${{pMeta.icon}} ${{f.diagnosis}}
          </button>
        </td>
        <td class="num">
          <span class="score-inline">
            <span class="sbar"><div style="width:${{f.score}}%"></div></span>
            <b style="color:${{numColor}};min-width:30px;">${{f.score}}</b>
          </span>
        </td>
        <td class="num">${{f.commits}}</td>
        <td class="num">${{f.fixes}} <span style="color:var(--muted)">(${{f.fixRatio}}%)</span></td>
        <td class="num">${{f.reworkRate}}%</td>
        <td class="num">${{f.maxFnCog}}</td>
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
  tbody.querySelectorAll(".diag-btn").forEach(btn => {{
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

renderCharts();
renderTable();
</script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")
    return output_path
