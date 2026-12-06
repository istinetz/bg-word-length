(() => {
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
// Bulgarian port: strings and number formats from i18n.js; numbers that depend on the corpus
// from D.meta (read defensively: older or partial data still renders).
const META = D.meta || {};
const { t: T, locale: LOC, lang: LANG } = window.WL_I18N;
const metaNum = (v, fallback) => typeof v === "number" && isFinite(v) ? v : fallback;

// The posted chart's styling (v54). Sizes are in points of its 9.18 x 7.5 in figure; the
// canvas multiplies them by uf, its pixels per point.
const BG = "#f7f4ec", INK = "#2a2622", MUTED = "#5f5850", GRID = "#e7e1d4", AXIS = "#9a9284";
const LONG = "#2f6db3", SHORT = "#d4632a", NEUTRAL = "#8f8679";
const SANS = '"Avenir Next", Avenir, "Nunito Sans", "Segoe UI", "Helvetica Neue", Arial, sans-serif';
const PLOT_W_PT = 0.8965 * 9.179 * 72;               // posted axes width in points
const ASPECT = PLOT_W_PT / (0.765 * 7.5 * 72);        // posted axes width / height
const R_DOT = Math.sqrt(1.1) / 2, R_PIN = Math.sqrt(40) / 2, R_AUTO = 2.2;
const F_LABEL = 10, F_AUTO = 9.4, TICK_X = 9.5, TICK_Y = 8.8, F_AXIS = 10;
const DOT_ALPHA = 0.5;
// Initial pins for a visit without a label selection in the address.
const DEFAULT_WORDS = Array.isArray(META.defaultWords) ? META.defaultWords.map(String) : [];

// ---- Data ---------------------------------------------------------------------------------
// Words come most common first. Frequencies sit on steps 0.01 apart in log10 ("centibels"):
// each word's step, and the average line's length there, come from D.
const W = D.words.split("\n"), N = W.length;
const LX = new Float64Array(N), F = new Float64Array(N), AVG = new Float64Array(N), DIST = new Float64Array(N);
const LEN = new Uint8Array(N), LV = new Uint8Array(N), JX = new Float64Array(N), JY = new Float64Array(N);
function jitter(s, seed = 2166136261) {  // fixed per word, so a word sits in the same spot on every load
  let h = seed;
  for (let k = 0; k < s.length; k++) { h ^= s.charCodeAt(k); h = Math.imul(h, 16777619); }
  // FNV-1a alone leaves the high bits badly mixed for short words; MurmurHash3's finalizer fixes that.
  h ^= h >>> 16; h = Math.imul(h, 0x85ebca6b); h ^= h >>> 13; h = Math.imul(h, 0xc2b2ae35); h ^= h >>> 16;
  return (h >>> 0) / 4294967296 - 0.5;  // -0.5 .. 0.5
}
const INDEX = new Map();
{
  let i = 0;
  D.steps.forEach((cb, s) => {
    for (let k = 0; k < D.counts[s]; k++, i++) {
      LX[i] = cb / 100; F[i] = 10 ** LX[i]; AVG[i] = D.line[s];
      LEN[i] = W[i].length; DIST[i] = LEN[i] - AVG[i]; LV[i] = D.sizes[+D.lvl[i]];
      // Spread within the length's row and within the frequency step, so dots don't stack.
      JY[i] = LEN[i] + 0.86 * jitter(W[i]);
      JX[i] = LX[i] + 0.01 * jitter(W[i], 0x9e3779b9);
      INDEX.set(W[i], i);
    }
  });
}
const LINE_X = D.lineX, LINE_Y = D.lineY;
const lineAt = lx => {  // the average line's length at a log frequency
  if (lx <= LINE_X[0]) return LINE_Y[0];
  for (let k = 1; k < LINE_X.length; k++)
    if (lx <= LINE_X[k]) return LINE_Y[k - 1] + (LINE_Y[k] - LINE_Y[k - 1]) * (lx - LINE_X[k - 1]) / (LINE_X[k] - LINE_X[k - 1]);
  return LINE_Y[LINE_Y.length - 1];
};

// Colour: the posted chart's fade from gray (near the line) to blue (too long) / orange (too short).
const STEPS = 48, DOT = [0xc3, 0xb9, 0xaa], RGB_LONG = [0x2f, 0x6d, 0xb3], RGB_SHORT = [0xd4, 0x63, 0x2a];
const mix = (a, b, t) => `rgb(${a.map((v, k) => Math.round(v + (b[k] - v) * t)).join(",")})`;
const COLORS = [];  // index bucket + STEPS, bucket in -STEPS..STEPS
for (let b = -STEPS; b <= STEPS; b++) COLORS.push(mix(DOT, b < 0 ? RGB_SHORT : RGB_LONG, Math.abs(b) / STEPS));
const COLOR_RGB = Float64Array.from(COLORS.flatMap(c => c.slice(4, -1).split(",").map(Number)));  // the same colours, r g b
const BUCKET = new Int8Array(N);
for (let i = 0; i < N; i++) {
  const t = Math.min(1, Math.max(0, (Math.abs(DIST[i]) - 1) / 5));
  BUCKET[i] = Math.round(t * STEPS) * (DIST[i] < 0 ? -1 : 1);
}
const dotColour = i => COLORS[BUCKET[i] + STEPS];
// Labeled words: full strength, gray when within a letter of the line.
const markColour = i => Math.abs(DIST[i]) < 1 ? NEUTRAL : DIST[i] > 0 ? LONG : SHORT;
// Gray first, so the coloured (off-line) words sit on top. Within a colour, top to bottom and left
// to right: dots of one colour look the same in any order, and neighbours drawn together are faster.
const DRAW_ORDER = Int32Array.from(Array.from({ length: N }, (_, i) => i)
  .sort((a, b) => Math.abs(BUCKET[a]) - Math.abs(BUCKET[b]) || BUCKET[a] - BUCKET[b] || JY[b] - JY[a] || JX[a] - JX[b]));
// The same, already in drawing order, for blendDots (reading them in order is much faster).
const OX = Float64Array.from(DRAW_ORDER, i => JX[i]), OY = Float64Array.from(DRAW_ORDER, i => JY[i]);
const OLV = Uint8Array.from(DRAW_ORDER, i => LV[i]), OCOL = Uint8Array.from(DRAW_ORDER, i => BUCKET[i] + STEPS);

// Every word in the data is shown (the largest tier included). Familiarity tiers still set
// which words get names first as you zoom; tier 0 is "familiar".
let level = D.sizes[D.sizes.length - 1];
const shown = i => LV[i] <= level;
const familiarWord = i => LV[i] <= D.sizes[0];

// Home view: from the rarest word to past the most common one, one row per length up to
// meta.homeY1 (23.65 in the original: 23 letters).
let minJX = Infinity, maxJX = -Infinity;
for (let i = 0; i < N; i++) { minJX = Math.min(minJX, JX[i]); maxJX = Math.max(maxJX, JX[i]); }
const HOME = { x0: Math.min(minJX, LINE_X[0]), x1: Math.max(Math.log10(70000), maxJX + 0.05), y0: 0.35, y1: metaNum(META.homeY1, 23.65) };
const Z_MIN = 1.5 / (HOME.y1 - HOME.y0);  // closest zoom: 1.5 letters tall
let view = { ...HOME };
const isHome = () => ["x0", "x1", "y0", "y1"].every(k => Math.abs(view[k] - HOME[k]) < 1e-9);

// Numbers in the page's locale: bg-BG has a decimal comma and a space between thousands.
const fmt = n => n.toLocaleString(LOC);
const num = v => v.toLocaleString(LOC, { maximumFractionDigits: 6 });   // a value already rounded
const fix1 = v => v.toLocaleString(LOC, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
function fmtFreq(f) {
  if (f >= 100) return fmt(Math.round(f));
  if (f >= 1) return fix1(f);
  return num(+f.toPrecision(2));
}
function oneIn(f) {
  const n = 1e6 / f;
  if (n < 1000) return fmt(Math.round(n));
  if (n < 1e6) return T.thousands(num(+(n / 1e3).toPrecision(2)));
  return T.millions(num(+(n / 1e6).toPrecision(2)));
}
// Bulgarian writes the round numbers out (1000, 10 000); English keeps the original's "10k".
const tickLabel = v => v >= 1000 && LANG === "en" ? `${+(v / 1000).toPrecision(3)}k` : num(+v.toPrecision(3));

// ---- Layout -------------------------------------------------------------------------------
const chart = document.getElementById("chart"), canvas = document.getElementById("c");
const ctx = canvas.getContext("2d"), tip = document.getElementById("tip");
const hov = document.getElementById("hov"), hctx = hov.getContext("2d");
let CW = 0, CH = 0, dpr = 1, uf = 1, M = null, narrow = false;
const font = (w, pt) => `${w} ${pt * uf}px ${SANS}`;
function layout() {
  fitTitle();
  CW = chart.clientWidth; dpr = window.devicePixelRatio || 1;
  narrow = CW < 640;
  // Points -> pixels. Below ~720 px the text stops shrinking with the chart so it stays readable
  // on a phone. Margins in points: room for the y tick labels on the left, so they share the
  // title's left edge as posted.
  const ML = 26, MR = 6;
  uf = Math.max(1.1, CW / (PLOT_W_PT + ML + MR));
  M = narrow ? { l: 30, r: 8, t: 22 * uf, b: 44 * uf } : { l: ML * uf, r: MR * uf, t: 22 * uf, b: 44 * uf };
  const pw = CW - M.l - M.r;
  CH = Math.round(M.t + M.b + pw / (narrow ? 0.9 : ASPECT));
  canvas.style.height = `${CH}px`;
  const cw = Math.round(CW * dpr), ch = Math.round(CH * dpr);
  if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; hov.width = cw; hov.height = ch; }
  hov.style.width = `${CW}px`; hov.style.height = `${CH}px`;
  render();
  ensureLevels(-1);
}
const pw = () => CW - M.l - M.r, ph = () => CH - M.t - M.b;
const sx = lx => M.l + (lx - view.x0) / (view.x1 - view.x0) * pw();
const sy = y => M.t + (view.y1 - y) / (view.y1 - view.y0) * ph();
const dataX = px => view.x0 + (px - M.l) / pw() * (view.x1 - view.x0);
const dataY = py => view.y1 - (py - M.t) / ph() * (view.y1 - view.y0);
const inView = i => JX[i] >= view.x0 && JX[i] <= view.x1 && JY[i] >= view.y0 && JY[i] <= view.y1;
const zoomLevel = () => (HOME.y1 - HOME.y0) / (view.y1 - view.y0);

// ---- Drawing ------------------------------------------------------------------------------
let frame = 0;
const draw = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; render(); }); };
function haloText(text, x, y, width) {
  ctx.lineJoin = "round"; ctx.lineWidth = width; ctx.strokeStyle = BG; ctx.strokeText(text, x, y);
}
// A word under the pointer in the lists is previewed the same way, until the pointer leaves it.
const marked = () => [...new Set([...pins, ...(preview >= 0 ? [preview] : [])])].filter(shown);
let labelHits = [];

