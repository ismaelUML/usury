const REDUCED_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const PILLARS = [
  { key: "movement", label: "High-churn hotspot", short: "Movement", cssVar: "--p-move", icon: "&#9650;" },
  { key: "complexity_peak", label: "Complex bottleneck", short: "Complexity", cssVar: "--p-comp", icon: "&#9670;" },
  { key: "social_friction", label: "Coordination hotspot", short: "Coordination", cssVar: "--p-coord", icon: "&#9679;" },
  { key: "blast_radius", label: "Coupling hub", short: "Coupling", cssVar: "--p-coup", icon: "&#9632;" },
];
const PILLAR_BY_KEY = Object.fromEntries(PILLARS.map(p => [p.key, p]));

function safeGet(key) { try { return localStorage.getItem(key); } catch { return null; } }
function safeSet(key, val) { try { localStorage.setItem(key, val); } catch {} }
function cssColor(varName) { return getComputedStyle(document.documentElement).getPropertyValue(varName).trim(); }
function splitPath(fullPath) {
  const idx = fullPath.lastIndexOf("/");
  return idx === -1 ? { dir: ".", name: fullPath } : { dir: fullPath.slice(0, idx), name: fullPath.slice(idx + 1) };
}

const tt = document.getElementById("tooltip");
function showTip(ev, content) {
  tt.innerHTML = content;
  tt.style.opacity = "1";
  tt.style.left = Math.min(ev.clientX + 14, window.innerWidth - 355) + "px";
  tt.style.top = Math.min(ev.clientY + 14, window.innerHeight - 165) + "px";
}
function hideTip() { tt.style.opacity = "0"; }

async function copyText(text, btn) {
  const orig = btn.textContent;
  try { await navigator.clipboard.writeText(text); btn.textContent = "COPIED"; }
  catch { btn.textContent = "FAILED"; }
  setTimeout(() => { btn.textContent = orig; }, 1400);
}

// Top Telemetry Strip
const teleItems = [
  ["REPO", DATA.repo],
  ["VERSION", "v" + DATA.version],
  ["COMMITS", DATA.totalCommits.toLocaleString()],
  ["MODULES", String(DATA.files.length)],
  ["RUNTIME", DATA.elapsedMs + " ms"],
];
if (DATA.coverageLoaded) {
  teleItems.push(["BLIND HOTSPOTS", String(DATA.blindHotspots || 0)]);
}
document.getElementById("telemetryCells").innerHTML = teleItems
  .map(([k, v]) => `<div class="tele-cell"><span class="tele-k">${k}</span><span class="tele-v">${v}</span></div>`)
  .join("");

function covColorVar(cov) {
  if (cov === null || cov === undefined) return "--text-dim";
  if (cov < (DATA.lowCoverageThreshold || 50)) return "--risk";
  if (cov >= 80) return "--ok";
  return "--warn";
}

// Hero Readout
const c = DATA.calibration;
const b = c.baselines;
const confColorVar = c.confidence === "high" ? "--ok" : (c.confidence === "medium" ? "--warn" : "--risk");
const modeLabel = c.validationMode === "rolling-oos"
  ? `Rolling out-of-sample (fit T1->T2, tested on unseen T3: ${c.t3Commits} commits)`
  : (c.validationMode === "in-sample-2win" ? "In-sample 2-window fallback (history < 60 commits)" : "Insufficient history");

const legendHtml = PILLARS.map(p =>
  `<span style="color:var(${p.cssVar});opacity:${c.weights[p.key] === 0 ? "0.4" : "1"}"><span class="legend-dot" style="background:var(${p.cssVar})"></span>${p.short}${c.weights[p.key] === 0 ? " [OFF]" : ""}</span>`
).join("");

const baselineDefs = [
  { label: "Usury calibrated", val: b.usury, color: "var(--text)", strong: true },
  { label: "Fixed global prior", val: b.fixedPrior, color: "var(--p-move)", strong: false },
  { label: "Churn only", val: b.churnOnly, color: "var(--p-coord)", strong: false },
  { label: "Static AST only", val: b.staticAst, color: "var(--p-comp)", strong: false },
  { label: "LOC only", val: b.locOnly, color: "var(--text-dim)", strong: false },
];
const maxBase = Math.max(50, ...baselineDefs.map(x => x.val));
const baselineRowsHtml = baselineDefs.map(row => `
  <div class="base-row">
    <span class="base-name" style="color:${row.strong ? "var(--text)" : "var(--text-dim)"}">${row.label}</span>
    <div class="base-track" title="Vertical tick = 20% random baseline">
      <div class="base-rand" style="left:${((20 / maxBase) * 100).toFixed(1)}%"></div>
      <div class="base-fill" style="width:${((row.val / maxBase) * 100).toFixed(1)}%;background:${row.color}"></div>
    </div>
    <span class="base-val" style="color:${row.strong ? "var(--text)" : "var(--text-dim)"}">${row.val.toFixed(1)}%</span>
  </div>
`).join("");

const weightsRows = PILLARS.map(p => {
  const rho = c.rhos[p.key];
  const off = c.weights[p.key] === 0;
  return `
    <div class="w-row" style="opacity:${off ? "0.45" : "1"}">
      <span class="label" style="color:var(${p.cssVar})">${p.icon} ${p.short}</span>
      <div class="w-track"><div class="w-fill" style="width:${c.weights[p.key]}%;background:var(${p.cssVar})"></div></div>
      <span class="w-val">${c.weights[p.key]}% &middot; ${off ? "OFF" : `ρ=${rho >= 0 ? "+" : ""}${rho.toFixed(2)}`}</span>
    </div>`;
}).join("");

