// Minimal SVG charts: thin marks, recessive axes, a hover layer on everything.
const NS = "http://www.w3.org/2000/svg";
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const showTok = (s) => esc(JSON.stringify(s).slice(1, -1));

function svgEl(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

const Tip = {
  el: null,
  show(html, ev) {
    this.el = this.el || document.getElementById("tip");
    this.el.innerHTML = html;
    this.el.style.display = "block";
    const pad = 14, r = this.el.getBoundingClientRect();
    let x = ev.clientX + pad, y = ev.clientY + pad;
    if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - pad;
    if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - pad;
    this.el.style.left = x + "px";
    this.el.style.top = y + "px";
  },
  hide() { if (this.el) this.el.style.display = "none"; },
};

function hexToRgb(h) {
  h = h.replace("#", "");
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
}
// Sequential single-hue ramp: t in [0,1] -> color between seq-0 (near surface) and seq-2.
function seqColor(t) {
  t = Math.max(0, Math.min(1, t));
  const stops = [hexToRgb(css("--seq-0")), hexToRgb(css("--seq-1")), hexToRgb(css("--seq-2"))];
  const seg = t < 0.5 ? 0 : 1, u = t < 0.5 ? t * 2 : (t - 0.5) * 2;
  const a = stops[seg], b = stops[seg + 1];
  return `rgb(${a.map((x, i) => Math.round(x + (b[i] - x) * u)).join(",")})`;
}

function niceStep(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}
function niceMax(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

// Horizontal bars, single series (no legend; the card title names it).
function barH(el, items, { fmt = (v) => v.toFixed(2), color = "--series-1", onClick } = {}) {
  el.innerHTML = "";
  const W = el.clientWidth || 500, rowH = 26, labelW = 110, H = items.length * rowH + 20;
  const svg = svgEl("svg", { width: W, height: H }, el);
  const max = niceMax(Math.max(...items.map((d) => d.value)));
  const x = (v) => labelW + (v / max) * (W - labelW - 60);
  for (const t of [0, max / 2, max]) {
    svgEl("line", { x1: x(t), x2: x(t), y1: 0, y2: H - 18, stroke: css("--grid") }, svg);
    svgEl("text", { x: x(t), y: H - 4, "text-anchor": "middle" }, svg).textContent = fmt(t);
  }
  items.forEach((d, i) => {
    const y = i * rowH + 4;
    svgEl("text", { x: labelW - 8, y: y + 13, "text-anchor": "end" }, svg).textContent = d.label;
    const w = Math.max(2, x(d.value) - labelW);
    svgEl("rect", { x: labelW, y: y + 3, width: w, height: 14, rx: 4, fill: css(color) }, svg);
    svgEl("text", { x: labelW + w + 6, y: y + 14 }, svg).textContent = fmt(d.value);
    const hit = svgEl("rect", { x: 0, y, width: W, height: rowH, fill: "transparent", style: onClick ? "cursor:pointer" : "" }, svg);
    hit.addEventListener("mousemove", (ev) => Tip.show(`<div class="t">${esc(d.label)}</div>${esc(d.tip || fmt(d.value))}`, ev));
    hit.addEventListener("mouseleave", () => Tip.hide());
    if (onClick) hit.addEventListener("click", () => onClick(d, i));
  });
}

// Line chart over integer x (layers). series: [{name, color: "--series-1", values}]
function lineChart(el, xs, series, { fmt = (v) => v.toFixed(3), yMin = null, yMax = null, height = 240, xLabel = "layer", onClick } = {}) {
  el.innerHTML = "";
  if (series.length > 1) {
    const lg = document.createElement("div");
    lg.className = "legend";
    lg.innerHTML = series.map((s) => `<span><span class="swatch" style="background:var(${s.color})"></span>${esc(s.name)}</span>`).join("");
    el.appendChild(lg);
  }
  const W = el.clientWidth || 600, H = height, m = { l: 46, r: series.length > 1 ? 70 : 16, t: 10, b: 28 };
  const svg = svgEl("svg", { width: W, height: H }, el);
  const all = series.flatMap((s) => s.values);
  let lo = yMin ?? Math.min(0, ...all), hi = yMax ?? Math.max(...all);
  const step = niceStep((hi - lo) / 4);
  lo = Math.floor(lo / step - 1e-9) * step; hi = Math.ceil(hi / step - 1e-9) * step;
  const x = (i) => m.l + (i / Math.max(1, xs.length - 1)) * (W - m.l - m.r);
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo || 1)) * (H - m.t - m.b);
  for (let v = lo; v <= hi + step / 2; v += step) {
    svgEl("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: css("--grid") }, svg);
    svgEl("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end" }, svg).textContent = fmt(v);
  }
  const xstep = Math.ceil(xs.length / 14);
  xs.forEach((xv, i) => { if (i % xstep === 0 || i === xs.length - 1) svgEl("text", { x: x(i), y: H - 10, "text-anchor": "middle" }, svg).textContent = xv; });
  svgEl("text", { x: W - m.r, y: H - 10, "text-anchor": "end" }, svg).textContent = "";
  if (lo < 0 && hi > 0) svgEl("line", { x1: m.l, x2: W - m.r, y1: y(0), y2: y(0), stroke: css("--text-secondary"), "stroke-dasharray": "3 3", "stroke-width": 1 }, svg);
  for (const s of series) {
    const d = s.values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    svgEl("path", { d, fill: "none", stroke: css(s.color), "stroke-width": 2, "stroke-linejoin": "round" }, svg);
  }
  if (series.length > 1) {  // direct end labels, pushed apart so they never collide
    const last = xs.length - 1;
    const labs = series.map((s) => ({ s, y: y(s.values[last]) + 4 })).sort((a, b) => a.y - b.y);
    for (let i = 1; i < labs.length; i++) labs[i].y = Math.max(labs[i].y, labs[i - 1].y + 13);
    for (const l of labs) svgEl("text", { x: x(last) + 6, y: l.y, style: `fill:${css("--text-primary")}` }, svg).textContent = l.s.name;
  }
  const cross = svgEl("line", { y1: m.t, y2: H - m.b, stroke: css("--text-secondary"), "stroke-width": 1, visibility: "hidden" }, svg);
  const dots = series.map((s) => svgEl("circle", { r: 4.5, fill: css(s.color), stroke: css("--surface-1"), "stroke-width": 2, visibility: "hidden" }, svg));
  const hit = svgEl("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent", style: onClick ? "cursor:pointer" : "" }, svg);
  const idx = (ev) => {
    const r = svg.getBoundingClientRect();
    return Math.max(0, Math.min(xs.length - 1, Math.round(((ev.clientX - r.left - m.l) / (W - m.l - m.r)) * (xs.length - 1))));
  };
  hit.addEventListener("mousemove", (ev) => {
    const i = idx(ev);
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    series.forEach((s, k) => { dots[k].setAttribute("cx", x(i)); dots[k].setAttribute("cy", y(s.values[i])); dots[k].setAttribute("visibility", "visible"); });
    Tip.show(`<div class="t">${esc(xLabel)} ${esc(xs[i])}</div>` + series.map((s) => `<div><span class="swatch" style="background:var(${s.color})"></span>${esc(s.name)}: <b>${fmt(s.values[i])}</b>${s.extra ? " " + esc(s.extra(i)) : ""}</div>`).join(""), ev);
  });
  hit.addEventListener("mouseleave", () => { Tip.hide(); cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); });
  if (onClick) hit.addEventListener("click", (ev) => onClick(idx(ev)));
}

