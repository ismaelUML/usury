// 02b / Orthographic 3D CodeCity + Cross-Boundary Coupling Arcs (pure offline Canvas)
const CITY_METRICS = {
  score: { label: "RISK SCORE", fmt: f => `${f.score} / 100` },
  maxFnCog: { label: "WORST FN COMPLEXITY", fmt: f => `cog ${f.maxFnCog}` },
  churn: { label: "TOTAL CHURN (LOG)", fmt: f => `${f.churn.toLocaleString()}L` },
  reworkRate: { label: "EARLY REWORK (<=14D)", fmt: f => `${f.reworkRate}%` },
  uncovered: {
    label: "UNCOVERED LINES (%)",
    fmt: f => (f.coverage === null || f.coverage === undefined ? "n/a" : `${(100 - f.coverage).toFixed(1)}% uncovered (${f.coverage}% cov)`),
  },
};
if (DATA.coverageLoaded) {
  const uncovBtn = document.getElementById("cityUncovBtn");
  if (uncovBtn) uncovBtn.style.display = "";
}

function hexWithAlpha(color, alpha) {
  const c = color.trim();
  if (c.startsWith("#")) {
    const full = c.length === 4 ? c[1] + c[1] + c[2] + c[2] + c[3] + c[3] : c.slice(1, 7);
    const n = Number.parseInt(full, 16);
    if (!Number.isNaN(n)) return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
  }
  return c;
}

function splitTreemap(items, x, z, w, d) {
  if (!items.length) return [];
  if (items.length === 1) return [{ ...items[0], x, z, w, d }];
  const total = items.reduce((s, it) => s + it.weight, 0) || 1;
  let acc = 0, cut = 1;
  for (let i = 0; i < items.length - 1; i++) {
    acc += items[i].weight;
    cut = i + 1;
    if (acc >= total * 0.5) break;
  }
  const left = items.slice(0, cut), right = items.slice(cut);
  const ratio = Math.max(0.08, Math.min(0.92, left.reduce((s, it) => s + it.weight, 0) / total));
  if (w >= d) {
    const w1 = w * ratio;
    return [
      ...splitTreemap(left, x, z, w1, d),
      ...splitTreemap(right, x + w1, z, w - w1, d),
    ];
  }
  const d1 = d * ratio;
  return [
    ...splitTreemap(left, x, z, w, d1),
    ...splitTreemap(right, x, z + d1, w, d - d1),
  ];
}

