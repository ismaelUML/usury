from __future__ import annotations

import html
import json
from pathlib import Path

from usury import __version__
from usury._core import PyCouplingPair
from usury.calibration import PILLAR_NAMES, CalibrationReport, ScoredHotspot
from usury.config import UsuryConfig


def _safe_json_for_script(obj: object) -> str:
    # Escapamos `</` para evitar que un path o string cierre la etiqueta <script> en HTML
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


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
    Genera un unico archivo HTML autocontenido (cero CDN, cero backend) con:
    - Resumen de auto-calibracion T1->T2 y pesos aprendidos
    - Scatter interactivo de Hotspots (Churn vs Max Function Cognitive Complexity)
    - Grafo interactivo de Change Coupling (layout circular con aristas ponderadas)
    - Tabla filtrable y ordenable con evidencia verificable por archivo
    """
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
            "shrinkageLambda": round(cal.shrinkage_lambda, 2),
            "t1Commits": cal.t1_commits,
            "t2Commits": cal.t2_commits,
        },
        "files": [
            {
                "path": item.snapshot.path,
                "lang": item.snapshot.language,
                "score": round(item.score * 100, 1),
                "commits": item.snapshot.commits,
                "churn": item.snapshot.churn_lines,
                "authors": item.snapshot.authors,
                "fixes": item.snapshot.fix_commits,
                "fixRatio": round(item.snapshot.fix_ratio * 100, 1),
                "reworkRate": round(item.snapshot.early_rework_rate * 100, 1),
                "sloc": item.snapshot.sloc,
                "maxFnCog": item.snapshot.max_func_cognitive,
                "maxFnLines": item.snapshot.max_func_lines,
                "inHubs": item.snapshot.in_coupled_partners,
                "cochanges": item.snapshot.coupling_cochanges,
                "driver": item.dominant_pillar,
                "essential": config.is_essential(item.snapshot.path),
            }
            for item in hotspots
        ],
        "pairs": [
            {
                "a": p.file_a,
                "b": p.file_b,
                "coChanges": p.co_changes,
                "pBA": round(p.confidence_a_to_b * 100, 1),
                "pAB": round(p.confidence_b_to_a * 100, 1),
            }
            for p in coupling_pairs[:30]
        ],
    }

    data_json = _safe_json_for_script(payload)
    safe_title = html.escape(repo_name)

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Usury Report — {safe_title}</title>
<style>
  :root {{
    --bg: #0b0f17;
    --panel: #131a26;
    --panel-2: #192233;
    --border: #253147;
    --text: #e6edf7;
    --muted: #8ea0bc;
    --accent: #38bdf8;
    --warn: #f59e0b;
    --danger: #f43f5e;
    --ok: #10b981;
    --purple: #a78bfa;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1320px; margin: 0 auto; padding: 28px 24px 64px; }}
  header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline;
    gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px;
  }}
  header h1 {{ margin: 0; font-size: 26px; letter-spacing: -0.02em; }}
  header h1 span {{ color: var(--accent); }}
  .meta {{ color: var(--muted); font-size: 13px; }}
  .grid-4 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 20px; }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 18px; margin-bottom: 22px; }}
  .card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 18px;
  }}
  .card h2 {{ margin: 0 0 12px; font-size: 15px; font-weight: 600; color: var(--text); }}
  .kpi-label {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }}
  .kpi-val {{ font-size: 28px; font-weight: 700; margin: 4px 0; }}
  .kpi-sub {{ font-size: 12px; color: var(--muted); }}
  .badge {{
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600;
  }}
  .badge-high {{ background: rgba(16,185,129,.18); color: var(--ok); }}
  .badge-medium {{ background: rgba(245,158,11,.18); color: var(--warn); }}
  .badge-low {{ background: rgba(244,63,94,.18); color: var(--danger); }}
  .badge-ess {{ background: rgba(167,139,250,.18); color: var(--purple); margin-left: 6px; }}
  .weights-bar {{
    display: flex; height: 14px; border-radius: 8px; overflow: hidden; margin: 10px 0 12px;
    background: var(--panel-2);
  }}
  .weights-legend {{ display: flex; flex-wrap: wrap; gap: 16px; font-size: 13px; color: var(--muted); }}
  .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }}
  svg.chart {{ width: 100%; height: 340px; display: block; background: var(--panel-2); border-radius: 8px; }}
  .tooltip {{
    position: fixed; pointer-events: none; background: #0f172a; border: 1px solid var(--accent);
    border-radius: 8px; padding: 10px 12px; font-size: 12px; max-width: 340px;
    box-shadow: 0 10px 30px rgba(0,0,0,.5); opacity: 0; transition: opacity .1s; z-index: 99;
  }}
  .controls {{ display: flex; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }}
  input.search {{
    flex: 1; min-width: 220px; background: var(--panel-2); border: 1px solid var(--border);
    color: var(--text); padding: 8px 12px; border-radius: 8px; font-size: 13px;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; white-space: nowrap; }}
  th:hover {{ color: var(--accent); }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tbody tr:hover {{ background: rgba(56,189,248,.06); }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1><span>Usury</span> — {safe_title}</h1>
    <div class="meta" id="headerMeta"></div>
  </header>

  <section class="grid-4" id="kpiGrid"></section>

  <section class="card" style="margin-bottom:20px;">
    <h2>Calibrated 4-Pillar Weights (T1 &rarr; T2 Empirical Bayes Shrinkage)</h2>
    <div class="weights-bar" id="weightsBar"></div>
    <div class="weights-legend" id="weightsLegend"></div>
  </section>

  <section class="grid-2">
    <div class="card">
      <h2>Hotspot Map (Churn vs Peak Function Cognitive Complexity)</h2>
      <svg id="scatterSvg" class="chart" viewBox="0 0 600 340"></svg>
      <div class="kpi-sub" style="margin-top:8px;">Bubble size = co-change blast radius &bull; Color = calibrated risk score</div>
    </div>
    <div class="card">
      <h2>Temporal Change-Coupling Network (Hidden Architectural Bonds)</h2>
      <svg id="graphSvg" class="chart" viewBox="0 0 600 340"></svg>
      <div class="kpi-sub" style="margin-top:8px;">Hover a node or edge to inspect co-change confidence P(B|A)</div>
    </div>
  </section>

  <section class="card">
    <h2>Calibrated Hotspots (Verifiable Evidence)</h2>
    <div class="controls">
      <input id="searchInput" class="search" type="search" placeholder="Filter by file path or driver..." />
    </div>
    <div style="overflow-x:auto;">
      <table>
        <thead>
          <tr>
            <th data-col="path">File</th>
            <th class="num" data-col="score">Score</th>
            <th class="num" data-col="commits">Commits</th>
            <th class="num" data-col="fixes">Fixes</th>
            <th class="num" data-col="reworkRate">Rework %</th>
            <th class="num" data-col="maxFnCog">MaxFnCog</th>
            <th class="num" data-col="inHubs">InHubs</th>
            <th class="num" data-col="cochanges">CoChanges</th>
            <th data-col="driver">Dominant Driver</th>
          </tr>
        </thead>
        <tbody id="tableBody"></tbody>
      </table>
    </div>
  </section>
</div>
<div class="tooltip" id="tooltip"></div>

<script>
const DATA = {data_json};
const PILLAR_COLORS = {{
  movement: "#38bdf8",
  complexity_peak: "#f43f5e",
  social_friction: "#f59e0b",
  blast_radius: "#a78bfa",
}};
const PILLAR_LABELS = {{
  movement: "Movement",
  complexity_peak: "Complexity Peak",
  social_friction: "Social Friction",
  blast_radius: "Blast Radius",
}};

const tt = document.getElementById("tooltip");
function showTip(ev, htmlContent) {{
  tt.innerHTML = htmlContent;
  tt.style.opacity = "1";
  const x = Math.min(ev.clientX + 14, window.innerWidth - 360);
  const y = Math.min(ev.clientY + 14, window.innerHeight - 160);
  tt.style.left = x + "px";
  tt.style.top = y + "px";
}}
function hideTip() {{ tt.style.opacity = "0"; }}

// Header & KPIs
const c = DATA.calibration;
document.getElementById("headerMeta").textContent =
  `v${{DATA.version}} • ${{DATA.totalCommits}} commits analyzed in ${{DATA.elapsedMs}} ms (Rust core)`;

const kpis = [
  {{
    label: "Self-Backtest (T1 -> T2)",
    val: `${{c.backtestRho >= 0 ? "+" : ""}}${{c.backtestRho.toFixed(2)}}`,
    sub: `Spearman ρ across N=${{c.sampleSize}} files (${{c.t1Commits}} -> ${{c.t2Commits}} commits)`,
  }},
  {{
    label: "Top 20% Future Bug Capture",
    val: `${{c.top20Capture}}%`,
    sub: `vs AST-only baseline: ${{c.astOnlyCapture}}%`,
  }},
  {{
    label: "Calibration Confidence",
    val: `<span class="badge badge-${{c.confidence}}">${{c.confidence.toUpperCase()}}</span>`,
    sub: `Empirical Bayes shrinkage λ=${{c.shrinkageLambda}}`,
  }},
  {{
    label: "Tracked Source Files",
    val: DATA.files.length,
    sub: `${{DATA.pairs.length}} strong temporal coupling bonds`,
  }},
];
document.getElementById("kpiGrid").innerHTML = kpis.map(k => `
  <div class="card">
    <div class="kpi-label">${{k.label}}</div>
    <div class="kpi-val">${{k.val}}</div>
    <div class="kpi-sub">${{k.sub}}</div>
  </div>`).join("");

// Weights bar
const bar = document.getElementById("weightsBar");
const leg = document.getElementById("weightsLegend");
Object.keys(PILLAR_COLORS).forEach(p => {{
  const w = c.weights[p] || 0;
  const r = c.rhos[p] || 0;
  const seg = document.createElement("div");
  seg.style.width = w + "%";
  seg.style.background = PILLAR_COLORS[p];
  seg.title = `${{PILLAR_LABELS[p]}}: ${{w}}%`;
  bar.appendChild(seg);
  leg.innerHTML += `<span><span class="dot" style="background:${{PILLAR_COLORS[p]}}"></span>${{PILLAR_LABELS[p]}}: <b>${{w}}%</b> (ρ=${{r >= 0 ? "+" : ""}}${{r.toFixed(2)}})</span>`;
}});

function scoreColor(score) {{
  if (score >= 80) return "#f43f5e";
  if (score >= 60) return "#f59e0b";
  return "#38bdf8";
}}

// Scatter plot
(function renderScatter() {{
  const svg = document.getElementById("scatterSvg");
  const W = 600, H = 340, pad = {{ l: 48, r: 20, t: 18, b: 36 }};
  const files = DATA.files;
  if (!files.length) return;
  const maxX = Math.max(...files.map(f => Math.log1p(f.churn)), 1);
  const maxY = Math.max(...files.map(f => f.maxFnCog), 10);
  const maxCo = Math.max(...files.map(f => f.cochanges), 1);

  const sx = v => pad.l + (Math.log1p(v) / maxX) * (W - pad.l - pad.r);
  const sy = v => H - pad.b - (v / maxY) * (H - pad.t - pad.b);

  let htmlParts = [
    `<line x1="${{pad.l}}" y1="${{H-pad.b}}" x2="${{W-pad.r}}" y2="${{H-pad.b}}" stroke="#334155"/>`,
    `<line x1="${{pad.l}}" y1="${{pad.t}}" x2="${{pad.l}}" y2="${{H-pad.b}}" stroke="#334155"/>`,
    `<text x="${{W/2}}" y="${{H-8}}" fill="#8ea0bc" font-size="11" text-anchor="middle">log(Churn Lines) &rarr;</text>`,
    `<text x="14" y="${{H/2}}" fill="#8ea0bc" font-size="11" text-anchor="middle" transform="rotate(-90 14 ${{H/2}})">Max Function Cognitive Complexity &rarr;</text>`,
  ];

  files.forEach((f, idx) => {{
    const cx = sx(f.churn);
    const cy = sy(f.maxFnCog);
    const r = 4.5 + 11 * Math.sqrt(f.cochanges / maxCo);
    const col = scoreColor(f.score);
    htmlParts.push(`<circle data-idx="${{idx}}" cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="${{r.toFixed(1)}}" fill="${{col}}" fill-opacity="0.72" stroke="#0b0f17" stroke-width="1.2" style="cursor:pointer"/>`);
  }});
  svg.innerHTML = htmlParts.join("");

  svg.querySelectorAll("circle").forEach(el => {{
    const f = files[Number(el.dataset.idx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>${{f.path}}</b><br/>Score: <b>${{f.score}}</b> • Driver: ${{PILLAR_LABELS[f.driver]}}<br/>` +
      `Commits: ${{f.commits}} • Fixes: ${{f.fixes}} (${{f.fixRatio}}%) • Rework: ${{f.reworkRate}}%<br/>` +
      `MaxFnCog: ${{f.maxFnCog}} • InHubs: ${{f.inHubs}} • CoChanges: ${{f.cochanges}}`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
}})();

// Coupling Graph (circular layout)
(function renderGraph() {{
  const svg = document.getElementById("graphSvg");
  const pairs = DATA.pairs.slice(0, 18);
  if (!pairs.length) {{
    svg.innerHTML = `<text x="300" y="170" fill="#8ea0bc" font-size="13" text-anchor="middle">No strong temporal coupling pairs detected.</text>`;
    return;
  }}
  const nodeSet = new Set();
  pairs.forEach(p => {{ nodeSet.add(p.a); nodeSet.add(p.b); }});
  const nodes = Array.from(nodeSet);
  const cx = 300, cy = 170, R = 122;
  const pos = {{}};
  nodes.forEach((n, i) => {{
    const ang = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    pos[n] = {{ x: cx + R * Math.cos(ang), y: cy + R * Math.sin(ang), short: n.split("/").slice(-2).join("/") }};
  }});
  const maxCo = Math.max(...pairs.map(p => p.coChanges), 1);

  let parts = [];
  pairs.forEach((p, idx) => {{
    const a = pos[p.a], b = pos[p.b];
    const w = 1.2 + 4.5 * (p.coChanges / maxCo);
    parts.push(`<line data-pidx="${{idx}}" x1="${{a.x.toFixed(1)}}" y1="${{a.y.toFixed(1)}}" x2="${{b.x.toFixed(1)}}" y2="${{b.y.toFixed(1)}}" stroke="#a78bfa" stroke-opacity="0.55" stroke-width="${{w.toFixed(1)}}" style="cursor:pointer"/>`);
  }});
  nodes.forEach(n => {{
    const p = pos[n];
    parts.push(`<circle data-node="${{n}}" cx="${{p.x.toFixed(1)}}" cy="${{p.y.toFixed(1)}}" r="6" fill="#38bdf8" stroke="#0b0f17" stroke-width="1.5" style="cursor:pointer"/>`);
    const anchor = p.x < cx - 10 ? "end" : (p.x > cx + 10 ? "start" : "middle");
    const dx = p.x < cx - 10 ? -10 : (p.x > cx + 10 ? 10 : 0);
    const dy = p.y < cy - 90 ? -10 : (p.y > cy + 90 ? 16 : 4);
    parts.push(`<text x="${{(p.x + dx).toFixed(1)}}" y="${{(p.y + dy).toFixed(1)}}" fill="#cbd5e1" font-size="10" text-anchor="${{anchor}}">${{p.short}}</text>`);
  }});
  svg.innerHTML = parts.join("");

  svg.querySelectorAll("line").forEach(el => {{
    const p = pairs[Number(el.dataset.pidx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>${{p.a}}</b> &harr; <b>${{p.b}}</b><br/>Co-changes: <b>${{p.coChanges}}</b><br/>P(B|A): ${{p.pBA}}% • P(A|B): ${{p.pAB}}%`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
  svg.querySelectorAll("circle").forEach(el => {{
    const name = el.dataset.node;
    const rel = pairs.filter(p => p.a === name || p.b === name);
    el.addEventListener("mousemove", ev => showTip(ev,
      `<b>${{name}}</b><br/>Connected in ${{rel.length}} strong coupling pair(s)`
    ));
    el.addEventListener("mouseleave", hideTip);
  }});
}})();

// Table sorting & filtering
let sortCol = "score", sortAsc = false;
function renderTable() {{
  const q = document.getElementById("searchInput").value.trim().toLowerCase();
  const rows = DATA.files
    .filter(f => !q || f.path.toLowerCase().includes(q) || f.driver.toLowerCase().includes(q))
    .slice()
    .sort((a, b) => {{
      const va = a[sortCol], vb = b[sortCol];
      if (typeof va === "string") return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
      return sortAsc ? va - vb : vb - va;
    }});

  document.getElementById("tableBody").innerHTML = rows.map(f => `
    <tr>
      <td><code>${{f.path}}</code>${{f.essential ? '<span class="badge badge-ess">essential</span>' : ''}}</td>
      <td class="num" style="color:${{scoreColor(f.score)}};font-weight:700">${{f.score}}</td>
      <td class="num">${{f.commits}}</td>
      <td class="num">${{f.fixes}} (${{f.fixRatio}}%)</td>
      <td class="num">${{f.reworkRate}}%</td>
      <td class="num">${{f.maxFnCog}}</td>
      <td class="num">${{f.inHubs}}</td>
      <td class="num">${{f.cochanges}}</td>
      <td><span class="dot" style="background:${{PILLAR_COLORS[f.driver]}}"></span>${{PILLAR_LABELS[f.driver]}}</td>
    </tr>`).join("");
}}
document.getElementById("searchInput").addEventListener("input", renderTable);
document.querySelectorAll("th[data-col]").forEach(th => {{
  th.addEventListener("click", () => {{
    const col = th.dataset.col;
    if (sortCol === col) sortAsc = !sortAsc; else {{ sortCol = col; sortAsc = col === "path"; }}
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
