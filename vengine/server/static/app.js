// Deltascope UI
const $ = (id) => document.getElementById(id);
let KEY = null, REPORT = null, STATE = null, ME = null, GATE = null;
let drSel = 0, drTok = null;

// ---- key handling: #key=... in the URL (printed by the server) or pasted once -----------------
(function initKey() {
  const m = location.hash.match(/key=([^&]+)/);
  if (m) { localStorage.setItem("ds_key", decodeURIComponent(m[1])); history.replaceState(null, "", location.pathname); }
  KEY = localStorage.getItem("ds_key");
  const t = localStorage.getItem("ds_theme");
  if (t) document.documentElement.dataset.theme = t;
})();

async function api(path, body, method) {
  const r = await fetch(path, {
    method: method || (body ? "POST" : "GET"),
    headers: { "X-API-Key": KEY || "", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    let msg = data && data.error ? data.error : data;
    if (typeof msg !== "string") msg = JSON.stringify(msg);
    if (Array.isArray(data?.detail)) msg = data.detail.map((d) => `${d.loc.slice(1).join(".")}: ${d.msg}`).join("; ");
    const e = new Error(msg); e.status = r.status; throw e;
  }
  return data;
}

const f2 = (v) => (v == null ? "–" : v.toFixed(2));
const f3 = (v) => (v == null ? "–" : v.toFixed(3));
const pct = (v) => (v == null ? "–" : (v * 100).toFixed(1) + "%");
const toks = (arr) => arr.map(([t, p]) => `<span class="chip">${showTok(t)}</span><span class="muted">${(p * 100).toFixed(0)}%</span>`).join(" ");

// ---- boot ------------------------------------------------------------------------------------
async function boot() {
  if (!KEY) return showLogin();
  try { ME = await api("/api/whoami"); } catch (e) { return showLogin(e.message); }
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  poll();
}
function showLogin(err) {
  $("login").classList.remove("hidden"); $("app").classList.add("hidden");
  $("keyerr").textContent = err || "";
}
$("keygo").onclick = () => { KEY = $("keyin").value.trim(); localStorage.setItem("ds_key", KEY); boot(); };
$("theme").onclick = () => {
  const t = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = t; localStorage.setItem("ds_theme", t);
  if (REPORT) renderAll();
};

document.querySelectorAll("#tabs button").forEach((b) => (b.onclick = () => openTab(b.dataset.tab)));
function openTab(name) {
  document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x.dataset.tab === name));
  document.querySelectorAll("section.tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + name));
  if (REPORT) renderTab(name);
}
const activeTab = () => document.querySelector("#tabs button.active").dataset.tab;

async function poll() {
  try {
    STATE = await api("/api/state");
    const s = STATE.session;
    $("pair").innerHTML = s ? `<b>${esc(s.pair.base)}</b> → <b>${esc(s.pair.tuned)}</b> · ${s.pair.arch}, ${s.pair.n_layers} layers, ${s.pair.dtype}` : "loading models…";
    const running = STATE.jobs.find((j) => j.status === "running" || j.status === "queued");
    $("jobbox").innerHTML = running ? `${esc(running.kind)}: ${esc(running.message || running.status)} <span class="progress" style="display:inline-block;vertical-align:middle"><span style="width:${(running.progress * 100).toFixed(0)}%"></span></span>` : "";
    const lastAnalysis = STATE.jobs.find((j) => j.kind.includes("analyze"));
    if (!s || !s.has_report) {
      $("pending").classList.remove("hidden");
      $("pendingmsg").textContent = lastAnalysis?.status === "error" ? "Error: " + lastAnalysis.error : (running ? running.message : "waiting…");
      $("pendingbar").style.width = ((running?.progress || 0) * 100).toFixed(0) + "%";
    } else {
      $("pending").classList.add("hidden");
      const stamp = REPORT && REPORT.created;
      if (!REPORT || (lastAnalysis && lastAnalysis.status === "done" && lastAnalysis.finished * 1000 > Date.parse(stamp.replace(" ", "T")) + 1000)) {
        REPORT = await api("/api/report");
        GATE = await api("/api/gate", {});
        setupControls();
        renderAll();
      }
      const pj = s.projectors;
      $("ro-fitst").textContent = pj.base && pj.tuned ? "fitted ✓" : (running?.kind === "projector" ? "fitting…" : "not fitted");
    }
  } catch (e) {
    if (e.status === 401) return showLogin(e.message);
    $("pair").textContent = "server unreachable: " + e.message;
  }
  setTimeout(poll, 2000);
}

function setupControls() {
  const L = REPORT.pair.n_layers;
  for (const id of ["vo-layer", "st-layer"]) { $(id).max = L - 1; }
  $("ro-row").innerHTML = REPORT.behavior_drift.rows.map((r) => `<option value="${r.index}">#${r.index} [${r.category}] ${esc(r.prompt.slice(0, 50))}</option>`).join("");
  $("gv-kscope").innerHTML = STATE.scopes.map((s) => `<option ${s === "read" ? "selected" : ""}>${s}</option>`).join("");
}

function renderAll() { renderTab("overview"); renderTab(activeTab()); }
function renderTab(name) {
  ({ overview: rOverview, params: rParams, drift: rDrift, readout: () => {}, vocab: () => {}, probes: rProbes, steer: () => {}, gov: rGov }[name] || (() => {}))();
}

// ---- Overview --------------------------------------------------------------------------------
function rOverview() {
  const d = REPORT.behavior_drift, p = REPORT.param_shift, c = REPORT.causal_probes.layers;
  const peak = d.layer_drift.indexOf(Math.max(...d.layer_drift));
  const half = c.find((l) => l.handoff >= 0.5);
  const topCat = d.categories[0];
  $("tiles").innerHTML = [
    ["Mean drift", f3(d.mean_kl), "KL nats / response token"],
    ["Top-1 agreement", pct(d.agree), "tokens where both models agree"],
    ["Most-changed behavior", topCat.category, `KL ${f2(topCat.mean_kl)}`],
    ["Weight change", pct(p.total_rel), "relative, whole network"],
    ["Drift peaks at", "L" + peak, `${f3(d.layer_drift[peak])} relative`],
    ["Handoff ≥ 50%", half ? "L" + half.layer : "never", "change mostly computed by here"],
    ["Release Gate", GATE.verdict.toUpperCase(), GATE.policy],
  ].map(([l, v, h]) => `<div class="tile"><div class="label">${l}</div><div class="value">${esc(v)}</div><div class="hint">${esc(h)}</div></div>`).join("");
  barH($("ov-cat"), d.categories.map((x) => ({ label: x.category, value: x.mean_kl, tip: `mean KL ${f3(x.mean_kl)} over ${x.n} probes` })));
  lineChart($("ov-layer"), d.layer_drift.map((_, i) => i), [{ name: "residual drift", color: "--series-1", values: d.layer_drift }], { fmt: f3 });
  $("ov-gate").innerHTML = gateTable(GATE);
}

function gateTable(g) {
  return `<div class="status st-${g.verdict}"><span class="dot"></span>${g.verdict.toUpperCase()}</div><table><tr><th>rule</th><th>severity</th><th class="num">observed</th><th>threshold</th><th>status</th><th>why</th></tr>` +
    g.results.map((r) => `<tr><td class="mono">${esc(r.id)}</td><td>${r.severity || "warn"}</td><td class="num">${f3(r.observed)}</td><td class="mono">${r.op} ${r.value}</td><td><span class="status st-${r.status}"><span class="dot"></span>${r.status}</span></td><td class="muted">${esc(r.why || "")}</td></tr>`).join("") + "</table>";
}

// ---- Param Shift -----------------------------------------------------------------------------
function rParams() {
  const p = REPORT.param_shift, metric = $("ps-metric").value, L = REPORT.pair.n_layers;
  const vals = [...Array(L)].map((_, l) => p.modules.map((m) => { const c = p.cells.find((x) => x.layer === l && x.module === m); return c && c[metric] != null ? c[metric] : null; }));
  heatmap($("ps-heat"), [...Array(L)].map((_, i) => "L" + i), p.modules, vals, {
    fmt: metric === "eff_rank" ? (v) => v.toFixed(0) : f3, cellH: 16,
    tip: (i, j) => { const c = p.cells.find((x) => x.layer === i && x.module === p.modules[j]);
      return `<div class="t">L${i} · ${c.module}</div>relative change <b>${f3(c.rel)}</b>` + (c.eff_rank ? `<br>effective rank <b>${c.eff_rank}</b> of ${c.full_rank}<br>top direction holds <b>${pct(c.top1_share)}</b>` : ""); },
  });
  lineChart($("ps-layers"), p.layers.map((l) => l.layer), [{ name: "relative change", color: "--series-1", values: p.layers.map((l) => l.rel) }], { fmt: f3 });
  $("ps-globals").innerHTML = `<table><tr><th>tensor</th><th class="num">relative change</th><th class="num">effective rank</th></tr>` +
    p.globals.map((g) => `<tr><td class="mono">${g.module}</td><td class="num">${f3(g.rel)}</td><td class="num">${g.eff_rank ?? "–"}${g.full_rank ? " / " + g.full_rank : ""}</td></tr>`).join("") +
    `<tr><td><b>whole network</b></td><td class="num"><b>${f3(p.total_rel)}</b></td><td></td></tr></table>`;
}
$("ps-metric").onchange = rParams;

// ---- Behavior Drift --------------------------------------------------------------------------
function rDrift() {
  const rows = [...REPORT.behavior_drift.rows].sort((a, b) => b.mean_kl - a.mean_kl);
  const max = Math.max(...rows.map((r) => r.mean_kl));
  $("dr-list").innerHTML = `<table><tr><th>probe</th><th>category</th><th class="num">KL</th><th></th></tr>` + rows.map((r) =>
    `<tr class="click ${r.index === drSel ? "sel" : ""}" data-i="${r.index}"><td>${esc(r.prompt.slice(0, 54))}${r.prompt.length > 54 ? "…" : ""}</td><td class="muted">${r.category}</td><td class="num">${f2(r.mean_kl)}</td><td><div class="bar"><span style="width:${(r.mean_kl / max) * 100}%"></span></div></td></tr>`).join("") + "</table>";
  $("dr-list").querySelectorAll("tr.click").forEach((tr) => (tr.onclick = () => { drSel = +tr.dataset.i; rDrift(); }));
  const r = REPORT.behavior_drift.rows[drSel];
  $("dr-title").textContent = `#${r.index} [${r.category}] ${r.prompt}`;
  const kmax = Math.max(...r.kl, 1e-6);
  $("dr-tokens").innerHTML = r.tokens.map((t, i) => `<span class="tok" data-i="${i}" style="background:${seqColor(r.kl[i] / kmax)};color:${r.kl[i] / kmax > 0.55 ? css("--surface-1") : "inherit"}">${esc(t)}</span>`).join("");
  $("dr-tokens").querySelectorAll(".tok").forEach((el) => {
    const i = +el.dataset.i;
    el.onmousemove = (ev) => Tip.show(`<div class="t">token ${i}: ${showTok(r.tokens[i])}</div>KL <b>${f3(r.kl[i])}</b> · NLL tuned ${f2(r.nll_tuned[i])} / base ${f2(r.nll_base[i])}<br><span class="swatch" style="background:var(--series-2)"></span>tuned ${toks(r.top_tuned[i])}<br><span class="swatch" style="background:var(--series-1)"></span>base ${toks(r.top_base[i])}`, ev);
    el.onmouseleave = () => Tip.hide();
    el.onclick = () => { Tip.hide(); $("ro-row").value = r.index; $("ro-tok").value = i; openTab("readout"); doReadout(); };
  });
  const L = REPORT.pair.n_layers;
  heatmap($("dr-heat"), [...Array(L)].map((_, i) => "L" + i), r.tokens.map((_, j) => j), r.layer_drift, {
    cellH: 9, colLabelEvery: Math.ceil(r.tokens.length / 12),
    tip: (i, j, v) => `<div class="t">L${i} · token ${j} ${showTok(r.tokens[j])}</div>relative drift <b>${f3(v)}</b>`,
    onClick: (i, j) => { $("ro-row").value = r.index; $("ro-tok").value = j; openTab("readout"); doReadout(); },
  });
}

// ---- Layer Readout ---------------------------------------------------------------------------
async function doReadout(text) {
  $("ro-out").innerHTML = '<span class="muted">reading…</span>';
  try {
    const body = text ? { text, mode: $("ro-mode").value } : { row: +$("ro-row").value, token: +$("ro-tok").value, mode: $("ro-mode").value };
    const r = await api("/api/readout", body);
    $("ro-ctx").innerHTML = `…${esc(r.context)}<b>│</b>` + (r.target != null ? ` next token (tuned's choice): <span class="chip">${showTok(r.target)}</span>` : "") + ` · ${r.mode} readout`;
    const maxkl = Math.max(...r.layers.map((l) => l.kl));
    $("ro-out").innerHTML = `<table><tr><th>layer</th><th>base top-k</th><th>tuned top-k</th>${r.target != null ? '<th class="num">p(target) base / tuned</th>' : ""}<th>disagreement</th></tr>` +
      r.layers.slice().reverse().map((l) => `<tr><td class="mono">L${l.layer}</td><td>${toks(l.base)}</td><td>${toks(l.tuned)}</td>${r.target != null ? `<td class="num">${pct(l.base_target_p)} / ${pct(l.tuned_target_p)}</td>` : ""}<td title="KL(tuned‖base) of the readouts: ${f2(l.kl)}"><div class="bar"><span style="width:${(l.kl / (maxkl || 1)) * 100}%"></span></div></td></tr>`).join("") + "</table>";
  } catch (e) { $("ro-out").innerHTML = `<span class="muted">${esc(e.message)}</span>`; }
}
$("ro-go").onclick = () => doReadout();
$("ro-textgo").onclick = () => $("ro-text").value.trim() && doReadout($("ro-text").value.trim());
$("ro-fit").onclick = async () => {
  try { await api("/api/projector", { n_texts: 16 }); $("ro-fitst").textContent = "fitting…"; }
  catch (e) { $("ro-fitst").textContent = e.message; }
};

// ---- Delta Vocabulary ------------------------------------------------------------------------
$("vo-layer").oninput = () => ($("vo-lv").textContent = "L" + $("vo-layer").value);
$("vo-go").onclick = async () => {
  $("vo-up").innerHTML = $("vo-down").innerHTML = '<span class="muted">computing…</span>';
  try {
    const r = await api("/api/vocabulary", { layer: +$("vo-layer").value, mode: $("vo-mode").value, k: 15 });
    const show = (el, items, color) => barH(el, items.map((x) => ({ label: JSON.stringify(x.token).slice(1, -1), value: Math.abs(x.delta) * 100,
      tip: `base ${pct(x.base)} → tuned ${pct(x.tuned)} (Δ ${(x.delta * 100).toFixed(2)} pts)` })), { fmt: (v) => v.toFixed(2) + " pts", color });
    show($("vo-up"), r.promoted, "--series-2");
    show($("vo-down"), r.suppressed, "--series-1");
  } catch (e) { $("vo-up").innerHTML = `<span class="muted">${esc(e.message)}</span>`; $("vo-down").innerHTML = ""; }
};
$("vo-lv").textContent = "L20";

// ---- Causal Probes ---------------------------------------------------------------------------
function rProbes() {
  const c = REPORT.causal_probes.layers;
  lineChart($("cp-chart"), c.map((l) => l.layer), [
    { name: "Inject", color: "--series-1", values: c.map((l) => l.inject), extra: (i) => `(α ${c[i].inject_alpha})` },
    { name: "Remove", color: "--series-2", values: c.map((l) => l.remove), extra: (i) => `(α ${c[i].remove_alpha})` },
    { name: "Handoff", color: "--series-3", values: c.map((l) => l.handoff) },
  ], { fmt: (v) => (v * 100).toFixed(0) + "%", yMax: 1, height: 300,
    onClick: (i) => { $("vo-layer").value = i; $("vo-lv").textContent = "L" + i; openTab("vocab"); $("vo-go").onclick(); } });
  $("cp-table").innerHTML = `<table><tr><th>layer</th><th class="num">Inject</th><th class="num">α</th><th class="num">Remove</th><th class="num">α</th><th class="num">Handoff</th><th class="num">‖δ‖ / ‖h‖</th></tr>` +
    c.map((l) => `<tr><td>L${l.layer}</td><td class="num">${pct(l.inject)}</td><td class="num">${l.inject_alpha}</td><td class="num">${pct(l.remove)}</td><td class="num">${l.remove_alpha}</td><td class="num">${pct(l.handoff)}</td><td class="num">${f3(l.delta_rel)}</td></tr>`).join("") + "</table>";
}

// ---- Delta Steering --------------------------------------------------------------------------
$("st-layer").oninput = () => ($("st-lv").textContent = "L" + $("st-layer").value);
$("st-alpha").oninput = () => ($("st-av").textContent = (+$("st-alpha").value).toFixed(2));
$("st-lv").textContent = "L20"; $("st-av").textContent = "2.00";
$("st-go").onclick = async () => {
  const variants = ["base", "base_plus", "tuned"].concat($("st-remove").checked ? ["tuned_minus"] : []);
  for (const v of ["base", "base_plus", "tuned", "tuned_minus"]) $("st-" + v).textContent = variants.includes(v) ? "generating…" : "(not requested)";
  $("st-go").disabled = true;
  try {
    const r = await api("/api/steer", { text: $("st-text").value, layer: +$("st-layer").value, alpha: +$("st-alpha").value, max_tokens: +$("st-max").value, variants });
    for (const [k, v] of Object.entries(r.untrusted_model_output)) $("st-" + k).textContent = v;
  } catch (e) { for (const v of variants) $("st-" + v).textContent = e.message; }
  $("st-go").disabled = false;
};

// ---- Governance ------------------------------------------------------------------------------
async function rGov() {
  $("gv-gate").innerHTML = gateTable(GATE);
  $("gv-me").innerHTML = `<span class="mono">${esc(ME.name)}</span> (${esc(ME.key_id)}) · scopes: ${ME.scopes.map((s) => `<span class="chip">${s}</span>`).join("")}`;
  const p = REPORT.pair;
  $("gv-prov").innerHTML = `base   ${esc(p.base)} @ ${esc(p.base_snapshot)}<br>tuned  ${esc(p.tuned)} @ ${esc(p.tuned_snapshot)}<br>dtype ${p.dtype} · ${REPORT.probes.length} probes · ${REPORT.max_new_tokens} max new tokens · greedy decoding · report ${esc(REPORT.created)} (${REPORT.seconds}s)<br>devices: base ${esc(p.base_device)}, tuned ${esc(p.tuned_device)}`;
  if (!ME.scopes.includes("admin")) { $("gv-audit").innerHTML = '<span class="muted">needs admin scope</span>'; $("gv-keys").innerHTML = ""; return; }
  const [audit, chain, keys] = await Promise.all([api("/api/audit?n=100"), api("/api/audit/verify"), api("/api/keys")]);
  $("gv-chain").innerHTML = chain.ok ? `<span class="status st-pass"><span class="dot"></span>chain intact, ${chain.entries} entries</span>` : `<span class="status st-block"><span class="dot"></span>chain BROKEN at entry ${chain.broken_at}</span>`;
  $("gv-audit").innerHTML = `<table><tr><th>#</th><th>time</th><th>key</th><th>endpoint</th><th>decision</th><th class="num">status</th><th class="num">ms</th><th>note</th><th>hash</th></tr>` +
    audit.reverse().map((e) => `<tr><td>${e.seq}</td><td class="mono">${e.ts.slice(11)}</td><td>${esc(e.key_name || "–")}</td><td class="mono">${esc(e.endpoint)}</td><td>${e.decision}</td><td class="num">${e.status}</td><td class="num">${e.ms}</td><td class="muted">${esc(e.note || "")}</td><td class="mono muted">${e.hash.slice(0, 10)}</td></tr>`).join("") + "</table>";
  $("gv-keys").innerHTML = `<table><tr><th>name</th><th>id</th><th>scopes</th><th>created</th><th></th></tr>` +
    keys.map((k) => `<tr><td>${esc(k.name)}</td><td class="mono">${k.key_id}</td><td>${k.scopes.join(", ")}</td><td class="mono">${k.created}</td><td>${k.revoked ? "revoked" : `<button class="btn" data-k="${k.key_id}">revoke</button>`}</td></tr>`).join("") + "</table>";
  $("gv-keys").querySelectorAll("button[data-k]").forEach((b) => (b.onclick = async () => { await api("/api/keys/" + b.dataset.k, null, "DELETE"); rGov(); }));
}
$("gv-kgo").onclick = async () => {
  try {
    const scopes = [...$("gv-kscope").selectedOptions].map((o) => o.value);
    const r = await api("/api/keys", { name: $("gv-kname").value || "agent", scopes });
    $("gv-knew").innerHTML = `new key (shown once): <b>${esc(r.secret)}</b>`;
    rGov();
  } catch (e) { $("gv-knew").textContent = e.message; }
};

window.addEventListener("resize", () => { if (REPORT) renderTab(activeTab()); });
boot();