function buildCityLayout(files) {
  if (!files.length) return { districts: [], buildings: [], byPath: {} };
  // Strip shared leading folders across nested files so one root file (e.g. build.rs)
  // doesn't collapse every crate/package into a single district.
  const nestedDirs = files.map(f => f.path.split("/").slice(0, -1)).filter(s => s.length > 0);
  let prefixLen = 0;
  if (nestedDirs.length > 1) {
    while (nestedDirs.every(s => s.length > prefixLen && s[prefixLen] === nestedDirs[0][prefixLen])) {
      prefixLen++;
    }
  }
  const containers = new Set(["src", "crates", "packages", "apps", "libs", "modules", "services"]);
  const groups = {};
  files.forEach(f => {
    const raw = f.path.split("/").slice(0, -1);
    let key = "root";
    if (raw.length) {
      const stripped = raw.slice(prefixLen);
      if (stripped.length >= 2 && containers.has(stripped[0])) key = stripped[1];
      else if (stripped.length >= 1) key = stripped[0];
      else key = raw[raw.length - 1];
    }
    (groups[key] = groups[key] || []).push(f);
  });

  const distItems = Object.entries(groups)
    .map(([name, list]) => ({
      name,
      files: list,
      weight: list.reduce((s, f) => s + Math.max(f.sloc || 20, 20), 0),
    }))
    .sort((a, b) => b.weight - a.weight);

  const rawDistricts = splitTreemap(distItems, -1.0, -1.0, 2.0, 2.0);
  const districts = [];
  const buildings = [];

  rawDistricts.forEach(dist => {
    const dPad = Math.min(0.036, Math.min(dist.w, dist.d) * 0.12);
    const dx = dist.x + dPad, dz = dist.z + dPad;
    const dw = Math.max(0.04, dist.w - dPad * 2), dd = Math.max(0.04, dist.d - dPad * 2);
    districts.push({ name: dist.name, x0: dx, z0: dz, x1: dx + dw, z1: dz + dd, count: dist.files.length });

    const bItems = dist.files
      .map(f => ({ file: f, weight: Math.max(f.sloc || 20, 20) }))
      .sort((a, b) => b.weight - a.weight);
    const innerPad = Math.min(0.02, Math.min(dw, dd) * 0.08);
    const bPlots = splitTreemap(bItems, dx + innerPad, dz + innerPad, Math.max(0.02, dw - innerPad * 2), Math.max(0.02, dd - innerPad * 2));
    bPlots.forEach(bp => {
      const aPad = Math.min(0.012, Math.min(bp.w, bp.d) * 0.16);
      const x0 = bp.x + aPad, z0 = bp.z + aPad;
      const x1 = Math.max(x0 + 0.008, bp.x + bp.w - aPad);
      const z1 = Math.max(z0 + 0.008, bp.z + bp.d - aPad);
      buildings.push({
        file: bp.file,
        district: dist.name,
        x0, z0, x1, z1,
        cx: (x0 + x1) * 0.5,
        cz: (z0 + z1) * 0.5,
      });
    });
  });

  const byPath = Object.fromEntries(buildings.map(b => [b.file.path, b]));
  return { districts, buildings, byPath };
}

function pointInPoly(px, py, pts) {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const xi = pts[i][0], yi = pts[i][1], xj = pts[j][0], yj = pts[j][1];
    if (((yi > py) !== (yj > py)) && (px < ((xj - xi) * (py - yi)) / ((yj - yi) || 1e-9) + xi)) {
      inside = !inside;
    }
  }
  return inside;
}

const cityLayout = buildCityLayout(DATA.files);
const cityState = {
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
};

function buildingHeight(f, metric) {
  const files = DATA.files;
  if (metric === "score") return 0.04 + (Math.max(0, Math.min(100, f.score)) / 100) * 0.92;
  if (metric === "uncovered") {
    if (f.coverage === null || f.coverage === undefined) return 0.04;
    return 0.04 + (Math.max(0, Math.min(100, 100 - f.coverage)) / 100) * 0.92;
  }
  if (metric === "churn") {
    const maxLog = Math.max(...files.map(x => Math.log1p(x.churn)), 1);
    return 0.04 + (Math.log1p(f.churn) / maxLog) * 0.92;
  }
  const maxVal = Math.max(...files.map(x => x[metric] || 0), 1);
  return 0.04 + ((f[metric] || 0) / maxVal) * 0.92;
}