document.getElementById("heroSection").innerHTML = `
  <div class="guide-line" role="note">
    <span>How to read: Scores (0-100) are weighted by this repo's history and audited out-of-sample. Click any card, dot, or row to inspect exact score math.</span>
    <div class="pillar-legend">${legendHtml}</div>
  </div>
  <div class="grid-12">
    <div class="hero-left">
      <div class="hero-metric-row">
        <div class="hero-num" id="heroNum">${c.top20Capture.toFixed(1)}%</div>
        <button type="button" class="status-pill" id="auditJumpBtn" aria-expanded="false" aria-controls="calDrawer">
          <span class="status-dot" style="background:var(${confColorVar})"></span>
          <span>${c.confidence} confidence &mdash; N=${c.evalSampleSize} files, rho ${c.backtestRho >= 0 ? "+" : ""}${c.backtestRho.toFixed(2)}</span>
        </button>
      </div>
      <div class="hero-caption">Held-out future fix capture by top 20% modules &middot; ${c.lift.toFixed(1)}x lift vs random &middot; 95% CI ${c.capCiLow}%-${c.capCiHigh}%</div>
      <div class="hero-baselines-inline">
        STATIC AST <strong>${b.staticAst.toFixed(1)}%</strong> &nbsp;/&nbsp; FIXED PRIOR <strong>${b.fixedPrior.toFixed(1)}%</strong> &nbsp;/&nbsp; CHURN <strong>${b.churnOnly.toFixed(1)}%</strong> &nbsp;/&nbsp; LOC <strong>${b.locOnly.toFixed(1)}%</strong> &nbsp;/&nbsp; RANDOM <strong>20.0%</strong>
      </div>
      <p class="hero-reason">${modeLabel}. Status rationale: ${c.confidenceReason}.</p>
      <div class="hero-caveat">
        Label caveat: "Bug fixes" are inferred from commit-message keywords (<code>fix</code>, <code>bug</code>, <code>revert</code>, <code>regression</code>), not SZZ defect tracing. A fix touching a file signals repair proximity, not guaranteed defect origin.${c.socialNote ? `<br/>Maintainer note: ${c.socialNote}` : ""}
      </div>
    </div>
    <div class="hero-right">
      <div class="label" style="margin-bottom:12px;">Baseline Capture Comparison // Tick = 20% Random</div>
      ${baselineRowsHtml}
    </div>
  </div>
  <details class="cal-drawer" id="calDrawer">
    <summary>Calibration weights &amp; rolling T1 &rarr; T2 &rarr; T3 methodology</summary>
    <div class="cal-grid">
      <div class="cal-weights">
        <div class="label" style="margin-bottom:10px;">Learned 4-Pillar Weights (Fit on T1->T2, λ=${c.shrinkageLambda})</div>
        ${weightsRows}
      </div>
      <div class="cal-notes">
        <div class="label" style="margin-bottom:8px;">Rolling-Origin Out-of-Sample Protocol</div>
        Weights are fit on <strong>T1 (${c.t1Commits} commits) -> T2 (${c.t2Commits} commits)</strong> across <strong>N=${c.sampleSize}</strong> files, then frozen and evaluated strictly out-of-sample on unseen <strong>T3 (${c.t3Commits} commits, N=${c.evalSampleSize} files, ${c.t2Fixes} keyword-labeled fixes${c.prEnriched ? " + GitHub PR friction" : ""})</strong>.
        Historical AST snapshots at each boundary are read via <code>git cat-file --batch</code>.
        Out-of-sample Spearman rank correlation: <strong>ρ=${c.backtestRho >= 0 ? "+" : ""}${c.backtestRho.toFixed(2)}</strong> (95% bootstrap CI: <strong>${c.rhoCiLow >= 0 ? "+" : ""}${c.rhoCiLow.toFixed(2)}..${c.rhoCiHigh >= 0 ? "+" : ""}${c.rhoCiHigh.toFixed(2)}</strong>).
      </div>
    </div>
  </details>
`;

const calDrawer = document.getElementById("calDrawer");
const auditBtn = document.getElementById("auditJumpBtn");
auditBtn.addEventListener("click", () => {
  calDrawer.open = !calDrawer.open;
  auditBtn.setAttribute("aria-expanded", calDrawer.open ? "true" : "false");
});
calDrawer.addEventListener("toggle", () => {
  auditBtn.setAttribute("aria-expanded", calDrawer.open ? "true" : "false");
});