// Background, gridlines and dots depend only on the view, the size and the familiar filter, so
// they're kept as a bitmap and copied in: labeling a word or previewing one from the lists then
// doesn't redraw every dot (slow with a quarter of a million words).
// Two bitmaps: one kept in memory for blending pixels directly (see blendDots), one for the canvas's
// own drawing, which is faster where the canvas is on the GPU.
const DOT_LAYERS = [false, true].map(read => { const c = document.createElement("canvas"); return { c, g: c.getContext("2d", { willReadFrequently: read }) }; });
let dotKey = "", dotLayer = DOT_LAYERS[0].c;
let slowDots = false;  // test hook: draw every dot with the canvas, to compare
// Area coverage of each square on each device pixel, times the dots' alpha, blended over what's
// there (an opaque background), clipped to the plot: what the canvas does for a fillRect.
function blendDots(img, ix, iy, pass, alpha, X0, X1, Y0, Y1, kx, ky, r) {
  const px32 = new Uint32Array(img.data.buffer), IW = img.width;  // img holds the pixels from (ix, iy); one uint32 a pixel
  const cx0 = X0 * dpr, cx1 = X1 * dpr, cy0 = Y0 * dpr, cy1 = Y1 * dpr;
  const vx0 = view.x0, vx1 = view.x1, vy0 = view.y0, vy1 = view.y1, ml = M.l, mt = M.t, fam = D.sizes[0];
  const lev = level, n = N, ox = OX, oy = OY, olv = OLV, ocol = OCOL, rgb = COLOR_RGB, f = dpr;
  for (let k = 0; k < n; k++) {
    const x = ox[k], y = oy[k];
    if (x < vx0 || x > vx1 || y < vy0 || y > vy1 || olv[k] > lev) continue;
    if (pass !== 0 && (olv[k] <= fam) !== (pass === 2)) continue;
    const px = ml + (x - vx0) * kx, py = mt + (vy1 - y) * ky;
    const l = Math.max(cx0, (px - r) * f), rt = Math.min(cx1, (px + r) * f);
    const t = Math.max(cy0, (py - r) * f), bt = Math.min(cy1, (py + r) * f);
    if (rt <= l || bt <= t) continue;
    const c = ocol[k] * 3, R = rgb[c], G = rgb[c + 1], B = rgb[c + 2];
    const xs = Math.floor(l);
    for (let yy = Math.floor(t); yy < bt; yy++) {
      const cy = alpha * (Math.min(bt, yy + 1) - Math.max(t, yy));
      let o = (yy - iy) * IW + xs - ix;
      for (let xx = xs; xx < rt; xx++, o++) {
        const a = cy * (Math.min(rt, xx + 1) - Math.max(l, xx)), p = px32[o];
        const r0 = p & 255, g0 = (p >>> 8) & 255, b0 = (p >>> 16) & 255;
        const r1 = (r0 + (R - r0) * a + 0.5) | 0, g1 = (g0 + (G - g0) * a + 0.5) | 0, b1 = (b0 + (B - b0) * a + 0.5) | 0;
        px32[o] = ((p & 0xff000000) | (b1 << 16) | (g1 << 8) | r1) >>> 0;
      }
    }
  }
}
function render() {
  if (!M) return;
  const X0 = M.l, X1 = CW - M.r, Y0 = M.t, Y1 = CH - M.b;

  // A gridline and tick label for every letter while there's room; every 2nd or 5th otherwise.
  const perLetter = ph() / (view.y1 - view.y0);
  const ystep = perLetter >= TICK_Y * uf * 1.5 ? 1 : perLetter * 2 >= TICK_Y * uf * 1.5 ? 2 : 5;
  const yticks = [];
  for (let y = Math.ceil(view.y0); y <= view.y1; y++) if (y >= 1 && y % ystep === 0) yticks.push(y);
  const span = view.x1 - view.x0;
  const mults = span > 3.2 ? [1] : span > 1.2 ? [1, 2, 5] : [1, 2, 3, 4, 5, 6, 7, 8, 9];
  const xticks = [];
  for (let e = Math.floor(view.x0); e <= Math.ceil(view.x1); e++)
    for (const m of mults) { const lx = e + Math.log10(m); if (lx >= view.x0 && lx <= view.x1) xticks.push(m * 10 ** e); }

  const zoom = zoomLevel();
  const r = DOT_R = Math.min(4, R_DOT * uf * (0.8 * Math.sqrt(zoom) + 0.2));
  const key = [view.x0, view.x1, view.y0, view.y1, CW, CH, dpr, FILTER.familiar, level].join("|");
  if (key !== dotKey) {
    dotKey = key;
    const kx = pw() / (view.x1 - view.x0), ky = ph() / (view.y1 - view.y0);
    const vx0 = view.x0, vx1 = view.x1, vy0 = view.y0, vy1 = view.y1, ml = M.l, mt = M.t, d = 2 * r;
    // Small dots (squares) are blended straight into the pixels: the same squares, translucency
    // and anti-aliased edges as fillRect, but fast enough for a quarter of a million of them.
    // (Reading and writing the pixels has a fixed cost, so only when there are many dots in view.)
    let many = 0;
    if (r < 1.5 && !slowDots)
      for (let i = 0; i < N && many < 12000; i++) if (JX[i] >= vx0 && JX[i] <= vx1 && JY[i] >= vy0 && JY[i] <= vy1) many++;
    const fast = many >= 12000;
    const layer = DOT_LAYERS[fast ? 1 : 0], g = layer.g;
    dotLayer = layer.c;
    if (dotLayer.width !== canvas.width || dotLayer.height !== canvas.height) { dotLayer.width = canvas.width; dotLayer.height = canvas.height; }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = BG; g.fillRect(0, 0, CW, CH);
    g.save();
    g.beginPath(); g.rect(X0, Y0, X1 - X0, Y1 - Y0); g.clip();
    g.lineWidth = 0.6 * uf; g.strokeStyle = GRID;
    for (const y of yticks) { const py = Math.round(sy(y)) + .5; g.beginPath(); g.moveTo(X0, py); g.lineTo(X1, py); g.stroke(); }

    // Dots, one fill each so translucent dots build up where words are dense. (sx and sy and
    // inView inlined: this loop runs over every word.)
    // With "Familiar words only" on, the other words are drawn first, faded to the same strength as
    // the wash over what's outside the ranges; then the familiar words on top at full strength.
    const fade = FILTER.familiar, fam = D.sizes[0];
    const ix = Math.max(0, Math.floor(X0 * dpr)), iy = Math.max(0, Math.floor(Y0 * dpr));
    const img = fast ? g.getImageData(ix, iy, Math.min(dotLayer.width, Math.ceil(X1 * dpr)) - ix, Math.min(dotLayer.height, Math.ceil(Y1 * dpr)) - iy) : null;
    for (const pass of fade ? [1, 2] : [0]) {  // 0 all, 1 faded, 2 full
      let cur = -1;
      g.globalAlpha = pass === 1 ? DOT_ALPHA * 0.22 : DOT_ALPHA;
      if (fast) { blendDots(img, ix, iy, pass, g.globalAlpha, X0, X1, Y0, Y1, kx, ky, r); continue; }
      for (let k = 0; k < N; k++) {
        const i = DRAW_ORDER[k], x = JX[i], y = JY[i];
        if (x < vx0 || x > vx1 || y < vy0 || y > vy1 || LV[i] > level) continue;
        if (pass && (LV[i] <= fam) !== (pass === 2)) continue;
        if (BUCKET[i] !== cur) { cur = BUCKET[i]; g.fillStyle = COLORS[cur + STEPS]; }
        const px = ml + (x - vx0) * kx, py = mt + (vy1 - y) * ky;
        if (r < 1.5) g.fillRect(px - r, py - r, d, d);
        else { g.beginPath(); g.arc(px, py, r, 0, 2 * Math.PI); g.fill(); }
      }
    }
    g.globalAlpha = 1;
    g.restore();
    if (img) g.putImageData(img, ix, iy);
  }
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  if (dotLayer.width && dotLayer.height) ctx.drawImage(dotLayer, 0, 0);  // (0 x 0 while the page has no width)
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  ctx.save();
  ctx.beginPath(); ctx.rect(X0, Y0, X1 - X0, Y1 - Y0); ctx.clip();

  // Labeled words' drops to the line: thin, solid, translucent, under the line. Drawn whenever
  // any part crosses the view, even with the word itself off-screen.
  const labeled = marked();
  ctx.lineWidth = 0.9 * uf; ctx.globalAlpha = 0.55;
  for (const i of labeled) {
    if (JX[i] < view.x0 || JX[i] > view.x1 || Math.max(JY[i], AVG[i]) < view.y0 || Math.min(JY[i], AVG[i]) > view.y1) continue;
    const px = sx(JX[i]);
    ctx.strokeStyle = markColour(i);
    ctx.beginPath(); ctx.moveTo(px, sy(JY[i])); ctx.lineTo(px, sy(lineAt(JX[i]))); ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // The average line.
  ctx.strokeStyle = INK; ctx.lineWidth = 1.5 * uf; ctx.lineJoin = "round";
  ctx.beginPath();
  LINE_X.forEach((lx, k) => k ? ctx.lineTo(sx(lx), sy(LINE_Y[k])) : ctx.moveTo(sx(lx), sy(LINE_Y[k])));
  ctx.stroke();

  // The ranges chosen below the chart: everything outside them fades under a wash of the page
  // colour. A range at its full extent leaves that side open, out to the plot's edge.
  if (FILTER.narrowed) {
    const big = 1e5;
    const xa = FILTER.flo <= F_MIN ? -big : sx(FILTER.flo / 100), xb = FILTER.fhi >= F_MAX ? big : sx(FILTER.fhi / 100);
    const ya = FILTER.lmax >= LEN_TOP ? -big : sy(FILTER.lmax + 0.5), yb = FILTER.lmin <= 1 ? big : sy(FILTER.lmin - 0.5);
    const veil = new Path2D();
    veil.rect(X0 - 1, Y0 - 1, X1 - X0 + 2, Y1 - Y0 + 2);
    veil.rect(xa, ya, xb - xa, yb - ya);
    ctx.fillStyle = "rgba(247,244,236,0.78)";
    ctx.fill(veil, "evenodd");
  }
  ctx.restore();

  // Axes: left and bottom spines, tick labels, axis titles at the edges, as posted.
  ctx.strokeStyle = AXIS; ctx.lineWidth = 0.7 * uf;
  ctx.beginPath(); ctx.moveTo(X0, Y0); ctx.lineTo(X0, Y1); ctx.lineTo(X1, Y1); ctx.stroke();
  ctx.fillStyle = MUTED; ctx.font = font(400, TICK_Y);
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  const pad = narrow ? 7 : 8 * uf;
  yticks.forEach(y => ctx.fillText(y, X0 - pad, sy(y)));
  const tickW = ctx.measureText(String(yticks[yticks.length - 1] || 20)).width;
  ctx.font = font(400, TICK_X); ctx.textAlign = "center"; ctx.textBaseline = "top";
  const rank = v => { const m = Math.round(v / 10 ** Math.floor(Math.log10(v) + 1e-9)); return m === 1 ? 0 : m === 5 ? 1 : m === 2 ? 2 : 3; };
  const taken = [];
  for (const x of [...xticks].sort((a, b) => rank(a) - rank(b))) {
    const t = tickLabel(x), px = sx(Math.log10(x)), hw = ctx.measureText(t).width / 2;
    if (px - hw < X0 - pad || taken.some(([l, rr]) => px - hw < rr + 6 && px + hw > l - 6)) continue;
    ctx.fillText(t, px, Y1 + 8 * uf); taken.push([px - hw, px + hw]);
  }
  ctx.font = font(400, F_AXIS); ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  ctx.fillText(T.axisY, Math.max(2, X0 - pad - tickW), Y0 - 7 * uf);
  ctx.textAlign = "right"; ctx.textBaseline = "top";
  ctx.fillText(T.axisX, X1, Y1 + 26 * uf);

  // Labeled dots (ringed) and labels, kept within a little of the plot area.
  ctx.save();
  ctx.beginPath(); ctx.rect(X0 - 8 * uf, Y0 - 20 * uf, X1 - X0 + 16 * uf, Y1 - Y0 + 28 * uf); ctx.clip();
  const boxes = [];
  const here = labeled.filter(inView);
  for (const i of here) {
    const rr = R_PIN * uf, x = sx(JX[i]), y = sy(JY[i]);
    ctx.fillStyle = markColour(i); ctx.strokeStyle = INK; ctx.lineWidth = 0.9 * uf;
    ctx.beginPath(); ctx.arc(x, y, rr, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
    boxes.push({ x0: x - rr, x1: x + rr, y0: y - rr, y1: y + rr, dot: i });
  }
  SHOWN_NOW = [];
  labelHits = [];
  drawLabels(here, boxes, labeled);
  ctx.restore();
  // The reset button takes room in the label row: refit the pills when it comes or goes.
  const resetEl = document.getElementById("reset"), home = isHome();
  if (resetEl.hidden !== home) { resetEl.hidden = home; fitPills(); }
  drawHover();
}
// The hover layer: a ring on the dot or the point of the line under the pointer. Cheap, so
// it's redrawn straight from the pointer handler.
let DOT_R = 1;
let preview = -1;  // a word under the pointer in the lists, shown as if labeled
function drawHover() {
  if (!M) return;
  hctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  hctx.clearRect(0, 0, CW, CH);
  hctx.save();
  hctx.beginPath(); hctx.rect(M.l - 8 * uf, M.t - 20 * uf, CW - M.r - M.l + 16 * uf, CH - M.b - M.t + 28 * uf); hctx.clip();
  hctx.strokeStyle = INK; hctx.lineWidth = 1.6;
  if (lineHover !== null) {
    hctx.fillStyle = BG;
    hctx.beginPath(); hctx.arc(sx(lineHover), sy(lineAt(lineHover)), 4.5, 0, 2 * Math.PI); hctx.fill(); hctx.stroke();
  }
  if (hover >= 0 && shown(hover) && inView(hover)) {
    const big = marked().includes(hover);
    hctx.beginPath(); hctx.arc(sx(JX[hover]), sy(JY[hover]), (big ? R_PIN * uf : DOT_R) + 3.5, 0, 2 * Math.PI); hctx.stroke();
  }
  hctx.restore();
}

// Labels for labeled words: right of the dot, level with it, if that's clear; otherwise the
// clearest of the usual alternatives. They always show.
function drawLabels(list, boxes, labeled) {
  const X0 = M.l, X1 = CW - M.r;
  const overlap = (b, o) => Math.max(0, Math.min(b.x1, o.x1) - Math.max(b.x0, o.x0)) * Math.max(0, Math.min(b.y1, o.y1) - Math.max(b.y0, o.y0));
  const hard = b => {
    let c = 0;
    for (const o of boxes) if (o.dot !== b.dot) c += overlap(b, o) * (o.label ? 6 : 2);
    return c + (Math.max(0, X0 - 4 * uf - b.x0) + Math.max(0, b.x1 - X1 - 2) + Math.max(0, M.t - 18 * uf - b.y0) + Math.max(0, b.y1 - (CH - M.b))) * (b.y1 - b.y0) * 8;
  };
  // Text over the average line: how far the line runs inside the box.
  const crossing = b => {
    let n = 0;
    for (let k = 1; k < LINE_X.length; k++) {
      const ax = sx(LINE_X[k - 1]), bx = sx(LINE_X[k]);
      if (bx < b.x0 || ax > b.x1) continue;
      const ay = sy(LINE_Y[k - 1]), by = sy(LINE_Y[k]);
      const midY = (ay + by) / 2;
      if (midY > b.y0 && midY < b.y1) n += Math.min(bx, b.x1) - Math.max(ax, b.x0);
    }
    return n;
  };
  ctx.font = font(600, F_LABEL);
  for (const i of [...list].sort((a, b) => a - b)) {
    const w = ctx.measureText(W[i]).width, h = F_LABEL * uf * 1.05;
    const x = sx(JX[i]), y = sy(JY[i]), g = R_PIN * uf + 3 * uf, d = g * 0.7;
    const spots = [[x + g, y], [x - g - w, y], [x + d, y - d - h / 2], [x + d, y + d + h / 2],
                   [x - d - w, y - d - h / 2], [x - d - w, y + d + h / 2], [x - w / 2, y - g - h / 2], [x - w / 2, y + g + h / 2]];
    let pick = null, best = Infinity;
    for (const [lx, cy] of spots) {
      const b = { x0: lx - 1, x1: lx + w + 1, y0: cy - h / 2, y1: cy + h / 2, dot: i };
      const c = hard(b) + crossing(b) * 3;
      if (c < best) { best = c; pick = b; }
      if (c === 0) break;
    }
    boxes.push({ ...pick, dot: undefined, label: true });
    labelHits.push(pick);
    ctx.textAlign = "left"; ctx.textBaseline = "middle";
    const lx = pick.x0 + 1, cy = (pick.y0 + pick.y1) / 2;
    haloText(W[i], lx, cy, 3.4 * uf);
    ctx.fillStyle = INK; ctx.fillText(W[i], lx, cy);
  }
  // Zoom labels: each word's name appears from its own zoom level on (see placeZoomLevel).
  if (!showZoomLabels) return;
  const L = levelFor(zoomLevel());
  if (L < 0) return;
  ensureLevels(L);
  const kx = pw() / (view.x1 - view.x0), ky = ph() / (view.y1 - view.y0);
  const ra = R_AUTO * uf * 0.8, g = ra + 3 * uf, h = F_AUTO * uf * 1.05;
  const busy = new Set(labeled);
  ctx.font = font(500, F_AUTO);
  for (const [i, side, lev] of ZL.placed) {
    if (lev > L || busy.has(i) || hiddenLabels.has(i) || !inView(i)) continue;
    const x = sx(JX[i]), y = sy(JY[i]), w = widthOf(i), lx = side > 0 ? x + g : x - g - w;
    // Only names wholly inside the plot: a name cut off at the edge reads as a different word.
    if (Math.min(lx, x - ra) < X0 + 2 || Math.max(lx + w, x + ra) > X1 || y - h / 2 < M.t || y + h / 2 > CH - M.b) continue;
    // A word you labeled keeps its spot; a name it covers waits until there's room.
    const b = { x0: lx - 1, x1: lx + w + 1, y0: y - h / 2, y1: y + h / 2 };
    if (boxes.some(o => b.x0 < o.x1 && b.x1 > o.x0 && b.y0 < o.y1 && b.y1 > o.y0)) continue;
    ctx.fillStyle = dotColour(i); ctx.strokeStyle = INK; ctx.lineWidth = 0.8 * uf;
    ctx.beginPath(); ctx.arc(x, y, ra, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
    ctx.textAlign = "left"; ctx.textBaseline = "middle";
    haloText(W[i], lx, y, 3.8 * uf);
    ctx.fillStyle = MUTED; ctx.fillText(W[i], lx, y);
    labelHits.push({ ...b, dot: i });
    SHOWN_NOW.push(i);
  }
}

// Zoom labels, placed the way map software places them: once, ahead of time, not per frame.
//  - Zoom is divided into fixed levels (each 10% closer than the last). At each level, in a
//    fixed priority order (lowest familiarity tier first, then most common), a word gets a name if
//    the name fits: clear of other names (with a gap that shrinks as you zoom in) and not across
//    the average line. A named word's dot is drawn dark and ringed, so it stands out even in a
//    dense patch of dots. A word that fits keeps its name, on the same side, at every closer
//    level; placement only ever adds names.
//  - It can do that because zoom scales both axes together: zooming in only spreads dots
//    apart. Each name's footprint is measured from its own dot (dot, gap and name together),
//    so a name that fits at one level still fits at every closer one, and nothing is checked
//    against the screen edges, so panning never changes which words are named.
//  - The result is each word's first level and side. Drawing just shows the words whose level
//    has been reached: zooming in adds names, zooming out removes them, nothing jumps.
// Coordinates while placing are "absolute" pixels at a level's scale: x = JX * kx, y = -JY * ky.
const LZ_START = 1.6, LZ_STEP = 1.1;
const LZ_MAX = 1 / Z_MIN;
const LEVELS = [];
for (let z = LZ_START; z < LZ_MAX * LZ_STEP; z *= LZ_STEP) LEVELS.push(z);
const levelFor = z => { let k = -1; while (k + 1 < LEVELS.length && LEVELS[k + 1] <= z + 1e-9) k++; return k; };
// Word widths from a per-letter table (lowercase Cyrillic а-я, U+0430-U+044F): measuring every
// word with the canvas would be slow. Any other character is measured once and cached.
const LETTER_W = { uf: 0, w: new Float64Array(32), other: new Map(), cache: new Float64Array(N) };
function widthOf(i) {
  if (LETTER_W.uf !== uf) {
    const f = ctx.font; ctx.font = font(500, F_AUTO);
    for (let c = 0; c < 32; c++) LETTER_W.w[c] = ctx.measureText(String.fromCharCode(0x430 + c)).width;
    ctx.font = f; LETTER_W.uf = uf; LETTER_W.other.clear(); LETTER_W.cache.fill(0);
  }
  if (LETTER_W.cache[i] > 0) return LETTER_W.cache[i];
  let w = 0; const s = W[i];
  for (let k = 0; k < s.length; k++) {
    const c = s.charCodeAt(k) - 0x430;
    if (c >= 0 && c < 32) { w += LETTER_W.w[c]; continue; }
    let o = LETTER_W.other.get(s[k]);
    if (o === undefined) {
      const f = ctx.font; ctx.font = font(500, F_AUTO);
      o = ctx.measureText(s[k]).width; ctx.font = f; LETTER_W.other.set(s[k], o);
    }
    w += o;
  }
  return (LETTER_W.cache[i] = w);
}
// Priority: lowest familiarity tier first, then most common (words are stored most common first).
const PRIORITY = Array.from({ length: N }, (_, i) => i).sort((a, b) => LV[a] - LV[b] || a - b);
// Placement state; reset when the chart's size or the tier shown changes.
let ZL = { key: "", done: 0, placed: [], has: new Uint8Array(N) };
let SHOWN_NOW = [];
function zlKey() { return [pw().toFixed(2), ph().toFixed(2), uf, level].join("|"); }
function ensureLevels(L) {
  const key = zlKey();
  if (ZL.key !== key) { ZL = { key, done: 0, placed: [], has: new Uint8Array(N) }; scheduleLevels(); }
  while (ZL.done <= L && ZL.done < LEVELS.length) placeZoomLevel(ZL.done++);
}
// Work out the remaining levels in the background, one per frame, so zooming never waits.
let levelTimer = 0;
function scheduleLevels() {
  clearTimeout(levelTimer);
  const step = () => {
    if (!M || ZL.key !== zlKey()) return;
    if (ZL.done < LEVELS.length) { placeZoomLevel(ZL.done++); levelTimer = setTimeout(step, 16); }
  };
  levelTimer = setTimeout(step, 50);
}
function placeZoomLevel(k) {
  const LZ = LEVELS[k];
  const kx = pw() * LZ / (HOME.x1 - HOME.x0), ky = ph() * LZ / (HOME.y1 - HOME.y0);
  const AX = i => JX[i] * kx, AY = i => -JY[i] * ky;
  const t = Math.min(1, Math.max(0, Math.log(LZ / LZ_START) / Math.log(10 / LZ_START)));
  const padX = (34 - 20 * t) * uf, padY = (10 - 5 * t) * uf;
  const ra = R_AUTO * uf * 0.8, h = F_AUTO * uf * 1.05, g = ra + 3 * uf;
  const half = Math.max(ra, h / 2);
  // Footprint of a name: its dot, the gap and the name, as one box.
  const footprint = (i, side) => {
    const x = AX(i), y = AY(i), w = widthOf(i);
    return side > 0 ? { x0: x - ra, x1: x + g + w + 1, y0: y - half, y1: y + half }
                    : { x0: x - g - w - 1, x1: x + ra, y0: y - half, y1: y + half };
  };
  // Spatial grid of placed footprints (64 px cells).
  const boxes = new Map();
  const cellKey = (cx, cy) => cx * 1e7 + cy;
  const addBox = b => {
    for (let cx = Math.floor(b.x0 / 64); cx <= Math.floor(b.x1 / 64); cx++)
      for (let cy = Math.floor(b.y0 / 64); cy <= Math.floor(b.y1 / 64); cy++) {
        const key = cellKey(cx, cy), cell = boxes.get(key);
        if (cell) cell.push(b); else boxes.set(key, [b]);
      }
  };
  const hits = b => {
    const x0 = b.x0 - padX, x1 = b.x1 + padX, y0 = b.y0 - padY, y1 = b.y1 + padY;
    for (let cx = Math.floor(x0 / 64); cx <= Math.floor(x1 / 64); cx++)
      for (let cy = Math.floor(y0 / 64); cy <= Math.floor(y1 / 64); cy++)
        for (const o of boxes.get(cellKey(cx, cy)) || [])
          if (x0 < o.x1 && x1 > o.x0 && y0 < o.y1 && y1 > o.y0) return true;
    return false;
  };
  const segs = [];
  for (let s = 1; s < LINE_X.length; s++) segs.push([LINE_X[s - 1] * kx, -LINE_Y[s - 1] * ky, LINE_X[s] * kx, -LINE_Y[s] * ky]);
  // The line's x only grows, so the segments that can reach a box start at a bisection.
  const crosses = b => {
    let lo = 0, hi = segs.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (segs[m][2] < b.x0) lo = m + 1; else hi = m; }
    for (let s = lo; s < segs.length; s++) {
      const [x0, y0, x1, y1] = segs[s];
      if (x0 > b.x1) break;
      if (x1 < b.x0) continue;
      const ya = y0 + (y1 - y0) * (Math.max(x0, b.x0) - x0) / (x1 - x0 || 1);
      const yb = y0 + (y1 - y0) * (Math.min(x1, b.x1) - x0) / (x1 - x0 || 1);
      if (Math.max(ya, yb) > b.y0 && Math.min(ya, yb) < b.y1) return true;
    }
    return false;
  };
  // Names from earlier levels stay, on the same side.
  for (const [i, side] of ZL.placed) addBox(footprint(i, side));
  for (const i of PRIORITY) {
    if (ZL.has[i] || !shown(i)) continue;
    for (const side of [1, -1]) {
      const b = footprint(i, side);
      if (hits(b) || crosses(b)) continue;
      addBox(b); ZL.placed.push([i, side, k]); ZL.has[i] = 1;
      break;
    }
  }
}

// ---- Explore: range sliders and the lists ------------------------------------------------
// Length runs 1 to LEN_TOP letters (the top step means "or longer"); frequency runs over the data's
// range in tenths of a power of ten, on a log scale like the chart's.
const LEN_TOP = Math.max(2, Math.round(metaNum(META.lenTop, 20)));
let cbLo = Infinity, cbHi = -Infinity;
for (let i = 0; i < N; i++) { const c = LX[i] * 100; if (c < cbLo) cbLo = c; if (c > cbHi) cbHi = c; }
const F_MIN = Math.floor(cbLo / 10) * 10, F_MAX = Math.ceil(cbHi / 10) * 10;
// The familiarity filter uses tier 0 (forms of the most common lemmas) as familiar words.
// The lists omit forms flagged as inflections: only dictionary headwords are listed.
const DEFAULT_FILTER = { lmin: 1, lmax: LEN_TOP, flo: F_MIN, fhi: F_MAX, familiar: false };
const FILTER = { ...DEFAULT_FILTER, narrowed: false };
const INFL = D.infl;
const inFilter = i => shown(i) && INFL[i] !== "1" && (!FILTER.familiar || familiarWord(i)) && LEN[i] >= FILTER.lmin && (FILTER.lmax >= LEN_TOP || LEN[i] <= FILTER.lmax)
  && LX[i] * 100 >= FILTER.flo - 1e-6 && LX[i] * 100 <= FILTER.fhi + 1e-6;
const tlong = document.getElementById("tlong"), tshort = document.getElementById("tshort");
const LIST_ROWS = 200;
let LIST_COUNT = 0;  // words in the chosen ranges (for the tests)
function renderLists() {
  preview = -1;
  const longs = [], shorts = [];
  let n = 0;
  for (let i = 0; i < N; i++) {
    if (!inFilter(i)) continue;
    n++;
    if (DIST[i] > 0) longs.push(i); else if (DIST[i] < 0) shorts.push(i);
  }
  longs.sort((a, b) => DIST[b] - DIST[a] || a - b);
  shorts.sort((a, b) => DIST[a] - DIST[b] || a - b);
  const fill = (table, list) => {
    if (!list.length) { table.replaceChildren(); table.parentElement.dataset.empty = T.emptyList; return; }
    delete table.parentElement.dataset.empty;
    table.replaceChildren(...list.slice(0, LIST_ROWS).map(i => {
      const tr = document.createElement("tr"), a = document.createElement("td"), b = document.createElement("td"), c = document.createElement("td");
      a.textContent = W[i];
      b.className = c.className = "n";
      b.textContent = T.listVs(LEN[i], fix1(AVG[i]));
      c.textContent = `${DIST[i] > 0 ? "+" : "−"}${fix1(Math.abs(DIST[i]))}`;
      tr.append(a, b, c);
      tr.dataset.i = i;
      tr.addEventListener("pointerenter", e => { if (e.pointerType === "mouse") { preview = i; draw(); } });
      tr.addEventListener("pointerleave", () => { if (preview === i) { preview = -1; draw(); } });
      tr.classList.toggle("on", pins.has(i));
      // Click to label the word on the chart (and bring it into view); click again to remove it.
      tr.addEventListener("click", () => {
        if (pins.has(i)) { hideLabel(i); return; }
        pinWord(i);
      });
      return tr;
    }));
    table.parentElement.scrollTop = 0;
  };
  fill(tlong, longs); fill(tshort, shorts);
  LIST_COUNT = n;
}
// A two-handle slider: two range inputs on one track. The handles can't cross; the one nearer the
// pointer's end of the track sits on top, so a pair pushed to one end can still be pulled apart.
function dualSlider(el, min, max, step, get, set, onChange) {
  const [lo, hi] = el.querySelectorAll("input"), fill = el.querySelector(".fill");
  for (const inp of [lo, hi]) { inp.min = min; inp.max = max; inp.step = step; }
  const paint = el.paint = () => {
    const [a, b] = get();
    lo.value = a; hi.value = b;
    const p = v => (v - min) / (max - min);
    fill.style.left = `calc(var(--thumb) / 2 + (100% - var(--thumb)) * ${p(a)})`;
    fill.style.width = `calc((100% - var(--thumb)) * ${p(b) - p(a)})`;
    lo.style.zIndex = a > (min + max) / 2 ? 2 : 1;
  };
  lo.addEventListener("input", () => { const [, b] = get(); set(Math.min(+lo.value, b), b); paint(); onChange(); });
  hi.addEventListener("input", () => { const [a] = get(); set(a, Math.max(+hi.value, a)); paint(); onChange(); });
  paint();
}
const lenOut = document.getElementById("len-out"), freqOut = document.getElementById("freq-out");
function describeFilter() {
  const { lmin, lmax, flo, fhi } = FILTER;
  lenOut.textContent = lmin === 1 && lmax >= LEN_TOP ? T.anyLength
    : lmax >= LEN_TOP ? T.lenAtLeast(lmin) : lmin === lmax ? T.letters(lmin) : T.lenRange(lmin, lmax);
  const rate = cb => T.rate(oneIn(10 ** (cb / 100)));
  freqOut.textContent = flo <= F_MIN && fhi >= F_MAX ? T.anyFreq
    : fhi >= F_MAX ? T.freqAtLeast(rate(flo))
    : flo <= F_MIN ? T.freqAtMost(rate(fhi))
    : flo === fhi ? T.freqAbout(rate(flo)) : T.freqRange(rate(flo), rate(fhi));
  FILTER.narrowed = !(lmin === 1 && lmax >= LEN_TOP && flo <= F_MIN && fhi >= F_MAX);
}
const resetBtn = document.getElementById("freset"), familiarBox = document.getElementById("familiar");
const isDefault = () => !FILTER.narrowed && FILTER.familiar === DEFAULT_FILTER.familiar;
function filterChanged() { describeFilter(); renderLists(); resetBtn.hidden = isDefault(); draw(); }
familiarBox.checked = FILTER.familiar;
familiarBox.addEventListener("change", e => { FILTER.familiar = e.target.checked; filterChanged(); });
resetBtn.addEventListener("click", () => {
  Object.assign(FILTER, DEFAULT_FILTER);
  familiarBox.checked = FILTER.familiar;
  document.getElementById("len").paint(); document.getElementById("freq").paint();
  filterChanged();
});
dualSlider(document.getElementById("len"), 1, LEN_TOP, 1, () => [FILTER.lmin, FILTER.lmax],
           (a, b) => { FILTER.lmin = a; FILTER.lmax = b; }, filterChanged);
dualSlider(document.getElementById("freq"), F_MIN, F_MAX, 10, () => [FILTER.flo, FILTER.fhi],
           (a, b) => { FILTER.flo = a; FILTER.fhi = b; }, filterChanged);
// Phones: one list at a time.
const listsEl = document.querySelector(".lists");
for (const tab of document.querySelectorAll(".ltabs button")) tab.addEventListener("click", () => {
  listsEl.dataset.tab = tab.dataset.tab;
  for (const t of document.querySelectorAll(".ltabs button")) t.setAttribute("aria-selected", String(t === tab));
});

// ---- Interaction --------------------------------------------------------------------------
let hover = -1;
const pins = new Set();
const hiddenLabels = new Set();  // Words dismissed individually in this page view.
let showZoomLabels = true;

// Dots by cell of a fixed grid over the data (GX log units by GY letters), so the pointer only
// looks at the dots near it. Same answer as checking every dot in order: lowest index wins ties.
const GX = 0.05, GY = 0.5, GRID_CELLS = new Map();
for (let i = 0; i < N; i++) {
  const key = Math.floor(JX[i] / GX) * 4096 + Math.floor(JY[i] / GY), cell = GRID_CELLS.get(key);
  if (cell) cell.push(i); else GRID_CELLS.set(key, [i]);
}
function nearest(mx, my, reach) {
  let best = -1, bd = reach * reach;
  const big = new Set([...marked(), ...SHOWN_NOW]);
  const r2 = Math.sqrt(reach * reach + 16);  // a big dot's head start reaches a little further
  const xa = Math.max(view.x0, dataX(mx - r2)), xb = Math.min(view.x1, dataX(mx + r2));
  const ya = Math.max(view.y0, dataY(my + r2)), yb = Math.min(view.y1, dataY(my - r2));
  if (xa > xb || ya > yb) return -1;
  for (let cx = Math.floor(xa / GX); cx <= Math.floor(xb / GX); cx++)
    for (let cy = Math.floor(ya / GY); cy <= Math.floor(yb / GY); cy++) {
      const cell = GRID_CELLS.get(cx * 4096 + cy);
      if (!cell) continue;
      for (const i of cell) {
        if (!shown(i) || !inView(i)) continue;
        const dx = sx(JX[i]) - mx, dy = sy(JY[i]) - my;
        const d = dx * dx + dy * dy - (big.has(i) ? 16 : 0);  // labeled dots are bigger, so they win ties
        if (d < bd || (d === bd && i < best)) { bd = d; best = i; }
      }
    }
  return best;
}

// The average line's distance from a point, in pixels (measured across the line, not straight
// down, so it's the same where the line is steep); Infinity beyond the line's ends.
function lineDistance(mx, my) {
  const lx = dataX(mx);
  if (lx < Math.max(view.x0, LINE_X[0]) || lx > Math.min(view.x1, LINE_X[LINE_X.length - 1])) return [Infinity, lx];
  const y = sy(lineAt(lx)), d = 0.01;
  const slope = (sy(lineAt(lx + d)) - sy(lineAt(lx - d))) / (sx(lx + d) - sx(lx - d));
  return [Math.abs(my - y) / Math.sqrt(1 + slope * slope), lx];
}
// What the pointer is on. Label text is clickable just like its dot.
// Right on the line (within lineCore px), the line: dots there are
// "about average" anyway, and the dense rows would otherwise always put a dot under the
// pointer. A labeled word's big ringed dot still wins there. Elsewhere, the nearest dot within
// reach; failing that, the line if it's within lineReach.
function pickAt(mx, my, dotReach, lineCore, lineReach) {
  for (let k = labelHits.length - 1; k >= 0; k--) {
    const b = labelHits[k];
    if (mx >= b.x0 && mx <= b.x1 && my >= b.y0 && my <= b.y1) return { dot: b.dot, label: true };
  }
  const [dl, lx] = lineDistance(mx, my);
  const inPlot = my >= M.t && my <= CH - M.b;
  if (inPlot && dl <= lineCore) {
    const close = (i, reach) => inView(i) && Math.hypot(sx(JX[i]) - mx, sy(JY[i]) - my) <= reach;
    const big = [...marked(), ...SHOWN_NOW].find(i => close(i, R_PIN * uf + 2));
    const dismissed = big ?? [...hiddenLabels].find(i => close(i, Math.max(DOT_R, 2.5)));
    return dismissed === undefined ? { line: lx } : { dot: dismissed };
  }
  const i = nearest(mx, my, dotReach);
  if (i >= 0) return { dot: i };
  return inPlot && dl <= lineReach ? { line: lx } : null;
}
let lineHover = null;  // log frequency where the line tooltip points, or null
let TIP = { key: "", w: 0, h: 0 };
const tipEl = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
function tipContent(key, build, wide) {
  if (TIP.key === key) return;
  TIP.key = key;
  tip.replaceChildren(); tip.classList.toggle("wide", wide); tip.classList.toggle("word", key.startsWith("dot|"));
  build();
  tip.style.display = "block";
  TIP.w = tip.offsetWidth; TIP.h = tip.offsetHeight;
}
// Above and to the right of the pointer (or the point), flipped when it would leave the chart.
function placeTip(x, y) {
  let left = x + 16, top = y - TIP.h - 14;
  if (left + TIP.w > CW) left = x - TIP.w - 16;
  if (left < 0) left = Math.max(0, Math.min(CW - TIP.w, x - TIP.w / 2));
  if (top < 0) top = y + 20;
  tip.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
}
function hideTip() { lineHover = null; if (TIP.key) { TIP.key = ""; tip.style.display = "none"; } }
function showLineTip(lx, x = sx(lx), y = sy(lineAt(lx))) {
  hover = -1; lineHover = lx;
  // Read off a smooth line, so two significant figures: "about 12", "about 0.32", "about 1,200".
  const f = 10 ** lx, about = +f.toPrecision(2), aboutText = num(about);
  const head = T.lineHead(fix1(lineAt(lx)));
  const sub = T.lineSub(aboutText, about === 1);
  tipContent(`line|${head}|${sub}`, () => tip.append(tipEl("div", "name", head), tipEl("div", "m", sub)), true);
  placeTip(x, y);
}
function showTip(i, x, y) {
  lineHover = null;
  if (i < 0) { hideTip(); return; }
  tipContent(`dot|${i}`, () => {
    // In words, how far it is from the line; the exact numbers follow in the rows.
    const d = DIST[i], a = Math.abs(d), dir = d > 0 ? T.longer : T.shorter;
    const key = a < 1 ? null : T.verdict(a, dir);
    const row = (a, b) => { const r = tipEl("div", "row"); r.append(tipEl("span", null, a), tipEl("b", null, b)); return r; };
    const line = tipEl("div", "verdict");
    if (key) line.append(tipEl("b", d > 0 ? "long" : "short", key), document.createTextNode(T.verdictRest));
    else line.textContent = T.typical;
    tip.append(tipEl("div", "name", W[i]), line,
               row(T.tipLength, T.letters(LEN[i])),
               row(T.tipAvg, `${fix1(AVG[i])} ${T.lettersWord}`),
               row(T.tipFreq, T.perMillion(fmtFreq(F[i]))));
  }, false);
  placeTip(x === undefined ? sx(JX[i]) : x, y === undefined ? sy(JY[i]) : y);
}

// Zoom keeps the chart's proportions (one scale for both axes), never goes wider than the home
// view, and panning stays inside it.
function clampView(v) {
  const z = Math.min(1, Math.max(Z_MIN, (v.y1 - v.y0) / (HOME.y1 - HOME.y0)));
  if (z === 1) return { ...HOME };
  const xs = (HOME.x1 - HOME.x0) * z, ys = (HOME.y1 - HOME.y0) * z;
  const cx = (v.x0 + v.x1) / 2, cy = (v.y0 + v.y1) / 2;
  const x0 = Math.min(Math.max(cx - xs / 2, HOME.x0), HOME.x1 - xs), y0 = Math.min(Math.max(cy - ys / 2, HOME.y0), HOME.y1 - ys);
  return { x0, x1: x0 + xs, y0, y1: y0 + ys };
}
function zoomAt(px, py, k) {
  // Limit the factor to what's left before the closest or widest zoom, and zoom about the
  // cursor by that much, so scrolling on at a limit leaves the view where it is.
  const ys = view.y1 - view.y0, HY = HOME.y1 - HOME.y0;
  k = Math.min(HY, Math.max(Z_MIN * HY, ys * k)) / ys;
  if (Math.abs(k - 1) < 1e-12) return;
  const fx = dataX(px), fy = dataY(py);
  view = clampView({ x0: fx - (fx - view.x0) * k, x1: fx + (view.x1 - fx) * k,
                     y0: fy - (fy - view.y0) * k, y1: fy + (view.y1 - fy) * k });
}

// On a phone, shrink the title to fit two lines at most.
const titleEl = document.getElementById("title");
function fitTitle() { titleEl.style.fontSize = ""; }

const pos = e => { const b = canvas.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
// "Cooperative" gestures, as embedded maps do it, so the chart never traps the page:
//  - touch: one finger scrolls the page; two fingers pinch and move the chart; taps still work.
//  - desktop: scrolling over the chart zooms it; drag pans.
const nudge = document.getElementById("nudge");
let nudgeTimer = 0;
function showNudge(text) {
  nudge.textContent = text; nudge.classList.add("show");
  clearTimeout(nudgeTimer); nudgeTimer = setTimeout(() => nudge.classList.remove("show"), 1100);
}
const pointers = new Map();
let gesture = null;
canvas.addEventListener("pointerdown", e => {
  canvas.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, pos(e));
  const pts = [...pointers.values()];
  if (pts.length === 1) gesture = { kind: "pan", start: pts[0], v: { ...view }, moved: false };
  else if (pts.length === 2) {
    const [a, b] = pts;
    const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
    gesture = { kind: "pinch", d, d0: d, zooming: false, mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], moved: true };
  }
});
canvas.addEventListener("pointermove", e => {
  const [mx, my] = pos(e);
  if (pointers.has(e.pointerId)) pointers.set(e.pointerId, [mx, my]);
  if (gesture && gesture.kind === "pan" && pointers.size === 1) {
    const dx = mx - gesture.start[0], dy = my - gesture.start[1];
    if (!gesture.moved && Math.hypot(dx, dy) < 5) return;
    if (e.pointerType !== "mouse") { gesture.moved = true; return; }
    gesture.moved = true; canvas.classList.add("grab"); tip.style.display = "none"; hover = -1;
    const kx = (gesture.v.x1 - gesture.v.x0) / pw(), ky = (gesture.v.y1 - gesture.v.y0) / ph();
    view = clampView({ x0: gesture.v.x0 - dx * kx, x1: gesture.v.x1 - dx * kx, y0: gesture.v.y0 + dy * ky, y1: gesture.v.y1 + dy * ky });
    draw(); return;
  }
  if (gesture && gesture.kind === "pinch" && pointers.size === 2) {
    const [a, b] = [...pointers.values()];
    const d = Math.hypot(a[0] - b[0], a[1] - b[1]), mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    const kx = (view.x1 - view.x0) / pw(), ky = (view.y1 - view.y0) / ph();
    const ddx = mid[0] - gesture.mid[0], ddy = mid[1] - gesture.mid[1];
    view = clampView({ x0: view.x0 - ddx * kx, x1: view.x1 - ddx * kx, y0: view.y0 + ddy * ky, y1: view.y1 + ddy * ky });
    // Fingers never move in perfect parallel: zoom only once the spread has changed by ~15%.
    if (!gesture.zooming && Math.abs(Math.log(d / gesture.d0)) > 0.14) { gesture.zooming = true; gesture.d = d; }
    if (gesture.zooming && d > 10 && gesture.d > 10) zoomAt(mid[0], mid[1], gesture.d / d);
    if (gesture.zooming) gesture.d = d;
    gesture.mid = mid;
    tip.style.display = "none"; hover = -1; draw(); return;
  }
  if (e.pointerType === "mouse" && !gesture) {
    const hit = pickAt(mx, my, 10, 4, 8);
    if (hit && hit.line !== undefined) { showLineTip(hit.line, mx, my); canvas.style.cursor = ""; drawHover(); return; }
    const i = hit ? hit.dot : -1;
    if (i !== hover) canvas.style.cursor = i >= 0 ? "pointer" : "";
    hover = i; showTip(i, mx, my); drawHover();
  }
});
function endPointer(e) {
  const wasTap = gesture && gesture.kind === "pan" && !gesture.moved && pointers.size === 1;
  pointers.delete(e.pointerId);
  if (wasTap && e.type === "pointerup") {
    const [mx, my] = pos(e);
    if (e.pointerType === "mouse") {
      const hit = pickAt(mx, my, 10, 4, 8), i = hit && hit.dot !== undefined ? hit.dot : -1;
      if (i >= 0) toggleChartLabel(i);
    } else {
      const hit = pickAt(mx, my, 20, 10, 16);  // fingers are wider than cursors
      if (hit && hit.line !== undefined) { showLineTip(hit.line, mx, my); drawHover(); }
      else {
        const i = hit ? hit.dot : -1;
        // A visible label can be dismissed immediately. For an unlabeled dot, the first tap
        // shows its details and the second remembers the word.
        if (i >= 0 && (hit.label || hasVisibleLabel(i) || i === hover)) toggleChartLabel(i);
        else { hover = i; showTip(i, mx, my); drawHover(); }
      }
    }
  }
  if (e.type === "pointercancel" && e.pointerType === "touch" && pointers.size === 0 && gesture && gesture.kind === "pan")
    showNudge(T.nudge);
  if (pointers.size === 0) { gesture = null; canvas.classList.remove("grab"); }
  else if (pointers.size === 1) {
    const [p] = [...pointers.values()];
    gesture = e.pointerType === "mouse" ? { kind: "pan", start: p, v: { ...view }, moved: true } : { kind: "rest", moved: true };
  }
}
canvas.addEventListener("pointerup", endPointer);
canvas.addEventListener("pointercancel", endPointer);
canvas.addEventListener("pointerleave", e => { if (e.pointerType === "mouse" && !gesture) { hover = -1; showTip(-1); drawHover(); } });
canvas.addEventListener("wheel", e => {
  e.preventDefault();
  const [mx, my] = pos(e);
  zoomAt(mx, my, Math.exp(Math.max(-0.4, Math.min(0.4, e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)))));
  hover = -1; showTip(-1); draw();
}, { passive: false });
canvas.addEventListener("dblclick", () => { view = { ...HOME }; draw(); });
// Safari sends trackpad pinches as gesture events (not wheel): zoom the chart with them, and never
// let a pinch on the chart zoom the whole page.
let gestureScale = 1;
canvas.addEventListener("gesturestart", e => { e.preventDefault(); gestureScale = e.scale; });
canvas.addEventListener("gesturechange", e => {
  e.preventDefault();
  if (pointers.size) return;
  const [mx, my] = pos(e);
  zoomAt(mx, my, gestureScale / e.scale); gestureScale = e.scale;
  hover = -1; showTip(-1); draw();
});
canvas.addEventListener("gestureend", e => e.preventDefault());
document.getElementById("reset").addEventListener("click", () => { view = { ...HOME }; hover = -1; showTip(-1); draw(); });