function renderCodeCity() {
  const canvas = document.getElementById("cityCanvas");
  const stage = document.getElementById("cityStage");
  if (!canvas || !stage || !cityState.active) return;

  const rect = stage.getBoundingClientRect();
  const W = Math.max(300, Math.floor(rect.width));
  const H = Math.max(260, Math.floor(rect.height));
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== Math.floor(W * dpr) || canvas.height !== Math.floor(H * dpr)) {
    canvas.width = Math.floor(W * dpr);
    canvas.height = Math.floor(H * dpr);
  }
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

  if (!cityLayout.buildings.length) {
    ctx.fillStyle = dimCol;
    ctx.font = "12px ui-monospace, monospace";
    ctx.textAlign = "center";
    ctx.fillText("NO MODULES TO PROJECT", W / 2, H / 2);
    return;
  }

  const cosY = Math.cos(cityState.yaw), sinY = Math.sin(cityState.yaw);
  const cosP = Math.cos(cityState.pitch), sinP = Math.sin(cityState.pitch);
  const baseScale = Math.min(W * 0.34, H * 0.44) * cityState.zoom;
  const ox = W * 0.5;
  const oy = H * 0.62;

  const proj = (x, y, z) => {
    const x1 = x * cosY - z * sinY;
    const z1 = x * sinY + z * cosY;
    const y2 = y * cosP - z1 * sinP;
    const z2 = y * sinP + z1 * cosP;
    return [ox + x1 * baseScale, oy - y2 * baseScale, z2];
  };

  // Ground telemetry grid
  ctx.strokeStyle = lineCol;
  ctx.lineWidth = 1;
  for (let i = -5; i <= 5; i++) {
    const t = i / 5;
    const a = proj(t, 0, -1.04), b = proj(t, 0, 1.04);
    ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    const c = proj(-1.04, 0, t), d = proj(1.04, 0, t);
    ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.lineTo(d[0], d[1]); ctx.stroke();
  }

  // District footprints + collision-checked labels
  const usedDistLabels = [];
  cityLayout.districts.forEach(dist => {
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
    if (!collides) {
      usedDistLabels.push({ x0, x1, y0, y1 });
      ctx.fillStyle = dimCol;
      ctx.textAlign = "center";
      ctx.fillText(txt, front[0], front[1] + 12);
    }
  });

  // Exact orthographic painter's sort along camera horizontal view vector (sinY, cosY)
  const ordered = cityLayout.buildings
    .map(b => ({ b, h: buildingHeight(b.file, cityState.metric), depth: b.cx * sinY + b.cz * cosY }))
    .sort((a, b) => a.depth - b.depth);

  const showPosX = sinY >= 0;
  const showPosZ = cosY >= 0;
  const hitPolys = [];
  const roofPos = {};

  ordered.forEach(({ b, h }) => {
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

    const drawFace = (pts, fillStyle, strokeStyle, lw, dashed = false) => {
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
    };

    const lw = isHover ? 1.6 : (isHigh ? 1.15 : 0.85);
    const sideStroke = hexWithAlpha(edgeCol, isHover ? 1 : (isHigh ? 0.85 : 0.58));
    // Opaque body prevents wireframe spaghetti; dashed edges visually separate interface contracts from src towers
    drawFace(faceX, surfCol, sideStroke, lw, isIface);
    drawFace(faceX, hexWithAlpha(edgeCol, isHover ? 0.24 : (isDark ? 0.08 : 0.11)), sideStroke, lw, isIface);
    drawFace(faceZ, surfCol, sideStroke, lw, isIface);
    drawFace(faceZ, hexWithAlpha(edgeCol, isHover ? 0.16 : (isDark ? 0.04 : 0.06)), sideStroke, lw, isIface);
    drawFace(faceTop, surfCol, hexWithAlpha(edgeCol, isHover ? 1 : 0.92), lw, isIface);
    drawFace(faceTop, hexWithAlpha(edgeCol, isHover ? 0.45 : (isHigh ? 0.28 : 0.16)), hexWithAlpha(edgeCol, isHover ? 1 : 0.92), lw, isIface);

    roofPos[f.path] = { x: b.cx, y: effH, z: b.cz, screen: proj(b.cx, effH, b.cz) };
    hitPolys.push({ file: f, faces: [faceTop, faceX, faceZ] });
  });

  // Reverse so hit testing resolves frontmost building first
  cityState.hitPolys = hitPolys.reverse();

  // Elevated 3D parabolic coupling arcs
  if (cityState.showArcs && DATA.pairs.length) {
    const arcs = DATA.pairs.slice(0, 12);
    arcs.forEach(p => {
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
      for (let i = 0; i <= steps; i++) {
        const t = i / steps;
        const x = ra.x + (rb.x - ra.x) * t;
        const z = ra.z + (rb.z - ra.z) * t;
        const baseH = ra.y + (rb.y - ra.y) * t;
        const lift = 4 * t * (1 - t) * (apex - (ra.y + rb.y) * 0.5);
        const pt = proj(x, baseH + Math.max(0.05, lift), z);
        if (i === 0) ctx.moveTo(pt[0], pt[1]);
        else ctx.lineTo(pt[0], pt[1]);
        if (i === steps / 2) midPt = pt;
      }
      ctx.stroke();
      ctx.setLineDash([]);
      if (midPt && p.cross && !dimmed) {
        ctx.fillStyle = warnCol;
        ctx.fillRect(midPt[0] - 2, midPt[1] - 2, 4, 4);
      }
      ctx.restore();
    });
  }

  // Collision-checked skyline callouts for top 3 priority modules + hovered module
  const callouts = [...DATA.files.slice(0, 3)];
  if (cityState.hoveredPath && !callouts.some(f => f.path === cityState.hoveredPath)) {
    const hf = DATA.files.find(f => f.path === cityState.hoveredPath);
    if (hf) callouts.push(hf);
  }
  const usedLabels = [];
  ctx.font = "500 10.5px ui-monospace, monospace";
  callouts.forEach(f => {
    const rp = roofPos[f.path];
    if (!rp) return;
    const isHover = cityState.hoveredPath === f.path;
    const txt = `${String(f.rank).padStart(2, "0")} ${splitPath(f.path).name}`;
    const tw = ctx.measureText(txt).width + 10;
    const th = 16;
    let lx = Math.max(8, Math.min(W - tw - 8, rp.screen[0] - tw / 2));
    let ly = Math.max(8, rp.screen[1] - 24);
    for (const box of usedLabels) {
      if (lx < box.x1 && lx + tw > box.x0 && ly < box.y1 && ly + th > box.y0) {
        ly = Math.max(6, box.y0 - th - 4);
      }
    }
    usedLabels.push({ x0: lx, x1: lx + tw, y0: ly, y1: ly + th });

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
  });
}

