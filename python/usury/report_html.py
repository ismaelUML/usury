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
    top_partner: tuple[str, float, int] | None,
) -> tuple[str, str]:
    """
    Devuelve (diagnostico_estandarizado, accion_concreta) en lenguaje directo,
    basado unicamente en evidencia verificable del archivo.
    """
    f = item.snapshot
    p = item.dominant_pillar
    if p == "complexity_peak":
        fn_name = getattr(f, "worst_func_name", "")
        fn_line = getattr(f, "worst_func_line", 0)
        fn_loc = f"{fn_name} (line {fn_line} — " if fn_name and fn_line else "the worst function ("
        return (
            "Complex bottleneck",
            (
                f"Break down {fn_loc}{f.max_func_cognitive} cognitive complexity, "
                f"{f.max_func_lines} lines) before the next feature touches this file."
            ),
        )
    if p == "blast_radius":
        if top_partner:
            partner_path, conf, co = top_partner
            return (
                "Coupling hub",
                (
                    f"Narrow the boundary shared with {partner_path} — they changed together "
                    f"in {conf:.0f}% of commits ({co}x)."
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
                f"authors with {f.early_rework_rate*100:.0f}% early rework."
            ),
        )
    return (
        "High-churn hotspot",
        (
            f"Add characterization tests around the hottest paths before refactoring — "
            f"{f.commits} commits, {f.fix_commits} fixes ({f.early_rework_rate*100:.0f}% rework)."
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
    Genera un reporte HTML autocontenido (cero CDNs, 100% offline) con jerarquia
    editorial clara, cards compactas orientadas a la accion, ecuacion exacta del score
    en el inspector y soporte completo de teclado/accesibilidad.
    """
    partners_by_file: dict[str, list[dict[str, object]]] = {}
    for pair in coupling_pairs:
        partners_by_file.setdefault(pair.file_a, []).append(
            {
                "partner": pair.file_b,
                "coChanges": pair.co_changes,
                "conf": round(pair.confidence_a_to_b * 100, 1),
            }
        )
        partners_by_file.setdefault(pair.file_b, []).append(
            {
                "partner": pair.file_a,
                "coChanges": pair.co_changes,
                "conf": round(pair.confidence_b_to_a * 100, 1),
            }
        )
    for plist in partners_by_file.values():
        plist.sort(key=lambda x: float(x["conf"]) * int(x["coChanges"]), reverse=True)

    files_payload = []
    for rank, item in enumerate(hotspots, start=1):
        f = item.snapshot
        p_list = partners_by_file.get(f.path, [])
        top_p = (
            (str(p_list[0]["partner"]), float(p_list[0]["conf"]), int(p_list[0]["coChanges"]))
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

    payload = {
        "repo": repo_name,
        "version": __version__,
        "totalCommits": total_commits,
        "elapsedMs": round(elapsed_ms, 1),
        "calibration": {
            "weights": {p: round(cal.weights[p] * 100, 1) for p in PILLAR_NAMES},
            "rhos": {p: round(cal.pillar_rhos[p], 2) for p in PILLAR_NAMES},
            "backtestRho": round(cal.backtest_rho, 2),
            "top20Capture": round(cal.top20_bug_capture * 100, 1),
            "astOnlyCapture": round(cal.ast_only_top20_capture * 100, 1),
            "confidence": cal.confidence,
            "sampleSize": cal.sample_size,
            "t2Fixes": cal.t2_total_fixes,
            "shrinkageLambda": round(cal.shrinkage_lambda, 2),
            "t1Commits": cal.t1_commits,
            "t2Commits": cal.t2_commits,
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
    /* Warm paper & consistent WCAG-AA inks */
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
    --oxblood-tint: rgba(180, 35, 24, 0.05);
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
    --oxblood-tint: rgba(240, 106, 91, 0.075);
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
  :focus-visible {{
    outline: 2px solid var(--focus);
    outline-offset: 2px;
  }}
  .page {{
    max-width: 1320px;
    margin: 0 auto;
    padding: 36px 28px 104px;
  }}

  /* Masthead */
  .masthead {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-end;
    gap: 16px;
    padding-bottom: 16px;
    border-bottom: 2px solid var(--rule-strong);
    margin-bottom: 18px;
  }}
  .kicker {{
    font-family: var(--mono);
    font-size: 11px;
    letter-spacing: 0.11em;
    text-transform: uppercase;
    color: var(--muted);
  }}
  .masthead h1 {{
    margin: 4px 0 0;
    font-family: var(--serif);
    font-weight: 400;
    font-size: 32px;
    line-height: 1.1;
    letter-spacing: -0.02em;
  }}
  .masthead-right {{
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 8px;
  }}
  .meta-line {{ font-family: var(--mono); font-size: 12px; color: var(--muted); }}
  .ctrl-btn {{
    background: transparent;
    border: 1px solid var(--rule);
    color: var(--ink-2);
    font-family: var(--mono);
    font-size: 11px;
    padding: 5px 10px;
    border-radius: 3px;
    cursor: pointer;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }}
  .ctrl-btn:hover {{ border-color: var(--ink); color: var(--ink); background: var(--surface-alt); }}

  /* One-line How to Read bar */
  .guide-strip {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    font-size: 12.5px;
    color: var(--ink-2);
    padding: 9px 14px;
    background: var(--surface-alt);
    border: 1px solid var(--rule);
    margin-bottom: 20px;
  }}
  .legend-inline {{
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-family: var(--mono);
    font-size: 11px;
  }}
  .swatch {{
    display: inline-block;
    width: 9px;
    height: 9px;
    margin-right: 6px;
    vertical-align: -1px;
    border-radius: 1px;
  }}

  /* Executive Insight Box — single dominant focal figure */
  .exec-box {{
    background: var(--surface);
    border: 1px solid var(--rule);
    padding: 20px 24px;
  }}
  .exec-top {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 20px;
  }}
  .exec-hero {{
    display: flex;
    align-items: baseline;
    gap: 18px;
    flex-wrap: wrap;
    max-width: 800px;
  }}
  .hero-stat {{
    font-family: var(--serif);
    font-size: 40px;
    line-height: 1;
    color: var(--oxblood);
    letter-spacing: -0.02em;
    white-space: nowrap;
  }}
  .exec-copy {{ flex: 1; min-width: 260px; }}
  .exec-primary {{
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--ink);
    line-height: 1.35;
  }}
  .exec-sub {{
    margin: 4px 0 0;
    font-size: 12.5px;
    color: var(--muted);
  }}
  .audit-badge {{
    display: inline-flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 3px;
    color: inherit;
    padding: 9px 13px;
    border: 1px solid var(--rule);
    background: var(--surface-alt);
    border-radius: 3px;
    cursor: pointer;
    font-family: var(--mono);
    text-align: right;
  }}
  .audit-badge:hover {{ border-color: var(--ink); background: var(--surface-hover); }}
  .audit-badge .ab-top {{ font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.07em; }}
  .audit-badge .ab-sub {{ font-size: 11px; color: var(--muted); }}
  .conf-high {{ color: var(--pine); }}
  .conf-medium {{ color: var(--ochre); }}
  .conf-low {{ color: var(--oxblood); }}

  /* Expandable Calibration Panel */
  details.cal-drawer {{
    margin-top: 16px;
    border-top: 1px solid var(--rule);
    padding-top: 12px;
  }}
  details.cal-drawer summary {{
    cursor: pointer;
    font-family: var(--mono);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
    font-weight: 600;
  }}
  details.cal-drawer summary:hover {{ color: var(--ink); }}
  .cal-body {{
    display: grid;
    grid-template-columns: 1.15fr 1fr;
    gap: 28px;
    margin-top: 14px;
    align-items: start;
  }}
  .w-row {{
    display: grid;
    grid-template-columns: 132px 1fr 122px;
    align-items: center;
    gap: 10px;
    margin: 7px 0;
    font-size: 12.5px;
  }}
  .w-track {{ height: 7px; background: var(--surface-alt); overflow: hidden; }}
  .w-fill {{ height: 100%; }}
  .w-val {{
    font-family: var(--mono); font-size: 11.5px; text-align: right;
    color: var(--ink-2); white-space: nowrap;
  }}
  .cal-notes {{ font-size: 12.5px; color: var(--ink-2); line-height: 1.6; }}

  /* Section Header — generous breathing room */
  .sec-bar {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 10px;
    margin: 56px 0 20px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--rule);
  }}
  .sec-bar h2 {{
    margin: 0;
    font-family: var(--serif);
    font-weight: 400;
    font-size: 22px;
    letter-spacing: -0.01em;
  }}
  .sec-num {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--oxblood);
    margin-right: 8px;
    letter-spacing: 0.08em;
  }}
  .sec-note {{ font-size: 12.5px; color: var(--muted); }}

  /* 01. Priority Ledger — compact, action-led columns */
  .ledger-3 {{
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    background: var(--surface);
    border: 1px solid var(--rule);
  }}
  .ledger-item {{
    padding: 18px 20px 16px;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 14px;
    transition: background .12s;
  }}
  .ledger-item + .ledger-item {{ border-left: 1px solid var(--rule); }}
  .ledger-item:hover {{ background: var(--surface-hover); }}
  .li-meta {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }}
  .diag-tag {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.02em;
    padding: 2px 7px;
    border-radius: 2px;
    border: 1px solid currentColor;
  }}
  .rank-muted {{
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }}
  .li-file {{
    font-family: var(--mono);
    font-size: 13.5px;
    font-weight: 700;
    margin-top: 9px;
    word-break: break-all;
  }}
  .li-dir {{ font-family: var(--mono); font-size: 11px; color: var(--muted); }}
  .li-action-lead {{
    margin-top: 10px;
    font-size: 13.5px;
    line-height: 1.48;
    color: var(--ink);
  }}
  .li-statline {{
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--muted);
    padding-top: 10px;
    border-top: 1px solid var(--rule);
    display: flex;
    flex-wrap: wrap;
    gap: 4px 10px;
  }}
  .li-statline b {{ color: var(--ink-2); font-weight: 600; }}
  .li-foot {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    margin-top: 10px;
  }}
  .link-subtle {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--petrol);
    text-decoration: underline;
    text-underline-offset: 3px;
  }}
  .copy-btn {{
    background: transparent;
    border: 1px solid var(--rule);
    color: var(--muted);
    font-family: var(--mono);
    font-size: 10.5px;
    padding: 3px 8px;
    border-radius: 2px;
    cursor: pointer;
  }}
  .copy-btn:hover {{ border-color: var(--ink); color: var(--ink); background: var(--surface); }}

  /* 02. Diagnostics */
  .diag-grid {{
    display: grid;
    grid-template-columns: 1.2fr 1fr;
    gap: 24px;
  }}
  .panel {{
    background: var(--surface);
    border: 1px solid var(--rule);
    padding: 22px 24px;
  }}
  .panel h3 {{ margin: 0 0 4px; font-size: 15.5px; font-weight: 700; }}
  .panel .p-sub {{ margin: 0 0 14px; font-size: 12.5px; color: var(--muted); }}
  svg.chart {{ width: 100%; height: 360px; display: block; }}
  .bond-list {{ margin-top: 12px; border-top: 1px solid var(--rule); }}
  .bond-row {{
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 10px;
    align-items: center;
    padding: 7px 0;
    border-bottom: 1px solid var(--rule);
    font-size: 12px;
  }}
  .bond-row:last-child {{ border-bottom: none; }}
  .bond-files {{
    font-family: var(--mono); font-size: 11.5px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }}
  .bond-right {{
    display: flex; align-items: center; gap: 8px;
    font-family: var(--mono); font-size: 11.5px;
  }}
  .bond-bar {{ width: 62px; height: 6px; background: var(--surface-alt); }}
  .bond-bar > div {{ height: 100%; background: var(--pine); }}

  /* 03. Module Index Table */
  .toolbar {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 10px;
  }}
  .toolbar-left {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; flex: 1; }}
  input.search {{
    width: min(320px, 100%);
    background: var(--surface);
    border: 1px solid var(--rule);
    color: var(--ink);
    padding: 7px 11px;
    font-family: var(--mono);
    font-size: 12.5px;
    border-radius: 3px;
  }}
  input.search:focus {{ outline: none; border-color: var(--ink); }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 4px; }}
  .tab {{
    background: transparent;
    border: 1px solid var(--rule);
    color: var(--ink-2);
    padding: 6px 10px;
    font-family: var(--mono);
    font-size: 11px;
    letter-spacing: 0.02em;
    cursor: pointer;
    border-radius: 2px;
  }}
  .tab:hover {{ border-color: var(--ink); color: var(--ink); }}
  .tab.active {{ background: var(--ink); border-color: var(--ink); color: var(--surface); }}
  .abbr-legend {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--muted);
    margin-bottom: 10px;
  }}
  .table-wrap {{
    background: var(--surface);
    border: 1px solid var(--rule);
    overflow: auto;
    max-height: 580px;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--rule); }}
  table.compact th, table.compact td {{ padding: 6px 10px; font-size: 12.5px; }}
  thead th {{
    position: sticky;
    top: 0;
    z-index: 2;
    font-family: var(--mono);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--ink-2);
    background: var(--surface-alt);
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
    border-bottom: 2px solid var(--rule);
  }}
  thead th:hover {{ color: var(--ink); }}
  td.num, th.num {{
    text-align: right;
    font-family: var(--mono);
    font-variant-numeric: tabular-nums;
  }}
  tbody tr {{ cursor: pointer; }}
  tbody tr:hover {{ background: var(--surface-hover); }}
  tbody tr:last-child td {{ border-bottom: none; }}
  .diag-btn {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: transparent;
    border: 1px solid currentColor;
    padding: 2px 7px;
    border-radius: 2px;
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }}
  .diag-btn:hover {{ background: var(--surface-alt); }}
  .score-inline {{ display: inline-flex; align-items: center; gap: 8px; }}
  .sbar {{ width: 52px; height: 6px; background: var(--surface-alt); border: 1px solid var(--rule); }}
  .sbar > div {{ height: 100%; background: var(--bar-ink); }}
  .tag-ess {{
    display: inline-block; font-family: var(--mono); font-size: 10px;
    text-transform: uppercase; letter-spacing: 0.06em; padding: 1px 5px;
    border: 1px solid var(--petrol); color: var(--petrol); border-radius: 2px; margin-left: 6px;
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
    color: var(--ink); width: 32px; height: 32px; cursor: pointer; font-family: var(--mono);
    font-size: 16px;
  }}
  .equation-bar {{
    font-family: var(--mono);
    font-size: 11.5px;
    background: var(--surface-alt);
    border: 1px solid var(--rule);
    padding: 8px 10px;
    margin: 8px 0 12px;
    color: var(--ink-2);
    word-break: break-word;
  }}
  .d-kv {{
    display: grid; grid-template-columns: 1fr 1fr; border-top: 1px solid var(--rule);
    border-left: 1px solid var(--rule); margin: 16px 0;
  }}
  .d-kv > div {{
    padding: 10px 12px; border-right: 1px solid var(--rule); border-bottom: 1px solid var(--rule);
  }}
  .d-kv .k {{ font-family: var(--mono); font-size: 10px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; }}
  .d-kv .v {{ font-family: var(--mono); font-size: 15px; font-weight: 700; margin-top: 2px; }}
  .pm-row {{ margin: 11px 0; }}
  .pm-head {{ display: flex; justify-content: space-between; font-size: 12.5px; margin-bottom: 4px; gap: 8px; }}
  .pm-track {{ height: 7px; background: var(--surface-alt); }}
  .pm-fill {{ height: 100%; }}

  /* Floating Tooltip */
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
    .cal-body, .ledger-3, .diag-grid {{ grid-template-columns: 1fr; }}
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
    <span><strong>How to read:</strong> Scores (0–100) are calibrated against this repo's history. Click any card, dot, or row to inspect exact score math.</span>
    <div class="legend-inline" id="globalLegend"></div>
  </div>

  <section class="exec-box" id="execBox" aria-label="Executive calibration summary"></section>

  <div class="sec-bar">
    <h2><span class="sec-num">01</span>Priority Ledger — Start Here</h2>
    <span class="sec-note">Top 3 actionable recommendations, ranked by repo-calibrated risk</span>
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
      <svg id="scatterSvg" class="chart" viewBox="0 0 640 360" role="img" aria-label="Risk quadrants scatter plot"></svg>
    </div>
    <div class="panel">
      <h3>Temporal Change-Coupling</h3>
      <p class="p-sub">Top hubs labeled by default; hover or focus any node to reveal its full coupled cluster.</p>
      <svg id="graphSvg" class="chart" viewBox="0 0 540 250" style="height:245px;" role="img" aria-label="Temporal coupling network graph"></svg>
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
          <th class="num" data-col="score" title="0-100 risk score = weighted sum of 4 repo-calibrated pillar percentiles">Score</th>
          <th class="num" data-col="commits" title="Non-merge commits touching this file in the analysis window">Commits</th>
          <th class="num" data-col="fixes" title="Commits mentioning fix/bug/revert/regression (count and % of file commits)">Fixes</th>
          <th class="num" data-col="reworkRate" title="Early rework: % of added lines rewritten or deleted within 14 days">Rework</th>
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
function safeSet(key, val) {{ try {{ localStorage.setItem(key, val); }} catch {{ /* file:// restriction */ }} }}

function cssColor(varName) {{
  return getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
}}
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
  try {{
    await navigator.clipboard.writeText(text);
    btn.textContent = "Copied";
  }} catch {{
    btn.textContent = "Copy failed";
  }}
  setTimeout(() => {{ btn.textContent = orig; }}, 1400);
}}

// Header & Legend
const c = DATA.calibration;
document.getElementById("headerMeta").textContent =
  `v${{DATA.version}} / ${{DATA.totalCommits.toLocaleString()}} commits / ${{DATA.files.length}} modules / ${{DATA.elapsedMs}} ms`;

document.getElementById("globalLegend").innerHTML = PILLARS.map(p =>
  `<span style="color:var(${{p.cssVar}});font-weight:600">${{p.icon}} ${{p.short}}</span>`
).join("");

// Executive Insight Box (one hero figure, clean secondary context)
const domKey = Object.keys(c.weights).sort((a, b) => c.weights[b] - c.weights[a])[0];
const heroNum = c.confidence === "low" ? `N=${{c.sampleSize}}` : `${{c.top20Capture}}%`;
const heroPrimary = c.confidence === "low"
  ? "Small history sample — using conservative prior weights to avoid overfitting."
  : "of future bug fixes were captured by Usury's top 20% in historical backtesting.";
const heroSecondary = c.confidence === "low"
  ? `Backtest ρ=${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}} · Dominant signal so far: ${{PILLAR_BY_KEY[domKey].short}}.`
  : `Static AST alone captured ${{c.astOnlyCapture}}% · Dominant pain driver here: ${{PILLAR_BY_KEY[domKey].short}} (${{c.weights[domKey]}}% weight).`;

const weightsRows = PILLARS.map(p => {{
  const rho = c.rhos[p.key];
  const rhoColor = rho >= 0.6 ? `var(${{p.cssVar}})` : (rho >= 0.3 ? "var(--ink-2)" : "var(--muted)");
  return `
    <div class="w-row">
      <span style="color:var(${{p.cssVar}});font-weight:600">${{p.icon}} ${{p.short}}</span>
      <div class="w-track"><div class="w-fill" style="width:${{c.weights[p.key]}}%;background:var(${{p.cssVar}})"></div></div>
      <span class="w-val"><b>${{c.weights[p.key]}}%</b> <span style="color:${{rhoColor}};margin-left:4px">ρ=${{rho >= 0 ? "+" : ""}}${{rho.toFixed(2)}}</span></span>
    </div>`;
}}).join("");

document.getElementById("execBox").innerHTML = `
  <div class="exec-top">
    <div class="exec-hero">
      <div class="hero-stat">${{heroNum}}</div>
      <div class="exec-copy">
        <p class="exec-primary">${{heroPrimary}}</p>
        <p class="exec-sub">${{heroSecondary}}</p>
      </div>
    </div>
    <button type="button" class="audit-badge" id="auditJumpBtn" aria-expanded="false" aria-controls="calDrawer">
      <span class="ab-top conf-${{c.confidence}}">Self-Audit: ${{c.confidence}} confidence &#9662;</span>
      <span class="ab-sub">T1&rarr;T2 ρ=${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}} &middot; N=${{c.sampleSize}} files</span>
    </button>
  </div>
  <details class="cal-drawer" id="calDrawer">
    <summary>Calibration weights &amp; leak-free T1 &rarr; T2 backtest</summary>
    <div class="cal-body">
      <div>
        <div class="kicker" style="margin-bottom:8px;">Learned 4-Pillar Weights (Repo-Specific)</div>
        ${{weightsRows}}
      </div>
      <div class="cal-notes">
        <div class="kicker" style="margin-bottom:6px;">How this was verified</div>
        History was split chronologically into <b>T1 (${{c.t1Commits}} commits)</b> and <b>T2 (${{c.t2Commits}} commits)</b> across <b>N=${{c.sampleSize}}</b> production files (${{c.t2Fixes}} real fixes in T2${{c.prEnriched ? " + GitHub PR review friction" : ""}}).
        AST snapshots at the exact T1/T2 boundary were read via <code>git cat-file --batch</code> (zero future leakage).
        Empirical weights were blended toward a conservative prior using shrinkage <b>λ=${{c.shrinkageLambda}}</b>.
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

// Inspector Drawer (with explicit additive score equation)
const drawer = document.getElementById("drawer");
const backdrop = document.getElementById("backdrop");
let lastFocus = null;

function openDrawer(f) {{
  lastFocus = document.activeElement;
  const pMeta = PILLAR_BY_KEY[f.driver];

  const terms = PILLARS.map(p => `${{f.contributions[p.key].toFixed(1)}}`).join(" + ");
  const contribRows = PILLARS.map(p => {{
    const pct = Math.round(f.pillars[p.key]);
    const pts = f.contributions[p.key].toFixed(1);
    const w = c.weights[p.key];
    return `
      <div class="pm-row">
        <div class="pm-head">
          <span><span style="color:var(${{p.cssVar}});font-weight:700">${{p.icon}} ${{p.short}}</span> <span style="color:var(--muted);font-family:var(--mono);font-size:11px">(p${{pct}} &times; ${{w}}%)</span></span>
          <b style="font-family:var(--mono)">+${{pts}} pts</b>
        </div>
        <div class="pm-track"><div class="pm-fill" style="width:${{pct}}%;background:var(${{p.cssVar}})"></div></div>
      </div>`;
  }}).join("");

  const partnersHtml = f.partners.length
    ? f.partners.map(pt => `
        <div class="bond-row">
          <span class="bond-files" title="${{pt.partner}}">${{pt.partner}}</span>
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
      <div><div class="k">Fix Commits</div><div class="v">${{f.fixes}} <span style="font-size:11.5px;color:var(--muted)">(${{f.fixRatio}}%)</span></div></div>
      <div><div class="k">Early Rework (&le;14d)</div><div class="v">${{f.reworkRate}}%</div></div>
      <div><div class="k">Worst Function</div><div class="v">${{f.maxFnCog}} <span style="font-size:11.5px;color:var(--muted)">(${{f.maxFnLines}}L)</span></div>${{f.worstFnName ? `<div style="font-family:var(--mono);font-size:10.5px;color:var(--muted);margin-top:2px;word-break:break-all">${{f.worstFnName}}:${{f.worstFnLine}}</div>` : ""}}</div>
      <div><div class="k">Distinct Authors</div><div class="v">${{f.authors}}</div></div>
      <div><div class="k">SLOC / Nesting</div><div class="v">${{f.sloc}} <span style="font-size:11.5px;color:var(--muted)">(d${{f.maxNesting}})</span></div></div>
    </div>
    <div class="kicker" style="margin:18px 0 4px;">Exact Score Contribution (No Black Box)</div>
    <div class="equation-bar">Score = ${{terms}} = <b>${{f.score}}</b> / 100</div>
    ${{contribRows}}
    <div class="kicker" style="margin:20px 0 6px;">Co-Changing Partners</div>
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

// 01. Priority Ledger — compact, action-first cards
const ledger = document.getElementById("ledgerGrid");
DATA.files.slice(0, 3).forEach(f => {{
  const sp = splitPath(f.path);
  const pMeta = PILLAR_BY_KEY[f.driver];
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

  // Risk Quadrants Scatter
  const svg = document.getElementById("scatterSvg");
  const W = 640, H = 360, pad = {{ l: 48, r: 18, t: 18, b: 40 }};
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
      `<rect x="${{medX.toFixed(1)}}" y="${{pad.t}}" width="${{(W - pad.r - medX).toFixed(1)}}" height="${{(medY - pad.t).toFixed(1)}}" fill="${{oxTint}}"/>`,
      `<line x1="${{medX.toFixed(1)}}" y1="${{pad.t}}" x2="${{medX.toFixed(1)}}" y2="${{H - pad.b}}" stroke="${{rule}}" stroke-dasharray="3 3"/>`,
      `<line x1="${{pad.l}}" y1="${{medY.toFixed(1)}}" x2="${{W - pad.r}}" y2="${{medY.toFixed(1)}}" stroke="${{rule}}" stroke-dasharray="3 3"/>`,
      `<text x="${{W - pad.r - 6}}" y="${{pad.t + 14}}" fill="${{oxblood}}" font-family="ui-monospace,monospace" font-size="10" font-weight="700" text-anchor="end">HIGH CHURN + COMPLEXITY — PRIORITIZE</text>`,
      `<text x="${{pad.l + 6}}" y="${{pad.t + 14}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="9.5" text-anchor="start">COMPLEX / STABLE</text>`,
      `<text x="${{W - pad.r - 6}}" y="${{H - pad.b - 8}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="9.5" text-anchor="end">ACTIVE / LOW COMPLEXITY</text>`,
      `<line x1="${{pad.l}}" y1="${{H - pad.b}}" x2="${{W - pad.r}}" y2="${{H - pad.b}}" stroke="${{ink}}" stroke-width="1"/>`,
      `<line x1="${{pad.l}}" y1="${{pad.t}}" x2="${{pad.l}}" y2="${{H - pad.b}}" stroke="${{ink}}" stroke-width="1"/>`,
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
      `<text x="${{W / 2}}" y="${{H - 6}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10.5" text-anchor="middle">TOTAL CHURN LINES (LOG)</text>`,
      `<text x="13" y="${{H / 2}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10.5" text-anchor="middle" transform="rotate(-90 13 ${{H / 2}})">WORST FUNCTION COGNITIVE</text>`
    );

    [...files].reverse().forEach(f => {{
      const cx = sx(f.churn), cy = sy(f.maxFnCog);
      const r = 4.5 + 10 * Math.sqrt(f.cochanges / maxCo);
      const fill = cssColor(PILLAR_BY_KEY[f.driver].cssVar);
      parts.push(`<circle tabindex="0" role="button" aria-label="#${{f.rank}} ${{f.path}}, score ${{f.score}}, ${{f.diagnosis}}" data-rank="${{f.rank}}" cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="${{r.toFixed(1)}}" fill="${{fill}}" fill-opacity="0.82" stroke="${{surface}}" stroke-width="1.3" style="cursor:pointer"/>`);
    }});

    files.slice(0, 4).forEach((f, idx) => {{
      const cx = sx(f.churn), cy = sy(f.maxFnCog);
      const anchor = cx > W - 125 ? "end" : "start";
      const dx = cx > W - 125 ? -10 : 10;
      const dy = idx % 2 === 0 ? -9 : 14;
      parts.push(`<text x="${{(cx + dx).toFixed(1)}}" y="${{(cy + dy).toFixed(1)}}" fill="${{ink}}" stroke="${{surface}}" stroke-width="3" paint-order="stroke" font-family="ui-monospace,monospace" font-size="10" font-weight="600" text-anchor="${{anchor}}" style="pointer-events:none">${{splitPath(f.path).name}}</text>`);
    }});

    svg.innerHTML = parts.join("");
    const byRank = Object.fromEntries(files.map(f => [f.rank, f]));
    svg.querySelectorAll("circle").forEach(el => {{
      const f = byRank[Number(el.dataset.rank)];
      el.addEventListener("mousemove", ev => showTip(ev,
        `<b>#${{f.rank}} ${{f.path}}</b><br/>Score ${{f.score}} &middot; ${{f.diagnosis}}<br/>` +
        `Churn ${{f.churn.toLocaleString()}}L (${{f.commits}} commits) &middot; Fixes ${{f.fixes}} (${{f.fixRatio}}%)<br/>` +
        `Worst fn ${{f.maxFnCog}} cog &middot; Co-changes ${{f.cochanges}}`
      ));
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("click", () => openDrawer(f));
      el.addEventListener("keydown", ev => {{
        if (ev.key === "Enter" || ev.key === " ") {{ ev.preventDefault(); openDrawer(f); }}
      }});
    }});
  }}

  // Coupling Graph: label only Top 3 hubs by default to guarantee zero overlap;
  // reveal full cluster labels with clean paper halo on hover/focus.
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
  const topHubNodes = new Set(nodes.slice(0, 3));
  let gparts = [];
  visPairs.forEach((p, idx) => {{
    const a = pos[p.a], b = pos[p.b];
    const w = 1.3 + 4.0 * (p.coChanges / maxCo);
    gparts.push(`<line class="edge" data-a="${{p.a}}" data-b="${{p.b}}" data-pidx="${{idx}}" x1="${{a.x.toFixed(1)}}" y1="${{a.y.toFixed(1)}}" x2="${{b.x.toFixed(1)}}" y2="${{b.y.toFixed(1)}}" stroke="${{pine}}" stroke-opacity="0.48" stroke-width="${{w.toFixed(1)}}" style="cursor:pointer;transition:opacity .12s"/>`);
  }});
  nodes.forEach(n => {{
    const p = pos[n];
    const isHub = topHubNodes.has(n);
    gparts.push(`<circle class="gnode" tabindex="0" role="button" aria-label="Coupled module ${{n}}" data-node="${{n}}" cx="${{p.x.toFixed(1)}}" cy="${{p.y.toFixed(1)}}" r="${{isHub ? 6.5 : 5}}" fill="${{isHub ? pine : petrol}}" stroke="${{surface}}" stroke-width="1.5" style="cursor:pointer;transition:opacity .12s"/>`);
    const anchor = p.x < cx - 20 ? "end" : (p.x > cx + 20 ? "start" : "middle");
    const dx = p.x < cx - 20 ? -10 : (p.x > cx + 20 ? 10 : 0);
    const dy = p.y < 52 ? -10 : (p.y > 195 ? 16 : 4);
    const baseOp = isHub ? "1" : "0";
    gparts.push(`<text class="glabel" data-node="${{n}}" data-base-op="${{baseOp}}" x="${{(p.x + dx).toFixed(1)}}" y="${{(p.y + dy).toFixed(1)}}" fill="${{ink}}" stroke="${{surface}}" stroke-width="3" paint-order="stroke" opacity="${{baseOp}}" font-family="ui-monospace,monospace" font-size="10" font-weight="${{isHub ? "700" : "500"}}" text-anchor="${{anchor}}" style="pointer-events:none;transition:opacity .12s">${{p.short}}</text>`);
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
      <div class="bond-row">
        <div class="bond-files" title="${{p.a}} <-> ${{p.b}}" style="font-weight:${{strong ? "700" : "400"}}">${{splitPath(p.a).name}} &harr; ${{splitPath(p.b).name}} <span style="color:var(--muted);font-weight:400">(${{p.coChanges}}x)</span>${{crossTag}}</div>
        <div class="bond-right">
          <div class="bond-bar"><div style="width:${{maxConf}}%;opacity:${{strong ? "1" : "0.65"}}"></div></div>
          <b style="color:${{strong ? "var(--pine)" : "var(--ink-2)"}};min-width:34px;text-align:right">${{maxConf.toFixed(0)}}%</b>
        </div>
      </div>`;
  }}).join("");
}}

// Theme & Density toggles (with localStorage persistence)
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
densityBtn.addEventListener("click", () => {{
  applyDensity(!modTable.classList.contains("compact"));
}});

// 03. Table + Quick Diagnosis Filters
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