// Subtle count-up on headline metric (skipped if prefers-reduced-motion)
if (!REDUCED_MOTION && c.top20Capture > 0) {
  const el = document.getElementById("heroNum");
  const target = c.top20Capture;
  const dur = 480;
  const t0 = performance.now();
  function tick(now) {
    const k = Math.min(1, (now - t0) / dur);
    const eased = 1 - Math.pow(1 - k, 3);
    el.textContent = (target * eased).toFixed(1) + "%";
    if (k < 1) requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

// Inspector Drawer
const drawer = document.getElementById("drawer");
const backdrop = document.getElementById("backdrop");
let lastFocus = null;

function openDrawer(f) {
  lastFocus = document.activeElement;
  const pMeta = PILLAR_BY_KEY[f.driver];
  const weightsMap = f.effWeights || c.weights;
  const activePillars = PILLARS.filter(p => (weightsMap[p.key] || 0) > 0);
  const terms = activePillars.map(p => f.contributions[p.key].toFixed(1)).join(" + ");

  const contribRows = PILLARS.map(p => {
    const pct = Math.round(f.pillars[p.key]);
    const pts = f.contributions[p.key].toFixed(1);
    const w = weightsMap[p.key] || 0;
    const offLabel = f.role === "interface" && p.key === "complexity_peak" ? "[INTERFACE]" : "[OFF]";
    return `
      <div class="pm-row" style="opacity:${w === 0 ? "0.4" : "1"}">
        <div class="pm-head">
          <span class="label" style="color:var(${p.cssVar})">${p.icon} ${p.short} <span style="color:var(--text-dim);letter-spacing:0.04em">${w === 0 ? offLabel : `(p${pct} x ${w}%)`}</span></span>
          <span style="font-family:var(--mono);font-size:12px">+${pts} pts</span>
        </div>
        <div class="pm-track"><div class="pm-fill" style="width:${pct}%;background:var(${p.cssVar})"></div></div>
      </div>`;
  }).join("");

  const partnersHtml = f.partners.length
    ? f.partners.map(pt => `
        <div class="bond-row">
          <span class="bond-files" title="${pt.partner}">${pt.partner}${pt.cross ? '<span class="cross-tag">cross</span>' : ''}</span>
          <span class="bond-right" style="color:var(--p-coup)">${pt.conf}% (${pt.coChanges}x)</span>
        </div>`).join("")
    : `<div style="font-size:13px;color:var(--text-dim)">No strong temporal coupling partners detected.</div>`;

  const scoreColor = f.score >= 85 ? "var(--risk)" : "var(--text)";

  const covKvHtml = f.coverage !== null && f.coverage !== undefined
    ? `<div><div class="label">Line Coverage (HEAD)</div><div class="v" style="color:var(${covColorVar(f.coverage)})">${f.coverage}%</div></div>`
    : "";

  document.getElementById("drawerContent").innerHTML = `
    <div class="label">Rank #${String(f.rank).padStart(2, "0")} // ${f.lang} // ${f.role === "interface" ? "interface" : "src"}${f.blindHotspot ? '<span class="blind-tag">blind hotspot</span>' : ''}${f.role === "interface" ? '<span class="iface-tag">interface</span>' : ''}${f.essential ? '<span class="ess-tag">essential</span>' : ''}</div>
    <h3 style="margin:8px 0 10px;font-family:var(--mono);font-size:15px;font-weight:500;word-break:break-all;">${f.path}</h3>
    <div style="display:flex;align-items:baseline;justify-content:space-between;gap:12px;padding-bottom:14px;border-bottom:1px solid var(--line);">
      <span class="label" style="color:var(${pMeta.cssVar})">${pMeta.icon} ${f.diagnosis}</span>
      <span style="font-family:var(--mono);font-size:24px;font-weight:300;color:${scoreColor}">${f.score} <span style="font-size:12px;color:var(--text-dim)">/ 100</span></span>
    </div>
    <div style="margin:16px 0;padding:14px;background:var(--surface);border:1px solid var(--line);border-left:2px solid var(${pMeta.cssVar});">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <span class="label">Recommended Action</span>
        <button type="button" class="ghost-btn subtle" id="drawerCopyBtn">Copy</button>
      </div>
      <div style="font-size:14.5px;line-height:1.55;color:var(--text);">${f.action}</div>
    </div>
    <div class="d-kv">
      <div><div class="label">Commits / Churn</div><div class="v">${f.commits} <span style="font-size:12px;color:var(--text-dim)">(${f.churn.toLocaleString()}L)</span></div></div>
      <div><div class="label">Fix Commits (KW)</div><div class="v">${f.fixes} <span style="font-size:12px;color:var(--text-dim)">(${f.fixRatio}%)</span></div></div>
      <div><div class="label">Hunk Rework (&le;14d)</div><div class="v">${f.reworkRate}%</div></div>
      <div><div class="label">${f.role === "interface" ? "Module Role" : "Worst Function"}</div><div class="v">${f.role === "interface" ? "Contract" : `${f.maxFnCog} <span style="font-size:12px;color:var(--text-dim)">(${f.maxFnLines}L)</span>`}</div>${f.role !== "interface" && f.worstFnName ? `<div style="font-family:var(--mono);font-size:11px;color:var(--text-dim);margin-top:3px;word-break:break-all">${f.worstFnName}:${f.worstFnLine}</div>` : ""}</div>
      <div><div class="label">Distinct Authors</div><div class="v">${f.authors}</div></div>
      <div><div class="label">SLOC / Nesting</div><div class="v">${f.sloc} <span style="font-size:12px;color:var(--text-dim)">(d${f.maxNesting})</span></div></div>
      ${covKvHtml}
    </div>
    <div class="label" style="margin-top:20px;">Exact Score Contribution (No Black Box)</div>
    <div class="equation-bar">SCORE = ${terms} = <strong style="color:var(--text)">${f.score}</strong> / 100</div>
    ${contribRows}
    <div class="label" style="margin:22px 0 8px;">Co-Changing Partners (Conditional Prob.)</div>
    <div>${partnersHtml}</div>
  `;

  document.getElementById("drawerCopyBtn").addEventListener("click", (e) => {
    const snippet = `[Usury #${f.rank}] ${f.path} (Score ${f.score}, ${f.diagnosis}): ${f.action}`;
    void copyText(snippet, e.currentTarget);
  });

  drawer.classList.add("open");
  backdrop.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");
  document.getElementById("drawerClose").focus();
}
function closeDrawer() {
  drawer.classList.remove("open");
  backdrop.classList.remove("open");
  drawer.setAttribute("aria-hidden", "true");
  if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
}
document.getElementById("drawerClose").addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });

// 01 / Priority Ledger Cards (no repeated red tags; large mono rank & score + 4-bar breakdown)
const ledger = document.getElementById("ledgerGrid");
DATA.files.slice(0, 3).forEach(f => {
  const sp = splitPath(f.path);
  const pMeta = PILLAR_BY_KEY[f.driver];
  const scoreColor = f.score >= 85 ? "var(--risk)" : "var(--text)";

  const weightsMap = f.effWeights || c.weights;
  const pillarBarsHtml = PILLARS.map(p => {
    const pct = Math.round(f.pillars[p.key]);
    const pts = f.contributions[p.key];
    const off = (weightsMap[p.key] || 0) === 0;
    return `
      <div class="mp-row" style="opacity:${off ? "0.35" : "1"}">
        <span class="mp-label">${p.short}</span>
        <div class="mp-track"><div class="mp-fill" style="width:${pct}%;background:var(${p.cssVar})"></div></div>
        <span class="mp-pts">${off ? "--" : `+${pts.toFixed(0)}`}</span>
      </div>`;
  }).join("");

  const el = document.createElement("article");
  el.className = "frame ledger-card";
  el.tabIndex = 0;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `Inspect priority #${f.rank} ${f.path}, score ${f.score}, ${f.diagnosis}`);
  el.innerHTML = `
    <div>
      <div class="lc-top">
        <div class="lc-rank">${String(f.rank).padStart(2, "0")}</div>
        <div class="lc-score-block">
          <div class="lc-score" style="color:${scoreColor}">${Math.round(f.score)}</div>
          <div class="label" style="font-size:9.5px;margin-top:3px;">Risk Score</div>
        </div>
      </div>
      <div class="lc-file">${sp.name}${f.blindHotspot ? '<span class="blind-tag">blind</span>' : ''}${f.role === "interface" ? '<span class="iface-tag">interface</span>' : ''}${f.essential ? '<span class="ess-tag">essential</span>' : ''}</div>
      <div class="lc-path">${sp.dir}</div>
      <div class="lc-driver-line"><span style="color:var(${pMeta.cssVar})">${pMeta.icon}</span> ${f.diagnosis}</div>
      <p class="lc-action">${f.action}</p>
    </div>
    <div>
      <div class="mini-pillars" aria-label="Four-pillar score breakdown">
        ${pillarBarsHtml}
      </div>
      <div class="lc-telemetry" style="margin-top:14px;">
        <span><b>${f.fixes}</b> fixes (${f.fixRatio}%)</span>
        <span><b>${f.reworkRate}%</b> rework</span>
        <span>${f.role === "interface" ? "<b>contract</b>" : `fn <b>${f.maxFnCog}</b>`}</span>
        <span><b>${f.cochanges}</b> co-chg</span>
        ${f.coverage !== null && f.coverage !== undefined ? `<span>cov <b style="color:var(${covColorVar(f.coverage)})">${f.coverage}%</b></span>` : ""}
      </div>
      <div class="lc-foot">
        <span class="inspect-link">Inspect math &rarr;</span>
        <button type="button" class="ghost-btn subtle">Copy</button>
      </div>
    </div>
  `;
  const copyBtn = el.querySelector(".ghost-btn");
  copyBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const snippet = `[Usury #${f.rank}] ${f.path} (Score ${f.score}, ${f.diagnosis}): ${f.action}`;
    void copyText(snippet, copyBtn);
  });
  el.addEventListener("click", () => openDrawer(f));
  el.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); openDrawer(f); }
  });
  ledger.appendChild(el);
});

// Greedy 8-slot label collision solver
function placeLabelBox(cx, cy, textLen, placed, dots, bounds) {
  const w = textLen * 6.4 + 8;
  const h = 14;
  const candidates = [
    { dx: 10, dy: -8, anchor: "start" },
    { dx: -10, dy: -8, anchor: "end" },
    { dx: 10, dy: 14, anchor: "start" },
    { dx: -10, dy: 14, anchor: "end" },
    { dx: 0, dy: -13, anchor: "middle" },
    { dx: 0, dy: 18, anchor: "middle" },
    { dx: 14, dy: 4, anchor: "start" },
    { dx: -14, dy: 4, anchor: "end" },
  ];
  let best = null, bestCost = Infinity;

  for (const cand of candidates) {
    const tx = cx + cand.dx, ty = cy + cand.dy;
    const x0 = cand.anchor === "start" ? tx : (cand.anchor === "end" ? tx - w : tx - w / 2);
    const x1 = x0 + w, y0 = ty - h + 3, y1 = ty + 3;

    let cost = 0;
    if (x0 < bounds.l || x1 > bounds.r || y0 < bounds.t || y1 > bounds.b) cost += 600;
    for (const box of placed) {
      const ox = Math.max(0, Math.min(x1, box.x1) - Math.max(x0, box.x0));
      const oy = Math.max(0, Math.min(y1, box.y1) - Math.max(y0, box.y0));
      if (ox > 0 && oy > 0) cost += 250 + ox * oy;
    }
    for (const d of dots) {
      if (d.x >= x0 - d.r && d.x <= x1 + d.r && d.y >= y0 - d.r && d.y <= y1 + d.r) cost += 50;
    }
    if (cost < bestCost) {
      bestCost = cost;
      best = { x: tx, y: ty, anchor: cand.anchor, box: { x0, x1, y0, y1 } };
    }
  }
  if (best) placed.push(best.box);
  return best;
}