// CodeCity mode switch + camera & metric controls
const mode2dBtn = document.getElementById("mode2dBtn");
const modeCityBtn = document.getElementById("modeCityBtn");
const diag2dView = document.getElementById("diag2dView");
const diagCityView = document.getElementById("diagCityView");

function setDiagMode(mode) {
  const isCity = mode === "3d";
  cityState.active = isCity;
  diag2dView.classList.toggle("hidden", isCity);
  diagCityView.classList.toggle("hidden", !isCity);
  mode2dBtn.classList.toggle("active", !isCity);
  modeCityBtn.classList.toggle("active", isCity);
  mode2dBtn.setAttribute("aria-selected", !isCity ? "true" : "false");
  modeCityBtn.setAttribute("aria-selected", isCity ? "true" : "false");
  if (isCity) requestAnimationFrame(renderCodeCity);
}
mode2dBtn.addEventListener("click", () => setDiagMode("2d"));
modeCityBtn.addEventListener("click", () => setDiagMode("3d"));

document.querySelectorAll("[data-city-metric]").forEach(btn => {
  btn.addEventListener("click", () => {
    cityState.metric = btn.dataset.cityMetric;
    document.querySelectorAll("[data-city-metric]").forEach(b => b.classList.toggle("active", b === btn));
    document.getElementById("cityMetricReadout").textContent = CITY_METRICS[cityState.metric].label;
    renderCodeCity();
  });
});

const cityArcsBtn = document.getElementById("cityArcsBtn");
cityArcsBtn.addEventListener("click", () => {
  cityState.showArcs = !cityState.showArcs;
  cityArcsBtn.textContent = cityState.showArcs ? "Arcs: On" : "Arcs: Off";
  cityArcsBtn.classList.toggle("active", cityState.showArcs);
  cityArcsBtn.setAttribute("aria-pressed", cityState.showArcs ? "true" : "false");
  renderCodeCity();
});