// Pills show pinned words (click to focus, × to remove). Zoom labels appear separately.
const pillRow = document.getElementById("pills");
const labelsToggle = document.getElementById("labels-toggle");
labelsToggle.addEventListener("click", () => {
  showZoomLabels = !showZoomLabels;
  labelsToggle.setAttribute("aria-pressed", String(showZoomLabels));
  labelsToggle.querySelector(".check").textContent = showZoomLabels ? "✓" : "";
  draw();
});
const toolsEl = document.getElementById("tools");
let menuOpen = false;
function pillFor(i) {
  const pill = document.createElement("span"), name = document.createElement("button"),
        x = document.createElement("button"), dot = document.createElement("i");
  pill.className = shown(i) ? "pill" : "pill away";  // hidden by the tier shown: listed, greyed
  dot.style.background = markColour(i);
  name.type = "button"; name.title = T.showWord(W[i]);
  name.append(dot, document.createTextNode(W[i]));
  name.addEventListener("click", () => focusWord(i, true));
  x.type = "button"; x.className = "x"; x.textContent = "×"; x.setAttribute("aria-label", T.removeLabel(W[i]));
  x.addEventListener("click", () => hideLabel(i));
  pill.append(name, x);
  return pill;
}
function clearButton() {
  const clear = document.createElement("button");
  clear.type = "button"; clear.className = "clear"; clear.textContent = T.clearAll;
  clear.addEventListener("click", () => {
    menuOpen = false;
    for (const i of pins) hiddenLabels.add(i);
    if (pins.has(preview)) preview = -1;
    if (pins.has(hover)) { hover = -1; showTip(-1); }
    pins.clear();
    pinsChanged();
  });
  return clear;
}
function renderPills() {
  pillRow.replaceChildren();
  const order = [...pins].reverse();  // newest first, so the word you just added is always in view
  for (const i of order) pillRow.append(pillFor(i));
  // "+N more": every label in a list, each removable, with Clear all.
  const wrap = document.createElement("span"), more = document.createElement("button"), menu = document.createElement("div");
  wrap.className = "more-wrap"; wrap.hidden = true;
  more.type = "button"; more.className = "more"; more.setAttribute("aria-haspopup", "true"); more.setAttribute("aria-expanded", "false");
  menu.className = "pill-menu"; menu.hidden = true;
  for (const i of order) {
    const item = document.createElement("div"), name = document.createElement("button"), x = document.createElement("button"), dot = document.createElement("i");
    item.className = "item";
    dot.style.background = markColour(i);
    name.type = "button"; name.className = "name"; name.append(dot, document.createTextNode(W[i]));
    if (!shown(i)) name.style.opacity = ".45";
    name.addEventListener("click", () => { setMenu(false); focusWord(i, true); });
    x.type = "button"; x.className = "x"; x.textContent = "×"; x.setAttribute("aria-label", T.removeLabel(W[i]));
    x.addEventListener("click", () => hideLabel(i));
    item.append(name, x);
    menu.append(item);
  }
  const foot = document.createElement("div");
  foot.className = "foot"; foot.append(clearButton());
  menu.append(foot);
  more.addEventListener("click", e => { e.stopPropagation(); setMenu(menu.hidden); });
  wrap.append(more, menu);
  pillRow.append(wrap);
  if (pins.size) pillRow.append(clearButton());
  pillRow.append(toolsEl);  // the view switches always come last
  fitPills();
  queueMicrotask(tuckTools);
}
function setMenu(open) {
  const wrap = pillRow.querySelector(".more-wrap");
  menuOpen = open && !!wrap && !wrap.hidden;
  if (!wrap) return;
  wrap.querySelector(".pill-menu").hidden = !menuOpen;
  wrap.querySelector(".more").setAttribute("aria-expanded", String(menuOpen));
}
// Show as many pills as fit on the line; the rest go into "+N more".
function fitPills() {
  const pills = [...pillRow.querySelectorAll(":scope > .pill")], wrap = pillRow.querySelector(".more-wrap");
  const clear = pillRow.querySelector(":scope > .clear");
  if (!wrap) return;
  pills.forEach(p => { p.hidden = false; });
  wrap.hidden = true; if (clear) clear.hidden = false;
  const over = () => pillRow.scrollWidth > pillRow.clientWidth + 1;
  if (over()) {
    wrap.hidden = false;
    wrap.querySelector(".more").textContent = T.more(pills.length);  // widest it can be
    let shownCount = pills.length;
    while (over() && shownCount > 0) {
      pills[--shownCount].hidden = true;
      wrap.querySelector(".more").textContent = T.more(pills.length - shownCount);
    }
    wrap.querySelector(".more").textContent = T.more(pills.length - shownCount);
    if (over() && clear) clear.hidden = true;  // The menu still offers Clear all on narrow screens.
  }
  setMenu(menuOpen);
}
document.addEventListener("click", e => { if (menuOpen && !e.target.closest(".more-wrap")) setMenu(false); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && menuOpen) setMenu(false); });
// Phones: see ".toolbar.tuck" in the styles.
const toolbarEl = document.querySelector(".toolbar");
function tuckTools() {}  // (the elevation page tucks the switches on phones; here they keep their line)
new ResizeObserver(() => fitPills()).observe(toolbarEl);
// Labeled words are kept in the address (#дума+език), so a link shows the same words.
function rememberClearedSelection() {
  // Keep this history entry clear on reload while leaving its URL clean.
  history.replaceState({ wordLengthCleared: true }, "", location.pathname + location.search);
}
// Mark the labeled words in the lists, without rebuilding them (keeps their scroll position).
function markListRows() {
  for (const tr of document.querySelectorAll(".lists tr[data-i]")) tr.classList.toggle("on", pins.has(+tr.dataset.i));
}
function pinsChanged() {
  renderPills();
  markListRows();
  const h = [...pins].map(i => W[i]).join("+");
  if (h) history.replaceState(null, "", `#${h}`);
  else rememberClearedSelection();
  draw();
}
function hasVisibleLabel(i) {
  return pins.has(i) || (showZoomLabels && !hiddenLabels.has(i) && SHOWN_NOW.includes(i));
}
function hideLabel(i) {
  hiddenLabels.add(i);
  if (preview === i) preview = -1;
  if (hover === i) { hover = -1; showTip(-1); drawHover(); }
  if (pins.delete(i)) pinsChanged(); else draw();
}
function pinLabel(i) {
  hiddenLabels.delete(i);
  pins.add(i);
  pinsChanged();
}
function toggleChartLabel(i) {
  if (hasVisibleLabel(i)) hideLabel(i); else pinLabel(i);
}
function pinWord(i) {
  // Off-chart words get the message in focusWord without adding an invisible label.
  if (!pins.has(i) && JY[i] <= HOME.y1) pinLabel(i);
  focusWord(i, false);
}
function focusWord(i, withTip) {
  msg.textContent = "";
  if (JY[i] > HOME.y1) msg.textContent = T.aboveTop(W[i], T.letters(LEN[i]));
  else if (!inView(i)) {
    // Bring it into view at the current zoom.
    const hx = (view.x1 - view.x0) / 2, hy = (view.y1 - view.y0) / 2;
    view = clampView({ x0: JX[i] - hx, x1: JX[i] + hx, y0: JY[i] - hy, y1: JY[i] + hy });
  }
  if (withTip && shown(i) && inView(i)) { hover = i; draw(); requestAnimationFrame(() => showTip(i)); }
  else { hover = -1; showTip(-1); draw(); }
}