// 02 / Charts
function renderCharts() {
  const textCol = cssColor("--text");
  const dimCol = cssColor("--text-dim");
  const lineCol = cssColor("--line-strong");
  const riskCol = cssColor("--risk");
  const riskWash = cssColor("--risk-wash");
  const coupCol = cssColor("--p-coup");
  const surface = cssColor("--surface");

  // Risk Quadrants Scatter
  const svg = document.getElementById("scatterSvg");
  const W = 640, H = 380, pad = { l: 48, r: 20, t: 32, b: 52 };
  const files = DATA.files;
  if (files.length) {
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
      `<text x="${pad.l}" y="15" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="9.5" letter-spacing="1.1" text-anchor="start">COMPLEX / STABLE</text>`,
      `<text x="${W - pad.r}" y="15" fill="${riskCol}" font-family="ui-monospace,monospace" font-size="10" font-weight="600" letter-spacing="1.1" text-anchor="end">HIGH CHURN + COMPLEXITY — PRIORITIZE</text>`,
      `<rect x="${medX.toFixed(1)}" y="${pad.t}" width="${(W - pad.r - medX).toFixed(1)}" height="${(medY - pad.t).toFixed(1)}" fill="${riskWash}"/>`,
      `<line class="draw-line" x1="${medX.toFixed(1)}" y1="${pad.t}" x2="${medX.toFixed(1)}" y2="${H - pad.b}" stroke="${lineCol}" stroke-width="1" stroke-dasharray="3 3"/>`,
      `<line class="draw-line" x1="${pad.l}" y1="${medY.toFixed(1)}" x2="${W - pad.r}" y2="${medY.toFixed(1)}" stroke="${lineCol}" stroke-width="1" stroke-dasharray="3 3"/>`,
      `<line class="draw-line" x1="${pad.l}" y1="${H - pad.b}" x2="${W - pad.r}" y2="${H - pad.b}" stroke="${textCol}" stroke-width="1"/>`,
      `<line class="draw-line" x1="${pad.l}" y1="${pad.t}" x2="${pad.l}" y2="${H - pad.b}" stroke="${textCol}" stroke-width="1"/>`,
      `<text x="${W - pad.r}" y="${H - 6}" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="9.5" letter-spacing="1" text-anchor="end">BOTTOM-RIGHT: ACTIVE / LOW COMPLEXITY</text>`,
    ];

    for (let exp = minX; exp <= maxX; exp++) {
      const val = Math.pow(10, exp);
      const x = sx(val);
      const lbl = val >= 1000 ? `${val / 1000}k` : `${val}`;
      parts.push(`<line x1="${x.toFixed(1)}" y1="${H - pad.b}" x2="${x.toFixed(1)}" y2="${H - pad.b + 4}" stroke="${textCol}" stroke-width="1"/>`);
      parts.push(`<text x="${x.toFixed(1)}" y="${H - pad.b + 16}" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="10" text-anchor="middle">${lbl}</text>`);
    }
    for (let i = 0; i <= 4; i++) {
      const v = Math.round((maxY * i) / 4);
      const y = sy(v);
      parts.push(`<line x1="${pad.l - 4}" y1="${y.toFixed(1)}" x2="${pad.l}" y2="${y.toFixed(1)}" stroke="${textCol}" stroke-width="1"/>`);
      parts.push(`<text x="${pad.l - 8}" y="${(y + 3).toFixed(1)}" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="10" text-anchor="end">${v}</text>`);
    }
    parts.push(
      `<text x="${pad.l}" y="${H - 6}" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="10" letter-spacing="1" text-anchor="start">TOTAL CHURN LINES (LOG) &rarr;</text>`,
      `<text x="13" y="${(pad.t + H - pad.b) / 2}" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="10" letter-spacing="1" text-anchor="middle" transform="rotate(-90 13 ${(pad.t + H - pad.b) / 2})">WORST FUNCTION COGNITIVE</text>`
    );

    const dotCoords = files.map(f => ({
      rank: f.rank,
      x: sx(f.churn),
      y: sy(f.maxFnCog),
      r: 4 + 9 * Math.sqrt(f.cochanges / maxCo),
    }));
    const dotByRank = Object.fromEntries(dotCoords.map(d => [d.rank, d]));

    [...files].reverse().forEach(f => {
      const d = dotByRank[f.rank];
      const strokeCol = cssColor(PILLAR_BY_KEY[f.driver].cssVar);
      if (f.role === "interface") {
        const r = Math.max(4.5, d.r * 0.85);
        const pts = `${d.x.toFixed(1)},${(d.y - r).toFixed(1)} ${(d.x + r).toFixed(1)},${d.y.toFixed(1)} ${d.x.toFixed(1)},${(d.y + r).toFixed(1)} ${(d.x - r).toFixed(1)},${d.y.toFixed(1)}`;
        parts.push(`<polygon class="sdot" tabindex="0" role="button" aria-label="#${f.rank} ${f.path} (interface), score ${f.score}, ${f.diagnosis}" data-rank="${f.rank}" points="${pts}" fill="${surface}" stroke="${strokeCol}" stroke-width="1.3" style="cursor:pointer"/>`);
      } else {
        parts.push(`<circle class="sdot" tabindex="0" role="button" aria-label="#${f.rank} ${f.path}, score ${f.score}, ${f.diagnosis}" data-rank="${f.rank}" cx="${d.x.toFixed(1)}" cy="${d.y.toFixed(1)}" r="${d.r.toFixed(1)}" fill="${strokeCol}" fill-opacity="0.22" stroke="${strokeCol}" stroke-width="1.2" style="cursor:pointer"/>`);
      }
    });

    const placedBoxes = [];
    const bounds = { l: pad.l + 2, r: W - pad.r - 2, t: pad.t + 2, b: H - pad.b - 2 };
    const labelTargets = [...files.slice(0, 4)];
    const peakCog = files.reduce((a, b) => (b.maxFnCog > a.maxFnCog ? b : a), files[0]);
    if (peakCog && !labelTargets.some(f => f.rank === peakCog.rank)) labelTargets.push(peakCog);
    labelTargets.forEach(f => {
      const d = dotByRank[f.rank];
      const lbl = splitPath(f.path).name;
      const slot = placeLabelBox(d.x, d.y, lbl.length, placedBoxes, dotCoords, bounds);
      if (slot) {
        parts.push(`<text x="${slot.x.toFixed(1)}" y="${slot.y.toFixed(1)}" fill="${textCol}" stroke="${surface}" stroke-width="3.5" paint-order="stroke" font-family="ui-monospace,monospace" font-size="10" text-anchor="${slot.anchor}" style="pointer-events:none">${lbl}</text>`);
      }
    });

    svg.innerHTML = parts.join("");
    const byRank = Object.fromEntries(files.map(f => [f.rank, f]));
    svg.querySelectorAll(".sdot").forEach(el => {
      const f = byRank[Number(el.dataset.rank)];
      el.addEventListener("mousemove", ev => showTip(ev,
        `#${f.rank} ${f.path}<br/>SCORE ${f.score} // ${f.diagnosis.toUpperCase()}<br/>` +
        `CHURN ${f.churn.toLocaleString()}L (${f.commits} commits) &middot; FIXES ${f.fixes} (${f.fixRatio}%)<br/>` +
        `WORST FN ${f.worstFnName ? `${f.worstFnName}:${f.worstFnLine} ` : ""}(cog ${f.maxFnCog}) &middot; CO-CHG ${f.cochanges}`
      ));
      el.addEventListener("mouseleave", hideTip);
      el.addEventListener("click", () => openDrawer(f));
      el.addEventListener("keydown", ev => {
        if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); openDrawer(f); }
      });
    });
  }

  // Coupling Graph: thin 1px edges, small crisp nodes, label EVERY node that has an edge above threshold
  const gsvg = document.getElementById("graphSvg");
  const bondList = document.getElementById("bondList");
  const visPairs = DATA.pairs.slice(0, 6);
  if (!visPairs.length) {
    gsvg.innerHTML = `<text x="270" y="125" fill="${dimCol}" font-family="ui-monospace,monospace" font-size="11" letter-spacing="1" text-anchor="middle">NO STRONG TEMPORAL COUPLING BONDS DETECTED</text>`;
    return;
  }

  const deg = {};
  visPairs.forEach(p => {
    deg[p.a] = (deg[p.a] || 0) + p.coChanges;
    deg[p.b] = (deg[p.b] || 0) + p.coChanges;
  });
  const nodes = Object.keys(deg).sort((a, b) => deg[b] - deg[a]);

  // Disambiguate colliding basenames (e.g. globset/lib.rs vs ignore/lib.rs)
  const baseCounts = {};
  nodes.forEach(n => { const b = splitPath(n).name; baseCounts[b] = (baseCounts[b] || 0) + 1; });
  const shortOf = (fullPath) => {
    const segs = fullPath.split("/");
    const base = segs[segs.length - 1];
    if ((baseCounts[base] || 0) <= 1 || segs.length < 2) return base;
    const parent = segs[segs.length - 2] === "src" && segs.length >= 3 ? segs[segs.length - 3] : segs[segs.length - 2];
    return `${parent}/${base}`;
  };

  const cx = 270, cy = 125;
  const pos = {};
  nodes.forEach((n, i) => {
    const ang = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    pos[n] = { x: cx + 170 * Math.cos(ang), y: cy + 84 * Math.sin(ang), short: shortOf(n) };
  });
  for (let iter = 0; iter < 40; iter++) {
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = pos[nodes[i]], b = pos[nodes[j]];
        const dx = b.x - a.x, dy = b.y - a.y;
        const d = Math.hypot(dx, dy) || 1;
        if (d < 98) {
          const push = (98 - d) * 0.14;
          const ux = dx / d, uy = dy / d;
          a.x -= ux * push; a.y -= uy * push;
          b.x += ux * push; b.y += uy * push;
        }
      }
    }
    visPairs.forEach(p => {
      const a = pos[p.a], b = pos[p.b];
      const dx = b.x - a.x, dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      if (d > 155) {
        const pull = (d - 155) * 0.04;
        const ux = dx / d, uy = dy / d;
        a.x += ux * pull; a.y += uy * pull;
        b.x -= ux * pull; b.y -= uy * pull;
      }
    });
    nodes.forEach(n => {
      pos[n].x = Math.max(76, Math.min(464, pos[n].x));
      pos[n].y = Math.max(28, Math.min(222, pos[n].y));
    });
  }

  const gDots = nodes.map(n => ({ x: pos[n].x, y: pos[n].y, r: 6 }));
  const gPlaced = [];
  const gBounds = { l: 6, r: 534, t: 8, b: 244 };

  let gparts = [];
  visPairs.forEach((p, idx) => {
    const a = pos[p.a], b = pos[p.b];
    gparts.push(`<line class="edge draw-line" data-a="${p.a}" data-b="${p.b}" data-pidx="${idx}" x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="${coupCol}" stroke-opacity="0.58" stroke-width="1" style="cursor:pointer;transition:opacity 120ms ease"/>`);
  });
  // Label EVERY connected node cleanly with collision-avoiding placement
  nodes.forEach(n => {
    const p = pos[n];
    gparts.push(`<circle class="gnode" tabindex="0" role="button" aria-label="Coupled module ${n}" data-node="${n}" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.5" fill="${surface}" stroke="${coupCol}" stroke-width="1.4" style="cursor:pointer;transition:opacity 120ms ease"/>`);
    const slot = placeLabelBox(p.x, p.y, p.short.length, gPlaced, gDots, gBounds);
    const lx = slot ? slot.x : p.x + 8;
    const ly = slot ? slot.y : p.y - 6;
    const anchor = slot ? slot.anchor : "start";
    gparts.push(`<text class="glabel" data-node="${n}" x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" fill="${textCol}" stroke="${surface}" stroke-width="3.5" paint-order="stroke" font-family="ui-monospace,monospace" font-size="10" text-anchor="${anchor}" style="pointer-events:none;transition:opacity 120ms ease">${p.short}</text>`);
  });
  gsvg.innerHTML = gparts.join("");

  const edges = gsvg.querySelectorAll(".edge");
  const gnodes = gsvg.querySelectorAll(".gnode");
  const glabels = gsvg.querySelectorAll(".glabel");
  const fileByPath = Object.fromEntries(DATA.files.map(f => [f.path, f]));

  function focusCluster(name) {
    const conn = new Set([name]);
    edges.forEach(e => {
      const hit = e.dataset.a === name || e.dataset.b === name;
      e.style.opacity = hit ? "1" : "0.1";
      if (hit) { conn.add(e.dataset.a); conn.add(e.dataset.b); }
    });
    gnodes.forEach(n => { n.style.opacity = conn.has(n.dataset.node) ? "1" : "0.18"; });
    glabels.forEach(l => { l.style.opacity = conn.has(l.dataset.node) ? "1" : "0.14"; });
  }
  function clearCluster() {
    edges.forEach(e => { e.style.opacity = "0.58"; });
    gnodes.forEach(n => { n.style.opacity = "1"; });
    glabels.forEach(l => { l.style.opacity = "1"; });
  }

  edges.forEach(el => {
    const p = visPairs[Number(el.dataset.pidx)];
    el.addEventListener("mousemove", ev => showTip(ev,
      `${p.a} <-> ${p.b}<br/>CO-CHANGES: ${p.coChanges}<br/>P(B|A) ${p.pBA}% &middot; P(A|B) ${p.pAB}%`
    ));
    el.addEventListener("mouseleave", hideTip);
  });
  gnodes.forEach(el => {
    const name = el.dataset.node;
    el.addEventListener("mouseenter", () => focusCluster(name));
    el.addEventListener("focus", () => focusCluster(name));
    el.addEventListener("mousemove", ev => showTip(ev, `${name}<br/>Click or press Enter to inspect`));
    el.addEventListener("mouseleave", () => { clearCluster(); hideTip(); });
    el.addEventListener("blur", clearCluster);
    el.addEventListener("click", () => { if (fileByPath[name]) openDrawer(fileByPath[name]); });
    el.addEventListener("keydown", ev => {
      if ((ev.key === "Enter" || ev.key === " ") && fileByPath[name]) { ev.preventDefault(); openDrawer(fileByPath[name]); }
    });
  });

  bondList.innerHTML = visPairs.map(p => {
    const maxConf = Math.max(p.pBA, p.pAB);
    const crossTag = p.cross ? '<span class="cross-tag">cross</span>' : '';
    const ifaceTag = p.kind && p.kind !== "src-src" ? '<span class="iface-tag">iface</span>' : '';
    return `
      <div class="bond-row" title="Conditional co-change probability: P(B|A)=${p.pBA}%, P(A|B)=${p.pAB}% (${p.kind || "src-src"})">
        <div class="bond-files">${shortOf(p.a)} &harr; ${shortOf(p.b)} <span style="color:var(--text-dim)">(${p.coChanges}x)</span>${crossTag}${ifaceTag}</div>
        <div class="bond-right">
          <div class="bond-bar"><div style="width:${maxConf}%"></div></div>
          <span style="color:${maxConf >= 50 ? "var(--p-coup)" : "var(--text-dim)"};min-width:34px;text-align:right">${maxConf.toFixed(0)}%</span>
        </div>
      </div>`;
  }).join("");
}