document.querySelectorAll("[data-city-cam]").forEach(btn => {
  btn.addEventListener("click", () => {
    const preset = btn.dataset.cityCam;
    if (preset === "iso" || preset === "reset") { cityState.yaw = 0.62; cityState.pitch = 0.56; cityState.zoom = 1.0; }
    else if (preset === "top") { cityState.yaw = 0.0; cityState.pitch = 1.48; cityState.zoom = 1.05; }
    else if (preset === "side") { cityState.yaw = 0.78; cityState.pitch = 0.16; cityState.zoom = 1.0; }
    renderCodeCity();
  });
});

const cityCanvas = document.getElementById("cityCanvas");
function hitTestCity(ev) {
  const rect = cityCanvas.getBoundingClientRect();
  const px = ev.clientX - rect.left, py = ev.clientY - rect.top;
  for (const item of cityState.hitPolys) {
    if (item.faces.some(face => pointInPoly(px, py, face))) return item.file;
  }
  return null;
}

cityCanvas.addEventListener("pointerdown", ev => {
  cityState.dragging = true;
  cityState.dragDist = 0;
  cityState.lastX = ev.clientX;
  cityState.lastY = ev.clientY;
  cityCanvas.setPointerCapture(ev.pointerId);
});
cityCanvas.addEventListener("pointermove", ev => {
  if (cityState.dragging) {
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
  }
  const hit = hitTestCity(ev);
  const nextPath = hit ? hit.path : null;
  if (nextPath !== cityState.hoveredPath) {
    cityState.hoveredPath = nextPath;
    renderCodeCity();
  }
  if (hit) {
    const mDef = CITY_METRICS[cityState.metric];
    const covSeg = hit.coverage !== null && hit.coverage !== undefined ? ` &middot; COV ${hit.coverage}%` : "";
    showTip(ev,
      `#${hit.rank} ${hit.path}<br/>SCORE ${hit.score} // ${hit.diagnosis.toUpperCase()}<br/>` +
      `HEIGHT (${mDef.label}): ${mDef.fmt(hit)}<br/>` +
      `SLOC ${hit.sloc} &middot; FIXES ${hit.fixes} (${hit.fixRatio}%) &middot; CO-CHG ${hit.cochanges}${covSeg}`
    );
  } else {
    hideTip();
  }
});
cityCanvas.addEventListener("pointerup", ev => {
  if (cityState.dragging && cityState.dragDist < 5) {
    const hit = hitTestCity(ev);
    if (hit) openDrawer(hit);
  }
  cityState.dragging = false;
});
cityCanvas.addEventListener("pointerleave", () => {
  cityState.dragging = false;
  if (cityState.hoveredPath) {
    cityState.hoveredPath = null;
    renderCodeCity();
  }
  hideTip();
});
cityCanvas.addEventListener("wheel", ev => {
  ev.preventDefault();
  const factor = ev.deltaY < 0 ? 1.09 : 0.92;
  cityState.zoom = Math.max(0.55, Math.min(2.4, cityState.zoom * factor));
  renderCodeCity();
}, { passive: false });
cityCanvas.addEventListener("keydown", ev => {
  if (ev.key === "ArrowLeft") { cityState.yaw -= 0.12; renderCodeCity(); ev.preventDefault(); }
  else if (ev.key === "ArrowRight") { cityState.yaw += 0.12; renderCodeCity(); ev.preventDefault(); }
  else if (ev.key === "ArrowUp") { cityState.pitch = Math.min(1.48, cityState.pitch + 0.08); renderCodeCity(); ev.preventDefault(); }
  else if (ev.key === "ArrowDown") { cityState.pitch = Math.max(0.14, cityState.pitch - 0.08); renderCodeCity(); ev.preventDefault(); }
});
window.addEventListener("resize", () => { if (cityState.active) renderCodeCity(); });
if (new URLSearchParams(window.location.search).get("view") === "3d") setDiagMode("3d");