// Search: suggestions are words starting with what you typed, most common first. Latin input
// is read as Bulgarian transliteration (see latinCandidates).
const search = document.getElementById("search"), msg = document.getElementById("msg");
const sugg = document.getElementById("suggest");
let suggItems = [], suggActive = -1;
const lower = q => q.trim().toLocaleLowerCase("bg");
// Latin -> Cyrillic: the official (streamlined) system in reverse, plus the usual informal
// spellings (u or a for ъ, y for й or ь, ia/iu, w, x, q, j, c). Every way of splitting the input
// is tried, keeping only spellings that some word starts with, so "sht" is щ or шт and "a" is а
// or ъ, whichever exists.
const LATIN = /[a-z]/;
const TRANSLIT = [
  ["sht", ["щ"]], ["zh", ["ж"]], ["ch", ["ч"]], ["sh", ["ш"]], ["ts", ["ц"]], ["yu", ["ю"]], ["ya", ["я"]],
  ["iu", ["ю"]], ["ia", ["я"]], ["kh", ["х"]],
  ["a", ["а", "ъ"]], ["b", ["б"]], ["c", ["ц", "к"]], ["d", ["д"]], ["e", ["е"]], ["f", ["ф"]], ["g", ["г"]],
  ["h", ["х"]], ["i", ["и", "й"]], ["j", ["й", "ж"]], ["k", ["к"]], ["l", ["л"]], ["m", ["м"]], ["n", ["н"]],
  ["o", ["о"]], ["p", ["п"]], ["q", ["я"]], ["r", ["р"]], ["s", ["с"]], ["t", ["т"]], ["u", ["у", "ъ", "ю"]],
  ["v", ["в"]], ["w", ["в"]], ["x", ["кс", "х"]], ["y", ["й", "ь", "ъ", "и"]], ["z", ["з"]],
];
let SORTED = null;  // word indices in code-unit order, built on the first Latin search
function prefixRange(p) {  // [lo, hi) in SORTED: the words starting with p
  if (!SORTED) SORTED = Uint32Array.from({ length: N }, (_, i) => i).sort((a, b) => W[a] < W[b] ? -1 : W[a] > W[b] ? 1 : 0);
  let lo = 0, hi = N;
  while (lo < hi) { const m = (lo + hi) >> 1; if (W[SORTED[m]] < p) lo = m + 1; else hi = m; }
  // Words with prefix p sort right after p itself; p + "\uffff" bounds them.
  const top = p + "\uffff";
  let a = lo, b = N;
  while (a < b) { const m = (a + b) >> 1; if (W[SORTED[m]] < top) a = m + 1; else b = m; }
  return [lo, a];
}
function latinCandidates(k) {  // the Cyrillic spellings of k that some word starts with
  const at = [];
  for (let pos = 0; pos <= k.length; pos++) at[pos] = new Set(pos ? [] : [""]);
  for (let pos = 0; pos < k.length; pos++) {
    const pres = [...at[pos]].slice(0, 200);
    for (const pre of pres) {
      const rules = LATIN.test(k[pos]) ? TRANSLIT.filter(([lat]) => k.startsWith(lat, pos)) : [[k[pos], [k[pos]]]];
      for (const [lat, outs] of rules)
        for (const o of outs) {
          const s = pre + o, [lo, hi] = prefixRange(s);
          if (hi > lo) at[pos + lat.length].add(s);
        }
    }
  }
  return [...at[k.length]];
}
function suggestions(q) {
  const k = lower(q);
  if (!k) return [];
  const out = [];
  const exact = INDEX.get(k);
  if (exact !== undefined) out.push(exact);
  if (exact === undefined && LATIN.test(k)) {
    // Exact spellings first, then the most common words starting with any spelling.
    const cands = latinCandidates(k), seen = new Set();
    for (const i of cands.map(c => INDEX.get(c)).filter(i => i !== undefined).sort((a, b) => a - b)) { out.push(i); seen.add(i); }
    const more = [];
    for (const c of cands) { const [lo, hi] = prefixRange(c); for (let j = lo; j < hi; j++) more.push(SORTED[j]); }
    more.sort((a, b) => a - b);
    for (const i of more) { if (out.length >= 8) break; if (!seen.has(i)) { out.push(i); seen.add(i); } }
    return out.slice(0, 8);
  }
  for (let i = 0; i < N && out.length < 8; i++) if (i !== exact && W[i].startsWith(k)) out.push(i);
  return out;
}
function renderSugg() {
  sugg.replaceChildren();
  suggItems.forEach((i, j) => {
    const li = document.createElement("li"), name = document.createElement("span"), sub = document.createElement("span"), dot = document.createElement("i");
    li.id = `sg${j}`; li.setAttribute("role", "option"); li.setAttribute("aria-selected", String(j === suggActive));
    dot.style.background = markColour(i);
    name.textContent = W[i];
    sub.className = "sub";
    sub.textContent = `${T.letters(LEN[i])} · ${T.perMillion(fmtFreq(F[i]))}`;
    li.append(dot, name, sub);
    li.addEventListener("mousedown", e => { e.preventDefault(); pick(j); });
    sugg.append(li);
  });
  sugg.hidden = !suggItems.length;
  search.setAttribute("aria-expanded", String(!sugg.hidden));
  if (suggActive >= 0) search.setAttribute("aria-activedescendant", `sg${suggActive}`); else search.removeAttribute("aria-activedescendant");
}
const closeSugg = () => { suggItems = []; suggActive = -1; renderSugg(); };
function chooseWord(i) {
  search.value = ""; search.blur(); closeSugg();
  pinWord(i);
}
function pick(j) { chooseWord(suggItems[j]); }
function go() {
  const q = lower(search.value);
  if (!q) return;
  const i = INDEX.get(q);
  if (i !== undefined) { chooseWord(i); return; }
  const first = suggestions(q)[0];
  if (first !== undefined) { chooseWord(first); return; }
  search.value = ""; search.blur(); closeSugg();
  msg.textContent = T.notInList(q);
}
search.addEventListener("input", () => { suggItems = suggestions(search.value); suggActive = -1; renderSugg(); });
search.addEventListener("focus", () => { if (search.value.trim()) { suggItems = suggestions(search.value); renderSugg(); } });
search.addEventListener("blur", closeSugg);
search.addEventListener("keydown", e => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!suggItems.length) return;
    const n = suggItems.length + 1;
    suggActive = ((suggActive + 1 + (e.key === "ArrowDown" ? 1 : -1)) % n + n) % n - 1;
    renderSugg();
  } else if (e.key === "Escape") { closeSugg(); }
  else if (e.key === "Enter") { e.preventDefault(); if (suggActive >= 0) pick(suggActive); else go(); }
});