// Theme & Density toggles (dark default, light optional)
const themeBtn = document.getElementById("themeBtn");
function applyTheme(mode) {
  document.documentElement.setAttribute("data-theme", mode);
  themeBtn.textContent = mode === "dark" ? "Light mode" : "Dark mode";
  safeSet("usury_theme_v2", mode);
}
const savedTheme = safeGet("usury_theme_v2");
if (savedTheme === "dark" || savedTheme === "light") applyTheme(savedTheme);
themeBtn.addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "dark" ? "light" : "dark");
  renderCharts();
  if (typeof renderCodeCity === "function" && typeof cityState !== "undefined" && cityState.active) {
    renderCodeCity();
  }
});

const densityBtn = document.getElementById("densityBtn");
const modTable = document.getElementById("moduleTable");
function applyDensity(compact) {
  modTable.classList.toggle("compact", compact);
  densityBtn.textContent = compact ? "Comfortable rows" : "Compact rows";
  safeSet("usury_compact", compact ? "1" : "0");
}
if (safeGet("usury_compact") === "1") applyDensity(true);
densityBtn.addEventListener("click", () => applyDensity(!modTable.classList.contains("compact")));

// 03 / Module Table + Filters
let activeDriver = "all", activeRole = "all", onlyBlind = false, sortCol = "score", sortAsc = false;
const ifaceCount = DATA.files.filter(f => f.role === "interface").length;
const srcCount = DATA.files.length - ifaceCount;
if (DATA.coverageLoaded) {
  const covTh = document.getElementById("covColHead");
  if (covTh) covTh.style.display = "";
}
const tabDefs = [
  { id: "all", label: "All (" + DATA.files.length + ")" },
  ...PILLARS.map(p => ({
    id: p.key,
    label: p.short + " (" + DATA.files.filter(f => f.driver === p.key).length + ")",
  })),
];
const tabsEl = document.getElementById("filterTabs");

