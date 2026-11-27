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
    Devuelve (diagnostico_corto, accion_sugerida) en lenguaje humano directo,
    sin humo ni horas inventadas: basado solo en evidencia del propio archivo.
    """
    f = item.snapshot
    p = item.dominant_pillar
    if p == "complexity_peak":
        return (
            "Complex bottleneck",
            (
                f"Break down the worst function ({f.max_func_cognitive} cognitive complexity, "
                f"{f.max_func_lines} lines) before the next feature touches this file."
            ),
        )
    if p == "blast_radius":
        if top_partner:
            partner_path, conf, co = top_partner
            return (
                "Coupling hub",
                (
                    f"Frequently drags {partner_path} ({conf:.0f}% of commits, {co}x). "
                    "Narrow the shared boundary to stop ripple edits."
                ),
            )
        return (
            "Coupling hub",
            (
                f"{f.in_coupled_partners} other modules regularly change with this file "
                f"({f.coupling_cochanges} co-changes). Stabilize its public contract."
            ),
        )
    if p == "social_friction":
        return (
            "Coordination hotspot",
            (
                f"Touched by {f.authors} distinct authors with {f.early_rework_rate*100:.0f}% early rework. "
                "Split responsibilities so parallel PRs stop colliding here."
            ),
        )
    return (
        "High-churn hotspot",
        (
            f"Changed in {f.commits} commits ({f.fix_commits} fixes, {f.early_rework_rate*100:.0f}% rework). "
            "Add characterization tests around its hottest paths before refactoring."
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
    Genera un reporte HTML autocontenido (cero CDNs, 100% offline) con estetica de
    auditoria editorial / ledger suizo: papel calido + tinta oscura + cero gradientes
    ni neon de dashboard generico, mas modo carbon oscuro opcional.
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
                "maxNesting": f.max_nesting,
                "inHubs": f.in_coupled_partners,
                "cochanges": f.coupling_cochanges,
                "driver": item.dominant_pillar,
                "diagnosis": diagnosis,
                "action": action,
                "essential": config.is_essential(f.path),
                "pillars": {p: round(item.pillar_percentiles[p] * 100, 1) for p in PILLAR_NAMES},
                "partners": p_list[:5],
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
<title>Usury Ledger — {safe_title}</title>
<style>
  :root {{
    /* Warm paper & printer's ink — editorial audit aesthetic */
    --bg: #f7f5f0;
    --surface: #ffffff;
    --surface-alt: #f0ede6;
    --rule: #dcd6ca;
    --rule-strong: #1c1a17;
    --ink: #171512;
    --ink-2: #46423a;
    --muted: #767065;
    --oxblood: #b63621;
    --oxblood-tint: #f8e9e6;
    --petrol: #235870;
    --ochre: #9c6311;
    --pine: #2a6349;
    --serif: Georgia, "Iowan Old Style", "Palatino Linotype", "Times New Roman", serif;
    --sans: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    --mono: "Cascadia Mono", "SFMono-Regular", Consolas, ui-monospace, monospace;
  }}
  [data-theme="dark"] {{
    /* Warm carbon ink — never blue-tinted Tailwind slate */
    --bg: #141311;
    --surface: #1b1917;
    --surface-alt: #24211e;
    --rule: #322e29;
    --rule-strong: #e8e3d9;
    --ink: #ece8e0;
    --ink-2: #bdb6aa;
    --muted: #8c8578;
    --oxblood: #df6550;
    --oxblood-tint: #2c1c19;
    --petrol: #67a3bf;
    --ochre: #d89b44;
    --pine: #5eb089;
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
  .page {{
    max-width: 1240px;
    margin: 0 auto;
    padding: 36px 28px 96px;
  }}

  /* Masthead */
  .masthead {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-end;
    gap: 16px;
    padding-bottom: 18px;
    border-bottom: 2px solid var(--rule-strong);
    margin-bottom: 26px;
  }}
  .kicker {{
    font-family: var(--mono);
    font-size: 11px;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    color: var(--muted);
  }}
  .masthead h1 {{
    margin: 4px 0 0;
    font-family: var(--serif);
    font-weight: 400;
    font-size: 34px;
    line-height: 1.1;
    letter-spacing: -0.02em;
  }}
  .masthead-right {{
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 8px;
  }}
  .meta-line {{
    font-family: var(--mono);
    font-size: 12px;
    color: var(--muted);
  }}
  .toggle-btn {{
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
  .toggle-btn:hover {{
    border-color: var(--ink);
    color: var(--ink);
  }}

  /* Section Header */
  .sec-bar {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 10px;
    margin: 40px 0 16px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--rule);
  }}
  .sec-bar h2 {{
    margin: 0;
    font-family: var(--serif);
    font-weight: 400;
    font-size: 21px;
    letter-spacing: -0.01em;
  }}
  .sec-num {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--oxblood);
    margin-right: 8px;
    letter-spacing: 0.08em;
  }}
  .sec-note {{
    font-size: 12.5px;
    color: var(--muted);
  }}

  /* 01. Self-Audit Strip */
  .audit-grid {{
    display: grid;
    grid-template-columns: 1.5fr 1fr;
    gap: 28px;
    background: var(--surface);
    border: 1px solid var(--rule);
    padding: 22px 24px;
  }}
  .audit-lead {{
    font-family: var(--serif);
    font-size: 19px;
    line-height: 1.42;
    margin: 0 0 12px;
    color: var(--ink);
  }}
  .audit-lead em {{
    font-style: normal;
    border-bottom: 2px solid var(--oxblood);
    padding-bottom: 1px;
  }}
  .tag {{
    display: inline-block;
    font-family: var(--mono);
    font-size: 10.5px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    padding: 2px 7px;
    border: 1px solid var(--rule);
    color: var(--ink-2);
    border-radius: 2px;
  }}
  .tag-high {{ border-color: var(--pine); color: var(--pine); }}
  .tag-medium {{ border-color: var(--ochre); color: var(--ochre); }}
  .tag-low {{ border-color: var(--oxblood); color: var(--oxblood); }}
  .tag-ess {{ border-color: var(--petrol); color: var(--petrol); margin-left: 6px; }}

  .weights-col {{
    border-left: 1px solid var(--rule);
    padding-left: 24px;
    display: flex;
    flex-direction: column;
    justify-content: center;
  }}
  .w-row {{
    display: grid;
    grid-template-columns: 122px 1fr 78px;
    align-items: center;
    gap: 10px;
    margin: 5px 0;
    font-size: 12.5px;
  }}
  .w-track {{
    height: 7px;
    background: var(--surface-alt);
    overflow: hidden;
  }}
  .w-fill {{ height: 100%; }}
  .w-val {{
    font-family: var(--mono);
    font-size: 11.5px;
    text-align: right;
    color: var(--ink-2);
  }}
  details.method {{
    margin-top: 12px;
    font-size: 12.5px;
    color: var(--muted);
  }}
  details.method summary {{
    cursor: pointer;
    font-family: var(--mono);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--ink-2);
  }}
  details.method p {{ margin: 8px 0 0; }}

  /* 02. Priority Ledger (3 editorial columns separated by hairlines) */
  .ledger-3 {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    background: var(--surface);
    border: 1px solid var(--rule);
  }}
  .ledger-item {{
    padding: 20px 22px;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 14px;
    transition: background .12s;
  }}
  .ledger-item + .ledger-item {{
    border-left: 1px solid var(--rule);
  }}
  .ledger-item:hover {{
    background: var(--surface-alt);
  }}
  .li-head {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
  }}
  .li-score {{
    font-family: var(--mono);
    font-size: 26px;
    font-weight: 700;
    line-height: 1;
    font-variant-numeric: tabular-nums;
  }}
  .li-file {{
    font-family: var(--mono);
    font-size: 13.5px;
    font-weight: 700;
    margin-top: 6px;
    word-break: break-all;
  }}
  .li-dir {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--muted);
  }}
  .li-metrics {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 8px 12px;
    padding: 10px 0;
    border-top: 1px solid var(--rule);
    border-bottom: 1px solid var(--rule);
    font-size: 12px;
  }}
  .li-metrics span {{ color: var(--muted); display: block; font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.05em; }}
  .li-metrics b {{ font-family: var(--mono); font-size: 13px; color: var(--ink); }}
  .li-action {{
    font-size: 12.5px;
    color: var(--ink-2);
    line-height: 1.5;
  }}
  .li-action strong {{
    display: block;
    font-family: var(--mono);
    font-size: 10.5px;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--ink);
    margin-bottom: 3px;
  }}

  /* 03. Diagnostics */
  .diag-grid {{
    display: grid;
    grid-template-columns: 1.25fr 1fr;
    gap: 20px;
  }}
  .panel {{
    background: var(--surface);
    border: 1px solid var(--rule);
    padding: 20px 22px;
  }}
  .panel h3 {{
    margin: 0 0 3px;
    font-size: 15px;
    font-weight: 700;
  }}
  .panel .p-sub {{
    margin: 0 0 14px;
    font-size: 12.5px;
    color: var(--muted);
  }}
  svg.chart {{
    width: 100%;
    height: 360px;
    display: block;
  }}
  .bond-list {{
    margin-top: 12px;
    border-top: 1px solid var(--rule);
  }}
  .bond-row {{
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 10px;
    align-items: center;
    padding: 8px 0;
    border-bottom: 1px solid var(--rule);
    font-size: 12px;
  }}
  .bond-row:last-child {{ border-bottom: none; }}
  .bond-files {{
    font-family: var(--mono);
    font-size: 11.5px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }}
  .bond-right {{
    display: flex;
    align-items: center;
    gap: 8px;
    font-family: var(--mono);
    font-size: 11.5px;
  }}
  .bond-bar {{
    width: 58px;
    height: 5px;
    background: var(--surface-alt);
  }}
  .bond-bar > div {{ height: 100%; background: var(--pine); }}

  /* 04. Module Index Table */
  .toolbar {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 14px;
  }}
  input.search {{
    width: min(360px, 100%);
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
    text-transform: uppercase;
    letter-spacing: 0.05em;
    cursor: pointer;
    border-radius: 2px;
  }}
  .tab.active {{
    background: var(--ink);
    border-color: var(--ink);
    color: var(--surface);
  }}
  .table-wrap {{
    background: var(--surface);
    border: 1px solid var(--rule);
    overflow-x: auto;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }}
  th, td {{
    text-align: left;
    padding: 10px 12px;
    border-bottom: 1px solid var(--rule);
  }}
  th {{
    font-family: var(--mono);
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
    background: var(--surface-alt);
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
  }}
  th:hover {{ color: var(--ink); }}
  td.num, th.num {{
    text-align: right;
    font-family: var(--mono);
    font-variant-numeric: tabular-nums;
  }}
  tbody tr {{ cursor: pointer; }}
  tbody tr:hover {{ background: var(--surface-alt); }}
  tbody tr:last-child td {{ border-bottom: none; }}
  .score-inline {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }}
  .sbar {{
    width: 44px;
    height: 5px;
    background: var(--surface-alt);
  }}
  .sbar > div {{ height: 100%; }}
  .swatch {{
    display: inline-block;
    width: 8px;
    height: 8px;
    margin-right: 7px;
    vertical-align: middle;
  }}
  code {{ font-family: var(--mono); font-size: 12px; }}

  /* Inspector Drawer */
  .backdrop {{
    position: fixed; inset: 0; background: rgba(15, 14, 12, 0.45);
    opacity: 0; pointer-events: none; transition: opacity .18s; z-index: 90;
  }}
  .backdrop.open {{ opacity: 1; pointer-events: auto; }}
  .drawer {{
    position: fixed; top: 0; right: 0; height: 100vh; width: min(460px, 92vw);
    background: var(--surface); border-left: 2px solid var(--rule-strong);
    padding: 26px 24px; transform: translateX(100%); transition: transform .2s ease;
    z-index: 100; overflow-y: auto;
  }}
  .drawer.open {{ transform: translateX(0); }}
  .drawer-close {{
    float: right; background: transparent; border: 1px solid var(--rule);
    color: var(--ink); width: 30px; height: 30px; cursor: pointer; font-family: var(--mono);
  }}
  .d-kv {{
    display: grid; grid-template-columns: 1fr 1fr; border-top: 1px solid var(--rule);
    border-left: 1px solid var(--rule); margin: 16px 0;
  }}
  .d-kv > div {{
    padding: 10px 12px; border-right: 1px solid var(--rule); border-bottom: 1px solid var(--rule);
  }}
  .d-kv .k {{ font-family: var(--mono); font-size: 10px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; }}
  .d-kv .v {{ font-family: var(--mono); font-size: 16px; font-weight: 700; margin-top: 2px; }}
  .pm-row {{ margin: 10px 0; }}
  .pm-head {{ display: flex; justify-content: space-between; font-size: 12.5px; margin-bottom: 4px; }}
  .pm-track {{ height: 6px; background: var(--surface-alt); }}
  .pm-fill {{ height: 100%; }}

  /* Tooltip */
  .tooltip {{
    position: fixed; pointer-events: none; background: var(--surface);
    border: 1px solid var(--rule-strong); color: var(--ink);
    padding: 9px 11px; font-size: 12px; max-width: 330px;
    opacity: 0; transition: opacity .08s; z-index: 120;
  }}

  @media (max-width: 960px) {{
    .audit-grid, .ledger-3, .diag-grid {{ grid-template-columns: 1fr; }}
    .weights-col {{ border-left: none; border-top: 1px solid var(--rule); padding-left: 0; padding-top: 16px; }}
    .ledger-item + .ledger-item {{ border-left: none; border-top: 1px solid var(--rule); }}
  }}
</style>
</head>
<body>
<div class="page">
  <header class="masthead">
    <div>
      <div class="kicker">Usury Technical Debt Audit</div>
      <h1>{safe_title}</h1>
    </div>
    <div class="masthead-right">
      <div class="meta-line" id="headerMeta"></div>
      <button class="toggle-btn" id="themeBtn" type="button">Dark ink mode</button>
    </div>
  </header>

  <section class="audit-grid" id="auditSection"></section>

  <div class="sec-bar">
    <h2><span class="sec-num">01</span>Priority Ledger — Start Here</h2>
    <span class="sec-note">Click any entry to inspect its 4-pillar percentiles &amp; coupled partners</span>
  </div>
  <section class="ledger-3" id="ledgerGrid"></section>

  <div class="sec-bar">
    <h2><span class="sec-num">02</span>Structural &amp; Temporal Diagnostics</h2>
    <span class="sec-note">Where churn intersects complexity, and which modules secretly move together</span>
  </div>
  <section class="diag-grid">
    <div class="panel">
      <h3>Risk Quadrants</h3>
      <p class="p-sub">Churn (log scale) vs. peak function cognitive complexity. Dot radius scales with co-changes.</p>
      <svg id="scatterSvg" class="chart" viewBox="0 0 640 360"></svg>
    </div>
    <div class="panel">
      <h3>Temporal Change-Coupling</h3>
      <p class="p-sub">Files that repeatedly change in the same commits. Hover a node to isolate its cluster.</p>
      <svg id="graphSvg" class="chart" viewBox="0 0 540 245" style="height:240px;"></svg>
      <div class="bond-list" id="bondList"></div>
    </div>
  </section>

  <div class="sec-bar">
    <h2><span class="sec-num">03</span>Complete Module Index</h2>
    <span class="sec-note">Hover headers for metric definitions &bull; Click any row to open inspector</span>
  </div>
  <div class="toolbar">
    <input id="searchInput" class="search" type="search" placeholder="Filter by path or diagnosis..." />
    <div class="tabs" id="filterTabs"></div>
  </div>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th data-col="rank" title="Calibrated priority rank">#</th>
          <th data-col="path">Module</th>
          <th class="num" data-col="score" title="Calibrated 0-100 risk score using this repo's learned weights">Score</th>
          <th class="num" data-col="commits" title="Total non-merge commits touching this file">Commits</th>
          <th class="num" data-col="fixes" title="Commits mentioning fix/bug/revert/regression">Fixes</th>
          <th class="num" data-col="reworkRate" title="% of added lines deleted/rewritten within 14 days">Rework</th>
          <th class="num" data-col="maxFnCog" title="Cognitive complexity of the single worst function">MaxFn</th>
          <th class="num" data-col="cochanges" title="Total co-change occurrences with strongly coupled files">Co-chg</th>
          <th data-col="driver" title="Pillar where this module stands out most relative to the repo">Diagnosis</th>
        </tr>
      </thead>
      <tbody id="tableBody"></tbody>
    </table>
  </div>
</div>

<div class="backdrop" id="backdrop"></div>
<aside class="drawer" id="drawer" aria-hidden="true">
  <button class="drawer-close" id="drawerClose" type="button" aria-label="Close">&times;</button>
  <div id="drawerContent"></div>
</aside>
<div class="tooltip" id="tooltip"></div>

<script>
const DATA = {data_json};
const PILLARS = [
  {{ key: "movement", label: "Movement", cssVar: "--petrol" }},
  {{ key: "complexity_peak", label: "Complexity", cssVar: "--oxblood" }},
  {{ key: "social_friction", label: "Coordination", cssVar: "--ochre" }},
  {{ key: "blast_radius", label: "Coupling", cssVar: "--pine" }},
];
const PILLAR_BY_KEY = Object.fromEntries(PILLARS.map(p => [p.key, p]));

function cssColor(varName) {{
  return getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
}}
function scoreColorVar(score) {{
  if (score >= 80) return "--oxblood";
  if (score >= 60) return "--ochre";
  return "--petrol";
}}
function splitPath(fullPath) {{
  const idx = fullPath.lastIndexOf("/");
  return idx === -1 ? {{ dir: ".", name: fullPath }} : {{ dir: fullPath.slice(0, idx), name: fullPath.slice(idx + 1) }};
}}

const tt = document.getElementById("tooltip");
function showTip(ev, content) {{
  tt.innerHTML = content;
  tt.style.opacity = "1";
  tt.style.left = Math.min(ev.clientX + 14, window.innerWidth - 350) + "px";
  tt.style.top = Math.min(ev.clientY + 14, window.innerHeight - 160) + "px";
}}
function hideTip() {{ tt.style.opacity = "0"; }}

// Header
const c = DATA.calibration;
document.getElementById("headerMeta").textContent =
  `v${{DATA.version}} / ${{DATA.totalCommits.toLocaleString()}} commits / ${{DATA.files.length}} modules / ${{DATA.elapsedMs}} ms`;

// 01. Audit Strip
const domKey = Object.keys(c.weights).sort((a, b) => c.weights[b] - c.weights[a])[0];
const leadCopy = c.confidence === "low"
  ? "History sample is small — weights stay close to a conservative prior to prevent overfitting."
  : `In historical backtesting, the top 20% of modules captured <em>${{c.top20Capture}}% of future bug fixes</em> (vs. ${{c.astOnlyCapture}}% for static AST alone). Dominant cost driver: <em>${{PILLAR_BY_KEY[domKey].label}}</em>.`;

const weightsRows = PILLARS.map(p => `
  <div class="w-row">
    <span><span class="swatch" style="background:var(${{p.cssVar}})"></span>${{p.label}}</span>
    <div class="w-track"><div class="w-fill" style="width:${{c.weights[p.key]}}%;background:var(${{p.cssVar}})"></div></div>
    <span class="w-val">${{c.weights[p.key]}}% · ρ${{c.rhos[p.key] >= 0 ? "+" : ""}}${{c.rhos[p.key].toFixed(2)}}</span>
  </div>
`).join("");

document.getElementById("auditSection").innerHTML = `
  <div>
    <p class="audit-lead">${{leadCopy}}</p>
    <span class="tag tag-${{c.confidence}}">Self-Audit: ${{c.confidence}} confidence</span>
    <details class="method">
      <summary>Calibration methodology (T1 &rarr; T2)</summary>
      <p>
        Split chronologically into <b>T1 (${{c.t1Commits}} commits)</b> and <b>T2 (${{c.t2Commits}} commits)</b> across <b>N=${{c.sampleSize}}</b> production files (${{c.t2Fixes}} real T2 fixes${{c.prEnriched ? " + GitHub PR review friction" : ""}}).
        AST snapshots at the T1/T2 boundary were read via <code>git cat-file --batch</code> with zero future leakage.
        Out-of-sample rank correlation: <b>ρ=${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}}</b>, Empirical Bayes shrinkage <b>λ=${{c.shrinkageLambda}}</b>.
      </p>
    </details>
  </div>
  <div class="weights-col">
    <div class="kicker" style="margin-bottom:8px;">Learned 4-Pillar Weights</div>
    ${{weightsRows}}
  </div>
`;

// Drawer
const drawer = document.getElementById("drawer");
const backdrop = document.getElementById("backdrop");
function openDrawer(f) {{
  const scVar = scoreColorVar(f.score);
  const pHtml = PILLARS.map(p => `
    <div class="pm-row">
      <div class="pm-head">
        <span><span class="swatch" style="background:var(${{p.cssVar}})"></span>${{p.label}}</span>
        <b style="font-family:var(--mono)">p${{Math.round(f.pillars[p.key])}}</b>
      </div>
      <div class="pm-track"><div class="pm-fill" style="width:${{f.pillars[p.key]}}%;background:var(${{p.cssVar}})"></div></div>
    </div>
  `).join("");

  const partnersHtml = f.partners.length
    ? f.partners.map(pt => `
        <div class="bond-row">
          <span class="bond-files" title="${{pt.partner}}">${{pt.partner}}</span>
          <span class="bond-right" style="color:var(--pine)"><b>${{pt.conf}}%</b> (${{pt.coChanges}}x)</span>
        </div>`).join("")
    : `<div style="font-size:12.5px;color:var(--muted)">No strong temporal coupling partners detected.</div>`;

  document.getElementById("drawerContent").innerHTML = `
    <div class="kicker">Rank #${{f.rank}} / ${{f.lang}} ${{f.essential ? '<span class="tag tag-ess">essential</span>' : ''}}</div>
    <h3 style="margin:6px 0 8px;font-family:var(--mono);font-size:14.5px;word-break:break-all;">${{f.path}}</h3>
    <div style="font-family:var(--mono);font-size:13px;color:var(${{scVar}});font-weight:700;margin-bottom:14px;">
      Score ${{f.score}} — ${{f.diagnosis}}
    </div>
    <div style="background:var(--surface-alt);border-left:3px solid var(${{PILLAR_BY_KEY[f.driver].cssVar}});padding:11px 13px;font-size:12.5px;color:var(--ink-2);">
      <div class="kicker" style="color:var(--ink);margin-bottom:4px;">Suggested Move</div>
      ${{f.action}}
    </div>
    <div class="d-kv">
      <div><div class="k">Commits / Churn</div><div class="v">${{f.commits}} <span style="font-size:11.5px;color:var(--muted)">(${{f.churn.toLocaleString()}}L)</span></div></div>
      <div><div class="k">Fix Commits</div><div class="v">${{f.fixes}} <span style="font-size:11.5px;color:var(--muted)">(${{f.fixRatio}}%)</span></div></div>
      <div><div class="k">Early Rework (&le;14d)</div><div class="v">${{f.reworkRate}}%</div></div>
      <div><div class="k">Worst Function</div><div class="v">${{f.maxFnCog}} <span style="font-size:11.5px;color:var(--muted)">(${{f.maxFnLines}}L)</span></div></div>
      <div><div class="k">Authors</div><div class="v">${{f.authors}}</div></div>
      <div><div class="k">SLOC / Nesting</div><div class="v">${{f.sloc}} <span style="font-size:11.5px;color:var(--muted)">(d${{f.maxNesting}})</span></div></div>
    </div>
    <div class="kicker" style="margin:18px 0 8px;">4-Pillar Percentiles</div>
    ${{pHtml}}
    <div class="kicker" style="margin:20px 0 6px;">Co-Changing Partners</div>
    <div>${{partnersHtml}}</div>
  `;
  drawer.classList.add("open");
  backdrop.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");
}}
function closeDrawer() {{
  drawer.classList.remove("open");
  backdrop.classList.remove("open");
  drawer.setAttribute("aria-hidden", "true");
}}
document.getElementById("drawerClose").addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);
document.addEventListener("keydown", e => {{ if (e.key === "Escape") closeDrawer(); }});

// 02. Priority Ledger (Top 3)
const ledger = document.getElementById("ledgerGrid");
DATA.files.slice(0, 3).forEach(f => {{
  const sp = splitPath(f.path);
  const scVar = scoreColorVar(f.score);
  const el = document.createElement("article");
  el.className = "ledger-item";
  el.innerHTML = `
    <div>
      <div class="li-head">
        <div>
          <div class="kicker">No. 0${{f.rank}} · ${{f.diagnosis}} ${{f.essential ? '<span class="tag tag-ess">essential</span>' : ''}}</div>
          <div class="li-file">${{sp.name}}</div>
          <div class="li-dir">${{sp.dir}}</div>
        </div>
        <div class="li-score" style="color:var(${{scVar}})">${{Math.round(f.score)}}</div>
      </div>
      <div class="li-metrics" style="margin-top:14px;">
        <div><span>Fix commits</span><b>${{f.fixes}} (${{f.fixRatio}}%)</b></div>
        <div><span>14d rework</span><b>${{f.reworkRate}}%</b></div>
        <div><span>Worst function</span><b>${{f.maxFnCog}} cog</b></div>
        <div><span>Co-changes</span><b>${{f.cochanges}}</b></div>
      </div>
    </div>
    <div class="li-action">
      <strong>Action</strong>
      ${{f.action}}
    </div>
  `;
  el.addEventListener("click", () => openDrawer(f));
  ledger.appendChild(el);
}});

// Render Charts (re-invoked on theme switch so SVG colors match active theme)
function renderCharts() {{
  const ink = cssColor("--ink");
  const muted = cssColor("--muted");
  const rule = cssColor("--rule");
  const oxblood = cssColor("--oxblood");
  const oxTint = cssColor("--oxblood-tint");
  const pine = cssColor("--pine");
  const petrol = cssColor("--petrol");
  const surface = cssColor("--surface");

  // Scatter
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
      `<text x="${{W - pad.r - 6}}" y="${{pad.t + 14}}" fill="${{oxblood}}" font-family="ui-monospace,monospace" font-size="10" font-weight="700" text-anchor="end">DANGER ZONE — REFACTOR FIRST</text>`,
      `<text x="${{pad.l + 6}}" y="${{pad.t + 14}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="9.5" text-anchor="start">COMPLEX / STABLE</text>`,
      `<text x="${{W - pad.r - 6}}" y="${{H - pad.b - 8}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="9.5" text-anchor="end">ACTIVE / CLEAN</text>`,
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
      `<text x="13" y="${{H / 2}}" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="10.5" text-anchor="middle" transform="rotate(-90 13 ${{H / 2}})">PEAK FUNCTION COGNITIVE</text>`
    );

    [...files].reverse().forEach(f => {{
      const cx = sx(f.churn), cy = sy(f.maxFnCog);
      const r = 4.5 + 10.5 * Math.sqrt(f.cochanges / maxCo);
      const fill = cssColor(scoreColorVar(f.score));
      parts.push(`<circle data-rank="${{f.rank}}" cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="${{r.toFixed(1)}}" fill="${{fill}}" fill-opacity="0.78" stroke="${{surface}}" stroke-width="1.3" style="cursor:pointer"/>`);
    }});

    files.slice(0, 4).forEach((f, idx) => {{
      const cx = sx(f.churn), cy = sy(f.maxFnCog);
      const anchor = cx > W - 125 ? "end" : "start";
      const dx = cx > W - 125 ? -10 : 10;
      const dy = idx % 2 === 0 ? -8 : 13;
      parts.push(`<text x="${{(cx + dx).toFixed(1)}}" y="${{(cy + dy).toFixed(1)}}" fill="${{ink}}" font-family="ui-monospace,monospace" font-size="10" font-weight="600" text-anchor="${{anchor}}" style="pointer-events:none">${{splitPath(f.path).name}}</text>`);
    }});

    svg.innerHTML = parts.join("");
    const byRank = Object.fromEntries(files.map(f => [f.rank, f]));
    svg.querySelectorAll("circle").forEach(el => {{
      const f = byRank[Number(el.dataset.rank)];
      el.addEventListener("mousemove", ev => showTip(ev,
        `<b>#${{f.rank}} ${{f.path}}</b><br/>Score ${{f.score}} · ${{f.diagnosis}}<br/>` +
        `Churn ${{f.churn.toLocaleString()}}L (${{f.commits}} commits) · Fixes ${{f.fixes}} (${{f.fixRatio}}%)<br/>` +
        `Worst fn ${{f.maxFnCog}} cog · Co-changes ${{f.cochanges}}`
      ));
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("click", () => openDrawer(f));
    }});
  }}

  // Coupling Graph
  const gsvg = document.getElementById("graphSvg");
  const bondList = document.getElementById("bondList");
  const pairs = DATA.pairs.slice(0, 12);
  if (!pairs.length) {{
    gsvg.innerHTML = `<text x="270" y="122" fill="${{muted}}" font-family="ui-monospace,monospace" font-size="12" text-anchor="middle">No strong temporal coupling bonds detected.</text>`;
    return;
  }}

  const nodeSet = new Set();
  pairs.forEach(p => {{ nodeSet.add(p.a); nodeSet.add(p.b); }});
  const nodes = Array.from(nodeSet).slice(0, 10);
  const activeSet = new Set(nodes);
  const visPairs = pairs.filter(p => activeSet.has(p.a) && activeSet.has(p.b));

  const cx = 270, cy = 122, rx = 160, ry = 82;
  const pos = {{}};
  nodes.forEach((n, i) => {{
    const ang = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    pos[n] = {{ x: cx + rx * Math.cos(ang), y: cy + ry * Math.sin(ang), short: splitPath(n).name }};
  }});
  const maxCo = Math.max(...visPairs.map(p => p.coChanges), 1);

  let gparts = [];
  visPairs.forEach((p, idx) => {{
    const a = pos[p.a], b = pos[p.b];
    const w = 1.2 + 3.8 * (p.coChanges / maxCo);
    gparts.push(`<line class="edge" data-a="${{p.a}}" data-b="${{p.b}}" data-pidx="${{idx}}" x1="${{a.x.toFixed(1)}}" y1="${{a.y.toFixed(1)}}" x2="${{b.x.toFixed(1)}}" y2="${{b.y.toFixed(1)}}" stroke="${{pine}}" stroke-opacity="0.5" stroke-width="${{w.toFixed(1)}}" style="cursor:pointer;transition:opacity .12s"/>`);
  }});
  nodes.forEach(n => {{
    const p = pos[n];
    gparts.push(`<circle class="gnode" data-node="${{n}}" cx="${{p.x.toFixed(1)}}" cy="${{p.y.toFixed(1)}}" r="5.5" fill="${{petrol}}" stroke="${{surface}}" stroke-width="1.5" style="cursor:pointer;transition:opacity .12s"/>`);
    const anchor = p.x < cx - 16 ? "end" : (p.x > cx + 16 ? "start" : "middle");
    const dx = p.x < cx - 16 ? -10 : (p.x > cx + 16 ? 10 : 0);
    const dy = p.y < cy - 55 ? -10 : (p.y > cy + 55 ? 15 : 4);
    gparts.push(`<text x="${{(p.x + dx).toFixed(1)}}" y="${{(p.y + dy).toFixed(1)}}" fill="${{ink}}" font-family="ui-monospace,monospace" font-size="10" text-anchor="${{anchor}}" style="pointer-events:none">${{p.short}}</text>`);
  }});
  gsvg.innerHTML = gparts.join("");

  const edges = gsvg.querySelectorAll(".edge");
  const gnodes = gsvg.querySelectorAll(".gnode");
  const fileByPath = Object.fromEntries(DATA.files.map(f => [f.path, f]));

  edges.forEach(el => {{
    const p = visPairs[Number(el.dataset.pidx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>${{p.a}}</b> &harr; <b>${{p.b}}</b><br/>Co-changes: <b>${{p.coChanges}}</b><br/>P(B|A) ${{p.pBA}}% · P(A|B) ${{p.pAB}}%`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
  gnodes.forEach(el => {{
    const name = el.dataset.node;
    el.addEventListener("mouseenter", () => {{
      const conn = new Set([name]);
      edges.forEach(e => {{
        const hit = e.dataset.a === name || e.dataset.b === name;
        e.style.opacity = hit ? "0.95" : "0.08";
        if (hit) {{ conn.add(e.dataset.a); conn.add(e.dataset.b); }}
      }});
      gnodes.forEach(n => {{ n.style.opacity = conn.has(n.dataset.node) ? "1" : "0.18"; }});
    }});
    el.addEventListener("mousemove", ev => showTip(ev, `<b>${{name}}</b><br/>Click to inspect module`));
    el.addEventListener("mouseleave", () => {{
      edges.forEach(e => {{ e.style.opacity = "0.5"; }});
      gnodes.forEach(n => {{ n.style.opacity = "1"; }});
      hideTip();
    }});
    el.addEventListener("click", () => {{ if (fileByPath[name]) openDrawer(fileByPath[name]); }});
  }});

  bondList.innerHTML = DATA.pairs.slice(0, 6).map(p => {{
    const maxConf = Math.max(p.pBA, p.pAB);
    return `
      <div class="bond-row">
        <div class="bond-files" title="${{p.a}} <-> ${{p.b}}">${{splitPath(p.a).name}} &harr; ${{splitPath(p.b).name}} <span style="color:var(--muted)">(${{p.coChanges}}x)</span></div>
        <div class="bond-right">
          <div class="bond-bar"><div style="width:${{maxConf}}%"></div></div>
          <b style="color:var(--pine);min-width:34px;text-align:right">${{maxConf.toFixed(0)}}%</b>
        </div>
      </div>`;
  }}).join("");
}}

// Theme switch
const themeBtn = document.getElementById("themeBtn");
themeBtn.addEventListener("click", () => {{
  const root = document.documentElement;
  const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
  root.setAttribute("data-theme", next);
  themeBtn.textContent = next === "light" ? "Dark ink mode" : "Paper light mode";
  renderCharts();
}});

// 03. Table + Tabs
let activeDriver = "all", sortCol = "score", sortAsc = false;
const tabDefs = [
  {{ id: "all", label: "All" }},
  ...PILLARS.map(p => ({{ id: p.key, label: p.label }})),
];
const tabsEl = document.getElementById("filterTabs");
tabDefs.forEach(def => {{
  const b = document.createElement("button");
  b.type = "button";
  b.className = "tab" + (def.id === "all" ? " active" : "");
  b.textContent = def.label;
  b.addEventListener("click", () => {{
    activeDriver = def.id;
    tabsEl.querySelectorAll(".tab").forEach(x => x.classList.remove("active"));
    b.classList.add("active");
    renderTable();
  }});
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
    const scVar = scoreColorVar(f.score);
    const drVar = PILLAR_BY_KEY[f.driver].cssVar;
    return `
      <tr data-rank="${{f.rank}}">
        <td style="font-family:var(--mono);color:var(--muted)">${{String(f.rank).padStart(2, "0")}}</td>
        <td><code>${{f.path}}</code>${{f.essential ? '<span class="tag tag-ess">essential</span>' : ''}}</td>
        <td class="num">
          <span class="score-inline">
            <span class="sbar"><div style="width:${{f.score}}%;background:var(${{scVar}})"></div></span>
            <b style="color:var(${{scVar}});min-width:30px;">${{f.score}}</b>
          </span>
        </td>
        <td class="num">${{f.commits}}</td>
        <td class="num">${{f.fixes}} <span style="color:var(--muted)">(${{f.fixRatio}}%)</span></td>
        <td class="num">${{f.reworkRate}}%</td>
        <td class="num">${{f.maxFnCog}}</td>
        <td class="num">${{f.cochanges}}</td>
        <td><span class="swatch" style="background:var(${{drVar}})"></span>${{f.diagnosis}}</td>
      </tr>`;
  }}).join("");

  const byRank = Object.fromEntries(DATA.files.map(f => [f.rank, f]));
  tbody.querySelectorAll("tr").forEach(tr => {{
    tr.addEventListener("click", () => openDrawer(byRank[Number(tr.dataset.rank)]));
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