// Methodology: the source line opens it; Escape, the ×, or a click outside closes it.
const method = document.getElementById("method");
const methodBody = method.querySelector(".body");
// Its text is a template per language (site/src/method.*.html) with {{placeholders}} filled from
// D.meta: the computed ones in METHOD_VALUES, or any {{path.in.meta}}. A key also looks for a
// _bg/_en variant first (name -> name_bg). Numbers take the page's locale.
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const pickLang = (o, k) => o == null ? undefined : o[`${k}_${LANG}`] ?? o[k];
const metaAt = path => path.split(".").reduce((o, k) => pickLang(o, k), META);
const bigNum = n => n >= 1e9 ? `${(n / 1e9).toLocaleString(LOC, { maximumFractionDigits: 2 })} ${LANG === "bg" ? "млрд." : "billion"}`
  : n >= 1e6 ? `${(n / 1e6).toLocaleString(LOC, { maximumFractionDigits: n < 1e7 ? 1 : 0 })} ${LANG === "bg" ? "млн." : "million"}` : fmt(n);
const linkTo = (name, url) => url ? `<a href="${esc(url)}">${esc(name)}</a>` : esc(name);
const sourceList = Array.isArray(META.sources) ? META.sources : [];
const METHOD_VALUES = {
  N: () => fmt(metaNum(META.N, N)),
  tokens: () => typeof META.tokens === "number" ? bigNum(META.tokens) : undefined,     // "1,2 млрд."
  tokensExact: () => typeof META.tokens === "number" ? fmt(META.tokens) : undefined,
  sourceCount: () => fmt(sourceList.length),
  // One item per source: its name (linked), its size, and its note if any.
  sources: () => sourceList.length ? `<ul>${sourceList.map(s => `<li>${linkTo(pickLang(s, "name") ?? s.id, s.url)}`
    + (typeof s.tokens === "number" ? `: ${bigNum(s.tokens)}` : "")
    + (pickLang(s, "note") ? ` (${esc(pickLang(s, "note"))})` : "") + "</li>").join("")}</ul>` : undefined,
  lexiconLink: () => META.lexicon ? linkTo(pickLang(META.lexicon, "name") ?? "", META.lexicon.url) : undefined,
  lenTop: () => fmt(LEN_TOP),
};
function fillMethod() {
  const tpl = document.getElementById(`method-${LANG}`);
  methodBody.innerHTML = tpl.innerHTML.replace(/\{\{\s*([\w.]+)\s*\}\}/g, (_, key) => {
    const computed = key in METHOD_VALUES;
    let v = computed ? METHOD_VALUES[key]() : metaAt(key);
    if (typeof v === "number") v = fmt(v);
    else if (v != null && !computed) v = esc(v);
    if (v == null) { console.warn(`methodology: no value for {{${key}}}`); v = "?"; }
    return v;
  });
}
fillMethod();
{
  const line = pickLang(META, "sourceLine");  // the footer's "Source: …", if the data names it
  document.getElementById("source").textContent = line ? String(line) : T.source;
}
document.getElementById("source").addEventListener("click", () => {
  methodBody.scrollTop = 0; method.classList.remove("scrolled");
  method.showModal(); methodBody.focus();
});
methodBody.addEventListener("scroll", () => method.classList.toggle("scrolled", methodBody.scrollTop > 0));
method.querySelector(".close").addEventListener("click", () => method.close());
method.addEventListener("click", e => {
  const b = method.getBoundingClientRect();
  if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) method.close();
});