function setActiveDriver(id) {
  activeDriver = id;
  tabsEl.querySelectorAll(".ghost-btn[data-id]").forEach(btn => {
    const on = btn.dataset.id === id;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
  renderTable();
}

function setActiveRole(role) {
  activeRole = role;
  tabsEl.querySelectorAll(".ghost-btn[data-role]").forEach(btn => {
    const on = btn.dataset.role === role;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
  });
  renderTable();
}

tabDefs.forEach(def => {
  const b = document.createElement("button");
  b.type = "button";
  b.role = "tab";
  b.dataset.id = def.id;
  b.className = "ghost-btn subtle" + (def.id === "all" ? " active" : "");
  b.setAttribute("aria-selected", def.id === "all" ? "true" : "false");
  b.textContent = def.label;
  b.addEventListener("click", () => setActiveDriver(def.id));
  tabsEl.appendChild(b);
});

if (ifaceCount > 0) {
  [
    { role: "src", label: `Src (${srcCount})` },
    { role: "interface", label: `Interfaces (${ifaceCount})` },
  ].forEach(def => {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.role = def.role;
    b.className = "ghost-btn subtle";
    b.setAttribute("aria-pressed", "false");
    b.textContent = def.label;
    b.addEventListener("click", () => setActiveRole(activeRole === def.role ? "all" : def.role));
    tabsEl.appendChild(b);
  });
}

if (DATA.coverageLoaded && (DATA.blindHotspots || 0) > 0) {
  const bb = document.createElement("button");
  bb.type = "button";
  bb.className = "ghost-btn subtle";
  bb.setAttribute("aria-pressed", "false");
  bb.textContent = `Blind (${DATA.blindHotspots})`;
  bb.addEventListener("click", () => {
    onlyBlind = !onlyBlind;
    bb.classList.toggle("active", onlyBlind);
    bb.setAttribute("aria-pressed", onlyBlind ? "true" : "false");
    renderTable();
  });
  tabsEl.appendChild(bb);
}

function renderTable() {
  const q = document.getElementById("searchInput").value.trim().toLowerCase();
  const rows = DATA.files
    .filter(f => activeDriver === "all" || f.driver === activeDriver)
    .filter(f => activeRole === "all" || f.role === activeRole)
    .filter(f => !onlyBlind || f.blindHotspot)
    .filter(f => !q || f.path.toLowerCase().includes(q) || f.diagnosis.toLowerCase().includes(q) || (f.role || "").includes(q))
    .slice()
    .sort((a, b) => {
      const va = a[sortCol], vb = b[sortCol];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === "string") return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
      return sortAsc ? va - vb : vb - va;
    });

  const tbody = document.getElementById("tableBody");
  tbody.innerHTML = rows.map(f => {
    const pMeta = PILLAR_BY_KEY[f.driver];
    const numColor = f.score >= 85 ? "var(--risk)" : "var(--text)";
    const covTd = DATA.coverageLoaded
      ? `<td class="num" style="color:var(${covColorVar(f.coverage)})">${f.coverage !== null && f.coverage !== undefined ? `${f.coverage}%` : "-"}</td>`
      : "";
    return `
      <tr tabindex="0" data-rank="${f.rank}" aria-label="Row #${f.rank} ${f.path}, ${f.diagnosis}, score ${f.score}">
        <td style="font-family:var(--mono);color:var(--text-dim)">${String(f.rank).padStart(2, "0")}</td>
        <td><code>${f.path}</code>${f.blindHotspot ? '<span class="blind-tag">blind</span>' : ''}${f.role === "interface" ? '<span class="iface-tag">interface</span>' : ''}${f.essential ? '<span class="ess-tag">essential</span>' : ''}</td>
        <td>
          <button type="button" class="diag-filter-btn" data-filter="${f.driver}" style="color:var(${pMeta.cssVar})" title="Filter table by ${f.diagnosis}">
            ${pMeta.icon} ${f.diagnosis}
          </button>
        </td>
        <td class="num">
          <span class="score-cell">
            <span class="sbar"><div style="width:${f.score}%;background:${f.score >= 85 ? "var(--risk)" : "var(--text)"}"></div></span>
            <span style="color:${numColor};min-width:32px;">${f.score}</span>
          </span>
        </td>
        <td class="num">${f.commits}</td>
        <td class="num">${f.fixes} <span style="color:var(--text-dim)">(${f.fixRatio}%)</span></td>
        <td class="num">${f.reworkRate}%</td>
        <td class="num">${f.role === "interface" ? '<span style="color:var(--text-dim)">contract</span>' : f.maxFnCog}</td>
        <td class="num">${f.cochanges}</td>
        ${covTd}
      </tr>`;
  }).join("");

  const byRank = Object.fromEntries(DATA.files.map(f => [f.rank, f]));
  tbody.querySelectorAll("tr").forEach(tr => {
    const f = byRank[Number(tr.dataset.rank)];
    tr.addEventListener("click", () => openDrawer(f));
    tr.addEventListener("keydown", ev => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); openDrawer(f); }
    });
  });
  tbody.querySelectorAll(".diag-filter-btn").forEach(btn => {
    btn.addEventListener("click", ev => {
      ev.stopPropagation();
      const target = btn.dataset.filter;
      setActiveDriver(activeDriver === target ? "all" : target);
    });
  });
}

document.getElementById("searchInput").addEventListener("input", renderTable);
document.querySelectorAll("th[data-col]").forEach(th => {
  th.addEventListener("click", () => {
    const col = th.dataset.col;
    if (sortCol === col) sortAsc = !sortAsc; else { sortCol = col; sortAsc = col === "path" || col === "rank"; }
    renderTable();
  });
});

// Subtle section reveal observer (no-op when reduced motion)
const sections = document.querySelectorAll(".reveal");
if (REDUCED_MOTION || !("IntersectionObserver" in window)) {
  sections.forEach(s => s.classList.add("visible"));
} else {
  const io = new IntersectionObserver(entries => {
    entries.forEach(e => {
      if (e.isIntersecting) { e.target.classList.add("visible"); io.unobserve(e.target); }
    });
  }, { threshold: 0.05 });
  sections.forEach(s => io.observe(s));
}

renderCharts();
renderTable();
