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
            "Complex Bottleneck",
            (
                f"Break down the worst function ({f.max_func_cognitive} cognitive complexity, "
                f"{f.max_func_lines} lines) before the next feature touches this file."
            ),
        )
    if p == "blast_radius":
        if top_partner:
            partner_path, conf, co = top_partner
            return (
                "Hidden Coupling Hub",
                (
                    f"Frequently drags `{partner_path}` ({conf:.0f}% of commits, {co}x). "
                    "Extract a narrower boundary/interface to stop ripple edits."
                ),
            )
        return (
            "Hidden Coupling Hub",
            (
                f"{f.in_coupled_partners} other modules regularly change with this file "
                f"({f.coupling_cochanges} co-changes). Stabilize its public contract."
            ),
        )
    if p == "social_friction":
        return (
            "Coordination Bottleneck",
            (
                f"Touched by {f.authors} distinct authors with {f.early_rework_rate*100:.0f}% early rework. "
                "Split responsibilities so parallel PRs stop colliding here."
            ),
        )
    return (
        "High-Churn Hotspot",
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
    Genera un reporte HTML autocontenido (cero CDNs, funciona 100% offline) diseñado para
    que cualquier dev entienda en 10 segundos:
    1) Donde empezar hoy (Top 3 Action Cards en lenguaje humano)
    2) Si puede confiar en la calibracion (Self-Audit sin jerga opaca)
    3) Donde estan los cuadrantes de riesgo (Scatter con zonas etiquetadas)
    4) Que modulos estan pegados en secreto (Red de acoplamiento + barras de confianza)
    5) Inspector lateral al hacer clic en cualquier archivo
    """
    # Mapeamos el socio mas fuerte por archivo para dar recomendaciones concretas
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
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Usury — {safe_title} Technical Debt Report</title>
<style>
  :root {{
    --bg: #090d14;
    --surface: #111824;
    --surface-2: #161f2e;
    --surface-3: #1d293d;
    --border: #243248;
    --text: #edf2fa;
    --text-soft: #b8c6db;
    --muted: #7f92ad;
    --accent: #38bdf8;
    --accent-soft: rgba(56, 189, 248, 0.14);
    --danger: #fb7185;
    --danger-soft: rgba(251, 113, 133, 0.14);
    --warn: #fbbf24;
    --warn-soft: rgba(251, 191, 36, 0.14);
    --ok: #34d399;
    --ok-soft: rgba(52, 211, 153, 0.14);
    --purple: #a78bfa;
    --purple-soft: rgba(167, 139, 250, 0.14);
    --shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
  }}
  [data-theme="light"] {{
    --bg: #f6f8fb;
    --surface: #ffffff;
    --surface-2: #f1f5f9;
    --surface-3: #e2e8f0;
    --border: #d8e1ec;
    --text: #0f172a;
    --text-soft: #334155;
    --muted: #64748b;
    --accent: #0284c7;
    --accent-soft: rgba(2, 132, 199, 0.12);
    --danger: #e11d48;
    --danger-soft: rgba(225, 29, 72, 0.10);
    --warn: #d97706;
    --warn-soft: rgba(217, 119, 6, 0.12);
    --ok: #059669;
    --ok-soft: rgba(5, 150, 105, 0.12);
    --purple: #7c3aed;
    --purple-soft: rgba(124, 58, 237, 0.11);
    --shadow: 0 10px 28px rgba(15, 23, 42, 0.08);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{ max-width: 1360px; margin: 0 auto; padding: 28px 24px 80px; }}
  header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 16px; padding-bottom: 20px; margin-bottom: 24px; border-bottom: 1px solid var(--border);
  }}
  .brand {{ display: flex; align-items: center; gap: 12px; }}
  .logo {{
    width: 36px; height: 36px; border-radius: 10px; display: grid; place-items: center;
    background: linear-gradient(135deg, var(--accent), var(--purple));
    color: #fff; font-weight: 800; font-size: 18px; letter-spacing: -0.04em;
  }}
  .brand h1 {{ margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.02em; }}
  .brand .sub {{ font-size: 13px; color: var(--muted); }}
  .header-actions {{ display: flex; align-items: center; gap: 10px; }}
  .btn {{
    background: var(--surface); border: 1px solid var(--border); color: var(--text-soft);
    padding: 7px 12px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer;
    transition: border-color .15s, background .15s;
  }}
  .btn:hover {{ border-color: var(--accent); color: var(--text); }}

  /* Trust / Audit Banner */
  .audit-banner {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
    padding: 18px 20px; margin-bottom: 24px; box-shadow: var(--shadow);
  }}
  .audit-top {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 16px;
  }}
  .audit-headline {{ font-size: 15px; color: var(--text); max-width: 780px; }}
  .audit-headline strong {{ color: var(--accent); }}
  .pill {{
    display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px;
    border-radius: 999px; font-size: 11px; font-weight: 700; letter-spacing: 0.03em;
  }}
  .pill-high {{ background: var(--ok-soft); color: var(--ok); }}
  .pill-medium {{ background: var(--warn-soft); color: var(--warn); }}
  .pill-low {{ background: var(--danger-soft); color: var(--danger); }}
  .pill-ess {{ background: var(--purple-soft); color: var(--purple); }}
  .weights-strip {{
    display: flex; height: 10px; border-radius: 999px; overflow: hidden;
    background: var(--surface-2); margin: 14px 0 10px; gap: 2px;
  }}
  .weights-legend {{ display: flex; flex-wrap: wrap; gap: 18px; font-size: 12.5px; color: var(--text-soft); }}
  .dot {{ display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }}
  details.methodology {{ margin-top: 12px; font-size: 12.5px; color: var(--muted); }}
  details.methodology summary {{ cursor: pointer; color: var(--accent); font-weight: 600; }}
  details.methodology p {{ margin: 8px 0 0; max-width: 920px; }}

  /* Section Titles */
  .section-head {{
    display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap;
    gap: 8px; margin: 28px 0 14px;
  }}
  .section-head h2 {{ margin: 0; font-size: 17px; font-weight: 700; letter-spacing: -0.01em; }}
  .section-head span {{ font-size: 12.5px; color: var(--muted); }}

  /* Top 3 Action Cards */
  .action-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px;
  }}
  .action-card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
    padding: 18px; cursor: pointer; transition: transform .15s, border-color .15s;
    display: flex; flex-direction: column; justify-content: space-between; gap: 14px;
  }}
  .action-card:hover {{ transform: translateY(-2px); border-color: var(--accent); }}
  .ac-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }}
  .ac-rank {{ font-size: 11px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; }}
  .ac-file {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 13.5px; font-weight: 700; word-break: break-all; margin-top: 2px; }}
  .ac-dir {{ font-size: 11.5px; color: var(--muted); }}
  .score-ring {{
    min-width: 52px; height: 52px; border-radius: 12px; display: grid; place-items: center;
    font-size: 18px; font-weight: 800; font-variant-numeric: tabular-nums;
  }}
  .ac-stats {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .stat-chip {{
    background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px;
    padding: 4px 9px; font-size: 11.5px; color: var(--text-soft);
  }}
  .stat-chip b {{ color: var(--text); }}
  .ac-advice {{
    background: var(--surface-2); border-left: 3px solid var(--accent); border-radius: 0 8px 8px 0;
    padding: 9px 11px; font-size: 12.5px; color: var(--text-soft);
  }}
  .ac-advice b {{ color: var(--text); display: block; margin-bottom: 2px; font-size: 12px; }}

  /* Charts */
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(520px, 1fr)); gap: 18px; }}
  .card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 18px;
  }}
  .card-title {{ margin: 0 0 4px; font-size: 15px; font-weight: 700; }}
  .card-sub {{ margin: 0 0 14px; font-size: 12.5px; color: var(--muted); }}
  svg.chart {{
    width: 100%; height: 370px; display: block; background: var(--surface-2);
    border-radius: 10px; border: 1px solid var(--border);
  }}
  .bond-list {{ margin-top: 14px; display: grid; gap: 8px; max-height: 185px; overflow-y: auto; }}
  .bond-row {{
    display: grid; grid-template-columns: 1fr auto; gap: 8px; align-items: center;
    background: var(--surface-2); padding: 8px 10px; border-radius: 8px; font-size: 12px;
  }}
  .bond-files {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .bond-bar-wrap {{ display: flex; align-items: center; gap: 8px; min-width: 135px; justify-content: flex-end; }}
  .bond-bar {{ width: 64px; height: 6px; border-radius: 99px; background: var(--surface-3); overflow: hidden; }}
  .bond-bar > div {{ height: 100%; background: var(--purple); }}

  /* Table */
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; align-items: center; }}
  input.search {{
    flex: 1; min-width: 240px; background: var(--surface-2); border: 1px solid var(--border);
    color: var(--text); padding: 8px 12px; border-radius: 9px; font-size: 13px;
  }}
  input.search:focus {{ outline: none; border-color: var(--accent); }}
  .filter-pills {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .fpill {{
    background: var(--surface-2); border: 1px solid var(--border); color: var(--text-soft);
    padding: 6px 11px; border-radius: 999px; font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  .fpill.active {{ background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 10px 10px; border-bottom: 1px solid var(--border); }}
  th {{
    color: var(--muted); font-weight: 600; font-size: 12px; cursor: pointer; user-select: none;
    white-space: nowrap;
  }}
  th:hover {{ color: var(--accent); }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tbody tr {{ cursor: pointer; transition: background .1s; }}
  tbody tr:hover {{ background: var(--accent-soft); }}
  .score-cell {{ display: flex; align-items: center; justify-content: flex-end; gap: 8px; }}
  .mini-bar {{ width: 48px; height: 6px; border-radius: 99px; background: var(--surface-3); overflow: hidden; }}
  .mini-bar > div {{ height: 100%; border-radius: 99px; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }}

  /* Detail Drawer */
  .drawer-backdrop {{
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.55); opacity: 0; pointer-events: none;
    transition: opacity .2s; z-index: 90;
  }}
  .drawer-backdrop.open {{ opacity: 1; pointer-events: auto; }}
  .drawer {{
    position: fixed; top: 0; right: 0; height: 100vh; width: min(470px, 92vw);
    background: var(--surface); border-left: 1px solid var(--border); padding: 24px;
    transform: translateX(100%); transition: transform .22s ease; z-index: 100;
    overflow-y: auto; box-shadow: -12px 0 40px rgba(0, 0, 0, 0.45);
  }}
  .drawer.open {{ transform: translateX(0); }}
  .drawer-close {{
    float: right; background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
    width: 32px; height: 32px; border-radius: 8px; cursor: pointer; font-size: 16px;
  }}
  .pillar-meter {{ margin: 10px 0; }}
  .pm-head {{ display: flex; justify-content: space-between; font-size: 12.5px; margin-bottom: 4px; }}
  .pm-track {{ height: 8px; background: var(--surface-2); border-radius: 99px; overflow: hidden; }}
  .pm-fill {{ height: 100%; border-radius: 99px; }}
  .kv-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 16px 0; }}
  .kv {{ background: var(--surface-2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; }}
  .kv .k {{ font-size: 11px; color: var(--muted); text-transform: uppercase; }}
  .kv .v {{ font-size: 17px; font-weight: 700; margin-top: 2px; }}

  /* Floating Tooltip */
  .tooltip {{
    position: fixed; pointer-events: none; background: var(--surface); border: 1px solid var(--accent);
    color: var(--text); border-radius: 10px; padding: 10px 12px; font-size: 12px; max-width: 340px;
    box-shadow: var(--shadow); opacity: 0; transition: opacity .1s; z-index: 120;
  }}
  @media (max-width: 640px) {{
    .grid-2 {{ grid-template-columns: 1fr; }}
    .action-grid {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="logo">U</div>
      <div>
        <h1>{safe_title}</h1>
        <div class="sub" id="headerMeta"></div>
      </div>
    </div>
    <div class="header-actions">
      <button class="btn" id="themeBtn" type="button">Switch to Light</button>
    </div>
  </header>

  <section class="audit-banner" id="auditBanner"></section>

  <div class="section-head">
    <h2>Start Here — Top Priority Hotspots</h2>
    <span>Click any card to inspect its 4-pillar breakdown &amp; coupled files</span>
  </div>
  <section class="action-grid" id="actionGrid"></section>

  <div class="section-head">
    <h2>Visual Diagnostics</h2>
    <span>Where churn meets structural complexity, and which files secretly change together</span>
  </div>
  <section class="grid-2">
    <div class="card">
      <h3 class="card-title">Risk Quadrants (Churn vs. Worst Function Complexity)</h3>
      <p class="card-sub">Bubble size = temporal co-changes. Top-right files hurt every sprint; click any dot to inspect.</p>
      <svg id="scatterSvg" class="chart" viewBox="0 0 640 370"></svg>
    </div>
    <div class="card">
      <h3 class="card-title">Hidden Temporal Coupling</h3>
      <p class="card-sub">Files that repeatedly change in the same commits. Hover a node to isolate its cluster.</p>
      <svg id="graphSvg" class="chart" viewBox="0 0 640 370" style="height:255px;"></svg>
      <div class="bond-list" id="bondList"></div>
    </div>
  </section>

  <div class="section-head">
    <h2>All Tracked Modules</h2>
    <span>Hover column headers for definitions &bull; Click any row for full file inspector</span>
  </div>
  <section class="card">
    <div class="toolbar">
      <input id="searchInput" class="search" type="search" placeholder="Filter by file path or diagnosis..." />
      <div class="filter-pills" id="filterPills"></div>
    </div>
    <div style="overflow-x:auto;">
      <table>
        <thead>
          <tr>
            <th data-col="rank" title="Calibrated priority rank">#</th>
            <th data-col="path">File</th>
            <th class="num" data-col="score" title="Calibrated 0-100 risk score using this repo's learned weights">Score</th>
            <th class="num" data-col="commits" title="Total non-merge commits touching this file">Commits</th>
            <th class="num" data-col="fixes" title="Commits mentioning fix/bug/revert/regression">Fixes</th>
            <th class="num" data-col="reworkRate" title="% of added lines rewritten/deleted within 14 days">Rework</th>
            <th class="num" data-col="maxFnCog" title="Cognitive complexity of the single hardest function in the file">MaxFnCog</th>
            <th class="num" data-col="cochanges" title="Total co-change occurrences with strongly coupled files">CoChanges</th>
            <th data-col="driver" title="The pillar where this file ranks highest relative to the repo">Primary Driver</th>
          </tr>
        </thead>
        <tbody id="tableBody"></tbody>
      </table>
    </div>
  </section>
</div>

<div class="drawer-backdrop" id="drawerBackdrop"></div>
<aside class="drawer" id="drawer" aria-hidden="true">
  <button class="drawer-close" id="drawerClose" type="button" aria-label="Close">&times;</button>
  <div id="drawerContent"></div>
</aside>
<div class="tooltip" id="tooltip"></div>

<script>
const DATA = {data_json};
const PILLAR_COLORS = {{
  movement: "#38bdf8",
  complexity_peak: "#fb7185",
  social_friction: "#fbbf24",
  blast_radius: "#a78bfa",
}};
const PILLAR_LABELS = {{
  movement: "Movement (Churn)",
  complexity_peak: "Complexity Peak",
  social_friction: "Social Friction",
  blast_radius: "Blast Radius",
}};

// Theme toggle
const themeBtn = document.getElementById("themeBtn");
themeBtn.addEventListener("click", () => {{
  const root = document.documentElement;
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  root.setAttribute("data-theme", next);
  themeBtn.textContent = next === "dark" ? "Switch to Light" : "Switch to Dark";
}});

// Tooltip helpers
const tt = document.getElementById("tooltip");
function showTip(ev, content) {{
  tt.innerHTML = content;
  tt.style.opacity = "1";
  const x = Math.min(ev.clientX + 14, window.innerWidth - 360);
  const y = Math.min(ev.clientY + 14, window.innerHeight - 170);
  tt.style.left = x + "px";
  tt.style.top = y + "px";
}}
function hideTip() {{ tt.style.opacity = "0"; }}

function scoreTone(score) {{
  if (score >= 80) return {{ fg: "var(--danger)", bg: "var(--danger-soft)", hex: "#fb7185" }};
  if (score >= 60) return {{ fg: "var(--warn)", bg: "var(--warn-soft)", hex: "#fbbf24" }};
  return {{ fg: "var(--accent)", bg: "var(--accent-soft)", hex: "#38bdf8" }};
}}

function splitPath(fullPath) {{
  const idx = fullPath.lastIndexOf("/");
  if (idx === -1) return {{ dir: ".", name: fullPath }};
  return {{ dir: fullPath.slice(0, idx), name: fullPath.slice(idx + 1) }};
}}

// Header
const c = DATA.calibration;
document.getElementById("headerMeta").textContent =
  `Usury v${{DATA.version}} • ${{DATA.totalCommits.toLocaleString()}} commits • ${{DATA.files.length}} active modules • Rust core: ${{DATA.elapsedMs}} ms`;

// Self-Audit Banner (plain-language first, technical details expandable)
const dominantPillar = Object.keys(c.weights).sort((a, b) => c.weights[b] - c.weights[a])[0];
const trustText = c.confidence === "low"
  ? "Small history sample — weights stay close to a safe conservative prior to avoid overfitting."
  : `On past commits, Usury's Top 20% captured <strong>${{c.top20Capture}}% of future bug fixes</strong> (vs. ${{c.astOnlyCapture}}% for static AST alone). Dominant pain driver here: <strong>${{PILLAR_LABELS[dominantPillar]}}</strong>.`;

const weightBarHtml = Object.keys(PILLAR_COLORS).map(p =>
  `<div style="width:${{c.weights[p]}}%;background:${{PILLAR_COLORS[p]}}" title="${{PILLAR_LABELS[p]}}: ${{c.weights[p]}}%"></div>`
).join("");

const weightLegendHtml = Object.keys(PILLAR_COLORS).map(p =>
  `<span><span class="dot" style="background:${{PILLAR_COLORS[p]}}"></span>${{PILLAR_LABELS[p]}}: <b>${{c.weights[p]}}%</b> <span style="color:var(--muted)">(ρ=${{c.rhos[p] >= 0 ? "+" : ""}}${{c.rhos[p].toFixed(2)}})</span></span>`
).join("");

document.getElementById("auditBanner").innerHTML = `
  <div class="audit-top">
    <div class="audit-headline">${{trustText}}</div>
    <span class="pill pill-${{c.confidence}}">SELF-AUDIT: ${{c.confidence.toUpperCase()}} CONFIDENCE</span>
  </div>
  <div class="weights-strip">${{weightBarHtml}}</div>
  <div class="weights-legend">${{weightLegendHtml}}</div>
  <details class="methodology">
    <summary>How Usury calibrated these weights on ${{DATA.repo}}</summary>
    <p>
      History was split chronologically into <b>T1 (${{c.t1Commits}} commits)</b> and <b>T2 (${{c.t2Commits}} commits)</b> across <b>N=${{c.sampleSize}}</b> production files (${{c.t2Fixes}} real fixes in T2${{c.prEnriched ? " + GitHub PR review friction" : ""}}).
      Historical AST snapshots were extracted at the exact T1/T2 boundary via <code>git cat-file --batch</code> (zero future leakage).
      Backtest Spearman rank correlation: <b>ρ=${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}}</b>, blended with Empirical Bayes shrinkage <b>λ=${{c.shrinkageLambda}}</b>.
    </p>
  </details>
`;

// Detail Drawer
const drawer = document.getElementById("drawer");
const backdrop = document.getElementById("drawerBackdrop");
function openDrawer(f) {{
  const tone = scoreTone(f.score);
  const pillarsHtml = Object.keys(PILLAR_COLORS).map(p => `
    <div class="pillar-meter">
      <div class="pm-head">
        <span><span class="dot" style="background:${{PILLAR_COLORS[p]}}"></span>${{PILLAR_LABELS[p]}}</span>
        <b>p${{Math.round(f.pillars[p])}}</b>
      </div>
      <div class="pm-track"><div class="pm-fill" style="width:${{f.pillars[p]}}%;background:${{PILLAR_COLORS[p]}}"></div></div>
    </div>
  `).join("");

  const partnersHtml = f.partners.length
    ? f.partners.map(pt => `
        <div class="bond-row">
          <span class="bond-files" title="${{pt.partner}}">${{pt.partner}}</span>
          <span style="color:var(--purple);font-weight:700">${{pt.conf}}% (${{pt.coChanges}}x)</span>
        </div>`).join("")
    : `<div style="font-size:12.5px;color:var(--muted)">No strong temporal coupling partners detected.</div>`;

  document.getElementById("drawerContent").innerHTML = `
    <div style="margin-bottom:14px;">
      <div class="ac-rank">Priority #${{f.rank}} &bull; ${{f.lang.toUpperCase()}} ${{f.essential ? '<span class="pill pill-ess">ESSENTIAL</span>' : ''}}</div>
      <h3 style="margin:6px 0 4px;font-family:ui-monospace,monospace;font-size:15px;word-break:break-all;">${{f.path}}</h3>
      <span class="pill" style="background:${{tone.bg}};color:${{tone.fg}}">Score ${{f.score}} &mdash; ${{f.diagnosis}}</span>
    </div>
    <div class="ac-advice" style="margin-bottom:16px;">
      <b>Recommended Next Step</b>
      ${{f.action}}
    </div>
    <div class="kv-grid">
      <div class="kv"><div class="k">Commits / Churn</div><div class="v">${{f.commits}} <span style="font-size:12px;color:var(--muted)">(${{f.churn.toLocaleString()}}L)</span></div></div>
      <div class="kv"><div class="k">Fix Commits</div><div class="v">${{f.fixes}} <span style="font-size:12px;color:var(--muted)">(${{f.fixRatio}}%)</span></div></div>
      <div class="kv"><div class="k">Early Rework (&le;14d)</div><div class="v">${{f.reworkRate}}%</div></div>
      <div class="kv"><div class="k">Worst Function</div><div class="v">${{f.maxFnCog}} cog <span style="font-size:12px;color:var(--muted)">(${{f.maxFnLines}}L)</span></div></div>
      <div class="kv"><div class="k">Distinct Authors</div><div class="v">${{f.authors}}</div></div>
      <div class="kv"><div class="k">SLOC / Nesting</div><div class="v">${{f.sloc}} <span style="font-size:12px;color:var(--muted)">(depth ${{f.maxNesting}})</span></div></div>
    </div>
    <h4 style="margin:18px 0 6px;font-size:13px;color:var(--muted);text-transform:uppercase;letter-spacing:0.04em;">4-Pillar Percentile Breakdown</h4>
    ${{pillarsHtml}}
    <h4 style="margin:20px 0 8px;font-size:13px;color:var(--muted);text-transform:uppercase;letter-spacing:0.04em;">Co-Changing Partners</h4>
    <div style="display:grid;gap:6px;">${{partnersHtml}}</div>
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

// Top 3 Action Cards
const actionGrid = document.getElementById("actionGrid");
DATA.files.slice(0, 3).forEach(f => {{
  const sp = splitPath(f.path);
  const tone = scoreTone(f.score);
  const card = document.createElement("div");
  card.className = "action-card";
  card.innerHTML = `
    <div>
      <div class="ac-top">
        <div>
          <div class="ac-rank">#${{f.rank}} &bull; ${{f.diagnosis}} ${{f.essential ? '<span class="pill pill-ess">ESSENTIAL</span>' : ''}}</div>
          <div class="ac-file">${{sp.name}}</div>
          <div class="ac-dir">${{sp.dir}}</div>
        </div>
        <div class="score-ring" style="background:${{tone.bg}};color:${{tone.fg}}">${{Math.round(f.score)}}</div>
      </div>
      <div class="ac-stats" style="margin-top:12px;">
        <span class="stat-chip"><b>${{f.fixes}}</b> fixes (${{f.fixRatio}}%)</span>
        <span class="stat-chip"><b>${{f.reworkRate}}%</b> rework</span>
        <span class="stat-chip">MaxFn <b>${{f.maxFnCog}}</b></span>
        <span class="stat-chip"><b>${{f.cochanges}}</b> co-changes</span>
      </div>
    </div>
    <div class="ac-advice" style="border-left-color:${{PILLAR_COLORS[f.driver]}}">
      <b>Why it hurts &rarr; Suggested move</b>
      ${{f.action}}
    </div>
  `;
  card.addEventListener("click", () => openDrawer(f));
  actionGrid.appendChild(card);
}});

// Quadrant Scatter Plot
(function renderScatter() {{
  const svg = document.getElementById("scatterSvg");
  const W = 640, H = 370, pad = {{ l: 52, r: 22, t: 22, b: 42 }};
  const files = DATA.files;
  if (!files.length) return;

  const logChurns = files.map(f => Math.log10(Math.max(10, f.churn)));
  const minX = Math.floor(Math.min(...logChurns));
  const maxX = Math.max(minX + 1, Math.ceil(Math.max(...logChurns)));
  const maxY = Math.max(20, Math.ceil(Math.max(...files.map(f => f.maxFnCog)) / 10) * 10);
  const maxCo = Math.max(...files.map(f => f.cochanges), 1);

  const sx = churn => pad.l + ((Math.log10(Math.max(10, churn)) - minX) / (maxX - minX)) * (W - pad.l - pad.r);
  const sy = cog => H - pad.b - (cog / maxY) * (H - pad.t - pad.b);

  // Median lines define the 4 actionable quadrants
  const sortedCh = files.map(f => f.churn).sort((a, b) => a - b);
  const sortedCg = files.map(f => f.maxFnCog).sort((a, b) => a - b);
  const medX = sx(sortedCh[Math.floor(sortedCh.length * 0.6)] || 100);
  const medY = sy(sortedCg[Math.floor(sortedCg.length * 0.6)] || 10);

  let parts = [
    // Danger zone tint (top-right)
    `<rect x="${{medX.toFixed(1)}}" y="${{pad.t}}" width="${{(W - pad.r - medX).toFixed(1)}}" height="${{(medY - pad.t).toFixed(1)}}" fill="#fb7185" fill-opacity="0.07" rx="4"/>`,
    `<line x1="${{medX.toFixed(1)}}" y1="${{pad.t}}" x2="${{medX.toFixed(1)}}" y2="${{H - pad.b}}" stroke="#64748b" stroke-dasharray="4 4" stroke-opacity="0.45"/>`,
    `<line x1="${{pad.l}}" y1="${{medY.toFixed(1)}}" x2="${{W - pad.r}}" y2="${{medY.toFixed(1)}}" stroke="#64748b" stroke-dasharray="4 4" stroke-opacity="0.45"/>`,
    `<text x="${{W - pad.r - 6}}" y="${{pad.t + 14}}" fill="#fb7185" font-size="10.5" font-weight="700" text-anchor="end">DANGER ZONE (REFACTOR FIRST)</text>`,
    `<text x="${{pad.l + 8}}" y="${{pad.t + 14}}" fill="#94a3b8" font-size="10" text-anchor="start">Complex but stable</text>`,
    `<text x="${{W - pad.r - 6}}" y="${{H - pad.b - 8}}" fill="#94a3b8" font-size="10" text-anchor="end">High churn, low complexity</text>`,
    `<line x1="${{pad.l}}" y1="${{H - pad.b}}" x2="${{W - pad.r}}" y2="${{H - pad.b}}" stroke="#475569"/>`,
    `<line x1="${{pad.l}}" y1="${{pad.t}}" x2="${{pad.l}}" y2="${{H - pad.b}}" stroke="#475569"/>`,
  ];

  // X log ticks
  for (let exp = minX; exp <= maxX; exp++) {{
    const val = Math.pow(10, exp);
    const x = sx(val);
    const lbl = val >= 1000 ? `${{val / 1000}}k` : `${{val}}`;
    parts.push(`<text x="${{x.toFixed(1)}}" y="${{H - pad.b + 16}}" fill="#7f92ad" font-size="10" text-anchor="middle">${{lbl}}</text>`);
  }}
  // Y ticks
  for (let i = 0; i <= 4; i++) {{
    const v = Math.round((maxY * i) / 4);
    const y = sy(v);
    parts.push(`<text x="${{pad.l - 8}}" y="${{(y + 3).toFixed(1)}}" fill="#7f92ad" font-size="10" text-anchor="end">${{v}}</text>`);
  }}

  parts.push(
    `<text x="${{W / 2}}" y="${{H - 8}}" fill="#7f92ad" font-size="11" text-anchor="middle">Total Churn Lines (log scale) &rarr;</text>`,
    `<text x="15" y="${{H / 2}}" fill="#7f92ad" font-size="11" text-anchor="middle" transform="rotate(-90 15 ${{H / 2}})">Peak Function Complexity &rarr;</text>`
  );

  // Draw lower-ranked dots first so Top hotspots stay on top
  [...files].reverse().forEach(f => {{
    const cx = sx(f.churn);
    const cy = sy(f.maxFnCog);
    const r = 5 + 11 * Math.sqrt(f.cochanges / maxCo);
    const tone = scoreTone(f.score);
    parts.push(`<circle data-rank="${{f.rank}}" cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="${{r.toFixed(1)}}" fill="${{tone.hex}}" fill-opacity="0.78" stroke="#090d14" stroke-width="1.4" style="cursor:pointer"/>`);
  }});

  // Auto-label top 4 hotspots so screenshots tell the story immediately
  files.slice(0, 4).forEach((f, idx) => {{
    const cx = sx(f.churn);
    const cy = sy(f.maxFnCog);
    const shortName = splitPath(f.path).name;
    const anchor = cx > W - 130 ? "end" : "start";
    const dx = cx > W - 130 ? -10 : 10;
    const dy = idx % 2 === 0 ? -8 : 14;
    parts.push(`<text x="${{(cx + dx).toFixed(1)}}" y="${{(cy + dy).toFixed(1)}}" fill="currentColor" font-size="10.5" font-weight="600" text-anchor="${{anchor}}" style="pointer-events:none">${{shortName}}</text>`);
  }});

  svg.innerHTML = parts.join("");

  const byRank = Object.fromEntries(files.map(f => [f.rank, f]));
  svg.querySelectorAll("circle").forEach(el => {{
    const f = byRank[Number(el.dataset.rank)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>#${{f.rank}} ${{f.path}}</b><br/>Score: <b>${{f.score}}</b> &bull; ${{f.diagnosis}}<br/>` +
      `Churn: ${{f.churn.toLocaleString()}}L (${{f.commits}} commits) &bull; Fixes: ${{f.fixes}} (${{f.fixRatio}}%)<br/>` +
      `Worst fn: ${{f.maxFnCog}} cog &bull; Co-changes: ${{f.cochanges}}<br/>` +
      `<span style="color:var(--accent)">Click to open inspector</span>`
    ));
    el.addEventListener("mouseleave", hideTip);
    el.addEventListener("click", () => openDrawer(f));
  }});
}})();

// Coupling Network + Clean Bond List
(function renderCoupling() {{
  const svg = document.getElementById("graphSvg");
  const bondList = document.getElementById("bondList");
  const pairs = DATA.pairs.slice(0, 12);

  if (!pairs.length) {{
    svg.innerHTML = `<text x="320" y="130" fill="#7f92ad" font-size="13" text-anchor="middle">No strong temporal coupling bonds detected in this window.</text>`;
    return;
  }}

  const nodeSet = new Set();
  pairs.forEach(p => {{ nodeSet.add(p.a); nodeSet.add(p.b); }});
  const nodes = Array.from(nodeSet).slice(0, 12);
  const activeSet = new Set(nodes);
  const visPairs = pairs.filter(p => activeSet.has(p.a) && activeSet.has(p.b));

  const cx = 320, cy = 128, rx = 185, ry = 88;
  const pos = {{}};
  nodes.forEach((n, i) => {{
    const ang = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    pos[n] = {{ x: cx + rx * Math.cos(ang), y: cy + ry * Math.sin(ang), short: splitPath(n).name }};
  }});
  const maxCo = Math.max(...visPairs.map(p => p.coChanges), 1);

  let parts = [];
  visPairs.forEach((p, idx) => {{
    const a = pos[p.a], b = pos[p.b];
    const w = 1.4 + 4.2 * (p.coChanges / maxCo);
    parts.push(`<line class="edge" data-a="${{p.a}}" data-b="${{p.b}}" data-pidx="${{idx}}" x1="${{a.x.toFixed(1)}}" y1="${{a.y.toFixed(1)}}" x2="${{b.x.toFixed(1)}}" y2="${{b.y.toFixed(1)}}" stroke="#a78bfa" stroke-opacity="0.55" stroke-width="${{w.toFixed(1)}}" style="cursor:pointer;transition:opacity .15s"/>`);
  }});
  nodes.forEach(n => {{
    const p = pos[n];
    parts.push(`<circle class="gnode" data-node="${{n}}" cx="${{p.x.toFixed(1)}}" cy="${{p.y.toFixed(1)}}" r="6.5" fill="#38bdf8" stroke="#090d14" stroke-width="1.5" style="cursor:pointer;transition:opacity .15s"/>`);
    const anchor = p.x < cx - 18 ? "end" : (p.x > cx + 18 ? "start" : "middle");
    const dx = p.x < cx - 18 ? -11 : (p.x > cx + 18 ? 11 : 0);
    const dy = p.y < cy - 60 ? -11 : (p.y > cy + 60 ? 17 : 4);
    parts.push(`<text class="glabel" data-node="${{n}}" x="${{(p.x + dx).toFixed(1)}}" y="${{(p.y + dy).toFixed(1)}}" fill="currentColor" font-size="10.5" text-anchor="${{anchor}}" style="pointer-events:none">${{p.short}}</text>`);
  }});
  svg.innerHTML = parts.join("");

  const edges = svg.querySelectorAll(".edge");
  const gnodes = svg.querySelectorAll(".gnode");

  function highlightNode(name) {{
    const connected = new Set([name]);
    edges.forEach(e => {{
      const hit = e.dataset.a === name || e.dataset.b === name;
      e.style.opacity = hit ? "0.95" : "0.1";
      if (hit) {{ connected.add(e.dataset.a); connected.add(e.dataset.b); }}
    }});
    gnodes.forEach(n => {{ n.style.opacity = connected.has(n.dataset.node) ? "1" : "0.2"; }});
  }}
  function resetHighlight() {{
    edges.forEach(e => {{ e.style.opacity = "0.55"; }});
    gnodes.forEach(n => {{ n.style.opacity = "1"; }});
  }}

  const fileByPath = Object.fromEntries(DATA.files.map(f => [f.path, f]));
  edges.forEach(el => {{
    const p = visPairs[Number(el.dataset.pidx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>${{p.a}}</b> &harr; <b>${{p.b}}</b><br/>Co-changes: <b>${{p.coChanges}}</b><br/>P(B|A): ${{p.pBA}}% &bull; P(A|B): ${{p.pAB}}%`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
  gnodes.forEach(el => {{
    const name = el.dataset.node;
    el.addEventListener("mouseenter", () => highlightNode(name));
    el.addEventListener("mousemove", ev => {{
      const rel = visPairs.filter(p => p.a === name || p.b === name);
      showTip(ev, `<b>${{name}}</b><br/>Connected to ${{rel.length}} strong partner(s)${{fileByPath[name] ? '<br/><span style="color:var(--accent)">Click to inspect</span>' : ''}}`);
    }});
    el.addEventListener("mouseleave", () => {{ resetHighlight(); hideTip(); }});
    el.addEventListener("click", () => {{ if (fileByPath[name]) openDrawer(fileByPath[name]); }});
  }});

  // Clean scannable ranked list of strongest bonds
  bondList.innerHTML = DATA.pairs.slice(0, 6).map(p => {{
    const maxConf = Math.max(p.pBA, p.pAB);
    return `
      <div class="bond-row">
        <div class="bond-files" title="${{p.a}} <-> ${{p.b}}">${{splitPath(p.a).name}} &harr; ${{splitPath(p.b).name}} <span style="color:var(--muted)">(${{p.coChanges}}x)</span></div>
        <div class="bond-bar-wrap">
          <div class="bond-bar"><div style="width:${{maxConf}}%"></div></div>
          <b style="color:var(--purple);min-width:38px;text-align:right">${{maxConf.toFixed(0)}}%</b>
        </div>
      </div>`;
  }}).join("");
}})();

// Filter Pills & Table
let activeDriver = "all";
let sortCol = "score", sortAsc = false;

const pillDefs = [
  {{ id: "all", label: "All" }},
  {{ id: "movement", label: "Movement" }},
  {{ id: "complexity_peak", label: "Complexity" }},
  {{ id: "social_friction", label: "Social" }},
  {{ id: "blast_radius", label: "Coupling" }},
];
const pillsEl = document.getElementById("filterPills");
pillDefs.forEach(def => {{
  const b = document.createElement("button");
  b.type = "button";
  b.className = "fpill" + (def.id === "all" ? " active" : "");
  b.textContent = def.label;
  b.addEventListener("click", () => {{
    activeDriver = def.id;
    pillsEl.querySelectorAll(".fpill").forEach(x => x.classList.remove("active"));
    b.classList.add("active");
    renderTable();
  }});
  pillsEl.appendChild(b);
}});

function renderTable() {{
  const q = document.getElementById("searchInput").value.trim().toLowerCase();
  const rows = DATA.files
    .filter(f => (activeDriver === "all" || f.driver === activeDriver))
    .filter(f => !q || f.path.toLowerCase().includes(q) || f.diagnosis.toLowerCase().includes(q))
    .slice()
    .sort((a, b) => {{
      const va = a[sortCol], vb = b[sortCol];
      if (typeof va === "string") return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
      return sortAsc ? va - vb : vb - va;
    }});

  const tbody = document.getElementById("tableBody");
  tbody.innerHTML = rows.map(f => {{
    const tone = scoreTone(f.score);
    return `
      <tr data-rank="${{f.rank}}">
        <td style="color:var(--muted);font-weight:600">#${{f.rank}}</td>
        <td><code>${{f.path}}</code>${{f.essential ? ' <span class="pill pill-ess">essential</span>' : ''}}</td>
        <td class="num">
          <div class="score-cell">
            <div class="mini-bar"><div style="width:${{f.score}}%;background:${{tone.hex}}"></div></div>
            <b style="color:${{tone.fg}};min-width:30px;">${{f.score}}</b>
          </div>
        </td>
        <td class="num">${{f.commits}}</td>
        <td class="num">${{f.fixes}} <span style="color:var(--muted)">(${{f.fixRatio}}%)</span></td>
        <td class="num">${{f.reworkRate}}%</td>
        <td class="num">${{f.maxFnCog}}</td>
        <td class="num">${{f.cochanges}}</td>
        <td><span class="dot" style="background:${{PILLAR_COLORS[f.driver]}}"></span>${{f.diagnosis}}</td>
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
renderTable();
</script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")
    return output_path