// Links restore the selected pins. Fresh visits start with the initial selection.
function fromHash() {
  let hash = location.hash.slice(1);
  try { hash = decodeURIComponent(hash); } catch { /* Invalid escape sequences cannot match words. */ }
  if (hash === "labels=") {
    rememberClearedSelection();
    hash = "";
  }
  pins.clear();
  const initialWords = history.state?.wordLengthCleared ? [] : DEFAULT_WORDS;
  const words = hash ? hash.toLocaleLowerCase("bg").split("+") : initialWords;
  for (const w of words) {
    const i = INDEX.get(w);
    if (i !== undefined && JY[i] <= HOME.y1) pins.add(i);
  }
  renderPills(); markListRows(); draw();
}
window.addEventListener("hashchange", fromHash);
let msgTimer = 0;
new MutationObserver(() => { clearTimeout(msgTimer); if (msg.textContent) msgTimer = setTimeout(() => { msg.textContent = ""; }, 5000); })
  .observe(msg, { childList: true, characterData: true, subtree: true });
new MutationObserver(tuckTools).observe(msg, { childList: true, characterData: true, subtree: true });
// Read-only hook for the automated tests.
window.__explorer = { view: () => ({ ...view }), home: () => ({ ...HOME }), zoomLabels: () => SHOWN_NOW.map(i => W[i]), levels: () => [ZL.done, LEVELS.length],
                      namedAtZoom: () => { const L = levelFor(zoomLevel()); return ZL.placed.filter(([, , lev]) => lev <= L).map(([i]) => W[i]).sort(); },
                      pins: () => [...pins].map(i => W[i]), index: w => INDEX.get(w),
                      markedLabels: () => marked().filter(inView).map(i => W[i]),
                      labelCenter: w => {
                        const box = labelHits.find(b => b.dot === INDEX.get(w));
                        return box ? [(box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2] : null;
                      },
                      screenOf: w => { const i = INDEX.get(w); return [sx(JX[i]), sy(JY[i])]; },
                      lineScreenAt: w => { const i = INDEX.get(w); return [sx(JX[i]), sy(lineAt(JX[i]))]; },
                      setView: v => { view = clampView(v); draw(); },
                      listCount: () => LIST_COUNT,
                      preview: () => preview >= 0 ? W[preview] : null,
                      lineScreenAtFreq: f => [sx(Math.log10(f)), sy(lineAt(Math.log10(f)))],
                      // Timings in ms, for the performance checks at large N.
                      slowDots: on => { slowDots = !!on; dotKey = ""; draw(); },
                      timeRender: cold => { if (cold) dotKey = ""; const t = performance.now(); render(); return performance.now() - t; },
                      timePick: (x, y) => { const t = performance.now(); pickAt(x, y, 10, 4, 8); return performance.now() - t; },
                      timeLevels: () => { ZL.key = ""; const t = performance.now(); ensureLevels(LEVELS.length - 1); return performance.now() - t; },
                      suggest: q => suggestions(q).map(i => W[i]),
                      lang: () => LANG };
new ResizeObserver(layout).observe(chart);
// Canvas text doesn't update on its own when a stand-in font finishes loading; redraw then.
if (document.fonts) document.fonts.addEventListener("loadingdone", () => { if (M) layout(); fitPills(); });
describeFilter(); renderLists();
fromHash();
})();