// Heatmap: values[r][c]; sequential color scaled to [0, vmax].
function heatmap(el, rows, cols, values, { fmt = (v) => v.toFixed(3), vmax = null, cellH = 14, tip, onClick, colLabelEvery = 1 } = {}) {
  el.innerHTML = "";
  const flat = values.flat().filter((v) => v != null);
  const max = vmax ?? (flat.length ? Math.max(...flat) : 1);
  const W = el.clientWidth || 700, labelW = 44, top = 18;
  const cw = Math.max(4, (W - labelW - 8) / cols.length);
  const H = top + rows.length * cellH + 4;
  const svg = svgEl("svg", { width: labelW + cw * cols.length + 8, height: H }, el);
  cols.forEach((c, j) => {
    if (j % colLabelEvery === 0) svgEl("text", { x: labelW + j * cw + cw / 2, y: 12, "text-anchor": "middle" }, svg).textContent = c;
  });
  rows.forEach((r, i) => {
    if (cellH >= 10 || i % 4 === 0) svgEl("text", { x: labelW - 6, y: top + i * cellH + cellH - 3, "text-anchor": "end" }, svg).textContent = r;
    cols.forEach((c, j) => {
      const v = values[i][j];
      const rect = svgEl("rect", { x: labelW + j * cw + 1, y: top + i * cellH + 1, width: Math.max(1, cw - 2), height: cellH - 2, rx: 2,
        fill: v == null ? "transparent" : seqColor(v / (max || 1)) }, svg);
      if (v == null) return;
      rect.addEventListener("mousemove", (ev) => Tip.show(tip ? tip(i, j, v) : `<div class="t">${esc(r)} · ${esc(c)}</div>${fmt(v)}`, ev));
      rect.addEventListener("mouseleave", () => Tip.hide());
      if (onClick) { rect.style.cursor = "pointer"; rect.addEventListener("click", () => onClick(i, j, v)); }
    });
  });
  const lg = document.createElement("div");
  lg.className = "legend";
  lg.innerHTML = `<span>0</span><span style="display:inline-block;width:140px;height:8px;border-radius:4px;background:linear-gradient(90deg,${seqColor(0)},${seqColor(0.5)},${seqColor(1)})"></span><span>${fmt(max)}</span>`;
  el.appendChild(lg);
}
