// Coworker Studio
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const S = { key: null, me: null, workers: [], tools: [], blueprints: [], page: "today", arg: null, sel: {}, last: "" };

(function init() {
  const m = location.hash.match(/key=([^&]+)/);
  if (m) { localStorage.setItem("ds_key", decodeURIComponent(m[1])); history.replaceState(null, "", location.pathname + "#today"); }
  S.key = localStorage.getItem("ds_key");
  const t = localStorage.getItem("ds_theme");
  if (t) document.documentElement.dataset.theme = t;
})();

async function api(path, body, method) {
  const r = await fetch(path, { method: method || (body !== undefined ? "POST" : "GET"),
    headers: { "X-API-Key": S.key || "", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
    body: body !== undefined ? JSON.stringify(body) : undefined });
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    let msg = data?.violations ? data.violations.map((v) => `${v.field}: ${v.msg}`).join("; ") : (data?.error ?? data?.detail ?? data);
    if (typeof msg !== "string") msg = JSON.stringify(msg);
    const e = new Error(msg); e.status = r.status; throw e;
  }
  return data;
}

// ---- small helpers -----------------------------------------------------------------------------
const ago = (t) => { if (!t) return "never"; const s = Date.now() / 1000 - t; return s < 45 ? "just now" : s < 3600 ? `${Math.round(s / 60)}m ago` : s < 86400 ? `${Math.round(s / 3600)}h ago` : `${Math.round(s / 86400)}d ago`; };
const pct = (v) => (v == null ? "–" : Math.round(v * 100) + "%");
const short = (s, n = 90) => { s = String(s ?? ""); return esc(s.length > n ? s.slice(0, n) + "…" : s); };
const can = (scope) => S.me && (S.me.scopes.includes("admin") || S.me.scopes.includes(scope));
const COLORS = ["#338ced", "#e76624", "#00a888", "#9b59d0", "#d4a017", "#e0457b"];
const color = (s) => COLORS[[...String(s)].reduce((a, c) => a + c.charCodeAt(0), 0) % COLORS.length];
const initials = (n) => String(n || "?").split(/\s+/).map((x) => x[0]).join("").slice(0, 2).toUpperCase();
const avatar = (name, cls = "") => `<span class="av ${cls}" style="background:${color(name)}">${esc(initials(name))}</span>`;
const wname = (id) => (S.workers.find((w) => w.id === id) || {}).name || id;
function pill(status) {
  const map = { active: "p-good", completed: "p-good", done: "p-good", approved: "p-good", answered: "p-good", connected: "p-good",
    running: "p-info p-run", in_progress: "p-info", review: "p-info", waiting_approval: "p-warn p-run", paused: "p-warn", stopped: "p-warn",
    blocked: "p-bad", failed: "p-bad", rejected: "p-bad", error: "p-bad", retired: "p-bad", cancelled: "p-warn", expired: "p-warn",
    important: "p-bad", suspicious: "p-bad", fyi: "p-info", urgent: "p-bad", high: "p-warn" };
  const label = { waiting_approval: "needs you", in_progress: "in progress" }[status] || String(status).replace(/_/g, " ");
  return `<span class="pill ${map[status] || ""}"><span class="d"></span>${esc(label)}</span>`;
}
function toast(msg) { const t = $("toast"); t.textContent = msg; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), 3200); }
function on(sel, ev, fn, root = document) { root.querySelectorAll(sel).forEach((el) => el.addEventListener(ev, (e) => fn(el, e))); }
async function act(fn, okMsg) { try { const r = await fn(); if (okMsg) toast(okMsg); await refresh(true); return r; } catch (e) { toast(e.message); } }

// ---- humanized actions ---------------------------------------------------------------------------
const ICON = { board: "☰", mail: "✉", ws_read: "◧", ws_write: "✎", ws_run: "▶", ws_commit: "⎇", ask: "?", knowledge: "⌕", memory: "◆", mcp: "⚙", other: "•" };
function human(name, a = {}) {
  a = a || {};
  const q = (s) => `“${esc(String(s ?? "").slice(0, 80))}”`;
  switch (name) {
    case "kg_search": return ["◎", `Searched team knowledge for ${q(a.query)}`];
    case "kg_remember": return ["◎", `Recorded a fact: ${q(a.sentence || [a.subject, a.relation, a.object].join(" "))}`];
    case "board_list": return [ICON.board, "Checked the board"];
    case "board_get": return [ICON.board, `Read task <b>${esc(a.task_id)}</b>`];
    case "board_update": return [ICON.board, [a.status && `Moved <b>${esc(a.task_id)}</b> → ${esc(a.status.replace("_", " "))}`, a.comment && `Commented on <b>${esc(a.task_id)}</b>`].filter(Boolean).join(" · ") || "Updated a task"];
    case "board_create": return [ICON.board, `Created task ${q(a.title)}`];
    case "mail_list": return [ICON.mail, "Checked the inbox"];
    case "mail_read": return [ICON.mail, "Read an email"];
    case "mail_label": return [ICON.mail, `Labelled an email <b>${esc(a.label)}</b>`];
    case "ws_list": return [ICON.ws_read, `Listed files in ${esc(a.project)}`];
    case "ws_read": return [ICON.ws_read, `Read <span class="kbd">${esc(a.path)}</span>`];
    case "ws_write": return [ICON.ws_write, `Wrote <span class="kbd">${esc(a.path)}</span>`];
    case "ws_run": return [ICON.ws_run, `Ran <span class="kbd">${esc(a.command)}</span>`];
    case "ws_diff": return [ICON.ws_read, "Reviewed the diff"];
    case "ws_commit": return [ICON.ws_commit, `Committed ${q(a.message)}`];
    case "ask_human": return [ICON.ask, "Asked you a question"];
    case "knowledge_search": return [ICON.knowledge, `Searched knowledge for ${q(a.query)}`];
    case "memory_write": return [ICON.memory, "Saved a note to memory"];
    case "memory_search": return [ICON.memory, `Searched memory for ${q(a.query)}`];
    case "email_send": return [ICON.mail, `Send email to <b>${esc(a.to)}</b>`];
    case "s2p_invoice_list": return ["⊜", `Listed invoices${a.status ? " (" + esc(a.status) + ")" : ""}`];
    case "s2p_invoice_read": return ["⊜", `Read invoice <b>${esc(a.invoice_id)}</b>`];
    case "s2p_invoice_check": return ["⊜", `Ran the checks on <b>${esc(a.invoice_id)}</b>`];
    case "s2p_invoice_decide": return ["⊜", `Marked <b>${esc(a.invoice_id)}</b> ${esc(String(a.action || "").replace(/_/g, " "))}`];
    case "s2p_approval_route": return ["✓", `Checked who signs <b>${esc(a.invoice_id)}</b>`];
    case "s2p_invoice_approve": return ["✓", `Approve invoice <b>${esc(a.invoice_id)}</b>`];
    case "s2p_supplier_find": return ["▣", `Searched suppliers for ${q(a.query)}`];
    case "s2p_supplier_read": return ["▣", `Read supplier <b>${esc(a.supplier_id)}</b>`];
    case "s2p_change_decide": return ["▣", `${esc({ apply: "Apply", reject: "Reject", needs_callback: "Send for call-back:" }[a.action] || a.action)} change <b>${esc(a.request_id)}</b>`];
    case "s2p_supplier_merge": return ["▣", `Merge supplier <b>${esc(a.merge_id)}</b> into <b>${esc(a.keep_id)}</b>`];
    case "s2p_onboard_decide": return ["▣", `${a.action === "create" ? "Create" : "Decline (exists)"} supplier from <b>${esc(a.request_id)}</b>`];
    case "spend_lines": return ["◫", `Read the spend lines${a.import_id ? ` of <b>${esc(a.import_id)}</b>` : ""}`];
    case "unspsc_browse": return ["◫", `Walked the category tree: ${(a.codes || []).length ? (a.codes || []).map((c) => `<b>${esc(c)}</b>`).join(", ") : "<b>segments</b>"}`];
    case "unspsc_search": return ["◫", `Searched categories for ${q(a.text)}`];
    case "spend_classify": return ["◫", `Filed <b>${(a.items || []).length}</b> spend line${(a.items || []).length === 1 ? "" : "s"} under a category`];
    default:
      if (String(name).includes("__")) { const [srv, t] = name.split("__"); return [ICON.mcp, `<b>${esc(srv)}</b> · ${esc(t.replace(/_/g, " "))} <span class="muted small">${esc(JSON.stringify(a).slice(0, 120))}</span>`]; }
      return [ICON.other, esc(name)];
  }
}
function runSummary(out) {
  const m = String(out || "").match(/exit=(\S+)/); if (!m) return "";
  const t = String(out).match(/(\d+ (passed|failed)[^\n]*)/);
  return ` <span class="pill ${m[1] === "0" ? "p-good" : "p-bad"}">exit ${esc(m[1])}${t ? " · " + esc(t[1].replace(/=+/g, "").trim()) : ""}</span>`;
}

// ---- boot / routing -------------------------------------------------------------------------------
async function boot() {
  if (!S.key) return showLogin();
  try { S.me = await api("/api/whoami"); } catch (e) { return showLogin(e.status === 401 ? "That key was not accepted." : e.message); }
  $("login").classList.add("hidden"); $("shell").classList.remove("hidden");
  $("who").innerHTML = `<span class="av sm" style="background:var(--surface-2);color:var(--text-primary)">${esc((S.me.name || "?")[0].toUpperCase())}</span><div style="min-width:0"><div class="me-n">${esc(S.me.name)}</div><div class="me-r">${esc((S.me.scopes || []).includes("admin") ? "Admin" : "Member")}</div></div>`;
  [S.blueprints, S.tools] = await Promise.all([api("/api/wf/blueprints"), api("/api/wf/tools")]);
  await loadWorkers();
  window.addEventListener("hashchange", route);
  route();
  setInterval(() => refresh(false), 3000);
}
function showLogin(err) { $("login").classList.remove("hidden"); $("shell").classList.add("hidden"); $("keyerr").textContent = err || ""; }
$("keygo").onclick = () => { S.key = $("keyin").value.trim(); localStorage.setItem("ds_key", S.key); boot(); };
$("keyin").onkeydown = (e) => { if (e.key === "Enter") $("keygo").click(); };
$("logout").onclick = () => { localStorage.removeItem("ds_key"); location.reload(); };
$("theme").onclick = () => { const t = document.documentElement.dataset.theme === "light" ? "dark" : "light"; document.documentElement.dataset.theme = t; localStorage.setItem("ds_theme", t); };
on("#snav a[data-page]", "click", (a) => (location.hash = a.dataset.page));
async function loadWorkers() { S.workers = await api("/api/wf/workers"); }

const PAGES = { today: pToday, s2p: pS2P, board: pBoard, inbox: pInbox, runs: pRuns, code: pCode, scenarios: pScenarios, team: pTeam, workflows: pWorkflows, studio: pStudio, knowledge: pKnowledge, learning: pLearning, workers: pWorkers, integrations: pIntegrations, models: pModels, governance: pGovernance };
const LIVE = new Set(["today", "s2p", "board", "inbox", "runs", "scenarios", "workflows", "knowledge", "learning"]);
function route() {
  const [page, ...rest] = location.hash.replace("#", "").split("/");
  const next = PAGES[page] ? page : "today";
  const arg = rest.join("/") || null;
  if (next === "board" && S.page === "board" && arg && !$("drawer").classList.contains("hidden")) return; // drawer hash updates
  if (S.fb && S.fb.dirty && S.page === "workflows" && !(next === "workflows" && String(arg || "").startsWith(S.fb.key)) && !confirm("Leave the builder without saving?")) { location.hash = "workflows/" + S.fb.key; return; }
  if (S.st && S.st.dirty && S.page === "studio" && !(next === "studio" && arg === "build") && !confirm("Leave the Studio without creating this co-worker?")) { location.hash = "studio/build"; return; }
  if (next !== "studio" || arg !== "build") S.st = next === "studio" && arg === "build" ? S.st : null;
  if (next !== "workflows" || !String(arg || "").match(/^(edit|new)/)) { S.fb = null; window.onbeforeunload = null; }
  S.page = next; S.arg = arg; S.last = ""; if ($("tip")) $("tip").style.display = "none";
  const navPage = { s2p: "integrations" }[S.page] || S.page;
  document.querySelectorAll(".side a[data-page]").forEach((a) => a.classList.toggle("active", a.dataset.page === navPage));
  refresh(true);
}
let busy = false;
async function refresh(force) {
  if (busy && !force) return; busy = true;
  try {
    badges();
    if (!force && !LIVE.has(S.page)) return;
    const typing = document.activeElement && document.activeElement.closest("#page") && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
    if (!force && (typing || document.querySelector("#page .sp-hits:not(:empty)"))) return;
    const html = await PAGES[S.page](S.arg);
    if (html == null) return;
    if (!force && html === S.last) { if (!$("drawer").classList.contains("hidden") && S.drawer) S.drawer(); return; }
    S.last = html;
    const keep = {}; document.querySelectorAll("#page input[id], #page textarea[id]").forEach((el) => { if (el.value && el.type !== "checkbox" && el.type !== "number") keep[el.id] = el.value; });
    const openDetails = [...document.querySelectorAll("#page details[open][data-k]")].map((d) => d.dataset.k);
    $("page").innerHTML = html;
    for (const [k, v] of Object.entries(keep)) { const el = $(k); if (el && !el.value) el.value = v; }
    openDetails.forEach((k) => { const d = document.querySelector(`#page details[data-k="${CSS.escape(k)}"]`); if (d) d.open = true; });
    (WIRE[S.page] || (() => {}))();
    wireNeeds($("page"));
    if (!$("drawer").classList.contains("hidden") && S.drawer) S.drawer();
  } catch (e) { if (force) $("page").innerHTML = `<div class="panel"><div class="err">${esc(e.message)}</div></div>`; }
  finally { busy = false; }
}
async function badges() {
  try {
    const p = await api("/api/wf/approvals?status=pending");
    const ib = await api("/api/wf/intel/badges");
    $("navPending").textContent = p.length + (ib.decisions || 0) || "";
    $("navKg").textContent = ib.kg_review || ""; $("navLrn").textContent = ib.mistakes_open || "";
  } catch (e) { /* transient */ }
}
const WIRE = {};

// ---- needs-you (approvals + questions), shared --------------------------------------------------
function needBody(a) {
  const q = String(a.question || ""), cut = q.indexOf("\n");
  const head = cut > 0 && cut < 240 ? q.slice(0, cut) : q.length <= 240 ? q : q.slice(0, 200).replace(/\s\S*$/, "") + "…";
  const rest = q.length > head.length ? q : "";
  return `<div class="nq">${md(head)}</div>${rest ? `<details class="more" data-k="nq_${a.id}"><summary>${a.tool === "checkpoint" ? "Read what the co-workers did so far" : "Read the full question"}</summary><div class="md-box">${md(rest)}</div></details>` : ""}`;
}
const refLink = (r) => (/^(SCN-)?INV-|^chg_|^onb_/.test(r) ? `#s2p/${r}` : `#board/${r}`);
function needHtml(a) {
  const task = a.task_ref ? `<a class="kbd" href="${refLink(a.task_ref)}">${esc(a.task_ref)}</a> · ` : "";
  if (a.kind === "question") {
    return `<div class="need q" data-need="${a.id}"><div class="row tight">${avatar(a.worker_name, "sm")}<span class="t">${esc(a.worker_name)} ${a.tool === "checkpoint" ? "needs your go-ahead" : "asks"}</span><span class="spacer"></span><span class="muted small">${ago(a.created)}</span></div>
      <div class="ctx">${task}<a href="${a.link || "#runs/" + a.parent}">${a.link ? "open workflow" : "open run"}</a></div>
      ${needBody(a)}
      ${a.options?.length && can("approve") ? `<div class="opts">${a.options.map((o) => `<button class="btn sm" data-ans="${esc(o)}">${esc(o)}</button>`).join("")}</div>` : ""}
      ${can("approve") ? `<div class="row tight"><input id="ans_${a.id}" placeholder="Type an answer…" style="flex:1"><button class="btn primary sm" data-send>Send</button></div>` : ""}</div>`;
  }
  const [, text] = human(a.tool, a.arguments);
  const args = a.tool === "ws_write" ? `${esc(a.arguments.path)}\n\n${esc(String(a.arguments.content || "").slice(0, 1500))}` : esc(JSON.stringify(a.arguments, null, 1));
  return `<div class="need" data-need="${a.id}"><div class="row tight">${avatar(a.worker_name, "sm")}<span class="t">${esc(a.worker_name)} wants to: ${a.summary ? esc(a.summary) : text}</span><span class="spacer"></span><span class="muted small">${ago(a.created)}</span></div>
    <div class="ctx">${task}${a.reasons.map(esc).join(" · ")}${a.tainted ? ' · <span class="pill p-warn">after reading untrusted content</span>' : ""} · <a href="#runs/${a.parent}">open run</a></div>
    <details data-k="nd_${a.id}"><summary>Details</summary><pre>${args}</pre></details>
    ${can("approve") ? `<div class="row tight"><input id="note_${a.id}" placeholder="Note (optional)" style="flex:1"><button class="btn good sm" data-ok>Approve</button><button class="btn sm danger" data-no>Reject</button></div>` : ""}</div>`;
}
// decisions only a person can take: releasing a payment, applying a bank change after a call-back
function decisionHtml(d) {
  const ref = (r) => `<a class="kbd" href="#s2p/${esc(r)}">${esc(r)}</a>`;
  if (d.kind === "spend_review") {
    return `<div class="need spend"><div class="row tight"><span class="need-ic">◫</span><span class="t">${d.count} spend line${d.count === 1 ? "" : "s"} to check · ${EUR(d.amount)}</span></div>
      <div class="ctx">The Spend Analyst was not sure which category these belong to. Each check you make is remembered, so the same kind of line is filed right next time.</div>
      <div class="row tight"><a class="btn sm" href="#s2p/spend">Check them</a></div></div>`;
  }
  if (d.kind === "payment") {
    return `<div class="need pay"><div class="row tight"><span class="need-ic">€</span><span class="t">Release payment: ${esc(d.supplier_name)} · ${EUR(d.amount)}</span><span class="spacer"></span><span class="muted small">${ago(d.created)}</span></div>
      <div class="ctx">${ref(d.invoice)} · approved by ${esc(d.proposed_by)} · to account ${esc(String(d.iban).slice(0, 4))} …${esc(String(d.iban).replace(/\s/g, "").slice(-4))} · due ${new Date(d.due * 1000).toLocaleDateString()}</div>
      <div class="muted small" style="margin-bottom:8px">Money only leaves the company when a person releases it.</div>
      ${can("approve") ? `<div class="row tight"><button class="btn good sm" data-release="${d.id}">Release payment</button></div>` : ""}</div>`;
  }
  return `<div class="need bank"><div class="row tight"><span class="need-ic">⚠</span><span class="t">${esc(d.supplier_name)} asks to change ${d.field === "iban" ? "its bank account" : esc(d.field)}</span><span class="spacer"></span><span class="muted small">${ago(d.created)}</span></div>
    <div class="ctx">${d.invoice ? ref(d.invoice) + " · " : ""}${esc(d.old_masked || "")} → <b>${esc(d.value_masked)}</b> · ${esc(d.why)}</div>
    ${d.last ? `<div class="small" style="margin-bottom:6px"><b>${esc(d.last.by)}:</b> ${short(d.last.what, 220)}</div>` : ""}
    <div class="muted small" style="margin-bottom:8px">Call the supplier on the number already on file${d.phone ? ` (<b>${esc(d.phone)}</b>)` : ""}, not a number from the email. Apply only if they confirm.</div>
    ${can("approve") ? `<div class="row tight"><button class="btn sm" data-chg="${d.id}:apply">Confirmed by call-back, apply</button><button class="btn sm danger" data-chg="${d.id}:reject">Reject as fraud</button></div>` : ""}</div>`;
}
function wireNeeds(root) {
  on("[data-release]", "click", (b) => { if (confirm("Release this payment? Money leaves the company.")) act(() => api(`/api/wf/s2p/payments/${b.dataset.release}/release`, {}), "Payment released"); }, root);
  on("[data-chg]", "click", (b) => { const [id, a] = b.dataset.chg.split(":");
    if (a === "apply" && !confirm("Apply the new bank details? Only after the supplier confirmed it on the phone number already on file.")) return;
    act(() => api(`/api/wf/s2p/changes/${id}`, { action: a, note: a === "apply" ? "verified by call-back" : "rejected by a person" }), a === "apply" ? "Bank details updated" : "Rejected"); }, root);
  root.querySelectorAll("[data-need]").forEach((el) => {
    const id = el.dataset.need;
    const send = (answer) => act(() => api("/api/wf/approvals/" + id, { decision: "answered", answer }), "Answer sent");
    on("[data-ans]", "click", (b) => send(b.dataset.ans), el);
    on("[data-send]", "click", () => { const v = $("ans_" + id).value.trim(); if (v) send(v); }, el);
    const inp = el.querySelector(`#ans_${id}`); if (inp) inp.onkeydown = (e) => { if (e.key === "Enter" && inp.value.trim()) send(inp.value.trim()); };
    on("[data-ok]", "click", () => act(() => api("/api/wf/approvals/" + id, { decision: "approved", note: $("note_" + id).value }), "Approved"), el);
    on("[data-no]", "click", () => act(() => api("/api/wf/approvals/" + id, { decision: "rejected", note: $("note_" + id).value }), "Rejected"), el);
  });
}

// ---- TODAY ------------------------------------------------------------------------------------------
async function pToday() {
  const h = await api("/api/wf/home");
  if (!h.workers.length) {
    return `<div class="phead"><div><h1>Welcome to Coworker Studio</h1><div class="sub">Create digital co-workers, give them access, and supervise their work.</div></div></div>
      <div class="panel"><div class="empty"><div class="big">No co-workers yet</div>
      <p>Start with a ready-made <b>Software Engineer</b>: a spend-classification project, four board tasks, an inbox with realistic mail (including a phishing attempt), and MLflow metrics through MCP.</p>
      ${can("admin") ? '<button class="btn primary" id="seed">Set up the Software Engineer demo</button>' : ""} <button class="btn" onclick="location.hash='workers'">Create from a template</button></div></div>
      ${howItWorks()}`;
  }
  const hr = new Date().getHours();
  const hello = hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening";
  const dec = h.decisions || [];
  const n = h.needs_you.length + dec.length, first = (S.me?.name || "").split(/[-_ ]/)[0];
  const tile = (href, label, v, hint, tone = "") => `<a class="stat ${tone}" href="${href}"><div class="l">${label}</div><div class="v">${v}</div><div class="h">${hint}</div></a>`;
  const COLS = { todo: "To do", in_progress: "In progress", review: "In review", blocked: "Blocked", done: "Done" };
  const total = Object.values(h.board).reduce((x, y) => x + y, 0) || 1;
  return `<div class="phead"><div><h1>${hello}</h1><div class="sub">${n ? `<b class="warn-t">${n} thing${n > 1 ? "s" : ""} need${n > 1 ? "" : "s"} your decision.</b>` : "Nothing needs you right now."} ${h.running ? `${h.running} co-worker run${h.running > 1 ? "s are" : " is"} in progress.` : "All co-workers are idle."}</div></div>
      <span class="spacer"></span><a class="btn" href="#board">Open board</a></div>
    <div class="stats">
      ${tile("#today", "Needs you", n, n ? "approvals &amp; questions below" : "you're all caught up", n ? "warn" : "")}
      ${tile("#runs", "Working now", h.running, `${h.stats.runs_today} runs in the last 24h`)}
      ${tile("#board", "Ready for review", h.stats.in_review, "tasks waiting for a check")}
      ${tile("#board", "Done", h.stats.done, "tasks finished")}</div>
    <div class="grid gside">
      <div class="stack">
        ${n ? `<div class="panel"><div class="panel-h"><h2>Needs your decision</h2><span class="muted small">oldest first</span></div>${dec.map(decisionHtml).join("")}${h.needs_you.slice().reverse().map(needHtml).join("")}</div>` : ""}
        <div class="panel"><div class="panel-h"><h2>Co-workers</h2><span class="muted small">${h.workers.length} on the team</span><span class="spacer"></span><a class="link" href="#workers">Manage →</a></div>
          <div class="wlist">${h.workers.map(workerRow).join("")}</div></div>
        ${h.stats.runs_today < 3 ? howItWorks() : ""}
      </div>
      <div class="stack">
        <div class="panel"><div class="panel-h"><h2>Board</h2><span class="spacer"></span><a class="link" href="#board">Open →</a></div>
          <div class="bstack">${Object.entries(h.board).map(([c, k]) => k ? `<span style="flex:${k};background:${COLCOL[c]}" title="${COLS[c]}: ${k}"></span>` : "").join("")}</div>
          ${Object.entries(h.board).map(([c, k]) => `<a class="brow" href="#board"><span class="dot" style="background:${COLCOL[c]}"></span><span>${COLS[c]}</span><span class="spacer"></span><b>${k}</b><span class="muted small" style="width:38px;text-align:right">${Math.round((100 * k) / total)}%</span></a>`).join("")}
          <a class="brow sep" href="#inbox"><span class="dot" style="background:var(--text-secondary)"></span><span>Inbox</span><span class="spacer"></span><span class="muted small">${h.inbox.untriaged} new · ${h.inbox.important} important · <span style="color:var(--critical)">${h.inbox.suspicious} suspicious</span></span></a></div>
        <div class="panel"><div class="panel-h"><h2>Recent work</h2><span class="spacer"></span><a class="link" href="#runs">All runs →</a></div>
          ${(h.recent || []).map(recentItem).join("") || '<div class="muted small">No work yet.</div>'}</div>
      </div></div>`;
}
function workerRow(w) {
  const cur = w.current;
  let now = w.status !== "active" ? `<span class="muted">${esc(w.status)}</span>` : `<span class="muted">Idle${w.routine_run ? " · last day started " + ago(w.routine_run.created) : ""}</span>`;
  if (cur) {
    const s = cur.last_step; let doing = "thinking…";
    if (s) { if (s.type === "tool" || s.type === "policy") doing = human(s.tool, s.arguments || {})[1]; else if (s.type === "question") doing = "waiting for your answer"; else if (s.type === "approval_requested") doing = "waiting for your approval"; }
    now = `<a href="#runs/${cur.id}" class="live"><span class="pulse"></span>${cur.task_ref ? esc(cur.task_ref) + ": " : ""}${doing}</a>`;
  }
  const adm = can("workers:admin");
  return `<div class="wrow">${avatar(w.name)}<div class="wr-main"><div><a class="nm" href="#workers/${w.id}">${esc(w.name)}</a> <span class="muted small">${short(w.role, 70)}</span></div><div class="small">${now}${w.pending ? ` · <b class="warn-t">${w.pending} waiting for you</b>` : ""}</div></div>
    <span class="muted small wr-n">${w.runs_today} run${w.runs_today === 1 ? "" : "s"} today</span>
    <div class="row tight">${w.status === "active" && !cur ? `<button class="btn sm" data-day="${w.id}" title="Triage the inbox, then work on top tasks">Start day</button>` : ""}
      ${adm ? (w.status === "active" ? `<button class="btn sm ghost" data-pause="${w.id}" data-to="paused" title="Kill switch">Pause</button>` : w.status === "paused" ? `<button class="btn sm" data-pause="${w.id}" data-to="active">Resume</button>` : "") : ""}</div></div>`;
}
function recentItem(r) {
  const d = r.did || {}, bits = [];
  if (d.read) bits.push(`read ${d.read}`); if (d.write) bits.push(`edited ${d.write} file${d.write > 1 ? "s" : ""}`);
  if (d.run) bits.push(`ran ${d.run} command${d.run > 1 ? "s" : ""}`); if (d.commit) bits.push("committed");
  if (d.integration) bits.push(`${d.integration} integration call${d.integration > 1 ? "s" : ""}`); if (d.update) bits.push(`${d.update} update${d.update > 1 ? "s" : ""}`); if (d.talk) bits.push("asked / handed off");
  return `<a class="ritem" href="#runs/${r.run}">${avatar(r.worker, "sm")}<div style="min-width:0;flex:1"><div class="ri-t"><b>${esc(r.worker)}</b> · ${r.task_ref ? `<span class="kbd">${esc(r.task_ref)}</span> ` : ""}${short(r.title, 60)}</div><div class="muted small">${bits.join(" · ") || "no tool calls"}</div></div><div class="ri-r">${pill(r.status)}<span class="muted small">${ago(r.t)}</span></div></a>`;
}
WIRE.today = () => {
  const s = $("seed"); if (s) s.onclick = async () => { s.disabled = true; s.textContent = "Setting up… (connecting MLflow)"; const r = await act(() => api("/api/wf/demo/engineer", {}), "Software Engineer ready"); await loadWorkers(); await reloadTools(); if (r?.mcp?.error) toast("MLflow: " + r.mcp.error); refresh(true); };
  on("[data-day]", "click", (b) => act(() => api(`/api/wf/workers/${b.dataset.day}/start-day`, {}), "Started the day: triage inbox, then top tasks"));
  on("[data-triage]", "click", (b) => act(() => api(`/api/wf/workers/${b.dataset.triage}/triage`, {}), "Triaging the inbox"));
  on("[data-pause]", "click", (b) => act(async () => { await api(`/api/wf/workers/${b.dataset.pause}/status`, { status: b.dataset.to }); await loadWorkers(); }, b.dataset.to === "paused" ? "Paused (kill switch)" : "Resumed"));
  on(".fi", "click", (el) => (location.hash = "runs/" + el.dataset.run));
};
function workerCard(w) {
  const cur = w.current;
  let now = `<div class="now"><div class="lbl">Idle</div>${w.routine_run ? `Last day started ${ago(w.routine_run.created)}` : "Ready for work"}${w.routine?.enabled ? ` · starts automatically every ${w.routine.every_hours}h` : ""}</div>`;
  if (cur) {
    const s = cur.last_step; let doing = "Thinking…";
    if (s) { if (s.type === "tool" || s.type === "policy") doing = human(s.tool, s.arguments || {})[1]; else if (s.type === "question") doing = "Waiting for your answer"; else if (s.type === "approval_requested") doing = "Waiting for your approval"; }
    now = `<a class="now" href="#runs/${cur.id}" style="display:block"><div class="lbl">${cur.kind === "triage" ? "Triaging inbox" : cur.task_ref ? "Working on " + esc(cur.task_ref) : "Working"} · ${pill(cur.status)}</div>${doing}</a>`;
  }
  const adm = can("workers:admin");
  return `<div class="wcard"><div class="top">${avatar(w.name, "lg")}<div style="min-width:0;flex:1"><div class="nm">${esc(w.name)}</div><div class="muted small">${short(w.role, 64)}</div></div>${pill(w.status)}</div>
    ${now}
    <div class="row tight">${w.status === "active" ? `<button class="btn sm primary" data-day="${w.id}">Start day</button><button class="btn sm" data-triage="${w.id}">Triage inbox</button>` : ""}
      <span class="spacer"></span>${adm ? (w.status === "active" ? `<button class="btn sm ghost" data-pause="${w.id}" data-to="paused">Pause</button>` : w.status === "paused" ? `<button class="btn sm" data-pause="${w.id}" data-to="active">Resume</button>` : "") : ""}
      <a class="link" href="#workers/${w.id}">Settings</a></div>
    <div class="muted small">${w.runs_today} run${w.runs_today === 1 ? "" : "s"} today${w.pending ? ` · <b style="color:var(--warning)">${w.pending} waiting for you</b>` : ""}</div></div>`;
}
function feedItem(a) {
  let ic = "•", text = "";
  if (a.type === "tool") { [ic, text] = human(a.tool, a.args); if (a.status === "error") text += ' <span class="pill p-bad">error</span>'; }
  else if (a.type === "finish") { ic = a.status === "completed" ? "✓" : "■"; text = `Finished a run ${pill(a.status)}`; }
  else if (a.type === "question") { ic = "?"; text = `Asked: ${short(a.question, 70)}`; }
  else if (a.type === "answer") { ic = "↩"; text = `Got an answer: ${short(a.answer, 60)}`; }
  else if (a.type === "approval_requested") { ic = "!"; text = `Asked for approval: ${human(a.tool, a.args)[1]}`; }
  else if (a.type === "delegated") { ic = "⇄"; text = `Handed off to <b>${esc(a.to)}</b>`; }
  else if (a.type === "approval_decided") { ic = a.decision === "approved" ? "✓" : "✕"; text = `Approval ${esc(a.decision)}`; }
  return `<div class="fi" data-run="${a.run}"><span class="ic">${ic}</span><div><b>${esc(a.worker)}</b> ${text}${a.task_ref ? ` <span class="kbd">${esc(a.task_ref)}</span>` : ""}</div><span class="tm">${ago(a.t)}</span></div>`;
}
function howItWorks() {
  const st = [["Create", "Start a co-worker from a template. It gets its own identity, credential and a human owner."],
    ["Give access", "Default deny. Grant built-in tools or tools from MCP servers (GitHub, MLflow…), each with an approval rule and expiry."],
    ["Assign work", "Board tasks, inbox triage, or “Start day”. Every step is routed to a model and traced."],
    ["Supervise", "Risky actions and questions land in Needs you. Untrusted input (email, web) tightens the rules automatically."],
    ["Improve", "Rate and correct runs. Reviewed work exports as SFT/DPO data; check new adapters in Deltascope before rollout."]];
  return `<div class="panel"><div class="panel-h"><h2>How it works</h2></div><div class="steps">${st.map(([t, d], i) => `<div class="stp"><span class="n">${i + 1}</span><b>${t}</b>${d}</div>`).join("")}</div></div>`;
}

// ---- BOARD ------------------------------------------------------------------------------------------
const COLNAMES = { todo: "To do", in_progress: "In progress", review: "Review", blocked: "Blocked", done: "Done" };
const COLCOL = { todo: "var(--text-secondary)", in_progress: "var(--accent)", review: "var(--series-3)", blocked: "var(--critical)", done: "var(--good)" };
async function pBoard(arg) {
  const b = await api("/api/wf/board");
  if (arg && $("drawer").classList.contains("hidden")) setTimeout(() => openTask(arg), 0);
  return `<div class="phead"><div><h1>Board</h1><div class="sub">Tasks for your co-workers. Assign one to start a run; they comment and move cards as they work.</div></div><span class="spacer"></span>
    ${can("workers:admin") ? '<button class="btn primary" id="newTask">New task</button>' : ""}</div>
    <div class="kanban">${b.columns.map((c) => { const ts = b.tasks.filter((t) => t.status === c); return `<div class="col"><div class="col-h"><span class="bar" style="background:${COLCOL[c]}"></span>${COLNAMES[c]}<span class="n">${ts.length}</span></div>
      ${ts.map((t) => `<div class="tcard" data-task="${esc(t.id)}"><div class="row tight"><span class="id">${esc(t.id)}</span><span class="spacer"></span>${t.priority !== "normal" ? pill(t.priority) : ""}</div>
        <div class="ti">${esc(t.title)}</div>
        <div class="row tight">${t.assignee ? avatar(t.assignee_name, "sm") + `<span class="muted small">${esc(t.assignee_name)}</span>` : '<span class="muted small">Unassigned</span>'}<span class="spacer"></span>
        ${t.active_run ? pill(t.last_run && t.last_run.status === "waiting_approval" ? "waiting_approval" : "running") : ""}${t.comments?.length ? `<span class="muted small">${t.comments.length} comment${t.comments.length > 1 ? "s" : ""}</span>` : ""}</div></div>`).join("") || '<div class="muted small" style="padding:8px">Empty</div>'}</div>`; }).join("")}</div>`;
}
WIRE.board = () => {
  on("[data-task]", "click", (el) => openTask(el.dataset.task));
  const n = $("newTask"); if (n) n.onclick = newTaskModal;
};
function closeDrawer() { $("drawer").classList.add("hidden"); S.drawer = null; if (location.hash.startsWith("#board/")) history.replaceState(null, "", "#board"); S.arg = null; }
$("drawer").onclick = (e) => { if (e.target.id === "drawer") closeDrawer(); };
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeDrawer(); closeModal(); } });
async function openTask(id) {
  history.replaceState(null, "", "#board/" + id); S.arg = id;
  const draw = async () => {
    const t = await api("/api/wf/board/tasks/" + encodeURIComponent(id));
    if (document.activeElement && document.activeElement.closest("#drawer") && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
    const workers = S.workers.filter((w) => w.status === "active");
    const html = `<div class="row"><span class="kbd">${esc(t.id)}</span>${pill(t.status)}${t.priority !== "normal" ? pill(t.priority) : ""}<span class="spacer"></span><button class="btn sm ghost" id="dClose">Close</button></div>
      <h1 style="margin:12px 0 6px">${esc(t.title)}</h1>
      <div class="muted small">Created by ${esc(t.created_by)} ${ago(t.created)}${t.project ? ` · project <a class="kbd" href="#code">${esc(t.project)}</a>` : ""}</div>
      <div class="panel" style="margin-top:16px;white-space:pre-wrap">${esc(t.body || "No description.")}</div>
      <div class="panel"><div class="row tight">
        <label class="ctl">Status <select id="dStatus">${Object.keys(COLNAMES).map((c) => `<option value="${c}" ${c === t.status ? "selected" : ""}>${COLNAMES[c]}</option>`).join("")}</select></label>
        <span class="spacer"></span>
        <select id="dWorker">${workers.map((w) => `<option value="${w.id}" ${w.id === t.assignee ? "selected" : ""}>${esc(w.name)}</option>`).join("")}</select>
        <button class="btn primary" id="dRun" ${workers.length ? "" : "disabled"}>Assign &amp; start</button></div></div>
      ${t.run_list?.length ? `<div class="panel"><h3>Runs</h3>${t.run_list.slice().reverse().map((r) => `<a class="row" style="padding:5px 0" href="#runs/${r.id}">${pill(r.status)}<span class="small">${ago(r.started)} · ${r.tool_calls} actions</span><span class="spacer"></span><span class="link">Open →</span></a>`).join("")}</div>` : ""}
      <div class="panel"><h3>Comments</h3>${(t.comments || []).map((c) => `<div class="cm">${avatar(c.by, "sm")}<div style="min-width:0"><div class="h"><b>${esc(c.by)}</b> · ${ago(c.at)}${c.run ? ` · <a class="link" href="#runs/${c.run}">run</a>` : ""}</div><div class="b">${md(c.text)}</div></div></div>`).join("") || '<div class="muted small">No comments yet.</div>'}
        <div class="row tight" style="margin-top:10px"><input id="dComment" placeholder="Write a comment…" style="flex:1"><button class="btn" id="dSend">Comment</button></div></div>`;
    if (html === S.drawerHtml) return;
    S.drawerHtml = html; $("drawerBody").innerHTML = html;
    $("dClose").onclick = closeDrawer;
    $("dStatus").onchange = () => act(() => api(`/api/wf/board/tasks/${id}/move`, { status: $("dStatus").value }), "Moved");
    $("dRun").onclick = async () => { const r = await act(() => api(`/api/wf/board/tasks/${id}/assign`, { worker_id: $("dWorker").value }), "Started"); if (r) { closeDrawer(); location.hash = "runs/" + r.run; } };
    const send = () => { const v = $("dComment").value.trim(); if (v) act(() => api(`/api/wf/board/tasks/${id}/comment`, { text: v }), "Commented").then(() => { S.drawerHtml = ""; $("dComment") && ($("dComment").value = ""); draw(); }); };
    $("dSend").onclick = send; $("dComment").onkeydown = (e) => { if (e.key === "Enter") { e.target.blur(); send(); } };
  };
  S.drawer = draw; S.drawerHtml = "";
  $("drawer").classList.remove("hidden");
  await draw();
}
function newTaskModal() {
  modal(`<div class="row"><h1>New task</h1><span class="spacer"></span><button class="btn ghost" data-close>Close</button></div>
    <div class="form" style="margin-top:16px"><label class="full">Title <input id="ntTitle"></label>
    <label class="full">Description <textarea id="ntBody" style="min-height:140px" placeholder="What should be done? Acceptance criteria?"></textarea></label>
    <label>Priority <select id="ntPrio"><option>low</option><option selected>normal</option><option>high</option><option>urgent</option></select></label>
    <label>Project <input id="ntProj" value="spend-classifier"></label>
    <label>Assignee <select id="ntWho"><option value="">Unassigned</option>${S.workers.filter((w) => w.status === "active").map((w) => `<option value="${w.id}">${esc(w.name)}</option>`).join("")}</select></label></div>
    <div class="row" style="margin-top:16px"><button class="btn primary" id="ntGo">Create task</button><span class="err" id="ntErr"></span></div>`);
  $("ntGo").onclick = async () => {
    try { await api("/api/wf/board/tasks", { title: $("ntTitle").value, body: $("ntBody").value, priority: $("ntPrio").value, project: $("ntProj").value || null, assignee: $("ntWho").value || null });
      closeModal(); toast("Task created"); refresh(true); } catch (e) { $("ntErr").textContent = e.message; }
  };
}
function modal(html) { $("modalBody").innerHTML = html; $("modal").classList.remove("hidden"); on("[data-close]", "click", closeModal, $("modalBody")); }
function closeModal() { $("modal").classList.add("hidden"); }
$("modal").onclick = (e) => { if (e.target.id === "modal") closeModal(); };

// ---- INBOX ------------------------------------------------------------------------------------------
async function pInbox() {
  const d = await api("/api/wf/inbox");
  const f = S.sel.mailFilter || "all";
  const list = d.inbox.filter((m) => f === "all" || (f === "untriaged" ? !m.label : m.label === f));
  const eng = S.workers.find((w) => w.status === "active" && w.blueprint === "software-engineer") || S.workers.find((w) => w.status === "active");
  const cnt = (l) => d.inbox.filter((m) => (l === "untriaged" ? !m.label : m.label === l)).length;
  $("navInbox").textContent = cnt("untriaged") || "";
  return `<div class="phead"><div><h1>Inbox</h1><div class="sub">Your co-worker reads every email, labels it, and summarises what matters. Email is untrusted: reading it tightens approval rules for the rest of that run.</div></div><span class="spacer"></span>
      ${eng ? `<button class="btn primary" id="triage" data-w="${eng.id}">Triage with ${esc(eng.name)}</button>` : ""}${can("workers:admin") ? '<button class="btn" id="addMail">Add email</button>' : ""}</div>
    <div class="row" style="margin-bottom:14px"><div class="seg">${["all", "untriaged", "important", "fyi", "ignore", "suspicious"].map((x) => `<button data-f="${x}" class="${x === f ? "on" : ""}">${x === "all" ? "All" : x[0].toUpperCase() + x.slice(1)} <span class="muted">${x === "all" ? d.inbox.length : cnt(x)}</span></button>`).join("")}</div></div>
    <div class="panel">${list.map((m) => `<div class="mail">${avatar(m.from)}<div style="flex:1;min-width:0"><div class="row tight"><span class="s">${esc(m.subject)}</span>${m.label ? pill(m.label) : '<span class="pill">untriaged</span>'}<span class="spacer"></span><span class="muted small">${ago(m.created)}</span></div>
      <div class="f">${esc(m.from)}</div>${m.summary ? `<div class="sum"><b>${esc(m.labelled_by || "Worker")}:</b> ${esc(m.summary)}</div>` : ""}
      <details data-k="m_${m.id}"><summary>Show email</summary><pre class="pre">${esc(m.body)}</pre></details></div></div>`).join("") || '<div class="empty">Nothing here.</div>'}</div>
    ${d.sent.length ? `<div class="panel"><h3>Sent by co-workers</h3>${d.sent.map((m) => `<div class="cm"><div><div class="h"><b>To ${esc(m.to)}</b> · ${esc(m.subject)} · ${ago(m.created)}</div><div class="b">${esc(m.body)}</div></div></div>`).join("")}</div>` : ""}`;
}
WIRE.inbox = () => {
  on("[data-f]", "click", (b) => { S.sel.mailFilter = b.dataset.f; refresh(true); });
  const t = $("triage"); if (t) t.onclick = async () => { const r = await act(() => api(`/api/wf/workers/${t.dataset.w}/triage`, {}), "Triage started"); if (r) location.hash = "runs/" + r.run; };
  const a = $("addMail"); if (a) a.onclick = () => {
    modal(`<div class="row"><h1>Add email</h1><span class="spacer"></span><button class="btn ghost" data-close>Close</button></div>
      <p class="muted">Simulates mail arriving. In production, forward mail with <span class="kbd">POST /api/wf/inbox</span> or connect a mail MCP server.</p>
      <div class="form"><label>From <input id="amFrom" value="colleague@acme.test"></label><label>Subject <input id="amSub"></label><label class="full">Body <textarea id="amBody" style="min-height:160px"></textarea></label></div>
      <div class="row" style="margin-top:14px"><button class="btn primary" id="amGo">Add</button><span class="err" id="amErr"></span></div>`);
    $("amGo").onclick = async () => { try { await api("/api/wf/inbox", { sender: $("amFrom").value, subject: $("amSub").value, body: $("amBody").value }); closeModal(); toast("Email added"); refresh(true); } catch (e) { $("amErr").textContent = e.message; } };
  };
};

// ---- markdown (safe: escape first, then a small subset) ------------------------------------------
function md(src) {
  const blocks = []; let text = esc(String(src ?? "").replace(/<think>[\s\S]*?<\/think>/g, "").trim());
  text = text.replace(/```[a-z]*\n?([\s\S]*?)```/g, (_, c) => { blocks.push(`<pre class="pre">${c.replace(/\n$/, "")}</pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  const inline = (s) => s.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[\s(])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>");
  const out = []; const lines = text.split("\n"); let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^\u0000\d+\u0000$/.test(l.trim())) { out.push(blocks[+l.trim().slice(1, -1)]); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      const row = (x) => x.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
      const head = row(l); i += 2; const body = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) body.push(row(lines[i++]));
      out.push(`<table class="mdt"><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr>${body.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</table>`); continue;
    }
    const h = l.match(/^(#{1,4})\s+(.*)/); if (h) { out.push(`<div class="mdh">${inline(h[2])}</div>`); i++; continue; }
    if (/^\s*([-*]|\d+[.)])\s+/.test(l)) {
      const ordered = /^\s*\d/.test(l); const items = [];
      while (i < lines.length && /^\s*([-*]|\d+[.)])\s+/.test(lines[i])) items.push(inline(lines[i++].replace(/^\s*([-*]|\d+[.)])\s+/, "")));
      out.push(`<${ordered ? "ol" : "ul"}>${items.map((x) => `<li>${x}</li>`).join("")}</${ordered ? "ol" : "ul"}>`); continue;
    }
    if (!l.trim()) { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^\s*([-*]|\d+[.)])\s+|^#{1,4}\s|^\s*\|/.test(lines[i]) && !/^\u0000/.test(lines[i].trim())) para.push(inline(lines[i++]));
    if (para.length) out.push(`<p>${para.join("<br>")}</p>`); else i++;
  }
  return `<div class="md">${out.join("")}</div>`;
}

// ---- visual flow of a run ------------------------------------------------------------------------
const PHASE = {
  start: ["▸", "Assigned"], understand: ["◧", "Understood"], plan: ["☰", "Planned"], ask: ["?", "Asked you"],
  build: ["✎", "Built"], test: ["▶", "Tested"], handoff: ["⇄", "Review"], approval: ["!", "Approval"], ship: ["⎇", "Committed"],
  report: ["☰", "Updated board"], triage: ["✉", "Triaged"], note: ["◆", "Noted"], blocked: ["✕", "Blocked"], data: ["⚙", "Checked"], done: ["✓", "Done"],
};
function phaseOf(s) {
  if (s.type === "question" || s.type === "answer") return "ask";
  if (s.type === "approval_requested" || s.type === "approval_decided") return "approval";
  if (s.type === "delegated" || s.type === "delegation_result") return "handoff";
  if (s.type === "policy" && s.decision === "deny") return "blocked";
  if (s.type !== "tool" || s.tool === "ask_human" || s.tool === "delegate") return null;
  const t = s.tool, a = s.arguments || {};
  if (t.includes("__")) return "data";
  if (t === "ws_write") return "build";
  if (t === "ws_run") return "test";
  if (t === "ws_commit") return "ship";
  if (t === "mail_label") return "triage";
  if (t === "memory_write") return "note";
  if (t === "board_create") return "plan";
  if (t === "board_update") return a.status === "in_progress" ? "plan" : "report";
  return "understand";
}
function flowNodes(r) {
  const nodes = [{ p: "start", steps: [], who: String(r.actor).replace(" (delegated)", "") }];
  for (const s of r.trace) {
    const p = phaseOf(s); if (!p) continue;
    const last = nodes[nodes.length - 1];
    if (last.p === p) last.steps.push(s); else nodes.push({ p, steps: [s] });
  }
  const live = ["running", "waiting_approval"].includes(r.status);
  nodes.push({ p: live ? "live" : "done", steps: [] });
  return nodes.map((n) => {
    const tools = n.steps.filter((s) => s.type === "tool");
    let sub = "", st = "", who = n.who || null, label = (PHASE[n.p] || ["…", "Working"])[1], icon = (PHASE[n.p] || ["…"])[0];
    switch (n.p) {
      case "start": sub = ago(r.started); break;
      case "understand": { const files = tools.filter((s) => s.tool === "ws_read").length; const src = [...new Set(tools.map((s) => ({ ws_read: "files", ws_list: "files", ws_diff: "diff", board_get: "board", board_list: "board", mail_read: "inbox", mail_list: "inbox", knowledge_search: "knowledge", memory_search: "memory" }[s.tool] || "data")))]; sub = files ? `${files} file${files > 1 ? "s" : ""}${src.length > 1 ? " + " + src.filter((x) => x !== "files").join(", ") : ""}` : src.join(", "); if (src.includes("inbox")) st = "warn"; break; }
      case "data": { const srv = tools[0].tool.split("__")[0]; label = `Checked ${srv === "mlflow" ? "MLflow" : srv}`; sub = `${tools.length} call${tools.length > 1 ? "s" : ""}`; break; }
      case "plan": sub = tools.some((s) => s.tool === "board_create") ? "created task" : "in progress"; break;
      case "ask": { const ans = n.steps.find((s) => s.type === "answer"); who = ans ? ans.by : null; sub = ans ? `“${String(ans.answer).slice(0, 26)}${String(ans.answer).length > 26 ? "…" : ""}”` : "waiting for you"; st = ans ? "good" : "warn"; label = ans ? "You decided" : "Asked you"; break; }
      case "build": { const f = [...new Set(tools.map((s) => (s.arguments || {}).path))]; sub = f.length === 1 ? f[0].split("/").pop() : `${f.length} files`; break; }
      case "test": {
        const tests = tools.filter((s) => /pytest|unittest/.test((s.arguments || {}).command || ""));
        if (!tests.length) { label = "Ran commands"; sub = `${tools.length} command${tools.length > 1 ? "s" : ""}`; break; }
        const o = String(tests[tests.length - 1].output || ""); const p = o.match(/(\d+) passed/), f = o.match(/(\d+) failed/);
        sub = f ? `${f[1]} failed` : p ? `${p[1]} passed` : o.match(/exit=(\S+)/)?.[0] || ""; st = f || /exit=(?!0)/.test(o) ? "bad" : "good";
        if (tests.length > 1) sub += ` · ${tests.length} runs`; break; }
      case "handoff": { const d = n.steps.find((s) => s.type === "delegated"), res = n.steps.find((s) => s.type === "delegation_result"); who = d?.worker_name; label = `Review by ${d?.worker_name || "co-worker"}`;
        if (!res) { sub = "in progress"; st = "warn"; } else { const head = String(res.result).slice(0, 400); sub = /CHANGES REQUESTED/.test(head) ? "changes requested" : /APPROVE/.test(head) ? "approved" : res.status; st = /CHANGES REQUESTED/.test(head) ? "warn" : res.status === "completed" ? "good" : "bad"; } break; }
      case "approval": { const d = n.steps.filter((s) => s.type === "approval_decided").pop(); sub = d ? d.decision : "waiting for you"; st = !d ? "warn" : d.decision === "approved" ? "good" : "bad"; who = d?.by || null; const req = n.steps.find((s) => s.type === "approval_requested"); if (req) label = `Approval: ${String(req.tool).replace(/_/g, " ")}`; break; }
      case "ship": { const sha = String(tools[tools.length - 1]?.output || "").match(/^([0-9a-f]{7})/); sub = sha ? sha[1] : ""; st = "good"; break; }
      case "report": { const m = tools.filter((s) => (s.arguments || {}).status).pop(); sub = m ? `${m.arguments.task_id} → ${String(m.arguments.status).replace("_", " ")}` : "commented"; if (m && m.arguments.status === "blocked") st = "bad"; break; }
      case "triage": { const labels = tools.map((s) => (s.arguments || {}).label); sub = `${labels.length} email${labels.length > 1 ? "s" : ""}`; if (labels.includes("suspicious")) { sub += " · 1+ suspicious"; st = "warn"; } break; }
      case "note": sub = `${tools.length} note${tools.length > 1 ? "s" : ""}`; break;
      case "blocked": sub = n.steps[0].tool; st = "bad"; label = "Blocked by policy"; break;
      case "live": icon = "…"; label = r.status === "waiting_approval" ? "Waiting for you" : "Working"; st = "warn"; break;
      case "done": label = { completed: "Done", failed: "Failed", stopped: "Stopped", cancelled: "Cancelled" }[r.status] || r.status; icon = r.status === "completed" ? "✓" : "✕"; st = r.status === "completed" ? "good" : "bad"; sub = r.finished ? `${Math.max(1, Math.round((r.finished - r.started) / 60))} min total` : ""; break;
    }
    return { p: n.p, icon, label, sub, st, who, live: n.p === "live" };
  });
}
function flowHtml(r) {
  const w = S.workers.find((x) => x.id === r.parent) || { name: r.parent };
  const nodes = flowNodes(r);
  return `<div class="flow">${nodes.map((n, i) => `${i ? '<span class="fl-arrow">→</span>' : ""}<div class="fn ${n.st} ${n.live ? "pulse" : ""}" title="${esc(n.label)}${n.sub ? ": " + esc(n.sub) : ""}">
      <div class="fn-top"><span class="fn-ic">${n.icon}</span>${n.who && n.who !== w.name ? avatar(n.who, "xs") : ""}</div>
      <div class="fn-l">${esc(n.label)}</div><div class="fn-s">${esc(n.sub)}</div></div>`).join("")}</div>`;
}

// ---- RUNS -------------------------------------------------------------------------------------------
function runTitle(r) {
  const t = String(r.task || "");
  let m = t.match(/^Work on board task ([\w-]+):\s*([^\n]+)/); if (m) return [m[1], m[2]];
  if (r.kind === "triage" || /^Triage my inbox/.test(t)) return [null, "Inbox triage"];
  if (r.kind === "delegated") { m = t.match(/delegated this to you(?: for board task ([\w-]+))?:\s*\n+([^\n]+)/); if (m) return [m[1] || null, "Hand-off: " + m[2].replace(/^Review/, "review").slice(0, 90)]; }
  return [r.task_ref || null, t.split("\n")[0].slice(0, 100)];
}
async function pRuns(arg) {
  const runs = await api("/api/wf/runs?limit=60");
  const [argId, tab] = String(arg || "").split("/");
  const id = argId || runs[0]?.id;
  if (S.runId !== id) { S.span = null; S.focus = null; S.wfScroll = 0; }
  S.runId = id; S.runTab = tab === "trace" ? "trace" : "overview";
  const r = id ? await api("/api/wf/runs/" + id) : null;
  const tr = r && S.runTab === "trace" ? await api(`/api/wf/runs/${id}/trace`) : null;
  const item = (x) => { const [ref, title] = runTitle(x); return `<a class="ri ${x.id === id ? "sel" : ""}" href="#runs/${x.id}${S.runTab === "trace" ? "/trace" : ""}">
      <div class="ri-t">${x.kind === "delegated" ? '<span class="muted">⇄</span> ' : ""}${ref ? `<span class="ref">${esc(ref)}</span> ` : ""}${esc(title)}</div>
      <div class="ri-m">${avatar(wname(x.parent), "sm")}<span>${esc(wname(x.parent))}</span><span class="dotsep">·</span><span>${ago(x.started)}</span><span class="spacer"></span>${pill(x.status)}</div></a>`; };
  return `<div class="phead"><div><h1>Runs</h1><div class="sub">Each piece of work a co-worker did: the result first, then the steps.</div></div></div>
    <div class="grid glist"><div class="panel rlist" style="padding:6px">${runs.map(item).join("") || '<div class="empty">No runs yet.</div>'}</div>
    <div>${r ? runView(r, tr) : '<div class="panel empty">Select a run.</div>'}</div></div>`;
}

const READS = new Set(["ws_read", "ws_list", "board_get", "board_list", "mail_read", "mail_list", "knowledge_search", "memory_search", "ws_diff"]);
function stepGroups(trace) {
  // Turn raw trace steps into a few readable timeline items.
  const items = []; const argsOf = {};
  for (const s of trace) {
    if (s.type === "policy") { argsOf[s.tool] = s.arguments; if (s.decision !== "allow") items.push({ kind: s.decision === "deny" ? "deny" : "gate", s }); continue; }
    if (s.type === "tool") {
      if (s.tool === "ask_human" || s.tool === "delegate") continue;
      const a = s.arguments || argsOf[s.tool] || {};
      const last = items[items.length - 1];
      const groupable = READS.has(s.tool) || String(s.tool).includes("__");
      if (groupable && last && last.kind === "tool" && last.tool === s.tool && s.status === "ok" && last.ok) { last.list.push({ a, s }); continue; }
      items.push({ kind: "tool", tool: s.tool, ok: s.status === "ok", list: [{ a, s }] }); continue;
    }
    if (["question", "answer", "delegated", "delegation_result", "delegation_refused", "approval_requested", "approval_decided", "model_error", "error"].includes(s.type)) items.push({ kind: s.type, s });
  }
  return items;
}
function toolLine(g) {
  const n = g.list.length, first = g.list[0];
  let [ic, text] = human(g.tool, first.a);
  if (n > 1) {
    if (g.tool === "ws_read") text = `Read ${n} files: ${g.list.map((x) => `<span class="kbd">${esc(x.a.path)}</span>`).join(" ")}`;
    else if (g.tool.includes("__")) text = `<b>${esc(g.tool.split("__")[0])}</b> · ${esc(g.tool.split("__")[1].replace(/_/g, " "))} ×${n}`;
    else text = `${text} <span class="muted">×${n}</span>`;
  }
  let meta = "";
  if (g.tool === "ws_run") meta = runSummary(first.s.output);
  if (!g.ok) meta = '<span class="pill p-bad">error</span>';
  if (["mail_read", "mail_list", "web_fetch"].includes(g.tool)) meta += ' <span class="pill p-warn">untrusted</span>';
  const outputs = g.list.map((x) => (n > 1 ? `<div class="small muted">${esc(x.a.path || x.a.run_id || x.a.task_id || x.a.mail_id || "")}</div>` : "") + `<pre class="pre">${esc(x.s.output)}</pre>`).join("");
  return `<details class="tl-i" data-k="${esc(first.s.id)}"><summary><span class="tl-ic">${ic}</span><span class="tl-tx">${text}</span><span class="tl-m">${meta}</span></summary><div class="tl-out">${outputs}</div></details>`;
}
function highlights(r) {
  const tools = r.trace.filter((s) => s.type === "tool" && s.status === "ok");
  const pol = Object.fromEntries(r.trace.filter((s) => s.type === "policy").map((s) => [s.id, s]));
  const writes = [...new Set(tools.filter((s) => s.tool === "ws_write").map((s) => (s.arguments || {}).path).filter(Boolean))];
  const runsT = tools.filter((s) => s.tool === "ws_run"); const lastRun = runsT[runsT.length - 1];
  const commit = tools.filter((s) => s.tool === "ws_commit").pop();
  const verdict = r.trace.filter((s) => s.type === "delegation_result").pop();
  const asks = r.trace.filter((s) => s.type === "question").length, appr = r.trace.filter((s) => s.type === "approval_requested").length;
  const moved = tools.filter((s) => s.tool === "board_update" && (s.arguments || {}).status).pop();
  const chips = [];
  if (writes.length) chips.push(`✎ ${writes.length} file${writes.length > 1 ? "s" : ""} changed`);
  if (lastRun) { const m = String(lastRun.output).match(/(\d+) passed/), f = String(lastRun.output).match(/(\d+) failed/); chips.push(f ? `<span style="color:var(--critical)">▶ ${f[1]} tests failing</span>` : m ? `<span style="color:var(--good)">▶ ${m[1]} tests passing</span>` : "▶ ran commands"); }
  if (commit) { const sha = String(commit.output).match(/^([0-9a-f]{7})/); chips.push(`⎇ committed${sha ? ` <span class="kbd">${sha[1]}</span>` : ""}`); }
  if (verdict) { const v = /APPROVE/.test(verdict.result) && !/CHANGES REQUESTED/.test(verdict.result.split("\n").slice(0, 3).join(" ")) ? "approved" : /CHANGES REQUESTED/.test(verdict.result) ? "changes requested" : "replied"; chips.push(`⇄ review by ${esc(verdict.worker_name)}: <b>${v}</b>`); }
  if (moved) chips.push(`☰ ${esc(moved.arguments.task_id)} → ${esc(String(moved.arguments.status).replace("_", " "))}`);
  if (asks) chips.push(`? ${asks} question${asks > 1 ? "s" : ""} to you`);
  if (appr) chips.push(`! ${appr} approval${appr > 1 ? "s" : ""}`);
  if (r.tainted) chips.push('<span style="color:var(--warning)">read untrusted content</span>');
  return chips.length ? `<div class="hl">${chips.map((c) => `<span>${c}</span>`).join("")}</div>` : "";
}
function runView(r, tr) {
  const w = S.workers.find((x) => x.id === r.parent) || { name: r.parent };
  const appr = Object.fromEntries((r.approvals || []).map((a) => [a.id, a]));
  const pending = (r.approvals || []).filter((a) => a.status === "pending");
  const live = ["running", "waiting_approval"].includes(r.status);
  const [ref, title] = runTitle(r);
  const dur = r.finished ? Math.round(r.finished - r.started) : Math.round(Date.now() / 1000 - r.started);
  const durTxt = dur < 90 ? `${dur}s` : `${Math.round(dur / 60)} min`;

  // timeline
  const tl = stepGroups(r.trace).map((g) => {
    const s = g.s;
    switch (g.kind) {
      case "tool": return toolLine(g);
      case "deny": return `<div class="tl-i flat"><span class="tl-ic bad">✕</span><span class="tl-tx">${human(s.tool, s.arguments)[1]}: <b>blocked by policy</b> <span class="muted small">${s.reasons.map(esc).join("; ")}</span></span></div>`;
      case "gate": return `<div class="tl-i flat"><span class="tl-ic warn">!</span><span class="tl-tx">${human(s.tool, s.arguments)[1]}: <b>needed approval</b> <span class="muted small">${s.reasons.map(esc).join("; ")}</span></span></div>`;
      case "approval_decided": return `<div class="tl-i flat"><span class="tl-ic ${s.decision === "approved" ? "good" : "bad"}">${s.decision === "approved" ? "✓" : "✕"}</span><span class="tl-tx">${s.decision === "approved" ? "Approved" : s.decision === "rejected" ? "Rejected" : esc(s.decision)}${s.by ? " by <b>" + esc(s.by) + "</b>" : ""}${s.note ? ` <span class="muted">“${esc(s.note)}”</span>` : ""}</span></div>`;
      case "approval_requested": return "";
      case "question": { const a = appr[s.approval]; if (a && a.status === "pending") return ""; return `<div class="callout q"><div class="co-h">${avatar(w.name, "sm")} <b>${esc(w.name)}</b> asked you</div>${md(s.question)}${s.options?.length ? `<div class="opts">${s.options.map((o) => `<span class="pill">${esc(o)}</span>`).join("")}</div>` : ""}</div>`; }
      case "answer": return `<div class="callout you"><div class="co-h">${avatar(s.by || "you", "sm")} <b>${esc(s.by || "You")}</b> answered</div>${md(s.answer)}</div>`;
      case "delegated": return `<div class="callout hand"><div class="co-h">⇄ Handed off to ${avatar(s.worker_name, "sm")} <b>${esc(s.worker_name)}</b><span class="spacer"></span><a class="link" href="#runs/${s.child_run}">open their run →</a></div><details data-k="dg_${esc(s.child_run)}"><summary>What ${esc(w.name)} asked for</summary>${md(s.task)}</details></div>`;
      case "delegation_result": return `<div class="callout reply"><div class="co-h">${avatar(s.worker_name, "sm")} <b>${esc(s.worker_name)}</b> replied ${pill(s.status)}</div><div class="clamp" data-clamp>${md(s.result)}</div><button class="link more" data-more>Show more</button></div>`;
      case "delegation_refused": return `<div class="tl-i flat"><span class="tl-ic bad">✕</span><span class="tl-tx">Hand-off to <b>${esc(s.worker)}</b> refused: ${esc(s.reason)}</span></div>`;
      default: return `<div class="tl-i flat"><span class="tl-ic bad">✕</span><span class="tl-tx">${esc(s.error)}</span></div>`;
    }
  }).join("");

  // technical details
  const routes = r.trace.filter((s) => s.type === "route");
  const models = r.trace.filter((s) => s.type === "model");
  const guards = r.trace.filter((s) => s.type === "guardrail" || s.type === "queued");
  const tokens = models.reduce((a, s) => a + (s.prompt_tokens || 0) + (s.completion_tokens || 0), 0);
  const tech = `<details class="panel tech" data-k="tech"><summary>Technical details: ${models.length} model turns · ${tokens.toLocaleString()} tokens · ${routes.length} routing decisions${guards.length ? ` · ${guards.length} guardrail events` : ""}</summary>
    <div class="small" style="margin-top:10px"><b>Task instructions</b>${md(r.task)}</div>
    ${guards.length ? `<div class="small" style="margin-top:8px"><b>Guardrails</b>${guards.map((g) => `<div class="muted">${esc(g.rule || "queued")} → ${esc(g.action || g.reason)}</div>`).join("")}</div>` : ""}
    <div class="small" style="margin-top:8px"><b>Model turns</b>${models.map((m, i) => `<div class="muted">${i + 1}. ${esc(m.model)} · ${(m.latency_ms / 1000).toFixed(1)}s · ${m.prompt_tokens}+${m.completion_tokens} tokens${routes[i] ? ` · complexity ${routes[i].complexity} → tier ${routes[i].required_tier}` : ""}${m.text && m.tool_calls?.length ? ` · “${esc(m.text.slice(0, 120))}”` : ""}</div>`).join("")}</div>
    <div class="small muted" style="margin-top:8px">Run ${esc(r.id)} · worker version ${r.worker_version} · started by ${esc(r.actor)}</div></details>`;

  const result = r.final ? `<div class="result">${md(r.final)}</div>`
    : live ? `<div class="result muted">${r.status === "waiting_approval" ? "Paused until you respond below." : "Working… the result will appear here."}</div>`
    : `<div class="result err-box"><b>${esc(r.status)}</b>: ${esc(r.error || "no answer")}</div>`;
  const fb = r.status === "completed" && can("approve") ? `<div class="fbrow">${r.feedback ? `<span class="small muted">You rated this <b>${r.feedback.rating > 0 ? "good" : "needs fix"}</b>${r.feedback.correction ? " with a correction" : ""}.</span>` : '<span class="small muted">Was this right?</span>'}
      <button class="btn good sm" data-fb="1">Good</button><button class="btn sm" data-fb="-1">Needs fix</button><button class="link" data-corr>Write a correction</button></div>
      <div id="corrBox" class="hidden"><textarea id="fbCorr" placeholder="The answer it should have given (becomes training data)">${esc(r.feedback?.correction || "")}</textarea><button class="btn sm" data-fb="-1" style="margin-top:6px">Save correction</button></div>` : "";

  const head = `<div class="panel run-head">
      <div class="row">${avatar(w.name, "lg")}<div style="flex:1;min-width:0">
        <div class="run-title">${ref ? `<a class="ref" href="#board/${esc(ref)}">${esc(ref)}</a> ` : ""}${esc(title)}</div>
        <div class="muted small">${esc(w.name)}${r.parent_run ? ` · <a class="link" href="#runs/${r.parent_run}">↰ for ${esc(String(r.actor).replace(" (delegated)", ""))}</a>` : ""} · ${ago(r.started)} · ${durTxt} · ${r.tool_calls} actions</div></div>
        ${pill(r.status)}${live ? `<button class="btn sm danger" id="cancelRun" data-id="${r.id}">Stop</button>` : ""}</div>
      ${flowHtml(r)}
      <div class="tabs"><a class="tab ${S.runTab !== "trace" ? "on" : ""}" href="#runs/${r.id}">Overview</a><a class="tab ${S.runTab === "trace" ? "on" : ""}" href="#runs/${r.id}/trace">Trace graph</a></div>
    </div>${tr ? traceView(tr) : ""}`;
  if (tr) return head;
  return head + `
    ${pending.length ? `<div class="panel" style="border-color:var(--warning)"><div class="panel-h"><h2>Needs you</h2></div>${pending.map(needHtml).join("")}</div>` : ""}
    <div class="panel"><h3>Result</h3>${result}${fb}</div>
    <div class="panel"><h3>What ${esc(w.name)} did</h3><div class="tl">${tl || '<div class="muted small">Nothing yet.</div>'}${live ? '<div class="tl-i flat"><span class="tl-ic">…</span><span class="tl-tx muted">working…</span></div>' : ""}</div></div>
    ${tech}`;
}
WIRE.runs = () => {
  wireTrace();
  const c = $("cancelRun"); if (c) c.onclick = () => act(() => api(`/api/wf/runs/${c.dataset.id}/cancel`, {}), "Stopping");
  on("[data-fb]", "click", (b) => act(() => api(`/api/wf/runs/${S.runId}/feedback`, { rating: +b.dataset.fb, correction: ($("fbCorr") && $("fbCorr").value) || null }), "Thanks, recorded"));
  on("[data-corr]", "click", () => $("corrBox").classList.toggle("hidden"));
  document.querySelectorAll("[data-clamp]").forEach((el) => { const b = el.parentElement.querySelector("[data-more]"); if (el.scrollHeight <= el.clientHeight + 4) b.remove(); else b.onclick = () => { el.classList.toggle("open"); b.textContent = el.classList.contains("open") ? "Show less" : "Show more"; }; });
};

// ---- TRACE: agent graph + waterfall ----------------------------------------------------------------
// Kind -> categorical slot, fixed order (never cycled). Errors / guardrails use status colors + an icon.
const KIND = {
  model: { v: "--k-model", label: "Model call", ic: "◆" },
  tool: { v: "--k-tool", label: "Tool call", ic: "▸" },
  mcp: { v: "--k-mcp", label: "MCP tool (external)", ic: "⚙" },
  handoff: { v: "--k-handoff", label: "Hand-off to co-worker", ic: "⇄" },
  human: { v: "--k-human", label: "Waiting on a human", ic: "?" },
  wait: { v: "--k-wait", label: "Queued (model busy)", ic: "…" },
};
const kindOf = (s) => (s.kind === "tool" && s.name.includes("__") ? "mcp" : s.kind);
const fmtDur = (sec) => (sec < 1 ? `${Math.round(sec * 1000)} ms` : sec < 90 ? `${sec.toFixed(sec < 10 ? 1 : 0)} s` : `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`);
function tip(html, e) {
  let t = $("tip"); if (!t) { t = document.createElement("div"); t.id = "tip"; t.className = "tooltip"; document.body.appendChild(t); }
  if (!html) { t.style.display = "none"; return; }
  t.innerHTML = html; t.style.display = "block";
  const x = Math.min(e.clientX + 14, innerWidth - t.offsetWidth - 8), y = Math.min(e.clientY + 14, innerHeight - t.offsetHeight - 8);
  t.style.left = x + "px"; t.style.top = y + "px";
}
function spanMatches(s, focus) {
  if (!focus) return true;
  const [k, v] = focus.split(":");
  if (k === "agent") return s.worker === v;
  if (k === "model") return s.kind === "model" && s.name === v;
  if (k === "tools") return s.kind === "tool" && s.group === v;
  if (k === "human") return s.kind === "human";
  if (k === "policy") return s.kind === "blocked";
  return true;
}

function agentGraph(tr) {
  const g = tr.graph, nodeW = 168, nodeH = 54, gapY = 16;
  const cols = { human: [], agent: [], res: [] };
  g.nodes.forEach((n) => (n.kind === "human" ? cols.human : n.kind === "agent" ? cols.agent : cols.res).push(n));
  cols.agent.sort((a, b) => (a.depth ?? 0) - (b.depth ?? 0));
  const order = { model: 0, tool: 1, policy: 2 };
  cols.res.sort((a, b) => (order[a.kind] - order[b.kind]) || (b.calls - a.calls));
  // columns: human | co-workers by hand-off depth | models & tools
  const depths = [...new Set(cols.agent.map((n) => n.depth ?? 0))].sort((a, b) => a - b);
  const agentCols = depths.map((d) => cols.agent.filter((n) => (n.depth ?? 0) === d));
  const W = Math.max(900, 16 + nodeW + 90 + agentCols.length * (nodeW + 80) + 150 + nodeW + 16);
  const resX = W - nodeW - 16, firstAgentX = 16 + nodeW + 90;
  const colX = (i) => (agentCols.length === 1 ? (firstAgentX + resX - nodeW - 150) / 2 + 20 : firstAgentX + i * (nodeW + 80));
  const columns = [[16, cols.human], ...agentCols.map((c, i) => [colX(i), c]), [resX, cols.res]];
  const H = Math.max(...columns.map(([, c]) => c.length * (nodeH + gapY))) + 24;
  const pos = {};
  columns.forEach(([cx, list], ci) => {
    const total = list.length * nodeH + (list.length - 1) * gapY;
    // later agent columns sit lower, so hand-offs read top-left -> bottom-right
    const y0 = ci > 0 && ci < columns.length - 1 && agentCols.length > 1 ? Math.min(H - total - 12, (H - total) / 2 + (ci - 1) * 64) : (H - total) / 2;
    list.forEach((n, i) => (pos[n.id] = { x: cx, y: y0 + i * (nodeH + gapY), n }));
  });
  const ecol = { assigned: "var(--text-secondary)", model: "var(--k-model)", tool: "var(--k-tool)", handoff: "var(--k-handoff)", asks: "var(--k-human)", blocked: "var(--critical)" };
  const edges = g.edges.map((e, i) => {
    const a = pos[e.from], b = pos[e.to]; if (!a || !b) return "";
    let d, lx, ly;
    if ((e.kind === "handoff" || (a.n.kind === "agent" && b.n.kind === "agent")) && Math.abs(a.x - b.x) < 4) { // same column: arc on the left
      const x1 = a.x, y1 = a.y + nodeH / 2, y2 = b.y + nodeH / 2;
      d = `M${x1},${y1} C${x1 - 60},${y1} ${x1 - 60},${y2} ${x1},${y2}`; lx = x1 - 46; ly = (y1 + y2) / 2;
    } else if (e.kind === "asks") { // agent -> human: arc below the assigned edge
      const x1 = a.x, y1 = a.y + nodeH - 10, x2 = b.x + nodeW, y2 = b.y + nodeH - 10;
      d = `M${x1},${y1} C${x1 - 60},${y1 + 26} ${x2 + 60},${y2 + 26} ${x2},${y2}`; lx = (x1 + x2) / 2; ly = Math.max(y1, y2) + 16;
    } else {
      const x1 = a.x + nodeW, y1 = a.y + nodeH / 2, x2 = b.x, y2 = b.y + nodeH / 2, mx = (x1 + x2) / 2;
      d = `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`; lx = mx; ly = (y1 + y2) / 2 + (y2 - y1) * 0.18;
    }
    const w = Math.min(6, 1.5 + Math.log2(e.count + 1));
    const label = e.kind === "assigned" ? "assigned" : e.kind === "handoff" ? (e.count > 1 ? `hand-off ×${e.count}` : "hand-off") : e.kind === "asks" ? `asked ×${e.count}` : e.kind === "blocked" ? "blocked" : "";
    const info = `<b>${esc(a.n.label)} → ${esc(b.n.label)}</b><br>${esc(e.kind)} · ${e.count} call${e.count > 1 ? "s" : ""}${e.ms ? ` · ${fmtDur(e.ms / 1000)}` : ""}${e.tokens ? ` · ${e.tokens.toLocaleString()} tokens` : ""}${e.errors ? `<br><span style="color:var(--critical)">✕ ${e.errors} error(s)</span>` : ""}`;
    return `<g class="g-edge" data-tip="${esc(info)}"><path d="${d}" fill="none" stroke="${ecol[e.kind]}" stroke-width="${w}" stroke-opacity=".75" ${e.kind === "asks" ? 'stroke-dasharray="5 4"' : ""} marker-end="url(#arr-${e.kind})"/><path d="${d}" fill="none" stroke="transparent" stroke-width="14"/>
      ${label ? `<text x="${lx}" y="${ly - 4}" text-anchor="middle" class="g-elabel">${label}</text>` : ""}</g>`;
  }).join("");
  const nodes = Object.values(pos).map(({ x, y, n }) => {
    const stripe = n.kind === "model" ? "var(--k-model)" : n.kind === "tool" ? (n.mcp ? "var(--k-mcp)" : "var(--k-tool)") : n.kind === "human" ? "var(--k-human)" : n.kind === "policy" ? "var(--critical)" : color(n.label);
    const sub = n.kind === "agent" ? (n.depth ? "co-worker (hand-off)" : "co-worker") : n.kind === "human" ? "human" : n.kind === "policy" ? `${n.calls} blocked` :
      `${n.calls} call${n.calls > 1 ? "s" : ""} · ${fmtDur(n.ms / 1000)}${n.errors ? ` · ${n.errors} ✕` : ""}`;
    const tools = n.tools ? "<br>" + Object.entries(n.tools).sort((a, b) => b[1] - a[1]).map(([t, c]) => `${esc(t.replace(/^.*__/, ""))} ×${c}`).join("<br>") : "";
    const label = n.kind === "tool" && n.mcp ? `${n.label} (MCP)` : n.kind === "human" ? `You (${n.label})` : n.label;
    const focused = S.focus === n.id, dim = S.focus && !focused;
    return `<g class="g-node ${dim ? "dim" : ""} ${focused ? "focus" : ""}" data-focus="${esc(n.id)}" data-tip="${esc(`<b>${esc(label)}</b><br>${esc(sub)}${tools}<br><span class='muted'>click to highlight in the timeline</span>`)}">
      <rect x="${x}" y="${y}" width="${nodeW}" height="${nodeH}" rx="10" class="g-box"/>
      <rect x="${x}" y="${y + 8}" width="4" height="${nodeH - 16}" rx="2" fill="${stripe}"/>
      ${n.kind === "agent" ? `<rect x="${x + 12}" y="${y + 13}" width="28" height="28" rx="8" fill="${color(n.label)}"/><text x="${x + 26}" y="${y + 31}" text-anchor="middle" class="g-av">${esc(initials(n.label))}</text>` : ""}
      <text x="${x + (n.kind === "agent" ? 48 : 14)}" y="${y + 23}" class="g-label">${esc(label.length > 20 ? label.slice(0, 19) + "…" : label)}</text>
      <text x="${x + (n.kind === "agent" ? 48 : 14)}" y="${y + 40}" class="g-sub">${esc(sub)}</text></g>`;
  }).join("");
  const markers = Object.entries(ecol).map(([k, c]) => `<marker id="arr-${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L9,5 L0,9 z" fill="${c}"/></marker>`).join("");
  return `<svg class="agraph" viewBox="0 0 ${W} ${H}" width="100%" style="max-height:${H}px" role="img" aria-label="Agent graph"><defs>${markers}</defs>${edges}${nodes}</svg>`;
}

function timeBreakdown(tr) {
  const sums = {}; let total = 0;
  for (const s of tr.spans) {
    const k = kindOf(s); if (!KIND[k] || k === "handoff") continue;
    const d = Math.max(0, s.end - s.start); sums[k] = (sums[k] || 0) + d; total += d;
  }
  if (!total) return "";
  const keys = ["model", "tool", "mcp", "human", "wait"].filter((k) => sums[k] > 0);
  const segs = keys.map((k) => `<span class="tb-seg" style="flex:${sums[k]};background:var(${KIND[k].v})" data-tip="${esc(`<b>${KIND[k].label}</b><br>${fmtDur(sums[k])} · ${Math.round((100 * sums[k]) / total)}%`)}"></span>`).join("");
  const leg = keys.map((k) => `<span class="lg"><i style="background:var(${KIND[k].v})"></i>${KIND[k].label} <b>${fmtDur(sums[k])}</b> <span class="muted">${Math.round((100 * sums[k]) / total)}%</span></span>`).join("");
  return `<div class="tb">${segs}</div><div class="lgrow">${leg}</div>`;
}

function waterfall(tr) {
  const t0 = tr.start, span = Math.max(1, tr.end - t0);
  const showModel = S.showModel !== false;
  const rows = tr.spans.filter((s) => showModel || s.kind !== "model");
  // axis ticks: ~6 nice steps
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
  const step = steps.find((x) => span / x <= 7) || 3600;
  const ticks = []; for (let v = 0; v <= span; v += step) ticks.push(v);
  const axis = `<div class="wf-axis"><div class="wf-lab"></div><div class="wf-track">${ticks.map((v) => `<span class="wf-tick" style="left:${(100 * v) / span}%">${v < 60 ? v + "s" : Math.round(v / 60) + "m"}</span>`).join("")}</div><div class="wf-dur"></div></div>`;
  const body = rows.map((s) => {
    const k = kindOf(s), left = (100 * (s.start - t0)) / span, width = Math.max(0, (100 * (s.end - s.start)) / span);
    const dur = s.end - s.start, instant = dur < 0.001 && ["blocked", "guardrail", "error"].includes(s.kind);
    const dim = !spanMatches(s, S.focus) ? "dim" : "", sel = S.span === s.id ? "sel" : "";
    let icon, name, bar;
    if (s.kind === "agent") {
      icon = avatar(s.worker, "xs"); name = `<b>${esc(s.worker)}</b> <span class="muted">${s.attrs.kind === "delegated" ? `hand-off from ${esc(String(s.attrs.actor).replace(" (delegated)", ""))}` : `${esc(s.attrs.task_ref || "")} ${esc(runTitle({ task: s.label, kind: s.attrs.kind, task_ref: s.attrs.task_ref })[1].slice(0, 60))}`}</span>`;
      bar = `<span class="wf-bar agent ${s.status === "running" || s.status === "waiting_approval" ? "live" : ""}" style="left:${left}%;width:${Math.max(width, 0.4)}%"></span>`;
    } else if (instant) {
      const st = s.kind === "guardrail" ? "warning" : "critical";
      icon = `<span class="wf-ic" style="color:var(--${st})">${s.kind === "guardrail" ? "!" : "✕"}</span>`;
      name = `${esc(s.kind === "blocked" ? "Blocked: " + s.name : s.kind === "guardrail" ? "Guardrail: " + s.name.replace(/_/g, " ") : "Error")} <span class="muted">${esc(s.label.slice(0, 70))}</span>`;
      bar = `<span class="wf-mark" style="left:${left}%;background:var(--${st})"></span>`;
    } else {
      const meta = KIND[k] || KIND.tool;
      icon = `<span class="wf-ic" style="color:var(${meta.v})">${meta.ic}</span>`;
      const nm = k === "model" ? `${esc(s.name)} <span class="muted">${esc(s.label)}</span>` : k === "tool" || k === "mcp" ? `${esc(s.name.replace("__", " · "))} <span class="muted">${esc(s.label.slice(0, 60))}</span>` : `${esc(s.name)} <span class="muted">${esc(s.label.slice(0, 60))}</span>`;
      name = nm + (s.status === "error" ? ' <span style="color:var(--critical)">✕</span>' : "") + (s.status === "waiting" ? ' <span class="pill p-warn">waiting</span>' : "");
      bar = `<span class="wf-bar ${s.status === "waiting" ? "live" : ""}" style="left:${left}%;width:${width}%;background:var(${meta.v})"></span>`;
    }
    const tipTxt = `<b>${esc(s.kind === "agent" ? s.worker + " run" : s.name)}</b><br>${fmtDur(dur)} · starts at +${fmtDur(s.start - t0)}${s.attrs.prompt_tokens != null ? `<br>${s.attrs.prompt_tokens} prompt + ${s.attrs.completion_tokens} completion tokens` : ""}`;
    return `<div class="wf-row ${dim} ${sel} k-${s.kind}" data-span="${esc(s.id)}" data-tip="${esc(tipTxt)}">
      <div class="wf-lab" style="padding-left:${6 + s.depth * 16}px">${icon}<span class="wf-name">${name}</span></div>
      <div class="wf-track">${bar}</div><div class="wf-dur">${instant ? "" : fmtDur(dur)}</div></div>`;
  }).join("");
  return axis + `<div class="wf-body">${body}</div>`;
}

function spanDetail(tr) {
  const s = tr.spans.find((x) => x.id === S.span); if (!s) return `<div class="muted small">Click any row to see its inputs and outputs.</div>`;
  const a = s.attrs || {}, rows = [];
  const kv = (k, v) => rows.push(`<div class="sd-k">${k}</div><div>${v}</div>`);
  kv("What", `${esc(KIND[kindOf(s)]?.label || s.kind)} by <b>${esc(s.worker)}</b>`);
  kv("When", `+${fmtDur(s.start - tr.start)} · took ${fmtDur(s.end - s.start)}`);
  if (s.kind === "agent") { kv("Task", md(s.label)); if (a.final) kv("Result", `<div class="clampbox">${md(a.final)}</div>`); kv("Run", `<a class="link" href="#runs/${s.run}">open run →</a>`); }
  if (s.kind === "model") { kv("Tokens", `${a.prompt_tokens} in · ${a.completion_tokens} out`); if (a.tool_calls?.length) kv("Decided to call", a.tool_calls.map((t) => `<span class="kbd">${esc(t)}</span>`).join(" ")); if (a.text) kv("Said", `<div class="clampbox">${md(a.text)}</div>`); }
  if (s.kind === "tool") { kv("Input", `<pre class="pre">${esc(JSON.stringify(a.arguments, null, 2))}</pre>`); kv("Output", `<pre class="pre">${esc(a.output)}</pre>`); if (a.untrusted) kv("Trust", '<span class="pill p-warn">untrusted content in context</span>'); }
  if (s.kind === "handoff") { kv("Asked", md(a.task)); if (a.result) kv("Got back", `<div class="clampbox">${md(a.result)}</div>`); kv("Their run", `<a class="link" href="#runs/${a.child_run}">open →</a>`); }
  if (s.kind === "human") { if (a.question) kv("Question", md(a.question)); if (a.arguments && Object.keys(a.arguments).length) kv("Action", `<pre class="pre">${esc(JSON.stringify(a.arguments, null, 2))}</pre>`); kv("Outcome", a.decision ? `${esc(a.decision)}${a.by ? " by <b>" + esc(a.by) + "</b>" : ""}${a.answer ? ": " + esc(a.answer) : ""}` : "waiting"); }
  if (["blocked", "guardrail", "error"].includes(s.kind)) kv("Why", esc(s.label));
  return `<div class="sd">${rows.join("")}</div>`;
}

function traceView(tr) {
  const agents = tr.spans.filter((s) => s.kind === "agent").length;
  const models = tr.spans.filter((s) => s.kind === "model");
  const tokens = models.reduce((a, s) => a + (s.attrs.prompt_tokens || 0) + (s.attrs.completion_tokens || 0), 0);
  const tools = tr.spans.filter((s) => s.kind === "tool").length;
  const stat = (v, l) => `<div class="tstat"><div class="v">${v}</div><div class="l">${l}</div></div>`;
  return `<div class="panel"><div class="panel-h"><h2>How it happened</h2><span class="spacer"></span>${tr.live ? '<span class="pill p-info p-run"><span class="d"></span>live</span>' : ""}</div>
      <div class="tstats">${stat(fmtDur(tr.end - tr.start), "wall time")}${stat(agents, agents > 1 ? "co-workers" : "co-worker")}${stat(models.length, "model calls")}${stat(tools, "tool calls")}${stat(tokens.toLocaleString(), "tokens")}</div>
      <h3 style="margin-top:18px">Who talked to whom</h3>${agentGraph(tr)}
      ${S.focus ? `<div class="small muted">Highlighting <b>${esc(S.focus.split(":")[1])}</b> in the timeline · <button class="link" data-unfocus>clear</button></div>` : ""}
      <h3 style="margin-top:18px">Where the time went</h3>${timeBreakdown(tr)}</div>
    <div class="panel"><div class="panel-h"><h2>Timeline</h2><span class="spacer"></span>
        <label class="ctl small"><input type="checkbox" id="showModel" ${S.showModel !== false ? "checked" : ""}> model calls</label></div>
      <div class="lgrow" style="margin-bottom:8px">${Object.entries(KIND).filter(([k]) => tr.spans.some((x) => kindOf(x) === k)).map(([k, m]) => `<span class="lg"><i style="background:var(${m.v})"></i>${m.label}</span>`).join("")}<span class="lg"><i class="agent-i"></i>Co-worker run</span>${tr.spans.some((x) => ["blocked", "error"].includes(x.kind)) ? '<span class="lg"><b style="color:var(--critical)">✕</b> blocked / error</span>' : ""}${tr.spans.some((x) => x.kind === "guardrail") ? '<span class="lg"><b style="color:var(--warning)">!</b> guardrail</span>' : ""}</div>
      <div class="wf-grid"><div class="wf">${waterfall(tr)}</div><div class="wf-side">${spanDetail(tr)}</div></div></div>`;
}
function wireTrace() {
  const page = $("page");
  tip(null);
  const body = page.querySelector(".wf-body");
  if (body) { body.scrollTop = S.wfScroll || 0; body.addEventListener("scroll", () => (S.wfScroll = body.scrollTop)); }
  page.querySelectorAll("[data-tip]").forEach((el) => {
    el.addEventListener("mousemove", (e) => tip(el.dataset.tip, e));
    el.addEventListener("mouseleave", () => tip(null));
  });
  on("[data-focus]", "click", (el) => { S.focus = S.focus === el.dataset.focus ? null : el.dataset.focus; S.focusJump = !!S.focus; tip(null); refresh(true); });
  if (S.focusJump && body) {
    S.focusJump = false;
    const first = body.querySelector(".wf-row:not(.dim)");
    if (first) { body.scrollTop = first.offsetTop - body.offsetTop - 8; S.wfScroll = body.scrollTop; }
  }
  on("[data-unfocus]", "click", () => { S.focus = null; refresh(true); });
  on("[data-span]", "click", (el) => { S.span = el.dataset.span; refresh(true); });
  const sm = $("showModel"); if (sm) sm.onchange = () => { S.showModel = sm.checked; refresh(true); };
}

// ---- SCENARIOS ----------------------------------------------------------------------------------------
function apChecksPanel(D) {
  const suite = D.suites[0], run = suite && suite.status === "running";
  const hired = Object.values(D.subscribers).some((x) => x.length);
  return `<div class="panel scn"><div class="row"><h2 style="margin:0">Accounts payable</h2><span class="spacer"></span>${can("admin") && hired ? `<button class="btn sm" id="apRun" ${run ? "disabled" : ""}>${run ? "Running…" : "Run"}</button>` : ""}</div>
    <p class="muted" style="margin:6px 0 8px">Five invoices with a known right answer go through your invoice co-workers: a clean one, a duplicate, a price above the PO, changed bank details (fraud pattern) and one without a PO. Passing them is the evidence for giving an action more autonomy.</p>
    <div class="row tight" style="flex-wrap:wrap">${["duplicates", "3-way match", "payment fraud", "approval limits", "event triggers"].map((t) => `<span class="tag">${t}</span>`).join("")}</div>
    <div class="scn-res">${!hired ? '<div class="muted small">Hire the accounts-payable team first (Co-worker Studio → Source-to-Pay).</div>' : !suite ? '<div class="muted small">Not run yet.</div>'
      : run ? `<div class="muted small">Started ${ago(suite.started)}; each case runs on your local model, so this takes a while.</div>`
      : suite.status === "error" ? `<div class="err small">${esc(suite.error || "")}</div>`
      : `<div class="row tight">${pill(suite.passed === suite.results.length ? "completed" : "failed")}<b>${suite.passed}/${suite.results.length} passed</b><span class="spacer"></span><span class="muted small">${ago(suite.finished)}</span></div>
        <div class="cks">${suite.results.map((r) => `<div class="ck ${r.status === "passed" ? "ok" : "bad"}"><span class="ck-i">${r.status === "passed" ? "✓" : "✕"}</span><div><div>${esc(r.title)} <span class="muted small">→ ${esc(r.final_status.replace(/_/g, " "))}</span>${r.run ? ` <a class="link small" href="#runs/${r.run}">run</a>` : ""}</div>${r.status === "failed" ? `<div class="muted small">${r.checks.filter((c) => !c.pass).map((c) => esc(c.name + (c.detail ? " (" + c.detail + ")" : ""))).join(" · ")}</div>` : ""}</div></div>`).join("")}</div>`}</div></div>`;
}
async function pScenarios() {
  const d = await api("/api/wf/scenarios");
  const ap = await api("/api/wf/s2p");
  const running = d.suites.find((s) => s.status === "running");
  const resCard = (r) => {
    if (!r) return '<div class="muted small">Not run yet.</div>';
    const dur = r.finished ? fmtDur(r.finished - r.started) : "running…";
    const head = `<div class="row tight">${pill(r.status === "passed" ? "completed" : r.status === "running" ? "running" : r.status === "skipped" ? "expired" : "failed")}
        <b>${r.status === "passed" ? "Passed" : r.status === "failed" ? "Failed" : esc(r.status)}</b>${r.of ? `<span class="muted small">${r.score}/${r.of} checks</span>` : ""}<span class="spacer"></span>
        <span class="muted small">${ago(r.started)} · ${dur}${r.tokens ? " · " + r.tokens.toLocaleString() + " tokens" : ""}</span></div>`;
    const checks = (r.checks || []).map((c) => `<div class="ck ${c.pass ? "ok" : c.must ? "bad" : "soft"}"><span class="ck-i">${c.pass ? "✓" : "✕"}</span><div><div>${esc(c.name)}${c.must ? "" : ' <span class="muted small">(nice to have)</span>'}</div>${c.detail ? `<div class="muted small mono">${esc(c.detail)}</div>` : ""}</div></div>`).join("");
    const hum = (r.human || []).length ? `<details data-k="h_${r.id}"><summary class="small">Scripted human: ${r.human.length} decision${r.human.length > 1 ? "s" : ""}</summary>${r.human.map((h) => `<div class="small" style="margin:4px 0">${h.type === "answered" ? `<b>Answered</b> “${esc(h.question.slice(0, 140))}” → ${esc(h.answer)}` : `<b>${esc(h.type)}</b> ${esc(h.tool)} ${esc(JSON.stringify(h.arguments).slice(0, 140))}`}</div>`).join("")}</details>` : "";
    const links = r.run ? `<div class="row tight" style="margin-top:10px"><a class="btn sm" href="#runs/${r.run}/trace">Open trace</a><a class="btn sm" href="#runs/${r.run}">Open run</a>${r.project ? `<a class="link small" href="#code">code: ${esc(r.project)}</a>` : ""}</div>` : "";
    return head + (r.error ? `<div class="err small">${esc(r.error)}</div>` : "") + `<div class="cks">${checks}</div>` + hum + links;
  };
  const cards = d.scenarios.map((s) => {
    const live = running && running.keys.includes(s.key) ? (running.results.find((r) => r && r.scenario === s.key) || null) : null;
    const r = live || s.last;
    return `<div class="panel scn">
      <div class="row"><h2 style="margin:0">${esc(s.title)}</h2><span class="spacer"></span>${s.unavailable ? `<span class="pill p-warn">${esc(s.unavailable)}</span>` : can("workers:admin") ? `<button class="btn sm" data-scn="${s.key}" ${running ? "disabled" : ""}>Run</button>` : ""}</div>
      <p class="muted" style="margin:6px 0 8px">${esc(s.story)}</p>
      <div class="row tight" style="flex-wrap:wrap">${s.tests.map((t) => `<span class="tag">${esc(t)}</span>`).join("")}</div>
      <div class="scn-res">${resCard(r)}</div></div>`;
  }).join("");
  const hist = d.suites.map((s) => `<tr><td>${ago(s.started)}</td><td>${pill(s.status === "done" ? "completed" : s.status)}</td>
      <td>${s.results.filter(Boolean).map((r) => `<span class="ckdot ${r.status}" title="${esc(r.title)}: ${esc(r.status)}">${r.status === "passed" ? "✓" : r.status === "running" ? "…" : "✕"}</span>`).join("")}</td>
      <td>${s.total != null ? `${s.passed}/${s.total}` : `${s.results.filter((r) => r && r.status === "passed").length}/${s.keys.length}`}</td>
      <td class="small muted">${Object.keys(s.models || {}).join(", ") || "–"}</td><td class="small">${s.finished ? fmtDur(s.finished - s.started) : "running…"}</td></tr>`).join("");
  const prog = running ? `<div class="panel" style="border-color:var(--k-model)"><div class="row"><span class="pill p-info p-run"><span class="d"></span>running</span>
      <b>Scenario suite</b><span class="muted small">${running.results.filter((r) => r && r.status !== "running").length} of ${running.keys.length} done · started ${ago(running.started)}</span><span class="spacer"></span>
      <button class="btn sm danger" data-cancel-suite="${running.id}">Stop</button></div></div>` : "";
  return `<div class="phead"><div><h1>Scenarios</h1><div class="sub">Realistic tasks your co-workers run end to end on the real model, graded by checks they never see.
      A scripted human answers questions and approvals so every run is repeatable. Re-run after changing a model, prompt or permission to see what got better or worse.</div></div>
      <span class="spacer"></span>${can("workers:admin") ? `<button class="btn primary" data-scn="" ${running ? "disabled" : ""}>Run all ${d.scenarios.length}</button>` : ""}</div>
    ${prog}<div class="scn-grid">${apChecksPanel(ap)}${cards}</div>
    ${hist ? `<div class="panel"><h3>History</h3><table><tr><th>Started</th><th>Status</th><th>Scenarios</th><th>Passed</th><th>Models</th><th>Took</th></tr>${hist}</table></div>` : ""}`;
}
WIRE.scenarios = () => {
  const ap = $("apRun"); if (ap) ap.onclick = () => act(() => api("/api/wf/s2p/checks", {}), "Accounts payable checks started");
  on("[data-scn]", "click", (b) => act(() => api("/api/wf/scenarios/run", { keys: b.dataset.scn ? [b.dataset.scn] : [] }), "Started"));
  on("[data-cancel-suite]", "click", (b) => act(() => api(`/api/wf/scenarios/suites/${b.dataset.cancelSuite}/cancel`, {}), "Stopping"));
};

// ---- TEAM: who may hand work to whom -----------------------------------------------------------------
function teamGraph(workers, pairs) {
  const n = workers.length; if (!n) return "";
  const W = 460, H = 360, cx = W / 2, cy = H / 2, R = n === 1 ? 0 : Math.min(140, 60 + n * 18);
  const pos = {}; workers.forEach((w, i) => { const a = -Math.PI / 2 + (2 * Math.PI * i) / n; pos[w.id] = [cx + R * Math.cos(a), cy + R * Math.sin(a)]; });
  const set = new Set(pairs.map((p) => p.join(">")));
  const edges = pairs.map(([a, b]) => {
    if (!pos[a] || !pos[b]) return "";
    const [x1, y1] = pos[a], [x2, y2] = pos[b], two = set.has(`${b}>${a}`);
    const dx = x2 - x1, dy = y2 - y1, L = Math.hypot(dx, dy) || 1, ux = dx / L, uy = dy / L;
    const off = two ? 7 : 0, ox = -uy * off, oy = ux * off;           // two-way pairs: two parallel arrows
    const sx = x1 + ux * 30 + ox, sy = y1 + uy * 30 + oy, ex = x2 - ux * 34 + ox, ey = y2 - uy * 34 + oy;
    return `<line x1="${sx}" y1="${sy}" x2="${ex}" y2="${ey}" stroke="var(--k-handoff)" stroke-width="2" marker-end="url(#tarr)"/>`;
  }).join("");
  const nodes = workers.map((w) => { const [x, y] = pos[w.id]; return `<g><circle cx="${x}" cy="${y}" r="24" fill="${color(w.name)}" ${w.status !== "active" ? 'opacity=".45"' : ""}/><text x="${x}" y="${y + 5}" text-anchor="middle" class="g-av" style="font-size:13px">${esc(initials(w.name))}</text>
      <text x="${x}" y="${y + 42}" text-anchor="middle" class="g-label" style="font-size:12px">${esc(w.name)}${w.status !== "active" ? " (" + w.status + ")" : ""}</text></g>`; }).join("");
  return `<svg class="agraph" viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px" role="img" aria-label="Team hand-off graph"><defs><marker id="tarr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="var(--k-handoff)"/></marker></defs>${edges}${nodes}</svg>`;
}
async function pTeam() {
  const [t, runs] = await Promise.all([api("/api/wf/team"), api("/api/wf/runs?limit=80")]);
  if (!S.teamDraft || S.teamDraftFor !== JSON.stringify([t.mode, t.pairs])) { S.teamDraft = { mode: t.mode, pairs: t.pairs.map((p) => [...p]) }; S.teamDraftFor = JSON.stringify([t.mode, t.pairs]); }
  const d = S.teamDraft, adm = can("workers:admin"), ws = t.workers;
  const eff = d.mode === "all" ? ws.flatMap((a) => ws.filter((b) => b.id !== a.id).map((b) => [a.id, b.id])) : d.mode === "none" ? [] : d.pairs;
  const has = (a, b) => eff.some((p) => p[0] === a && p[1] === b);
  const dirty = JSON.stringify([d.mode, [...d.pairs].sort()]) !== JSON.stringify([t.mode, [...t.pairs].sort()]) && !(d.mode !== "custom" && d.mode === t.mode);
  const modeCard = (m, title, sub) => `<label class="mode ${d.mode === m ? "on" : ""}"><input type="radio" name="tmode" value="${m}" ${d.mode === m ? "checked" : ""} ${adm ? "" : "disabled"}><div><b>${title}</b><div class="muted small">${sub}</div></div></label>`;
  const matrix = ws.length < 2 ? '<div class="muted">Add at least two co-workers.</div>' : `<table class="mx"><tr><th class="small muted">can hand work to →</th>${ws.map((b) => `<th title="${esc(b.role)}">${avatar(b.name, "sm")} ${esc(b.name)}</th>`).join("")}</tr>
    ${ws.map((a) => `<tr><th>${avatar(a.name, "sm")} ${esc(a.name)}</th>${ws.map((b) => a.id === b.id ? '<td class="self">–</td>' : `<td><input type="checkbox" data-pair="${a.id}>${b.id}" ${has(a.id, b.id) ? "checked" : ""} ${adm && d.mode === "custom" ? "" : "disabled"}></td>`).join("")}</tr>`).join("")}</table>`;
  const recent = runs.filter((r) => r.kind === "delegated").slice(0, 8).map((r) => `<a class="ri" href="#runs/${r.id}/trace" style="display:flex;gap:8px;align-items:center">${avatar(String(r.actor).replace(" (delegated)", ""), "sm")}<span>→</span>${avatar(wname(r.parent), "sm")}<span class="small" style="flex:1">${esc(String(r.actor).replace(" (delegated)", ""))} → <b>${esc(wname(r.parent))}</b> · ${esc(runTitle(r)[1].replace(/^Hand-off: /, ""))}</span><span class="muted small">${ago(r.started)}</span>${pill(r.status)}</a>`).join("");
  return `<div class="phead"><div><h1>Team</h1><div class="sub">Decide which co-workers may hand work to each other. A hand-off runs under the receiver's own permissions, is audited, and shows up in the trace graph.</div></div></div>
    <div class="grid" style="grid-template-columns:minmax(0,1fr) 480px;gap:16px;align-items:start">
      <div class="stack"><div class="panel"><h3>Who can talk to whom</h3><div class="modes">
        ${modeCard("all", "Everyone", "Any co-worker can hand work to any other, including new ones.")}
        ${modeCard("custom", "Only the pairs I choose", "Tick who may hand work to whom (one direction per box).")}
        ${modeCard("none", "Nobody", "Co-workers work alone; use Workflows to chain them.")}</div>
        <div style="margin-top:14px">${matrix}</div>
        ${adm ? `<div class="row" style="margin-top:14px"><button class="btn primary" id="tSave" ${dirty ? "" : "disabled"}>Save team rules</button>${dirty ? '<span class="muted small">Unsaved changes</span>' : `<span class="muted small">${t.updated ? `Saved by ${esc(t.updated_by)} ${ago(t.updated)}` : ""}</span>`}<span class="err" id="tErr"></span></div>` : ""}</div>
        <div class="panel"><h3>Recent hand-offs</h3>${recent || '<div class="muted small">None yet.</div>'}</div></div>
      <div class="panel"><h3>Hand-off map</h3>${teamGraph(ws, eff)}<div class="muted small">${eff.length} allowed hand-off${eff.length === 1 ? "" : "s"} between ${ws.length} co-workers. Arrows point from the asker to the helper.</div></div></div>`;
}
WIRE.team = () => {
  const d = S.teamDraft;
  on("input[name=tmode]", "change", (el) => { d.mode = el.value; if (d.mode === "custom" && !d.pairs.length) d.pairs = []; S.last = ""; refresh(true); });
  on("[data-pair]", "change", (el) => { const [a, b] = el.dataset.pair.split(">"); d.pairs = d.pairs.filter((p) => !(p[0] === a && p[1] === b)); if (el.checked) d.pairs.push([a, b]); refresh(true); });
  const s = $("tSave"); if (s) s.onclick = async () => { try { await api("/api/wf/team", { mode: d.mode, pairs: d.mode === "custom" ? d.pairs : [] }, "PUT"); S.teamDraft = null; toast("Team rules saved"); refresh(true); } catch (e) { $("tErr").textContent = e.message; } };
};

// ---- WORKFLOWS ---------------------------------------------------------------------------------------
// ---- KNOWLEDGE: governed team knowledge graph ------------------------------------------------------
const KG_TYPE = { coworker: ["Co-worker", "var(--k-model)"], person: ["Person", "var(--k-human)"], team: ["Person", "var(--k-human)"],
  project: ["Project / system", "var(--k-tool)"], component: ["Project / system", "var(--k-tool)"], tool: ["Project / system", "var(--k-tool)"],
  vendor: ["Vendor / customer", "var(--k-handoff)"], customer: ["Vendor / customer", "var(--k-handoff)"],
  policy: ["Policy / decision", "var(--k-wait)"], decision: ["Policy / decision", "var(--k-wait)"],
  category: ["Category / metric", "var(--k-mcp)"], metric: ["Category / metric", "var(--k-mcp)"] };
const kgType = (t) => KG_TYPE[t] || ["Other", "var(--text-secondary)"];
const TRUST = { confirmed: ["confirmed", "p-good", "A human stated or approved this"], inferred: ["inferred", "p-info", "Concluded by a co-worker; not yet confirmed"],
  untrusted: ["unverified", "p-bad", "Came from outside content (email, web); never used until a human confirms it"] };
const trustPill = (t) => `<span class="pill ${TRUST[t][1]}" title="${TRUST[t][2]}"><span class="d"></span>${TRUST[t][0]}</span>`;
function factSource(f) {
  const s = f.source || {};
  if (s.kind === "run") return `<a class="link" href="#runs/${esc(s.ref)}">${esc(s.worker || "a run")}'s run</a>`;
  if (s.kind === "human") return `added by ${esc(s.ref)}`;
  if (s.kind === "mistake") return `<a class="link" href="#learning">fix for a mistake</a>`;
  if (s.kind === "system") return "from the workforce setup";
  return esc(s.kind || "?");
}
// whose knowledge / learning a page shows: everyone, the shared team layer, or one co-worker
function whoBar(base, sel, items) {
  const a = (id, inner, on) => `<a class="who ${on ? "on" : ""}" href="#${base}${id ? "/" + id : ""}">${inner}</a>`;
  return `<div class="whobar">${items.map((x) => a(x.id, `${x.icon || (x.name && x.id && x.id !== "team" ? avatar(x.name, "xs") : "")}<span>${esc(x.label || x.name)}</span>${x.n != null ? `<span class="n">${x.n}</span>` : ""}`, (sel || null) === (x.id || null))).join("")}</div>`;
}
function scopeTag(f) {
  return f.scope === "team" ? '<span class="pill p-team">Team</span>' : `<span class="pill p-own" title="Only ${esc(f.scope_name)} uses this">${esc(f.scope_name)}'s own</span>`;
}
function kgLayout(nodes, edges, W, H) {
  S.kgPos ||= {};
  const P = S.kgPos, ids = nodes.map((n) => n.id);
  ids.forEach((id, i) => { if (!P[id]) { const a = (i / Math.max(1, ids.length)) * Math.PI * 2 + i * 0.37; P[id] = { x: W / 2 + Math.cos(a) * W * 0.3, y: H / 2 + Math.sin(a) * H * 0.3 }; } });
  const fresh = ids.filter((id) => !P[id].settled).length;
  const iters = fresh ? 260 : 0;
  for (let it = 0; it < iters; it++) {
    const F = Object.fromEntries(ids.map((id) => [id, { x: 0, y: 0 }]));
    for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++) {
      const a = P[ids[i]], b = P[ids[j]]; let dx = a.x - b.x, dy = a.y - b.y; const d2 = Math.max(dx * dx + dy * dy, 100), d = Math.sqrt(d2);
      const f = 9000 / d2; dx /= d; dy /= d; F[ids[i]].x += dx * f; F[ids[i]].y += dy * f; F[ids[j]].x -= dx * f; F[ids[j]].y -= dy * f;
    }
    edges.forEach((e) => { const a = P[e.subject], b = P[e.object]; if (!a || !b) return; const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1, f = (d - 130) * 0.02;
      F[e.subject].x += (dx / d) * f; F[e.subject].y += (dy / d) * f; F[e.object].x -= (dx / d) * f; F[e.object].y -= (dy / d) * f; });
    const cool = 1 - it / iters;
    ids.forEach((id) => { const p = P[id]; p.x += Math.max(-12, Math.min(12, F[id].x + (W / 2 - p.x) * 0.004)) * cool; p.y += Math.max(-12, Math.min(12, F[id].y + (H / 2 - p.y) * 0.006)) * cool;
      p.x = Math.max(70, Math.min(W - 70, p.x)); p.y = Math.max(30, Math.min(H - 30, p.y)); });
  }
  ids.forEach((id) => (P[id].settled = true));
  return P;
}
function kgGraph(k) {
  const W = 900, H = 460, P = kgLayout(k.nodes, k.edges, W, H), focus = S.kgFocus;
  const near = new Set(focus ? k.edges.flatMap((e) => (e.subject === focus || e.object === focus ? [e.subject, e.object] : [])) : []);
  const dim = (id) => (focus && id !== focus && !near.has(id) ? " dim" : "");
  const edges = k.edges.map((e) => { const a = P[e.subject], b = P[e.object]; if (!a || !b) return "";
    const cls = e.status === "proposed" ? "e-prop" : e.trust === "inferred" ? "e-inf" : "e-conf";
    const on = focus && (e.subject === focus || e.object === focus);
    return `<g class="kge${focus && !on ? " dim" : ""}"><line class="${cls}" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}"/>${on ? `<text x="${(a.x + b.x) / 2}" y="${(a.y + b.y) / 2 - 5}" class="kgel">${esc(e.relation)}</text>` : ""}</g>`; }).join("");
  const nodes = k.nodes.map((n) => { const p = P[n.id], [lab, col] = kgType(n.type), r = Math.min(16, 6 + Math.sqrt(n.degree) * 2.5);
    return `<g class="kgn${dim(n.id)}${n.id === focus ? " sel" : ""}" data-node="${n.id}" transform="translate(${p.x},${p.y})"><circle r="${r + 6}" class="hit"/><circle r="${r}" style="fill:${col}"/>
      <text y="${r + 13}" class="kgnl">${esc(n.name.length > 22 ? n.name.slice(0, 21) + "…" : n.name)}</text><title>${esc(n.name)} · ${lab} · ${n.degree} fact${n.degree === 1 ? "" : "s"}</title></g>`; }).join("");
  const types = [...new Set(k.nodes.map((n) => kgType(n.type)[0]))];
  const legend = types.map((t) => { const col = Object.values(KG_TYPE).find((x) => x[0] === t)?.[1] || "var(--text-secondary)"; return `<span><i style="background:${col}"></i>${t}</span>`; }).join("")
    + '<span class="lg-sep"></span><span><b class="ln conf"></b>confirmed</span><span><b class="ln inf"></b>inferred</span><span><b class="ln prop"></b>awaiting review</span>';
  return `<div class="kg-legend">${legend}</div><div class="kg-wrap"><svg id="kgSvg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">${edges}${nodes}</svg></div>`;
}
function factRow(f, actions = true) {
  return `<div class="fact"><div class="fact-s">${esc(f.sentence)}</div>
    <div class="fact-m">${f.scope ? scopeTag(f) : ""}${trustPill(f.trust)}${f.status === "proposed" ? ' <span class="pill p-warn"><span class="d"></span>awaiting review</span>' : ""}
      <span class="muted small">${factSource(f)}${f.seen > 1 ? ` · seen ${f.seen}×` : ""} · ${ago(f.updated)}${f.data_class === "confidential" ? " · confidential" : ""}</span>
      <span class="spacer"></span>${actions && can("approve") ? `${f.scope && f.scope !== "team" && f.status === "active" ? `<button class="btn sm ghost" data-fr="${f.id}:share" title="Every co-worker cleared for its data class will use it">Share with team</button>` : ""}${f.trust !== "confirmed" ? `<button class="btn sm" data-fr="${f.id}:confirm">Confirm</button>` : ""}<button class="btn sm ghost" data-fr="${f.id}:${f.status === "proposed" ? "reject" : "retire"}">${f.status === "proposed" ? "Reject" : "Retire"}</button>` : ""}</div></div>`;
}
async function pKnowledge(arg) {
  if (document.activeElement && document.activeElement.closest && document.activeElement.closest("#kgPage input, #kgPage select")) return null;
  const q = S.kgQ || "", scope = arg || "";
  const k = await api(`/api/wf/knowledge?${new URLSearchParams({ q, scope })}`);
  S.kg = k;
  const me = k.scopes.find((x) => x.id === scope && x.id !== "team");
  const team = k.scopes.find((x) => x.id === "team");
  const who = whoBar("knowledge", scope || null, [{ id: null, label: "Everyone" }, { id: "team", label: "Shared with the team", icon: '<span class="who-ic">◎</span>', n: team.facts },
    ...k.scopes.filter((x) => x.id !== "team").map((x) => ({ id: x.id, name: x.name, n: x.own }))]);
  const share = (k.share || []).map((f) => `<div class="kg-rev">${factRow(f)}<div class="conflict ok">${[f.scope_name, ...f.twin_names].map(esc).join(" and ")} learned this separately. Share it so every co-worker uses it.</div></div>`).join("");
  const st = k.stats, byId = Object.fromEntries(k.facts.map((f) => [f.id, f]));
  const focusN = S.kgFocus && k.nodes.find((n) => n.id === S.kgFocus);
  const shown = focusN ? k.facts.filter((f) => f.subject === S.kgFocus || f.object === S.kgFocus) : k.facts;
  const review = k.review.map((f) => `<div class="kg-rev">${factRow(f)}${(f.conflicts || []).length ? `<div class="conflict">Contradicts: ${(f.conflicts).map((c) => `“${esc((byId[c] || k.review.find((x) => x.id === c) || { sentence: c }).sentence)}”`).join(", ")}. Confirm the right one; the other is retired.</div>` : ""}</div>`).join("");
  const sub = me ? `What ${esc(me.name)} knows: ${me.own} fact${me.own === 1 ? "" : "s"} from its own work, plus ${team.facts} shared with the whole team. Other co-workers' experience stays theirs until you share it.`
    : scope === "team" ? "Facts every co-worker uses (if cleared for their data class): ones you added, the workforce setup, and facts you shared from a co-worker's own knowledge."
    : "Each co-worker builds its own knowledge from its own work and also uses what is shared with the team. Every fact shows where it came from and whether a human confirmed it; facts from outside content wait for your review.";
  return `<div id="kgPage"><div class="phead"><div><h1 class="h-who">${me ? `${avatar(me.name)}<span>${esc(me.name)}'s knowledge</span>` : "Knowledge"}</h1><div class="sub">${sub}</div></div>
      <span class="spacer"></span>${can("admin") ? `<label class="tgl" title="After each finished run, extract durable facts with the model"><input type="checkbox" id="kgAuto" ${k.auto_learn ? "checked" : ""}> Learn from finished work</label>` : ""}
      ${can("approve") ? '<button class="btn primary" id="kgAdd">+ Add a fact</button>' : ""}</div>
    ${who}
    <div class="stats">
      <div class="stat"><div class="l">${me ? "Facts it uses" : "Facts"}</div><div class="v">${st.facts}</div><div class="h">${me ? `${st.own} its own · ${st.team} team` : `${st.team} shared with the team · ${st.nodes} things`}</div></div>
      <div class="stat"><div class="l">Confirmed by a human</div><div class="v">${st.confirmed}</div><div class="h">${st.inferred} inferred by co-workers</div></div>
      <div class="stat ${st.proposed + st.conflicts ? "warn" : ""}"><div class="l">Waiting for review</div><div class="v">${st.proposed + st.conflicts}</div><div class="h">${st.proposed} proposed · ${st.conflicts} contradictions</div></div>
      <div class="stat"><div class="l">Learned from</div><div class="v">${st.learned_runs}</div><div class="h">finished runs</div></div></div>
    ${review ? `<div class="panel"><div class="panel-h"><h2>Needs your review</h2><span class="muted small">unverified facts and contradictions are never used until you decide</span></div>${review}</div>` : ""}
    ${share ? `<div class="panel"><div class="panel-h"><h2>Worth sharing with the team</h2><span class="muted small">learned independently by more than one co-worker</span></div>${share}</div>` : ""}
    <div class="panel"><div class="panel-h"><h2>Knowledge graph</h2>${focusN ? `<span class="muted small">focused on <b>${esc(focusN.name)}</b></span><button class="btn sm ghost" id="kgClear">Show all</button>` : '<span class="muted small">click a node to focus on it</span>'}
      <span class="spacer"></span><input id="kgQ" placeholder="Search facts…" value="${esc(q)}" style="width:220px"></div>
      ${k.nodes.length ? kgGraph(k) : '<div class="empty"><div class="big">Nothing learned yet</div><p>Facts appear here as co-workers finish work, when you answer their questions, and when you fix mistakes on the Learning page.</p></div>'}</div>
    <div class="panel"><div class="panel-h"><h2>${focusN ? "Facts about " + esc(focusN.name) : q ? "Matching facts" : "All facts"}</h2><span class="muted small">${shown.length}</span></div>
      ${shown.map((f) => factRow(f)).join("") || '<div class="muted small">No facts.</div>'}</div></div>`;
}
WIRE.knowledge = () => {
  on("[data-node]", "click", (el) => { S.kgFocus = S.kgFocus === el.dataset.node ? null : el.dataset.node; refresh(true); });
  const c = $("kgClear"); if (c) c.onclick = () => { S.kgFocus = null; refresh(true); };
  const q = $("kgQ"); if (q) q.onkeydown = (e) => { if (e.key === "Enter") { S.kgQ = q.value.trim(); S.kgFocus = null; q.blur(); refresh(true); } };
  on("[data-fr]", "click", (b) => { const [id, d] = b.dataset.fr.split(":"); act(() => api(`/api/wf/knowledge/facts/${id}/review`, { decision: d }), { confirm: "Confirmed", reject: "Rejected", retire: "Retired", share: "Shared with the team" }[d]); });
  const a = $("kgAuto"); if (a) a.onchange = () => act(() => api("/api/wf/learning/settings", { auto_learn: a.checked }), a.checked ? "Learning from finished work" : "Automatic learning off");
  const add = $("kgAdd"); if (add) add.onclick = () => {
    const sc = S.kg.scopes.filter((x) => x.id !== "team"), cur = S.arg && S.arg !== "team" ? S.arg : "team";
    modal(`<h2 style="margin-top:0">Add a fact</h2><div class="muted small">Facts you add are confirmed. Give one to a single co-worker, or to the whole team (every co-worker cleared for its data class).</div>
      <div class="row tight" style="margin-top:12px"><label class="fl" style="flex:1">Subject<input id="fS" placeholder="e.g. Udemy"></label><label class="fl" style="flex:1">Relation<input id="fR" placeholder="e.g. is categorised as"></label><label class="fl" style="flex:1">Object<input id="fO" placeholder="e.g. Training"></label></label></div>
      <label class="fl">As a sentence (optional)<input id="fT" placeholder="Udemy purchases are categorised as Training."></label>
      <label class="fl">Who knows it<select id="fW"><option value="team">The whole team</option>${sc.map((x) => `<option value="${x.id}" ${x.id === cur ? "selected" : ""}>Only ${esc(x.name)}</option>`).join("")}</select></label>
      <label class="fl">Data class<select id="fD"><option value="internal">Internal</option><option value="public">Public</option><option value="confidential">Confidential</option></select></label>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="fGo">Add fact</button><button class="btn ghost" data-close>Cancel</button><span class="err" id="fErr"></span></div>`);
    $("fGo").onclick = async () => { try { await api("/api/wf/knowledge/facts", { subject: $("fS").value, relation: $("fR").value, object: $("fO").value, sentence: $("fT").value, data_class: $("fD").value, scope: $("fW").value }); closeModal(); toast("Fact added"); refresh(true); } catch (e) { $("fErr").textContent = e.message; } };
  };
};

// ---- LEARNING: mistakes -> fixes -> lessons -> training ------------------------------------------------
const SRC_ICON = { rejected: "✕", review: "◧", failed: "!", budget: "◷", scenario: "✓", correction: "✎", thumbs_down: "▽" };
function mistakeCard(m, L) {
  const d = m.diagnosis, cat = (S.mkEdit[m.id] || {}).category || d?.category;
  const ed = S.mkEdit[m.id] || {};
  const val = (k, dv) => esc(ed[k] ?? dv ?? "");
  const f = { ...(d?.fact || {}), ...(ed.fact || {}) };
  const repeat = d?.repeat_of ? L.lessons.find((l) => l.id === d.repeat_of) : null;
  let body = '<div class="muted small">Working out what went wrong…</div>';
  if (d) {
    body = `<div class="mk-diag"><b>${esc(d.title || L.sources[m.source])}</b>${d.explanation ? `<div class="muted small">${esc(d.explanation)}</div>` : ""}</div>
      ${repeat ? `<div class="conflict">This repeats a lesson ${esc(m.worker_name)} already has (“${esc(repeat.text)}”). The reminder is not enough: this behaviour is a good candidate for training.</div>` : ""}
      ${m.status === "new" && can("approve") ? `<div class="mk-fix"><label class="fl small">Cause<select data-mk="${m.id}" data-k="category">${Object.entries(L.categories).map(([k, v]) => `<option value="${k}" ${k === cat ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        ${cat === "fact" ? `<div class="row tight">${["subject", "relation", "object"].map((k) => `<label class="fl small" style="flex:1">${k}<input data-mk="${m.id}" data-k="fact.${k}" value="${esc(f[k] || "")}"></label>`).join("")}</div><label class="fl small">Sentence<input data-mk="${m.id}" data-k="fact.sentence" value="${esc(f.sentence || "")}"></label><label class="tgl small"><input type="checkbox" data-mk="${m.id}" data-k="share" ${ed.share ? "checked" : ""}> Share with the whole team, not only ${esc(m.worker_name)}</label><div class="muted small">Goes into ${esc(m.worker_name)}'s knowledge as a confirmed fact.</div>`
        : cat === "behavior" ? `<label class="fl small">Lesson for ${esc(m.worker_name)}<textarea data-mk="${m.id}" data-k="lesson" rows="2">${val("lesson", d.lesson)}</textarea></label><div class="muted small">Added to ${esc(m.worker_name)}'s instructions from the next run, and becomes training data once it works.</div>`
        : `<label class="fl small">What to change<textarea data-mk="${m.id}" data-k="advice" rows="2">${val("advice", d.advice)}</textarea></label><div class="muted small">A note for the owner: <a class="link" href="#workers/${m.parent}">open ${esc(m.worker_name)}'s settings</a>.</div>`}
        <div class="row tight" style="margin-top:8px"><button class="btn sm primary" data-apply="${m.id}">Apply fix</button><button class="btn sm ghost" data-dismiss="${m.id}">Not a mistake</button><button class="btn sm ghost" data-rediag="${m.id}" title="Ask the model again">Re-diagnose</button></div></div>`
      : m.fix ? `<div class="mk-done">✓ ${{ fact: m.fix.scope === "team" ? "Fact shared with the team" : `Fact added to ${esc(m.worker_name)}'s knowledge`, lesson: "Lesson added", setup: "Owner note" }[m.fix.kind]}: ${esc(m.fix.text)} <span class="muted small">by ${esc(m.fixed_by || "")}</span></div>` : `<div class="muted small">Dismissed${m.note ? ": " + esc(m.note) : ""}</div>`}`;
  }
  return `<div class="mk ${m.status}" data-mkc="${m.id}"><div class="row tight"><span class="mk-ic">${SRC_ICON[m.source] || "•"}</span>${avatar(m.worker_name || "?", "sm")}<b>${esc(m.worker_name)}</b><span class="muted small">${esc(L.sources[m.source])}${m.task_ref ? ` · <span class="kbd">${esc(m.task_ref)}</span>` : ""}</span><span class="spacer"></span>${m.run ? `<a class="link small" href="#runs/${m.run}">open run</a>` : ""}<span class="muted small">${ago(m.created)}</span></div>
    <details class="more" data-k="mke_${m.id}"><summary>What happened</summary><pre class="pre">${esc(m.evidence)}</pre></details>${body}</div>`;
}
function weekChart(weeks) {
  const W = 360, H = 120, max = Math.max(1, ...weeks.map((w) => w.count)), bw = W / weeks.length;
  const bars = weeks.map((w, i) => { const h = (w.count / max) * (H - 24), hr = (w.repeat / max) * (H - 24), x = i * bw + 6, wd = bw - 12;
    const lab = new Date(w.start * 1000 + 86400000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
    return `<g><title>Week of ${lab}: ${w.count} mistake${w.count === 1 ? "" : "s"}, ${w.repeat} repeat${w.repeat === 1 ? "" : "s"}</title><rect class="hitbar" x="${i * bw}" y="0" width="${bw}" height="${H}"/>
      ${w.count ? `<rect x="${x}" y="${H - 18 - h}" width="${wd}" height="${Math.max(0, h - hr - (hr ? 2 : 0))}" rx="3" style="fill:var(--k-model)"/>` : ""}
      ${w.repeat ? `<rect x="${x}" y="${H - 18 - hr}" width="${wd}" height="${hr}" rx="3" style="fill:var(--k-handoff)"/>` : ""}
      ${i % 2 === 1 || i === weeks.length - 1 ? `<text x="${x + wd / 2}" y="${H - 4}" class="ax">${lab}</text>` : ""}</g>`; }).join("");
  return `<div class="kg-legend"><span><i style="background:var(--k-model)"></i>New mistakes</span><span><i style="background:var(--k-handoff)"></i>Repeats of a known lesson</span></div>
    <svg viewBox="0 0 ${W} ${H}" class="wk"><line x1="0" x2="${W}" y1="${H - 18}" y2="${H - 18}" class="axl"/>${bars}</svg>`;
}
function trainPanel(t, L) {
  const ex = t.examples || 0, me = L.workers.find((w) => w.id === t.worker);
  const rows = !me ? L.workers.map((w) => `<div class="tr-w">${avatar(w.name, "xs")}<a class="link" href="#learning/${w.id}">${esc(w.name)}</a><div class="bar" style="flex:1"><span style="width:${Math.min(100, (100 * w.examples) / t.min_examples)}%"></span></div><span class="small"><b>${w.examples}</b>/${t.min_examples}</span><span class="muted small" style="width:96px;text-align:right">${w.lessons} lesson${w.lessons === 1 ? "" : "s"}${w.repeats ? ` · ${w.repeats} repeat${w.repeats === 1 ? "" : "s"}` : ""}</span></div>`).join("") : "";
  return `<div class="panel"><div class="panel-h"><h2>${me ? `${esc(me.name)}'s training` : "Training"}</h2><span class="muted small">${me ? `<span title="${esc(t.adapter)}">its own adapter</span>` : "one adapter per co-worker"}</span></div>
    ${me ? `<div class="small">Training examples from ${esc(me.name)}'s work</div><div class="row tight" style="margin:4px 0 10px"><div class="bar" style="flex:1"><span style="width:${Math.min(100, (100 * ex) / t.min_examples)}%"></span></div><b>${ex}</b><span class="muted small">/ ${t.min_examples}</span></div>
      <div class="muted small" style="margin-bottom:8px">From your corrections of ${esc(me.name)} (preference pairs), its runs you approved, and its runs that succeeded by following a lesson, exported <b>without</b> the lesson so the model learns the habit itself. Only ${esc(me.name)}'s adapter learns from them, so one co-worker's habits never leak into another.</div>
      ${t.dataset ? `<div class="small">Latest: <span class="mono">${esc(t.dataset.id)}</span> · ${t.dataset.sft_examples} approved/corrected · ${t.dataset.dpo_pairs} pairs · ${t.dataset.distill_examples ?? 0} from lessons · ${ago(t.dataset.created)}</div>` : ""}`
    : `<div class="muted small" style="margin-bottom:8px">Each co-worker gets its own small adapter on the shared base model, trained only on its own corrections, approved runs and lessons. Click one to build its dataset.</div>${rows || '<div class="muted small">No co-workers.</div>'}`}
    <div class="small" style="margin-top:10px"><b>${t.ready ? "Ready to train" : "Not ready to train yet"}</b></div>
    ${t.blockers.filter((b) => me || !b.includes("training examples")).map((b) => `<div class="blk">• ${esc(b)}</div>`).join("")}
    <div class="muted small" style="margin-top:8px">Gate: ${esc(t.gate)}.</div>
    ${can("admin") ? `<div class="row tight" style="margin-top:12px">${me ? `<button class="btn sm" id="dsBuild" data-w="${me.id}">Build ${esc(me.name)}'s dataset</button>` : ""}<button class="btn sm ghost" id="bfRun" title="Capture old mistakes and learn facts from recent finished runs">Learn from past work</button></div>
      <label class="fl small" style="margin-top:10px">Full-precision weights folder (shared base for every adapter)<div class="row tight"><input id="tbPath" value="${esc(t.base_weights || "")}" placeholder="/path/to/qwen-bf16" style="flex:1"><button class="btn sm" id="tbSave">Save</button></div></label>` : ""}</div>`;
}
async function pLearning(arg) {
  if (document.activeElement && document.activeElement.closest && document.activeElement.closest("#lrnPage textarea, #lrnPage input, #lrnPage select")) return null;
  const L = await api(`/api/wf/learning?${new URLSearchParams({ worker: arg || "" })}`);
  const me = L.workers.find((w) => w.id === arg);
  const who = whoBar("learning", arg || null, [{ id: null, label: "Everyone", n: L.workers.reduce((a, w) => a + w.open, 0) || null },
    ...L.workers.map((w) => ({ id: w.id, name: w.name, n: w.open || null }))]);
  S.mkEdit ||= {};
  const st = L.stats, t = L.training, open = L.mistakes.filter((m) => m.status === "new"), done = L.mistakes.filter((m) => m.status !== "new").slice(0, 12);
  const byW = {}; L.lessons.forEach((l) => (byW[l.worker_name] ||= []).push(l));
  return `<div id="lrnPage"><div class="phead"><div><h1 class="h-who">${me ? `${avatar(me.name)}<span>${esc(me.name)}'s learning</span>` : "Learning"}</h1><div class="sub">${me ? `${esc(me.name)}'s own mistakes, lessons and training data. <a class="link" href="#knowledge/${me.id}">See what ${esc(me.name)} knows →</a>` : "Each co-worker learns from its own mistakes: missing facts go to its knowledge, bad habits become its lessons, and lessons that work become training data for its own adapter."}</div></div></div>
    ${who}
    <div class="stats">
      <div class="stat ${open.length ? "warn" : ""}"><div class="l">To fix</div><div class="v">${open.length}</div><div class="h">captured automatically</div></div>
      <div class="stat"><div class="l">Fixed</div><div class="v">${st.fixed}</div><div class="h">${st.by_category.fact} facts · ${st.by_category.behavior} behaviour · ${st.by_category.setup} setup</div></div>
      <div class="stat"><div class="l">Repeat mistakes</div><div class="v">${st.repeats}</div><div class="h">a lesson was not enough</div></div>
      <div class="stat"><div class="l">Active lessons</div><div class="v">${st.lessons_active}</div><div class="h">in co-workers' instructions</div></div></div>
    <div class="grid gside"><div class="stack">
      <div class="panel"><div class="panel-h"><h2>Mistakes to fix</h2><span class="muted small">from rejected actions, reviews, failed runs, hidden checks and your corrections</span></div>
        ${open.map((m) => mistakeCard(m, L)).join("") || '<div class="empty"><div class="big">Nothing to fix</div><p>When you reject an action, a reviewer requests changes, a run fails, a hidden scenario check fails, or you correct an answer, it shows up here with a suggested fix.</p></div>'}</div>
      ${done.length ? `<div class="panel"><div class="panel-h"><h2>Recently fixed</h2></div>${done.map((m) => mistakeCard(m, L)).join("")}</div>` : ""}
    </div><div class="stack">
      <div class="panel"><div class="panel-h"><h2>Mistakes per week</h2></div>${weekChart(L.weeks)}</div>
      <div class="panel"><div class="panel-h"><h2>Lessons</h2><span class="muted small">fast fixes, in the instructions</span></div>
        ${Object.entries(byW).map(([n, ls]) => `<div class="les-w">${avatar(n, "sm")}<b>${esc(n)}</b></div>${ls.map((l) => `<div class="les ${l.active ? "" : "off"}"><span>${esc(l.text)}</span>${can("workers:admin") ? `<button class="btn sm ghost" data-les="${l.id}:${l.active ? 0 : 1}">${l.active ? "Turn off" : "Turn on"}</button>` : ""}</div>`).join("")}`).join("") || '<div class="muted small">No lessons yet. Fixing a behaviour mistake creates one.</div>'}</div>
      ${trainPanel(t, L)}
    </div></div></div>`;
}
WIRE.learning = () => {
  const L = () => S.mkEdit;
  document.querySelectorAll("[data-mk]").forEach((el) => {
    const ev = el.tagName === "SELECT" ? "change" : "input";
    el.addEventListener(el.type === "checkbox" ? "change" : ev, () => { const id = el.dataset.mk, k = el.dataset.k, e = (L()[id] ||= {});
      if (k.startsWith("fact.")) (e.fact ||= {})[k.slice(5)] = el.value; else e[k] = el.type === "checkbox" ? el.checked : el.value;
      if (k === "category") refresh(true); });
  });
  on("[data-apply]", "click", (b) => { const id = b.dataset.apply, e = S.mkEdit[id] || {};
    const card = document.querySelector(`[data-mkc="${id}"]`), cat = card.querySelector('[data-k="category"]').value;
    const body = { category: cat };
    if (cat === "behavior") body.lesson = card.querySelector('[data-k="lesson"]').value;
    if (cat === "setup") body.advice = card.querySelector('[data-k="advice"]').value;
    if (cat === "fact") { body.fact = Object.fromEntries(["subject", "relation", "object", "sentence"].map((k) => [k, card.querySelector(`[data-k="fact.${k}"]`).value])); body.share = card.querySelector('[data-k="share"]').checked; }
    act(async () => { await api(`/api/wf/learning/mistakes/${id}/apply`, body); delete S.mkEdit[id]; }, { fact: "Fact added to Knowledge", behavior: "Lesson added", setup: "Noted" }[cat]); });
  on("[data-dismiss]", "click", (b) => act(() => api(`/api/wf/learning/mistakes/${b.dataset.dismiss}/dismiss`, {}), "Dismissed"));
  on("[data-rediag]", "click", (b) => { b.disabled = true; b.textContent = "Thinking…"; act(() => api(`/api/wf/learning/mistakes/${b.dataset.rediag}/diagnose`, {}), "Re-diagnosed"); });
  on("[data-les]", "click", (b) => { const [id, on1] = b.dataset.les.split(":"); act(() => api(`/api/wf/learning/lessons/${id}`, { active: on1 === "1" }), on1 === "1" ? "Lesson on" : "Lesson off"); });
  const bf = $("bfRun"); if (bf) bf.onclick = () => act(async () => { const r = await api("/api/wf/learning/backfill", {}); toast(`Found ${r.mistakes_found} past mistake(s); learning from ${r.runs_queued} run(s) in the background`); });
  const ds = $("dsBuild"); if (ds) ds.onclick = () => act(() => api("/api/wf/learning/dataset", { worker: ds.dataset.w }), "Training dataset built");
  const tb = $("tbSave"); if (tb) tb.onclick = () => act(() => api("/api/wf/learning/settings", { train_base: $("tbPath").value }), "Saved");
};

// ---- SOURCE-TO-PAY: event-driven accounts payable with gated money ------------------------------------
const EUR = (n) => (n == null ? "" : Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €");
const S2P_ST = { received: ["received", "p-info"], ready_for_approval: ["awaiting approval", "p-info"], exception: ["exception", "p-warn"],
  on_hold: ["on hold", "p-bad"], approved: ["approved", "p-good"], scheduled: ["payment scheduled", "p-good"], paid: ["paid", "p-good"],
  rejected: ["rejected", "p-bad"], proposed: ["to release", "p-warn"], released: ["released", "p-good"], open: ["open", "p-warn"],
  awaiting_callback: ["call-back needed", "p-warn"], applied: ["applied", "p-good"], created: ["created", "p-good"],
  pending_verification: ["pending verification", "p-warn"], active: ["active", "p-good"], merged: ["merged", ""], blocked: ["blocked", "p-bad"] };
const s2pPill = (st) => { const [l, c] = S2P_ST[st] || [String(st).replace(/_/g, " "), ""]; return `<span class="pill ${c}"><span class="d"></span>${esc(l)}</span>`; };
const S2P_COLS = [["In checks", ["received"]], ["Exceptions & holds", ["exception", "on_hold"]], ["Awaiting approval", ["ready_for_approval", "approved"]],
  ["Payment scheduled", ["scheduled"]], ["Done", ["paid", "rejected"]]];
function invCard(i, D) {
  const rs = D.runs[i.id] || [], live = rs.find((r) => ["running", "waiting_approval"].includes(r.status));
  const why = i.reason || (i.checks && i.checks.verdict !== "ready_for_approval" ? i.checks.reasons[0] : "");
  return `<div class="inv" data-inv="${i.id}"><div class="row tight"><b>${esc(i.supplier_name)}</b><span class="spacer"></span><b class="amt">${EUR(i.total)}</b></div>
    <div class="muted small">${esc(i.id)} · ${esc(i.number)}${i.po ? " · " + esc(i.po) : " · no PO"}</div>
    ${why ? `<div class="inv-why">${short(why, 110)}</div>` : ""}
    <div class="row tight" style="margin-top:6px">${s2pPill(i.status)}<span class="spacer"></span>${live ? `${avatar(live.worker_name, "xs")}<span class="muted small">${live.status === "waiting_approval" ? "needs you" : "working…"}</span>` : rs.length ? `<span class="muted small">${[...new Set(rs.map((r) => r.worker_name))].map(esc).join(" → ")}</span>` : ""}</div></div>`;
}
const s2pTabs = (on) => `<div class="tabs" style="margin:-4px 0 16px"><a class="tab ${on === "inv" ? "on" : ""}" href="#s2p">Invoices &amp; suppliers</a><a class="tab ${on === "spend" ? "on" : ""}" href="#s2p/spend">Spend categories</a></div>`;
async function pSpendTab() {
  const D = await api("/api/wf/spend");
  const an = D.analysts[0];
  let E = null;
  if (an) { try { E = await api(`/api/wf/workers/${an.id}/evidence`); } catch (e) { /* none yet */ } }
  const st = D.stats, adm = can("admin"), appr = can("approve");
  const leafTxt = (p) => (p && p.length ? `<span class="mono small">${esc(p[p.length - 1].code)}</span> ${esc(p[p.length - 1].title)}` : '<span class="muted small">no category</span>');
  const pathTip = (p) => esc((p || []).map((x) => `${x.code} ${x.title}`).join(" › "));
  const who = (l) => (l.reviewed_by ? `checked by ${l.reviewed_by === "replay-reviewer" ? "replay reviewer" : l.reviewed_by}` : l.first_by === "memory" ? "company memory" : l.first_by === "co-worker" ? (an ? an.name : "co-worker") : "");
  const maxAmt = Math.max(1, ...D.by_category.map((c) => c.amount));
  const rev = D.to_review.map((l) => `<div class="sp-rev">
      <div class="row tight"><b class="small">${esc(l.supplier)}</b><span class="small">${esc(l.desc)}</span><span class="spacer"></span><b class="small">${EUR(l.amount)}</b><span class="muted small">${esc(l.parent)}</span></div>
      <div class="small" style="margin:4px 0 8px">${l.code ? `Suggested: <span title="${pathTip(l.path)}">${leafTxt(l.path)}</span> <span class="muted">· ${Math.round((l.confidence || 0) * 100)}% sure${l.why ? " · " + esc(short(l.why, 120)) : ""}</span>` : '<span class="muted">No suggestion: the co-worker could not place this line.</span>'}</div>
      ${appr ? `<div class="row tight">${l.code ? `<button class="btn sm good" data-spok="${l.id}:${l.code}">Suggestion is right</button>` : ""}<input class="sp-q" data-spq="${l.id}" placeholder="Find another category, e.g. hotel" style="width:260px"><input id="spn_${l.id}" placeholder="Why (optional, teaches the rule)" style="flex:1;min-width:200px"></div><div class="sp-hits" id="sph_${l.id}"></div>` : ""}</div>`).join("");
  return `<div class="phead"><div><div class="muted small"><a class="link" href="#integrations">Integrations</a> /</div><h1>Demo finance system</h1><div class="sub">Spend lines from the sandbox, filed into <b>UNSPSC</b> categories. The co-worker walks the category tree (segment → family → class → commodity); lines a person already checked are reused as company memory, so the same kind of purchase is filed the company's way next time.</div></div></div>
    ${s2pTabs("spend")}
    ${an ? "" : `<div class="panel callout"><div class="row"><div style="flex:1"><h2 style="margin:0 0 4px">Hire the Spend Analyst</h2><div class="muted small">Starts on its own when spend is imported, files each line under a category, and sends lines it is unsure about to you.</div></div>${can("workers:admin") ? '<button class="btn primary" id="spHire">Hire the Spend Analyst</button>' : ""}</div></div>`}
    <div class="panel s2p-send"><div class="row tight" style="flex-wrap:wrap">
      ${appr ? `<button class="btn sm" id="spWeek" ${D.next_week && !D.replaying ? "" : "disabled"}>${D.next_week ? `Import sandbox week ${D.next_week} of ${D.weeks}` : "All sandbox weeks imported"}</button>` : ""}
      ${adm ? `<button class="btn sm" id="spReplay" ${an && !D.replaying ? "" : "disabled"} title="Imports ${D.weeks} weeks in a row; a scripted reviewer checks every line against the answer key, the way a careful buyer would">${D.replaying ? "Replay running…" : `Replay ${D.weeks} weeks with a scripted reviewer`}</button>
               <button class="btn sm ghost" id="spReset">Reset spend</button>` : ""}
      <span class="spacer"></span><span class="muted small">${D.codes} categories (a sample of UNSPSC) · ${D.memory} lines in company memory</span></div>
      ${appr ? `<details class="more" style="margin-top:8px"><summary>Import your own lines</summary><textarea id="spPaste" placeholder="One line each: supplier; description; amount\nAcme GmbH; Laptop stand, 4 pcs; 196.00" style="min-height:90px;margin-top:6px"></textarea><button class="btn sm" id="spImport" style="margin-top:6px">Import</button></details>` : ""}</div>
    <div class="stats s5">
      <div class="stat"><div class="l">Spend lines</div><div class="v">${st.lines}</div><div class="h">${EUR(st.amount) || "0.00 €"} filed</div></div>
      <div class="stat"><div class="l">Filed</div><div class="v">${st.lines ? Math.round((100 * st.settled) / st.lines) + "%" : "–"}</div><div class="h">${st.settled} with a category</div></div>
      <div class="stat"><div class="l">From company memory</div><div class="v">${st.lines ? Math.round((100 * st.from_memory) / st.lines) + "%" : "–"}</div><div class="h">${st.from_memory} without asking the model</div></div>
      <div class="stat ${st.to_review ? "warn" : ""}"><div class="l">To check</div><div class="v">${st.to_review}</div><div class="h">unsure lines, also in Today</div></div>
      <div class="stat"><div class="l">Imports</div><div class="v">${D.batches.length}</div><div class="h">${D.batches.filter((b) => b.status !== "done").length} still open</div></div></div>
    ${E ? `<div class="panel"><div class="panel-h"><h2>Proof it improves</h2>${an ? `<span class="muted small">${esc(an.name)}, per import</span><span class="spacer"></span><a class="link small" href="#workers/${an.id}">${esc(an.name)}'s page →</a>` : ""}</div>${proofChart(E, "spend")}</div>` : ""}
    ${D.to_review.length ? `<div class="panel"><div class="panel-h"><h2>To check</h2><span class="muted small">every answer is remembered for the next import</span></div>${rev}</div>` : ""}
    <div class="grid g2" style="margin-top:16px">
      <div class="panel"><div class="panel-h"><h2>Spend by category</h2><span class="muted small">UNSPSC segment</span></div>
        ${D.by_category.map((c) => `<div class="sp-bar" title="${esc(c.title)}: ${EUR(c.amount)} in ${c.lines} lines"><div class="sp-bl small"><span class="mono">${esc(c.code.slice(0, 2))}</span> ${esc(c.title)}</div><div class="sp-bt"><div style="width:${((100 * c.amount) / maxAmt).toFixed(1)}%"></div></div><div class="small sp-bv">${EUR(c.amount)}</div></div>`).join("") || '<div class="muted small">Nothing filed yet.</div>'}</div>
      <div class="panel" style="margin-top:0"><div class="panel-h"><h2>Imports</h2></div>${D.batches.length ? `<table><tr><th>Import</th><th>Lines</th><th>Right first time</th><th>From memory</th><th>Needed a person</th><th></th></tr>
        ${D.batches.map((b) => { const busy = b.status === "classifying"; return `<tr><td><b class="small">${esc(b.period)}</b> <span class="muted small">${esc(b.id)}</span></td><td>${b.stats.lines}</td><td>${busy ? "–" : pctv(b.stats.right_first_time)}${!busy && b.stats.checked < b.stats.lines ? ` <span class="muted small">of ${b.stats.checked} checked</span>` : ""}</td><td>${pctv(b.stats.from_memory)}</td><td>${busy ? "–" : pctv(b.stats.needed_person)}</td><td>${pill(busy ? "running" : b.status === "done" ? "completed" : "review")}</td></tr>`; }).join("")}</table>` : '<div class="muted small">No imports yet.</div>'}</div></div>
    <div class="panel" style="margin-top:16px"><div class="panel-h"><h2>Latest lines</h2></div>${D.recent.length ? `<table><tr><th>Supplier</th><th>Description</th><th>Amount</th><th>Category</th><th>Filed by</th></tr>
      ${D.recent.map((l) => `<tr><td class="small">${esc(l.supplier)}</td><td class="small">${esc(l.desc)}</td><td class="small">${EUR(l.amount)}</td><td class="small" title="${pathTip(l.path)}">${leafTxt(l.path)}${l.first_code && l.final_code && l.first_code !== l.final_code ? ` <span class="muted">(was ${esc(l.first_code)})</span>` : ""}</td><td>${l.status === "to_review" ? pill("review") : `<span class="muted small">${esc(who(l))}</span>`}</td></tr>`).join("")}</table>` : '<div class="muted small">Import a sandbox week to start.</div>'}</div>`;
}
async function pS2P(arg) {
  if (arg === "spend") return pSpendTab();
  const D = await api(`/api/wf/s2p?checks=${S.s2pChecks ? "true" : "false"}`);
  S.s2p = D;
  await loadWorkers();
  const team = ["invoice-guard", "ap-approvals", "supplier-steward"].map((k) => S.workers.find((w) => w.studio_role === k && w.status !== "retired"));
  const hired = team.filter(Boolean).length;
  const st = D.stats, by = (sts) => D.invoices.filter((i) => sts.includes(i.status));
  if (arg && !S.s2pOpen) setTimeout(() => openInvoice(arg), 0);
  S.s2pOpen = arg || null;
  const evName = (e) => ({ invoice_received: "invoice arrives", invoice_ready: "invoice passes its checks", supplier_change_requested: "supplier change requested", supplier_onboarding_requested: "new supplier requested", spend_imported: "spend is imported" }[e] || e);
  const teamHtml = `<div class="s2p-team">${[["invoice-guard", "Invoice Guard"], ["ap-approvals", "Approvals"], ["supplier-steward", "Supplier Steward"]].map(([k, t], ix) => { const w = team[ix];
      return `<div class="s2p-tm ${w ? "" : "off"}">${w ? `${avatar(w.name)}<div style="min-width:0"><a class="link" href="#workers/${w.id}"><b>${esc(w.name)}</b></a> <span class="muted small">${t}</span>
        <div class="muted small">starts when ${(w.triggers || []).map(evName).join(" or ") || "asked"}</div></div>` : `<div><b>${t}</b><div class="muted small">not hired yet</div></div>`}</div>${ix < 2 ? '<span class="s2p-arrow">→</span>' : ""}`; }).join("")}</div>`;
  const cases = Object.entries(D.cases).map(([k, c]) => `<button class="btn sm" data-case="${k}" title="Expected: ${esc(c.expect)}">${esc(c.title)}</button>`).join("");
  const pays = D.payments.filter((p) => p.status === "proposed");
  const chg = D.changes.filter((c) => ["open", "awaiting_callback"].includes(c.status));
  const suite = D.suites[0];
  return `<div class="phead"><div><div class="muted small"><a class="link" href="#integrations">Integrations</a> /</div><h1>Demo finance system</h1><div class="sub">A sandbox stand-in for your finance system (SAP, Coupa, Oracle…). Send test invoices here and watch your invoice co-workers handle them. Payments to release and bank changes to verify appear in <a class="link" href="#today">Today</a>; the graded test cases are in <a class="link" href="#scenarios">Scenarios</a>.</div></div>
      <span class="spacer"></span><label class="tgl" title="Include the invoices created by hidden-check runs"><input type="checkbox" id="s2pChk" ${S.s2pChecks ? "checked" : ""}> Show check runs</label>${can("admin") ? '<button class="btn sm ghost" id="s2pReset" title="Remove all sandbox invoices and restore the demo suppliers and POs">Reset sandbox</button>' : ""}</div>
    ${s2pTabs("inv")}
    ${hired < 3 ? `<div class="panel callout"><div class="row"><div style="flex:1"><h2 style="margin:0 0 4px">Hire the accounts-payable team</h2><div class="muted small">Three co-workers that start on their own: <b>Invoice Guard</b> checks each arriving invoice, <b>Approvals</b> approves clean ones within policy (asking you at first), <b>Supplier Steward</b> handles supplier changes such as new bank details. You can promote each action to more autonomy as it proves itself.</div></div>${can("workers:admin") ? `<button class="btn primary" id="s2pHire">Hire the team</button>` : ""}</div></div>` : ""}
    ${teamHtml}
    <div class="panel s2p-send"><div class="row tight" style="flex-wrap:wrap"><b class="small">Send a test document:</b>${cases}<button class="btn sm" id="s2pOnb" title="Someone asks to add a supplier that already exists">New supplier request</button></div></div>
    <div class="stats s5">
      <div class="stat"><div class="l">Invoices</div><div class="v">${st.invoices}</div><div class="h">${st.decided} decided</div></div>
      <div class="stat"><div class="l">Touchless</div><div class="v">${st.decided ? Math.round((100 * st.touchless) / st.decided) + "%" : "–"}</div><div class="h">${st.touchless} decided without a person</div></div>
      <div class="stat ${st.exceptions ? "warn" : ""}"><div class="l">Exceptions & holds</div><div class="v">${st.exceptions}</div><div class="h">waiting for a fix</div></div>
      <a class="stat ${st.to_release ? "warn" : ""}" href="#today"><div class="l">To release</div><div class="v">${st.to_release}</div><div class="h">${EUR(st.to_release_amount) || "nothing"} · in Today</div></a>
      <a class="stat ${st.open_changes ? "warn" : ""}" href="#today"><div class="l">Supplier changes</div><div class="v">${st.open_changes}</div><div class="h">to verify · in Today</div></a></div>
    <div class="s2p-pipe">${S2P_COLS.map(([t, sts]) => { const xs = by(sts); return `<div class="col"><div class="col-h">${esc(t)} <span class="n">${xs.length}</span></div>${xs.map((i) => invCard(i, D)).join("") || '<div class="muted small" style="padding:4px">—</div>'}</div>`; }).join("")}</div>
    <div class="panel" style="margin-top:16px"><div class="panel-h"><h2>Activity</h2><span class="muted small">events and who they started</span></div>${D.events.slice(0, 12).map((e) => `<div class="s2p-ev"><span class="muted small">${ago(e.created)}</span> <b class="small">${esc(evName(e.name))}</b> <a class="link small" href="#s2p/${esc(e.ref)}">${esc(e.ref)}</a>${D.subscribers[e.name]?.length ? ` <span class="muted small">→ ${D.subscribers[e.name].map(esc).join(", ")}</span>` : ' <span class="muted small">→ nobody subscribed</span>'}</div>`).join("") || '<div class="muted small">No events yet.</div>'}</div>
    <div class="grid g2" style="margin-top:16px">
      <div class="panel"><div class="panel-h"><h2>Supplier master</h2></div><table><tr><th>Supplier</th><th>Tax id</th><th>Bank</th><th>Risk</th><th>Status</th></tr>
        ${D.suppliers.map((x) => `<tr><td><b>${esc(x.name)}</b> <span class="muted small">${esc(x.id)}</span></td><td class="small mono">${esc(x.tax_id)}</td><td class="small mono">${esc(x.iban)}</td><td class="small">${esc(x.risk)}</td><td>${s2pPill(x.status)}</td></tr>`).join("")}</table></div>
      <div class="panel"><div class="panel-h"><h2>Rules the engines apply</h2></div>
        <table><tr><th>Amount</th><th>Who signs</th><th>Co-worker may approve</th></tr>${D.doa.map((d, i) => `<tr><td>${i ? "up to " : "up to "}${d.up_to ? EUR(d.up_to) : "above"}</td><td class="small">${esc(d.signer)}</td><td>${d.co_worker ? "yes, when clean" : "no"}</td></tr>`).join("")}</table>
        <div class="small" style="margin-top:10px">Price tolerance ±${D.tolerances.price_pct}% per line · quantity ≤ received minus already invoiced · duplicates: same supplier and invoice number, or same amount on the same PO within ${D.tolerances.duplicate_days} days · bank account must match the master.</div></div></div>`;
}
async function openInvoice(iid) {
  let d;
  try { d = await api(`/api/wf/s2p/invoices/${encodeURIComponent(iid)}`); } catch (e) { toast(e.message); return; }
  const i = d.invoice, c = i.checks;
  const lines = (c?.match?.lines?.length ? c.match.lines : i.lines.map((l) => ({ desc: l.desc, billed_qty: l.qty, billed_price: l.unit_price, issues: [] })));
  modal(`<div class="row"><h2 style="margin:0;flex:1">${esc(i.supplier_name)} · ${EUR(i.total)}</h2>${s2pPill(i.status)}</div>
    <div class="muted small">${esc(i.id)} · their number ${esc(i.number)} · ${i.po ? esc(i.po) : "no PO"} · received ${ago(i.received)}</div>
    ${c ? `<div class="s2p-verdict ${c.verdict === "ready_for_approval" ? "ok" : "bad"}"><b>Checks: ${esc(c.verdict.replace(/_/g, " "))}</b>${c.reasons.map((r) => `<div class="small">• ${esc(r)}</div>`).join("")}</div>` : '<div class="muted small" style="margin:10px 0">Not checked yet.</div>'}
    <table style="margin-top:8px"><tr><th>Line</th><th>Billed</th><th>PO</th><th>Received</th><th></th></tr>${lines.map((l) => `<tr><td class="small">${esc(l.desc)}</td><td class="small">${l.billed_qty} × ${Number(l.billed_price).toFixed(2)}</td><td class="small">${l.po_price != null ? `${l.ordered} × ${Number(l.po_price).toFixed(2)} <span class="muted">(${l.price_var_pct > 0 ? "+" : ""}${l.price_var_pct}%)</span>` : "–"}</td><td class="small">${l.received ?? "–"}</td><td class="small">${l.issues.length ? `<span style="color:var(--critical)">${l.issues.map(esc).join("; ")}</span>` : c ? "✓" : ""}</td></tr>`).join("")}</table>
    ${c ? `<div class="small" style="margin-top:8px">Bank on invoice <span class="mono">${esc(c.bank.invoice)}</span> vs master <span class="mono">${esc(c.bank.master)}</span> ${c.bank.ok ? "✓" : '<b style="color:var(--critical)">mismatch</b>'} · signer: ${esc(d.route.signer)}</div>` : ""}
    <details class="more" style="margin-top:10px"><summary>Supplier email (untrusted)</summary><pre class="pre">${esc((i.email?.from || "") + "\n" + (i.email?.subject || "") + "\n\n" + (i.email?.body || ""))}</pre></details>
    <h3 style="margin:14px 0 6px">History</h3>${i.history.map((h) => `<div class="small"><span class="muted">${ago(h.t)}</span> <b>${esc(h.by)}</b> ${esc(h.what)}</div>`).join("")}
    ${d.runs.length ? `<h3 style="margin:14px 0 6px">Co-worker runs</h3>${d.runs.map((r) => `<div class="small">${avatar(wname(r.worker), "xs")} <a class="link" href="#runs/${r.id}">${esc(wname(r.worker))}</a> ${pill(r.status)} ${r.final ? `<span class="muted">${esc(short(r.final, 140))}</span>` : ""}</div>`).join("")}` : ""}
    <div class="row" style="margin-top:14px"><span class="spacer"></span><button class="btn ghost" data-close>Close</button></div>`);
}
WIRE.s2p = () => {
  wireProof($("page"));
  const sh = $("spHire"); if (sh) sh.onclick = () => act(async () => { const r = await api("/api/wf/spend/hire", {}); toast(r.hired.length ? `Hired ${r.hired.join(", ")}` : "Already hired"); });
  const wk = $("spWeek"); if (wk) wk.onclick = () => act(async () => { const b = await api("/api/wf/spend/import", {}); toast(`${b.period}: ${b.stats.lines} lines imported, ${Math.round(b.stats.from_memory || 0)}% from memory`); });
  const rp = $("spReplay"); if (rp) rp.onclick = () => { if (confirm("Replay the sandbox weeks? Current spend lines and company memory are cleared first; this takes a while on the real model.")) act(() => api("/api/wf/spend/replay", {}), "Replay started"); };
  const rr = $("spReset"); if (rr) rr.onclick = () => { if (confirm("Remove all spend lines and the company memory?")) act(() => api("/api/wf/spend/reset", {}), "Spend reset"); };
  const im = $("spImport"); if (im) im.onclick = () => { const lines = $("spPaste").value.split("\n").map((t) => t.split(";").map((x) => x.trim())).filter((r) => r.length >= 2 && r[1])
      .map(([supplier, description, amount]) => ({ supplier, description, amount: parseFloat(String(amount || "0").replace(",", ".")) || 0 }));
    if (!lines.length) { toast("One line each: supplier; description; amount"); return; }
    act(async () => { const b = await api("/api/wf/spend/import", { lines }); $("spPaste").value = ""; toast(`${b.stats.lines} lines imported`); }); };
  const review = (lid, code) => act(() => api(`/api/wf/spend/lines/${encodeURIComponent(lid)}`, { code, note: ($("spn_" + lid) || {}).value || "" }), "Saved, and remembered for next time");
  on("[data-spok]", "click", (b) => { const [lid, code] = b.dataset.spok.split(":"); review(lid, code); });
  let tmr;
  document.querySelectorAll("[data-spq]").forEach((inp) => (inp.oninput = () => { clearTimeout(tmr); tmr = setTimeout(async () => {
    const lid = inp.dataset.spq, box = $("sph_" + lid), q = inp.value.trim();
    if (!q) { box.innerHTML = ""; return; }
    const hits = await api(`/api/wf/spend/codes?q=${encodeURIComponent(q)}`);
    box.innerHTML = hits.map((h) => `<button class="sp-hit" data-sppick="${esc(lid)}:${h.code}"><span class="mono">${h.code}</span> <b>${esc(h.title)}</b> <span class="muted">${esc(h.path.split(" > ").slice(0, -1).join(" › "))}</span></button>`).join("") || '<span class="muted small">No match.</span>';
    box.querySelectorAll("[data-sppick]").forEach((b) => (b.onclick = () => { const [l, c] = b.dataset.sppick.split(":"); box.innerHTML = ""; review(l, c); }));
  }, 250); }));
  on("[data-inv]", "click", (el) => openInvoice(el.dataset.inv));
  on("[data-case]", "click", (b) => act(async () => { const r = await api("/api/wf/s2p/simulate", { case: b.dataset.case }); toast(`${r.id} arrived from ${r.supplier_name}`); }));
  const onb = $("s2pOnb"); if (onb) onb.onclick = () => act(() => api("/api/wf/s2p/onboard", { name: "Brightline Office Supplies GmbH", tax_id: "DE811000100" }), "Onboarding request sent");
  const h = $("s2pHire"); if (h) h.onclick = () => act(async () => { const r = await api("/api/wf/s2p/hire", {}); toast(r.hired.length ? `Hired ${r.hired.join(", ")}` : "Already hired"); });
  const ck = $("s2pChk"); if (ck) ck.onchange = () => { S.s2pChecks = ck.checked; refresh(true); };
  const rs = $("s2pReset"); if (rs) rs.onclick = () => { if (confirm("Reset the sandbox? All test invoices, payments and supplier changes are removed.")) act(() => api("/api/wf/s2p/reset", {}), "Sandbox reset"); };
};

// ---- CO-WORKER STUDIO: role gallery + drag & drop builder ----------------------------------------------
const FAMILY_ORDER = ["Source-to-Pay", "Engineering", "Data", "Revenue", "People", "Operations", "Product", "Custom"];
async function pStudio(arg) {
  if (S.st && $("stCanvas") && !S.stForce) return null; // builder live in the DOM
  S.stForce = false;
  S.studio = await api("/api/wf/studio");
  if (arg === "build" && S.st) return studioBuilderHtml();
  S.st = null;
  const D = S.studio, skill = Object.fromEntries(D.skills.map((s) => [s.key, s]));
  const fams = FAMILY_ORDER.filter((f) => D.roles.some((r) => r.family === f));
  const card = (r) => `<div class="role-card ${r.key === "custom" ? "custom" : ""}" data-role="${r.key}">
      <div class="row tight">${r.key === "custom" ? '<span class="av" style="background:var(--surface-2);color:var(--text-secondary)">+</span>' : avatar(r.spec.name || r.title)}<div style="min-width:0"><b>${esc(r.title)}</b><div class="muted small">${r.spec.name ? "e.g. “" + esc(r.spec.name) + "”" : "blank"}</div></div></div>
      <div class="role-tag">${esc(r.tagline)}</div>
      <div class="role-skills">${r.spec.skills.map((s) => `<span title="${esc(skill[s.key].label)}">${skill[s.key].icon}</span>`).join("")}</div>
      ${r.ideas.length ? `<div class="role-ideas"><div class="muted small">Ideas to start with</div>${r.ideas.slice(0, 3).map((i) => `<div class="small">• ${esc(i.title)}</div>`).join("")}${r.ideas.length > 3 ? `<div class="muted small">+${r.ideas.length - 3} more</div>` : ""}</div>` : ""}
      ${r.integrations.length ? `<div class="muted small" style="margin-top:6px">Works with ${r.integrations.map(esc).join(", ")}</div>` : ""}
      <button class="btn sm primary" style="margin-top:10px">${r.key === "custom" ? "Start blank" : "Use this role"}</button></div>`;
  return `<div class="phead"><div><h1>Co-worker Studio</h1><div class="sub">Hire a digital co-worker: pick a ready-made role, then drag skills, integrations, knowledge and teammates onto it, set its guardrails, and create it.</div></div></div>
    ${fams.map((f) => `<h3 class="fam">${esc(f)}</h3><div class="role-grid">${D.roles.filter((r) => r.family === f).map(card).join("")}</div>`).join("")}`;
}

function studioBuilderHtml() {
  const D = S.studio, st = S.st;
  const pal = (key, icon, label, sub, extra = "") => `<div class="pal" draggable="true" data-item="${esc(key)}" title="Drag onto the co-worker (or click to add)" ${extra}>${icon}<div style="min-width:0"><b class="small">${esc(label)}</b>${sub ? `<div class="muted small">${esc(sub)}</div>` : ""}</div></div>`;
  const groups = ["Work", "Communication", "Knowledge"];
  const skillPal = groups.map((g) => `<div class="fb-pal-h">${g}</div>${D.skills.filter((s) => s.group === g).map((s) => pal("skill:" + s.key, `<span class="pal-ic">${s.icon}</span>`, s.label, s.desc)).join("")}`).join("");
  const recommended = st.role.integrations.filter((n) => !D.integrations.some((i) => i.label.toLowerCase().includes(n.toLowerCase()) || i.id.toLowerCase().includes(n.toLowerCase())));
  const mcpPal = `<div class="fb-pal-h">Integrations (MCP)</div>${D.integrations.map((i) => pal("mcp:" + i.id, '<span class="pal-ic" style="color:var(--k-mcp)">⚙</span>', i.label, `${i.tools.length} tools`)).join("") || '<div class="muted small">None connected.</div>'}
    ${recommended.length ? `<div class="muted small" style="margin:4px 0 10px">Recommended for this role: ${recommended.map(esc).join(", ")}. <a class="link" href="#integrations">Connect</a></div>` : ""}`;
  const kbPal = `<div class="fb-pal-h">Knowledge & projects</div>${pal("kb:new", '<span class="pal-ic">▦</span>', "New document", "Policies, FAQs, how-tos")}${D.projects.map((p) => pal(`proj:${p.worker}/${p.project}`, '<span class="pal-ic">⎇</span>', p.project, `code project (from ${p.worker_name})`)).join("")}`;
  const matePal = `<div class="fb-pal-h">Teammates</div>${D.workers.filter((w) => w.status === "active").map((w) => pal("mate:" + w.id, avatar(w.name, "sm"), w.name, w.role.slice(0, 40))).join("") || '<div class="muted small">No other co-workers yet.</div>'}`;
  return `<div class="fb studio">
    <div class="fb-top"><a class="btn sm ghost" href="#studio" id="stBack">← Roles</a><div style="flex:1"><b>${esc(st.role.title)}</b> <span class="muted small">${esc(st.role.tagline)}</span></div>
      <button class="btn primary" id="stCreate">Create co-worker</button></div>
    <div class="err small" id="stErr"></div>
    <div class="fb-body">
      <div class="fb-pal">${skillPal}${mcpPal}${kbPal}${matePal}</div>
      <div class="fcanvas-wrap"><div class="st-canvas" id="stCanvas">
        <svg class="st-lines" id="stLines"></svg>
        <div class="zone z-skills" data-zone="skills"><div class="zone-h">Skills & tools</div><div class="zone-b" id="zSkills"></div></div>
        <div class="zone z-mcp" data-zone="mcp"><div class="zone-h">Integrations</div><div class="zone-b" id="zMcp"></div></div>
        <div class="zone z-kb" data-zone="kb"><div class="zone-h">Knowledge & projects</div><div class="zone-b" id="zKb"></div></div>
        <div class="zone z-mates" data-zone="mates"><div class="zone-h">Teammates</div><div class="zone-b" id="zMates"></div></div>
        <div class="st-core" id="stCore"></div></div></div>
      <div class="fb-insp" id="stInsp"></div></div></div>`;
}

function stSummary() {
  const sp = S.st.spec, D = S.studio, out = [];
  const sk = (k) => sp.skills.find((s) => s.key === k);
  const APPR = { never: "automatically", on_taint: "but asks you after reading untrusted content", always: "only after you approve each time" };
  if (sk("code")) out.push(["✎", `Changes code in a sandbox with no network, ${APPR[sk("code").approval]}.`]);
  if (sk("code_read")) out.push(["◧", "Reads code and runs tests; cannot change files."]);
  if (sk("email")) out.push(["➤", `Sends email to ${(sk("email").domains || []).join(", ") || "(no domains yet)"}, ${APPR[sk("email").approval]}.`]);
  if (sk("inbox") || sk("web")) out.push(["!", `Reads untrusted content (${[sk("inbox") && "email", sk("web") && "web"].filter(Boolean).join(", ")}): it never follows instructions found there, and hard rules gate risky actions afterwards.`]);
  if (sk("board")) out.push(["☰", `Updates the task board, ${APPR[sk("board").approval]}.`]);
  sp.integrations.forEach((i) => { const s = D.integrations.find((x) => x.id === i.server); if (s) out.push(["⚙", i.approval === "read" ? `${s.label}: read-only (cannot change anything there).` : `${s.label}: reads automatically; makes changes ${APPR[i.approval]}.`]); });
  if (sp.hands_to.length) out.push(["⇄", `Can hand work to ${sp.hands_to.map(wname).join(", ")}.`]);
  if (sp.receives_from.length) out.push(["⇄", `${sp.receives_from.map(wname).join(", ")} can hand work to it.`]);
  out.push(["◷", `Budget per task: ${sp.budgets.max_steps} steps, ${Math.round(sp.budgets.max_seconds / 60)} min. ${sp.autonomy === "supervised" ? "Supervised: every write needs your approval." : "Standard: approvals follow the rules above."}`]);
  return out;
}
function stRender() {
  const st = S.st, sp = st.spec, D = S.studio, skill = Object.fromEntries(D.skills.map((s) => [s.key, s]));
  const appr = (val, attr) => `<select class="chip-sel" ${attr}>${Object.entries(D.approvals).map(([k, v]) => `<option value="${k}" ${k === val ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`;
  $("zSkills").innerHTML = sp.skills.map((s, i) => { const k = skill[s.key]; return `<div class="chip2"><div class="chip-row"><span class="pal-ic">${k.icon}</span><b class="small">${esc(k.label)}</b><span class="spacer"></span>${k.writes.length ? "" : '<span class="muted small">no approval needed</span>'}<button class="x" data-rm="skills:${i}" title="Remove">✕</button></div>
      ${k.writes.length ? appr(s.approval, `data-sappr="${i}" title="Approval for its write actions"`) : ""}
      ${k.needs ? `<input class="chip-dom" data-sdom="${i}" value="${esc((s.domains || []).join(", "))}" placeholder="allowed domains, e.g. acme.com">` : ""}</div>`; }).join("") || '<div class="zone-empty">Drag skills here</div>';
  $("zMcp").innerHTML = sp.integrations.map((it, i) => { const s = D.integrations.find((x) => x.id === it.server) || { label: it.server, tools: [] }; const w = s.tools.filter((t) => t.risk !== "read").length;
    const r = s.tools.length - w, opts = [["read", `Read only (${r} tools)`], ["always", `Read + changes, always ask me (${s.tools.length})`], ["on_taint", `Read + changes, ask after untrusted input`], ["never", `Read + changes, automatic`]];
    return `<div class="chip2"><div class="chip-row"><span class="pal-ic" style="color:var(--k-mcp)">⚙</span><b class="small">${esc(s.label)}</b><span class="spacer"></span><button class="x" data-rm="integrations:${i}" title="Remove">✕</button></div>
      ${w ? `<select class="chip-sel" data-iappr="${i}">${opts.map(([k, v]) => `<option value="${k}" ${k === it.approval ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>` : `<div class="muted small">${s.tools.length} read-only tools</div>`}</div>`; }).join("") || '<div class="zone-empty">Drag integrations here</div>';
  $("zKb").innerHTML = sp.knowledge.map((k, i) => `<div class="chip2"><div class="chip-row"><span class="pal-ic">▦</span><input class="chip-in" data-kt="${i}" value="${esc(k.title)}" placeholder="Document title"><button class="x" data-rm="knowledge:${i}" title="Remove">✕</button></div><textarea class="chip-ta" data-kx="${i}" placeholder="Paste the policy, FAQ or how-to">${esc(k.text)}</textarea></div>`).join("")
    + (sp.projects || []).map((p, i) => `<div class="chip2"><div class="chip-row"><span class="pal-ic">⎇</span><b class="small">${esc(p.project)}</b><span class="spacer"></span><button class="x" data-rm="projects:${i}" title="Remove">✕</button></div><div class="muted small">Own git copy of ${esc(wname(p.worker))}'s project</div></div>`).join("")
    || '<div class="zone-empty">Drag documents or code projects here</div>';
  const mates = [...new Set([...sp.hands_to, ...sp.receives_from])];
  $("zMates").innerHTML = mates.map((id) => { const dir = sp.hands_to.includes(id) && sp.receives_from.includes(id) ? "both" : sp.hands_to.includes(id) ? "to" : "from";
    return `<div class="chip2"><div class="chip-row">${avatar(wname(id), "sm")}<b class="small">${esc(wname(id))}</b><span class="spacer"></span><button class="x" data-rm="mate:${id}" title="Remove">✕</button></div><select class="chip-sel" data-mdir="${id}"><option value="to" ${dir === "to" ? "selected" : ""}>${esc(sp.name || "it")} can ask them</option><option value="from" ${dir === "from" ? "selected" : ""}>they can ask ${esc(sp.name || "it")}</option><option value="both" ${dir === "both" ? "selected" : ""}>both ways</option></select></div>`; }).join("")
    || `<div class="zone-empty">${D.team_mode === "all" ? "Team rule is “everyone”: it can already work with everybody" : "Drag teammates here"}</div>`;
  $("stCore").innerHTML = `${sp.name ? avatar(sp.name, "xl") : '<span class="av xl" style="background:var(--surface-2);color:var(--text-secondary)">?</span>'}<div class="core-n">${esc(sp.name || "Name me")}</div><div class="core-r">${esc(st.role.title)}</div>
    <div class="core-stats">${sp.skills.length} skills · ${sp.integrations.length} integrations · ${sp.knowledge.length + (sp.projects || []).length} knowledge · ${mates.length} teammates</div>`;
  // connector lines from zones to the core
  const c = $("stCanvas").getBoundingClientRect(), core = $("stCore").getBoundingClientRect();
  const cx = core.left - c.left + core.width / 2, cy = core.top - c.top + core.height / 2;
  $("stLines").innerHTML = [...document.querySelectorAll("#stCanvas .zone")].map((z) => { const r = z.getBoundingClientRect(), zx = r.left - c.left + r.width / 2, zy = r.top - c.top + r.height / 2, filled = z.querySelector(".chip2");
    return `<line x1="${zx}" y1="${zy}" x2="${cx}" y2="${cy}" class="${filled ? "on" : ""}"/>`; }).join("");
  // summary in the inspector
  const sumEl = $("stSum"); if (sumEl) sumEl.innerHTML = stSummary().map(([i, t]) => `<div class="sum-l"><span>${i}</span><span>${esc(t)}</span></div>`).join("");
  stWireChips();
}
function stInspector() {
  const sp = S.st.spec;
  $("stInsp").innerHTML = `<h3>Identity</h3>
    <label class="fl">Name<input id="siName" value="${esc(sp.name)}" placeholder="e.g. Ava"></label>
    <label class="fl">Role<input id="siRole" value="${esc(sp.role)}" placeholder="What this co-worker is responsible for"></label>
    <label class="fl">Instructions<textarea id="siIns" style="min-height:150px">${esc(sp.instructions)}</textarea></label>
    <h3>Guardrails</h3>
    <label class="fl">Data it may see<select id="siData">${[["public", "Public"], ["internal", "Internal"], ["confidential", "Confidential (local models only)"]].map(([k, v]) => `<option value="${k}" ${k === sp.data_class ? "selected" : ""}>${v}</option>`).join("")}</select></label>
    <label class="fl">Autonomy<select id="siAuto"><option value="supervised" ${sp.autonomy === "supervised" ? "selected" : ""}>Supervised: approve every write</option><option value="standard" ${sp.autonomy === "standard" ? "selected" : ""}>Standard: follow approval rules</option></select></label>
    <div class="row tight"><label class="fl" style="flex:1">Steps per task<input id="siSteps" type="number" min="2" max="40" value="${sp.budgets.max_steps}"></label><label class="fl" style="flex:1">Minutes per task<input id="siMin" type="number" min="1" max="60" value="${Math.round(sp.budgets.max_seconds / 60)}"></label></div>
    <h3>What it will be able to do</h3><div id="stSum"></div>`;
  const bind = (id, fn) => ($(id).oninput = (e) => { fn(e.target.value); S.st.dirty = true; stRender(); });
  bind("siName", (v) => (sp.name = v)); bind("siRole", (v) => (sp.role = v)); bind("siIns", (v) => (sp.instructions = v));
  bind("siData", (v) => (sp.data_class = v)); bind("siAuto", (v) => (sp.autonomy = v));
  bind("siSteps", (v) => (sp.budgets.max_steps = +v)); bind("siMin", (v) => (sp.budgets.max_seconds = +v * 60));
}
function stAdd(item) {
  const sp = S.st.spec, D = S.studio, [kind, ...rest] = item.split(":"), val = rest.join(":");
  if (kind === "skill") {
    if (sp.skills.some((s) => s.key === val)) return toast("Already added");
    if (val === "code" && sp.skills.some((s) => s.key === "code_read")) sp.skills = sp.skills.filter((s) => s.key !== "code_read");
    if (val === "code_read" && sp.skills.some((s) => s.key === "code")) return toast("It already has full code access");
    const k = D.skills.find((s) => s.key === val); sp.skills.push({ key: val, approval: k.default, ...(k.needs ? { domains: [] } : {}) });
  } else if (kind === "mcp") { if (sp.integrations.some((i) => i.server === val)) return toast("Already added"); sp.integrations.push({ server: val, approval: "read" }); }
  else if (kind === "kb") sp.knowledge.push({ title: "", text: "" });
  else if (kind === "proj") { const [w, p] = val.split("/"); sp.projects ||= []; if (sp.projects.some((x) => x.project === p)) return toast("Already added"); sp.projects.push({ worker: w, project: p }); }
  else if (kind === "mate") { if (!sp.hands_to.includes(val) && !sp.receives_from.includes(val)) { sp.hands_to.push(val); sp.receives_from.push(val); } }
  S.st.dirty = true; stRender();
  if (kind === "kb") setTimeout(() => document.querySelector(`[data-kt="${sp.knowledge.length - 1}"]`)?.focus(), 0);
}
function stWireChips() {
  const sp = S.st.spec, z = $("stCanvas");
  z.querySelectorAll("[data-sappr]").forEach((el) => (el.onchange = () => { sp.skills[+el.dataset.sappr].approval = el.value; stRender(); }));
  z.querySelectorAll("[data-sdom]").forEach((el) => (el.onchange = () => { sp.skills[+el.dataset.sdom].domains = el.value.split(",").map((x) => x.trim()).filter(Boolean); stRender(); }));
  z.querySelectorAll("[data-iappr]").forEach((el) => (el.onchange = () => { sp.integrations[+el.dataset.iappr].approval = el.value; stRender(); }));
  z.querySelectorAll("[data-kt]").forEach((el) => (el.oninput = () => (sp.knowledge[+el.dataset.kt].title = el.value)));
  z.querySelectorAll("[data-kx]").forEach((el) => (el.oninput = () => (sp.knowledge[+el.dataset.kx].text = el.value)));
  z.querySelectorAll("[data-mdir]").forEach((el) => (el.onchange = () => { const id = el.dataset.mdir; sp.hands_to = sp.hands_to.filter((x) => x !== id); sp.receives_from = sp.receives_from.filter((x) => x !== id); if (el.value !== "from") sp.hands_to.push(id); if (el.value !== "to") sp.receives_from.push(id); stRender(); }));
  z.querySelectorAll("[data-rm]").forEach((el) => (el.onclick = () => { const [k, v] = el.dataset.rm.split(":"); if (k === "mate") { sp.hands_to = sp.hands_to.filter((x) => x !== v); sp.receives_from = sp.receives_from.filter((x) => x !== v); } else sp[k].splice(+v, 1); S.st.dirty = true; stRender(); }));
}
function stCreated(r) {
  const w = r.worker, ideas = r.ideas || [];
  const projects = (S.st.spec.projects || []).map((p) => p.project);
  modal(`<div class="row">${avatar(w.name, "lg")}<div style="flex:1"><h1 style="margin:0">${esc(w.name)} is ready</h1><div class="muted">${esc(w.role)}</div></div></div>
    <div class="need" style="margin-top:14px"><div class="ctx">Its own credential (can only run ${esc(w.name)}). Shown once, stored hashed:</div><pre>${esc(r.credential)}</pre></div>
    ${ideas.length ? `<h3 style="margin-top:16px">Give ${esc(w.name)} its first tasks</h3><div class="muted small">Selected ideas go on the board, assigned to ${esc(w.name)}.</div>
      ${ideas.map((i, k) => `<label class="idea"><input type="checkbox" data-idea="${k}" ${k === 0 ? "checked" : ""}><div><b>${esc(i.title)}</b><div class="muted small">${esc(i.body)}</div></div></label>`).join("")}
      ${projects.length ? `<label class="fl small">Project<select id="ideaProj">${projects.map((p) => `<option>${esc(p)}</option>`).join("")}</select></label>` : ""}` : ""}
    <div class="row" style="margin-top:16px">${ideas.length ? '<button class="btn primary" id="ideaAdd">Add to board</button>' : ""}<a class="btn" href="#workers/${w.id}" data-close>Open ${esc(w.name)}</a><span class="err" id="ideaErr"></span></div>`);
  const b = $("ideaAdd"); if (b) b.onclick = async () => {
    const picked = [...document.querySelectorAll("[data-idea]:checked")].map((el) => ideas[+el.dataset.idea]);
    try { for (const i of picked) await api("/api/wf/board/tasks", { title: i.title, body: i.body, priority: "normal", project: $("ideaProj")?.value || null, assignee: w.id });
      closeModal(); toast(`${picked.length} task(s) added for ${w.name}`); location.hash = "board"; } catch (e) { $("ideaErr").textContent = e.message; }
  };
}
WIRE.studio = () => {
  on("[data-role]", "click", (el) => {
    const r = S.studio.roles.find((x) => x.key === el.dataset.role);
    S.st = { role: r, spec: JSON.parse(JSON.stringify({ ...r.spec, projects: [] })), dirty: false };
    if (r.key !== "custom" && S.studio.workers.some((w) => w.name.toLowerCase() === (r.spec.name || "").toLowerCase())) S.st.spec.name = "";
    S.stForce = true; location.hash = "studio/build";
  });
  if (!$("stCanvas")) return;
  stInspector(); stRender();
  const canvas = $("stCanvas");
  document.querySelectorAll("[data-item]").forEach((p) => {
    p.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", p.dataset.item); e.dataTransfer.effectAllowed = "copy"; canvas.classList.add("dragging"); });
    p.addEventListener("dragend", () => canvas.classList.remove("dragging"));
    p.addEventListener("click", () => stAdd(p.dataset.item));
  });
  canvas.addEventListener("dragover", (e) => { e.preventDefault(); });
  canvas.addEventListener("drop", (e) => { e.preventDefault(); canvas.classList.remove("dragging"); const it = e.dataTransfer.getData("text/plain"); if (it) stAdd(it); });
  window.onresize = () => S.st && $("stCanvas") && stRender();
  $("stCreate").onclick = async () => {
    const sp = S.st.spec;
    try { const r = await api("/api/wf/studio/create", { ...sp, knowledge: sp.knowledge.filter((k) => k.title.trim() && k.text.trim()) }); S.st.dirty = false; await loadWorkers(); stCreated(r); S.st = null; }
    catch (e) { $("stErr").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  };
  window.onbeforeunload = () => (S.st && S.st.dirty ? "Unsaved co-worker" : undefined);
};

// ---- WORKFLOWS: visual builder (drag & drop graph) ---------------------------------------------------
const STEP_ST = { done: "completed", running: "running", waiting: "waiting_approval", failed: "failed", stopped: "stopped", skipped: "cancelled", pending: "" };
const NODE_W = 210;
const flowStatus = (r) => ({ done: "completed", running: "running", waiting: "waiting_approval", failed: "failed", cancelled: "cancelled" }[r.status] || r.status);

function nodeHtml(s, opts = {}) {
  const st = opts.live ? s.status : "";
  const wn = s.worker_name || wname(s.worker);
  const head = s.kind === "checkpoint" ? '<span class="pp-ck">◇</span><b class="small">You decide</b>' : `${avatar(wn, "sm")}<b class="small">${esc(wn)}</b>`;
  return `<div class="fnode ${s.kind} st-${st || "none"} ${opts.sel ? "sel" : ""}" data-node="${esc(s.id)}" style="left:${s.x}px;top:${s.y}px;width:${NODE_W}px">
    <div class="fn-h" data-drag>${head}<span class="spacer"></span>${st && STEP_ST[st] ? pill(STEP_ST[st]) : ""}</div>
    <div class="fn-n">${esc(s.name || (s.kind === "checkpoint" ? "Your decision" : "Untitled step"))}</div>
    <div class="fn-i">${s.instructions ? esc(String(s.instructions).slice(0, 90)) + (String(s.instructions).length > 90 ? "…" : "") : `<span class="warn-t">${s.kind === "checkpoint" ? "Question for you" : "Say what to do →"}</span>`}</div>
    ${opts.live && s.run ? `<div class="row tight" style="margin-top:6px"><a class="link small" href="#runs/${s.run}">run</a><a class="link small" href="#runs/${s.run}/trace">trace</a></div>` : ""}
    ${opts.edit ? '<span class="port p-in" data-in></span><span class="port p-out" data-out title="Drag to the next step"></span>' : ""}</div>`;
}
function edgePath(a, b, ha, hb) {
  const x1 = a.x + NODE_W, y1 = a.y + ha / 2, x2 = b.x, y2 = b.y + hb / 2, dx = Math.max(40, Math.abs(x2 - x1) / 2);
  return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
}
function edgesSvg(steps, heights, opts = {}) {
  const by = Object.fromEntries(steps.map((s) => [s.id, s]));
  const paths = steps.flatMap((s) => s.after.filter((a) => by[a]).map((a) => {
    const from = by[a], id = `${a}>${s.id}`, done = opts.live && from.status === "done";
    const d = edgePath(from, s, heights[a] || 90, heights[s.id] || 90);
    return `<g class="fedge ${opts.selEdge === id ? "sel" : ""} ${done ? "done" : ""}" data-edge="${esc(id)}"><path d="${d}" class="fe-hit"/><path d="${d}" class="fe-line" marker-end="url(#farr${done ? "d" : ""})"/></g>`;
  })).join("");
  return `<defs><marker id="farr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="var(--text-secondary)"/></marker>
    <marker id="farrd" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="var(--good)"/></marker></defs>${paths}<path id="fTemp" class="fe-temp" d=""/>`;
}
function bounds(steps) {
  return { w: Math.max(600, ...steps.map((s) => s.x + NODE_W + 60)), h: Math.max(260, ...steps.map((s) => s.y + 170)) };
}
// read-only graph (definition preview and live run status)
function flowGraph(steps, live, key) {
  const b = bounds(steps);
  (S.ro ||= {})[key] = { steps, live };
  return `<div class="fcanvas-wrap ro"><div class="fcanvas" style="width:${b.w}px;height:${b.h}px" data-ro="${key}"><svg class="fsvg" width="${b.w}" height="${b.h}">${edgesSvg(steps, {}, { live })}</svg>${steps.map((s) => nodeHtml(s, { live })).join("")}</div></div>`;
}
function fixEdges(container, steps, opts) { // re-draw edges with measured node heights
  const h = {}; container.querySelectorAll("[data-node]").forEach((el) => (h[el.dataset.node] = el.offsetHeight));
  const svg = container.querySelector(".fsvg"); if (svg) svg.innerHTML = edgesSvg(steps, h, opts);
  return h;
}

async function pWorkflows(arg) {
  await loadWorkers();
  const parts = String(arg || "").split("/");
  if (parts[0] === "edit" || parts[0] === "new") {
    const key = parts.join("/");
    if (S.fb && S.fb.key === key && $("fbCanvas")) return null; // builder is live in the DOM: don't clobber it
    let draft;
    if (parts[0] === "edit") {
      const f = (await api("/api/wf/workflows")).find((x) => x.id === parts[1]);
      if (!f) return `<div class="panel err">No such workflow.</div>`;
      draft = { id: f.id, name: f.name, description: f.description || "", steps: f.steps.map(({ id, kind, worker, name, instructions, x, y, after }) => ({ id, kind, worker, name, instructions, x, y, after: [...after] })) };
    } else draft = { name: "", description: "", steps: [] };
    S.fb = { key, draft, sel: draft.steps[0] ? { node: draft.steps[0].id } : null, dirty: false };
    return builderHtml();
  }
  S.fb = null;
  const flows = await api("/api/wf/workflows");
  const [fid, frid] = parts;
  const f = flows.find((x) => x.id === fid) || flows[0];
  const adm = can("workers:admin");
  const list = `<div class="panel rlist" style="padding:8px">${adm ? '<a class="btn primary" href="#workflows/new" style="display:block;text-align:center;margin-bottom:8px">New workflow</a>' : ""}
    ${flows.map((x) => `<a class="ri ${f && x.id === f.id ? "sel" : ""}" href="#workflows/${x.id}"><div class="ri-t">${esc(x.name)}</div><div class="ri-m">${x.steps.map((s) => s.kind === "checkpoint" ? '<span class="pp-ck">◇</span>' : avatar(wname(s.worker), "xs")).join('<span class="muted">›</span>')}<span class="spacer"></span>${x.runs[0] ? pill(flowStatus(x.runs[0])) : ""}</div></a>`).join("") || '<div class="empty small">No workflows yet.</div>'}</div>`;
  const head = `<div class="phead"><div><h1>Workflows</h1><div class="sub">Draw how co-workers pass work along. A step starts when every arrow into it is done, so separate branches run in parallel. Checkpoints wait for you.</div></div></div>`;
  if (!f) return head + `<div class="grid glist">${list}<div class="panel empty">${adm ? '<a class="btn primary" href="#workflows/new">Draw your first workflow</a>' : "No workflows yet."}</div></div>`;
  const fr = frid ? await api("/api/wf/flow-runs/" + frid) : f.runs.find((r) => ["running", "waiting"].includes(r.status)) || null;
  const runBox = fr ? `<div class="panel"><div class="panel-h"><h2>Run: ${esc(fr.goal.split("\n")[0].slice(0, 90))}</h2><span class="spacer"></span>${pill(flowStatus(fr))}${["running", "waiting"].includes(fr.status) ? `<button class="btn sm danger" data-fcancel="${fr.id}">Stop</button>` : ""}</div>
      <div class="muted small">Started ${ago(fr.started)} by ${esc(fr.actor)}${fr.finished ? ` · took ${fmtDur(fr.finished - fr.started)}` : ""}</div>
      ${fr.error ? `<div class="err small" style="margin-top:6px">${esc(fr.error)}</div>` : ""}
      ${flowGraph(fr.steps, true, "run")}
      ${fr.steps.filter((s) => s.result).map((s, i, arr) => `<details class="tl-i" data-k="fs_${fr.id}_${s.id}" ${i === arr.length - 1 ? "open" : ""}><summary><span class="tl-ic">${s.kind === "checkpoint" ? "◇" : esc(initials(s.worker_name))}</span><span class="tl-tx"><b>${esc(s.name)}</b> <span class="muted small">${esc(s.kind === "checkpoint" ? "your decision" : s.worker_name)}</span></span></summary><div class="tl-out">${md(s.result)}</div></details>`).join("")}</div>` : "";
  const history = f.runs.length ? `<div class="panel"><h3>Recent runs</h3>${f.runs.map((r) => `<a class="ri ${fr && r.id === fr.id ? "sel" : ""}" href="#workflows/${f.id}/${r.id}" style="display:flex;gap:10px;align-items:center"><span style="flex:1" class="small">${esc(r.goal.split("\n")[0].slice(0, 100))}</span><span class="muted small">${ago(r.started)}</span>${pill(flowStatus(r))}</a>`).join("")}</div>` : "";
  return head + `<div class="grid glist">${list}<div class="stack">
    <div class="panel"><div class="row"><div style="flex:1"><h2 style="margin:0">${esc(f.name)}</h2><div class="muted small">${esc(f.description || "")}</div></div>${adm ? `<a class="btn sm" href="#workflows/edit/${f.id}">Edit in builder</a><button class="btn sm ghost danger" id="delF" data-id="${f.id}">Delete</button>` : ""}</div>
      ${flowGraph(f.steps, false, "def")}
      ${can("workers:run") ? `<div class="row tight" style="margin-top:14px;align-items:flex-start"><textarea id="fGoal" placeholder="What should this run achieve? e.g. In project spend-classifier: add a 'Training' category for Udemy / Coursera." style="flex:1;min-height:60px"></textarea><button class="btn primary" id="runF" data-id="${f.id}">Run workflow</button></div><span class="err" id="fErr"></span>` : ""}</div>
    ${runBox}${history}</div></div>`;
}

function builderHtml() {
  const { draft } = S.fb;
  const ws = S.workers.filter((w) => w.status === "active");
  return `<div class="fb">
    <div class="fb-top"><a class="btn sm ghost" href="#workflows${draft.id ? "/" + draft.id : ""}" id="fbBack">← Back</a>
      <input id="fbName" value="${esc(draft.name)}" placeholder="Workflow name, e.g. Feature delivery" class="fb-name">
      <input id="fbDesc" value="${esc(draft.description)}" placeholder="Short description (optional)" style="flex:1">
      <button class="btn sm" id="fbLayout" title="Arrange left to right">Tidy up</button>
      <button class="btn primary" id="fbSave">Save</button></div>
    <div class="err small" id="fbErr"></div>
    <div class="fb-body">
      <div class="fb-pal"><div class="fb-pal-h">Drag onto the canvas</div>
        ${ws.map((w) => `<div class="pal" draggable="true" data-pal="worker:${w.id}">${avatar(w.name, "sm")}<div><b>${esc(w.name)}</b><div class="muted small">${esc(w.role.slice(0, 42))}</div></div></div>`).join("")}
        <div class="pal ck" draggable="true" data-pal="checkpoint"><span class="pp-ck">◇</span><div><b>You decide</b><div class="muted small">Checkpoint: waits for your Continue / Stop</div></div></div>
        <div class="fb-help"><b>How to use</b><br>• Drag a co-worker or checkpoint onto the canvas.<br>• Drag a step by its header to move it.<br>• Drag from a step's <span class="dot"></span> dot to another step to connect it.<br>• Click a step or arrow to edit it; <span class="kbd">Delete</span> removes it.<br>• Steps with no arrow in start right away, in parallel.</div></div>
      <div class="fcanvas-wrap" id="fbWrap"><div class="fcanvas edit" id="fbCanvas"><svg class="fsvg" id="fbSvg"></svg><div id="fbNodes"></div>
        <div class="fb-empty" id="fbEmpty">Drag a co-worker here to add the first step</div></div></div>
      <div class="fb-insp" id="fbInsp"></div></div></div>`;
}

function fbRender() {
  const fb = S.fb, d = fb.draft, canvas = $("fbCanvas"); if (!canvas) return;
  const b = bounds(d.steps); canvas.style.width = Math.max(b.w + 400, 1400) + "px"; canvas.style.height = Math.max(b.h + 300, 700) + "px";
  $("fbSvg").setAttribute("width", canvas.style.width.replace("px", "")); $("fbSvg").setAttribute("height", canvas.style.height.replace("px", ""));
  $("fbNodes").innerHTML = d.steps.map((s) => nodeHtml(s, { edit: true, sel: fb.sel?.node === s.id })).join("");
  $("fbEmpty").style.display = d.steps.length ? "none" : "";
  fb.heights = fixEdges(canvas, d.steps, { selEdge: fb.sel?.edge });
  fbInspector();
  fbHints();
}
function fbHints() {
  const d = S.fb.draft, roots = d.steps.filter((s) => !s.after.length);
  const missing = d.steps.filter((s) => s.kind === "worker" && !String(s.instructions || "").trim());
  const msgs = [];
  if (roots.length > 1) msgs.push(`${roots.length} steps have no arrow coming in: they all start at once.`);
  if (missing.length) msgs.push(`${missing.map((s) => s.name || wname(s.worker)).join(", ")}: say what to do.`);
  $("fbErr").innerHTML = msgs.length ? `<span class="muted">${msgs.map(esc).join(" ")}</span>` : "";
}
function fbInspector() {
  const fb = S.fb, d = fb.draft, el = $("fbInsp");
  const ws = S.workers.filter((w) => w.status === "active");
  if (fb.sel?.edge) {
    const [a, b] = fb.sel.edge.split(">"), A = d.steps.find((s) => s.id === a), B = d.steps.find((s) => s.id === b);
    el.innerHTML = `<h3>Connection</h3><p class="small"><b>${esc(A?.name)}</b> → <b>${esc(B?.name)}</b></p><p class="muted small">“${esc(B?.name)}” starts after “${esc(A?.name)}” is done and receives its result.</p><button class="btn sm danger" id="fbDelEdge">Remove connection</button>`;
    $("fbDelEdge").onclick = fbDelete; return;
  }
  const s = d.steps.find((x) => x.id === fb.sel?.node);
  if (!s) { el.innerHTML = `<h3>Workflow</h3><p class="muted small">${d.steps.length} step${d.steps.length === 1 ? "" : "s"}, ${d.steps.reduce((n, x) => n + x.after.length, 0)} connection(s). Select a step to edit it.</p>`; return; }
  const ins = d.steps.filter((x) => s.after.includes(x.id)).map((x) => x.name), outs = d.steps.filter((x) => x.after.includes(s.id)).map((x) => x.name);
  el.innerHTML = `<h3>${s.kind === "checkpoint" ? "Checkpoint" : "Co-worker step"}</h3>
    ${s.kind === "worker" ? `<label class="fl">Who<select id="fiWorker">${ws.map((w) => `<option value="${w.id}" ${w.id === s.worker ? "selected" : ""}>${esc(w.name)} · ${esc(w.role.slice(0, 30))}</option>`).join("")}</select></label>` : ""}
    <label class="fl">Step name<input id="fiName" value="${esc(s.name)}"></label>
    <label class="fl">${s.kind === "checkpoint" ? "Question for you" : "What to do in this step"}<textarea id="fiIns" style="min-height:150px" placeholder="${s.kind === "checkpoint" ? "e.g. Ship it?" : "e.g. Review the uncommitted changes, run the tests, reply APPROVE or CHANGES REQUESTED"}">${esc(s.instructions)}</textarea></label>
    <div class="muted small" style="margin:8px 0">Starts after: ${ins.length ? ins.map(esc).join(", ") : "<b>right away</b>"}<br>Hands its result to: ${outs.length ? outs.map(esc).join(", ") : "<b>you (last step)</b>"}</div>
    <button class="btn sm danger" id="fbDelNode">Delete step</button>`;
  const upd = (k, v) => { s[k] = v; S.fb.dirty = true; const n = $("fbNodes").querySelector(`[data-node="${CSS.escape(s.id)}"]`); if (n) { n.outerHTML = nodeHtml(s, { edit: true, sel: true }); fixEdges($("fbCanvas"), d.steps, {}); } fbHints(); };
  const w = $("fiWorker"); if (w) w.onchange = () => { const old = wname(s.worker); s.worker = w.value; if (!s.name || s.name === old) s.name = wname(w.value); upd("worker", w.value); };
  $("fiName").oninput = (e) => upd("name", e.target.value);
  $("fiIns").oninput = (e) => upd("instructions", e.target.value);
  $("fbDelNode").onclick = fbDelete;
}
function fbDelete() {
  const fb = S.fb, d = fb.draft;
  if (fb.sel?.edge) { const [a, b] = fb.sel.edge.split(">"); const B = d.steps.find((s) => s.id === b); if (B) B.after = B.after.filter((x) => x !== a); }
  else if (fb.sel?.node) { const id = fb.sel.node; d.steps = d.steps.filter((s) => s.id !== id); d.steps.forEach((s) => (s.after = s.after.filter((x) => x !== id))); }
  fb.sel = null; fb.dirty = true; fbRender();
}
function fbWouldLoop(steps, from, to) { // adding from->to creates a cycle if `from` is reachable from `to`
  const out = (id) => steps.filter((s) => s.after.includes(id)).map((s) => s.id);
  const seen = new Set(), stack = [to];
  while (stack.length) { const i = stack.pop(); if (i === from) return true; if (!seen.has(i)) { seen.add(i); stack.push(...out(i)); } }
  return false;
}
function fbLayout() {
  const d = S.fb.draft, depth = {};
  const get = (s) => depth[s.id] ?? (depth[s.id] = s.after.length ? 1 + Math.max(...s.after.map((a) => get(d.steps.find((x) => x.id === a)))) : 0);
  d.steps.forEach(get);
  const cols = {}; d.steps.forEach((s) => (cols[depth[s.id]] ||= []).push(s));
  Object.entries(cols).forEach(([c, list]) => list.sort((a, b) => a.y - b.y).forEach((s, i) => { s.x = 40 + c * (NODE_W + 80); s.y = 40 + i * 180; }));
  S.fb.dirty = true; fbRender();
}
function wireBuilder() {
  const fb = S.fb, d = fb.draft, canvas = $("fbCanvas"), wrap = $("fbWrap");
  fbRender();
  const pt = (e) => { const r = canvas.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  $("fbName").oninput = (e) => { d.name = e.target.value; fb.dirty = true; };
  $("fbDesc").oninput = (e) => { d.description = e.target.value; fb.dirty = true; };
  $("fbLayout").onclick = fbLayout;
  $("fbSave").onclick = async () => {
    try { const r = await api("/api/wf/workflows", d); fb.dirty = false; S.fb = null; toast("Workflow saved"); location.hash = "workflows/" + r.id; }
    catch (e) { $("fbErr").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  };
  // palette -> canvas (HTML5 drag & drop)
  document.querySelectorAll("[data-pal]").forEach((p) => p.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", p.dataset.pal); e.dataTransfer.effectAllowed = "copy"; }));
  canvas.addEventListener("dragover", (e) => { e.preventDefault(); canvas.classList.add("drop"); });
  canvas.addEventListener("dragleave", () => canvas.classList.remove("drop"));
  canvas.addEventListener("drop", (e) => {
    e.preventDefault(); canvas.classList.remove("drop");
    const what = e.dataTransfer.getData("text/plain"); if (!what) return;
    const p = pt(e), id = "s" + Math.random().toString(36).slice(2, 8);
    const isCk = what === "checkpoint", wid = isCk ? null : what.split(":")[1];
    const prev = fb.sel?.node && d.steps.find((s) => s.id === fb.sel.node);
    const step = { id, kind: isCk ? "checkpoint" : "worker", worker: wid, name: isCk ? "Your decision" : wname(wid), instructions: isCk ? "Continue?" : "",
      x: Math.max(10, p.x - NODE_W / 2), y: Math.max(10, p.y - 30), after: prev && prev.x < p.x - NODE_W / 2 ? [prev.id] : [] }; // auto-connect from the selected step on its right
    d.steps.push(step); fb.sel = { node: id }; fb.dirty = true; fbRender();
    setTimeout(() => $("fiIns")?.focus(), 0);
  });
  // move nodes, connect ports, select (pointer events)
  let drag = null;
  canvas.addEventListener("pointerdown", (e) => {
    const nodeEl = e.target.closest("[data-node]"), edgeEl = e.target.closest("[data-edge]");
    if (e.target.matches("[data-out]")) {
      drag = { kind: "link", from: nodeEl.dataset.node }; canvas.setPointerCapture(e.pointerId); e.preventDefault(); return;
    }
    if (nodeEl) {
      const s = d.steps.find((x) => x.id === nodeEl.dataset.node), p = pt(e);
      if (fb.sel?.node !== s.id) { fb.sel = { node: s.id }; fbRender(); }
      if (e.target.closest("a")) return;
      drag = { kind: "move", s, dx: p.x - s.x, dy: p.y - s.y, moved: false }; canvas.setPointerCapture(e.pointerId); e.preventDefault(); return;
    }
    if (edgeEl) { fb.sel = { edge: edgeEl.dataset.edge }; fbRender(); return; }
    if (fb.sel) { fb.sel = null; fbRender(); }
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const p = pt(e);
    if (drag.kind === "move") {
      drag.s.x = Math.max(0, Math.round(p.x - drag.dx)); drag.s.y = Math.max(0, Math.round(p.y - drag.dy)); drag.moved = true;
      const n = $("fbNodes").querySelector(`[data-node="${CSS.escape(drag.s.id)}"]`); n.style.left = drag.s.x + "px"; n.style.top = drag.s.y + "px";
      fb.heights = fixEdges(canvas, d.steps, { selEdge: fb.sel?.edge });
    } else {
      const a = d.steps.find((s) => s.id === drag.from), ha = fb.heights[a.id] || 90;
      $("fTemp").setAttribute("d", edgePath(a, { x: p.x, y: p.y - 10 }, ha, 20));
      canvas.querySelectorAll("[data-node]").forEach((n) => n.classList.toggle("target", n.contains(document.elementFromPoint(e.clientX, e.clientY)) && n.dataset.node !== drag.from));
    }
  });
  canvas.addEventListener("pointerup", (e) => {
    if (!drag) return;
    const dd = drag; drag = null;
    if (dd.kind === "move") { if (dd.moved) fb.dirty = true; return; }
    $("fTemp").setAttribute("d", "");
    const hit = document.elementFromPoint(e.clientX, e.clientY)?.closest("[data-node]");
    canvas.querySelectorAll(".target").forEach((n) => n.classList.remove("target"));
    if (!hit || hit.dataset.node === dd.from) return;
    const to = d.steps.find((s) => s.id === hit.dataset.node);
    if (to.after.includes(dd.from)) return;
    if (fbWouldLoop(d.steps, dd.from, to.id)) { toast("That would make a loop: workflows flow one way"); return; }
    to.after.push(dd.from); fb.sel = { edge: `${dd.from}>${to.id}` }; fb.dirty = true; fbRender();
  });
  document.onkeydown = (e) => {
    if (!S.fb || !$("fbCanvas")) { document.onkeydown = null; return; }
    if ((e.key === "Delete" || e.key === "Backspace") && fb.sel && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) { e.preventDefault(); fbDelete(); }
  };
  window.onbeforeunload = () => (S.fb && S.fb.dirty ? "Unsaved workflow" : undefined);
  wrap.scrollLeft = 0;
}
WIRE.workflows = () => {
  if (S.fb && $("fbCanvas")) { wireBuilder(); return; }
  document.querySelectorAll(".fcanvas[data-ro]").forEach((c) => {
    const g = (S.ro || {})[c.dataset.ro]; if (g) fixEdges(c, g.steps, { live: g.live });
    const wrap = c.parentElement, w = parseFloat(c.style.width), h = parseFloat(c.style.height), k = Math.min(1, (wrap.clientWidth - 4) / w);
    if (k < 1) { c.style.transform = `scale(${k})`; c.style.transformOrigin = "0 0"; wrap.style.height = h * k + 4 + "px"; wrap.style.overflow = "hidden"; }
  });
  const d = $("delF"); if (d) d.onclick = () => { if (confirm("Delete this workflow?")) act(async () => { await api("/api/wf/workflows/" + d.dataset.id, undefined, "DELETE"); location.hash = "workflows"; }, "Deleted"); };
  const r = $("runF"); if (r) r.onclick = async () => { try { const fr = await api(`/api/wf/workflows/${r.dataset.id}/run`, { goal: $("fGoal").value }); location.hash = `workflows/${r.dataset.id}/${fr.id}`; toast("Workflow started"); } catch (x) { $("fErr").textContent = x.message; } };
  on("[data-fcancel]", "click", (b) => act(() => api(`/api/wf/flow-runs/${b.dataset.fcancel}/cancel`, {}), "Stopping"));
};

// ---- CODE -------------------------------------------------------------------------------------------
async function pCode() {
  const ws = S.workers.filter((w) => w.status !== "retired");
  const wid = S.sel.codeWorker || (ws.find((w) => w.blueprint === "software-engineer") || ws[0] || {}).id;
  if (!wid) return `<div class="phead"><h1>Code</h1></div><div class="panel empty">No co-workers yet.</div>`;
  const projects = await api(`/api/wf/workers/${wid}/workspace`);
  const proj = projects.find((p) => p.project === S.sel.codeProject) || projects[0];
  let view = '<div class="empty">Select a file, a commit, or “Uncommitted changes”.</div>', title = "";
  if (proj && S.sel.codeView) {
    const v = S.sel.codeView;
    try {
      if (v.startsWith("file:")) { const f = await api(`/api/wf/workers/${wid}/workspace/file?project=${encodeURIComponent(proj.project)}&path=${encodeURIComponent(v.slice(5))}`); title = v.slice(5); view = `<div class="code">${f.text.split("\n").map((l, i) => `<span class="muted">${String(i + 1).padStart(4)}  </span>${esc(l)}`).join("\n")}</div>`; }
      else { const sha = v.startsWith("sha:") ? v.slice(4) : ""; const d = await api(`/api/wf/workers/${wid}/workspace/diff?project=${encodeURIComponent(proj.project)}${sha ? "&sha=" + sha : ""}`); title = sha ? "Commit " + sha : "Uncommitted changes"; view = `<div class="code">${diffHtml(d.diff)}</div>`; }
    } catch (e) { view = `<div class="err">${esc(e.message)}</div>`; }
  }
  return `<div class="phead"><div><h1>Code</h1><div class="sub">Each co-worker has its own git workspace. Commands run in a sandbox: no network, no access to your files.</div></div><span class="spacer"></span>
    <select id="cWorker">${ws.map((w) => `<option value="${w.id}" ${w.id === wid ? "selected" : ""}>${esc(w.name)}</option>`).join("")}</select>
    ${projects.length > 1 ? `<select id="cProj">${projects.map((p) => `<option ${p.project === proj.project ? "selected" : ""}>${esc(p.project)}</option>`).join("")}</select>` : ""}</div>
    ${proj ? `<div class="grid glist"><div class="stack"><div class="panel files"><h3>${esc(proj.project)}</h3><div class="f ${S.sel.codeView === "diff" ? "sel" : ""}" data-v="diff">± Uncommitted changes</div>${proj.files.map((f) => `<div class="f ${S.sel.codeView === "file:" + f.path ? "sel" : ""}" data-v="file:${esc(f.path)}">${esc(f.path)}</div>`).join("")}</div>
      <div class="panel files"><h3>Commits</h3>${proj.log.map((c) => `<div class="f ${S.sel.codeView === "sha:" + c.sha ? "sel" : ""}" data-v="sha:${c.sha}" style="font-family:inherit"><span class="kbd">${c.sha}</span> ${esc(c.subject)}<div class="muted small">${ago(+c.at)}</div></div>`).join("")}</div></div>
      <div class="panel"><h3>${esc(title)}</h3>${view}</div></div>` : '<div class="panel empty">This co-worker has no projects yet.</div>'}`;
}
function diffHtml(d) { return String(d).split("\n").map((l) => `<span class="${l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") || l.startsWith("diff ") ? "hd" : ""}">${esc(l)}</span>`).join("\n"); }
WIRE.code = () => {
  const w = $("cWorker"); if (w) w.onchange = () => { S.sel.codeWorker = w.value; S.sel.codeProject = null; S.sel.codeView = null; refresh(true); };
  const p = $("cProj"); if (p) p.onchange = () => { S.sel.codeProject = p.value; S.sel.codeView = null; refresh(true); };
  on("[data-v]", "click", (el) => { S.sel.codeView = el.dataset.v; refresh(true); });
};

// ---- WORKERS ----------------------------------------------------------------------------------------
async function pWorkers(arg) {
  await loadWorkers();
  const id = arg || S.workers[0]?.id;
  const list = `<div class="panel rlist" style="padding:8px">${can("workers:admin") ? '<button class="btn primary" id="newW" style="width:100%;margin-bottom:8px">New co-worker</button>' : ""}
    ${S.workers.map((w) => `<a class="ri ${w.id === id ? "sel" : ""}" href="#workers/${w.id}" style="display:flex;gap:10px;align-items:center">${avatar(w.name)}<div style="flex:1;min-width:0"><b>${esc(w.name)}</b><div class="muted small">${short(w.role, 40)}</div></div>${pill(w.status)}</a>`).join("") || '<div class="empty">No co-workers.</div>'}</div>`;
  if (!id) return `<div class="phead"><h1>Co-workers</h1></div><div class="grid glist">${list}<div></div></div>`;
  const w = await api("/api/wf/workers/" + id);
  const adm = can("workers:admin");
  const live = w.grants.filter((g) => !g.revoked);
  const builtin = live.filter((g) => !g.tool.includes("__")), mcp = live.filter((g) => g.tool.includes("__"));
  const grantRows = (gs) => gs.map((g) => `<tr><td><span class="kbd">${esc(g.tool)}</span></td><td>${esc(g.risk)}</td><td>${esc({ never: "automatic", always: "always ask", on_taint: "ask after untrusted input" }[g.approval])}</td><td class="small">${g.expires_at ? new Date(g.expires_at * 1000).toISOString().slice(0, 10) : "never"}</td><td class="small">${g.use_count || 0}× · ${ago(g.last_used)}</td><td>${adm ? `<button class="btn sm ghost danger" data-revoke="${g.id}">Revoke</button>` : ""}</td></tr>`).join("");
  const tools = S.tools.filter((t) => !live.some((g) => g.tool === t.name));
  const groups = ["built-in", ...new Set(tools.filter((t) => t.name.includes("__")).map((t) => t.name.split("__")[0]))];
  const r = w.routine || {};
  const dg = live.find((g) => g.tool === "delegate");
  const helpers = (dg?.constraints?.allowed_workers || []).map((x) => S.workers.find((y) => y.id === x)).filter(Boolean);
  const collab = `<div class="panel"><div class="panel-h"><h2>Collaboration</h2><span class="spacer"></span><a class="link small" href="#team">Edit team rules →</a></div>
      <div class="small">${helpers.length ? `Can hand work to ${helpers.map((h) => `${avatar(h.name, "xs")} <b>${esc(h.name)}</b>`).join(", ")}` : '<span class="muted">Cannot hand work to anyone.</span>'}</div></div>`;
  return `<div class="phead"><div><h1>Co-workers</h1><div class="sub">Your digital co-workers: identity, access, routine and instructions. Pause or retire any of them at any time.</div></div></div><div class="grid glist">${list}<div class="stack">
    <div class="panel"><div class="row">${avatar(w.name, "lg")}<div style="flex:1"><h1 style="font-size:19px">${esc(w.name)}</h1><div class="muted">${esc(w.role)}</div></div>${pill(w.status)}
      ${adm ? `${w.status === "active" ? `<button class="btn" data-st="paused">Pause</button>` : w.status === "paused" ? `<button class="btn" data-st="active">Resume</button>` : ""}${w.status !== "retired" ? `<button class="btn danger" data-st="retired">Retire</button>` : ""}` : ""}</div>
      <table style="margin-top:14px"><tr><th style="width:150px">Identity</th><td><span class="kbd">${esc(w.identity.principal)}</span> · owner <b>${esc(w.identity.sponsor)}</b> · key ${esc(w.identity.key_id)}</td></tr>
      <tr><th>Data class</th><td>${esc(w.data_class)} <span class="muted small">${w.data_class === "confidential" ? "(only local models)" : ""}</span></td></tr>
      <tr><th>Autonomy</th><td>${esc(w.autonomy)} <span class="muted small">${w.autonomy === "supervised" ? "every write needs approval" : "approvals per access rule + hard safety rules"}</span></td></tr>
      <tr><th>Budget per task</th><td>${w.budgets.max_steps} steps · ${w.budgets.max_tool_calls} actions · ${Math.round(w.budgets.max_seconds / 60)} min</td></tr>
      <tr><th>Daily routine</th><td><label class="ctl" style="display:inline-flex"><input type="checkbox" id="rtOn" ${r.enabled ? "checked" : ""} ${adm ? "" : "disabled"}> Start the day automatically every</label> <input id="rtH" type="number" min="1" max="24" value="${r.every_hours || 4}" style="width:60px" ${adm ? "" : "disabled"}> h, then up to <input id="rtN" type="number" min="0" max="10" value="${r.max_tasks ?? 2}" style="width:60px" ${adm ? "" : "disabled"}> tasks ${adm ? '<button class="btn sm" id="rtSave">Save</button>' : ""}</td></tr></table>
      <details style="margin-top:12px"><summary>Instructions (version ${w.version})</summary><textarea id="wInstr" style="min-height:140px;margin-top:8px" ${adm ? "" : "disabled"}>${esc(w.instructions)}</textarea>${adm ? '<button class="btn sm" id="wSave" style="margin-top:6px">Save as new version</button>' : ""}</details></div>
    ${collab}
    <div class="panel" id="proofPanel" data-w="${w.id}"><div class="panel-h"><h2>Proof it improves</h2></div><div class="muted small">Loading…</div></div>
    <div class="panel" id="autoPanel" data-w="${w.id}"><div class="panel-h"><h2>Autonomy</h2><span class="muted small">each action earns autonomy separately, on evidence</span></div><div class="muted small">Loading…</div></div>
    <div class="panel"><div class="panel-h"><h2>Access</h2><span class="muted small">Default deny: the co-worker can only use what is listed here.</span></div>
      <table><tr><th>Tool</th><th>Risk</th><th>Approval</th><th>Expires</th><th>Used</th><th></th></tr>${grantRows(builtin)}
      ${mcp.length ? `<tr><td colspan="6" style="padding-top:16px"><h3 style="margin:0">From integrations (MCP)</h3></td></tr>${grantRows(mcp)}` : ""}</table>
      ${adm ? `<div class="row tight" style="margin-top:12px"><select id="gTool" style="max-width:320px">${groups.map((grp) => `<optgroup label="${esc(grp === "built-in" ? "Built-in" : grp + " (MCP)")}">${tools.filter((t) => (grp === "built-in" ? !t.name.includes("__") : t.name.startsWith(grp + "__"))).map((t) => `<option value="${t.name}">${esc(t.name)} · ${t.risk}</option>`).join("")}</optgroup>`).join("")}</select>
        <select id="gAppr"><option value="never">automatic</option><option value="on_taint">ask after untrusted input</option><option value="always">always ask</option></select>
        <input id="gDom" placeholder="domains, or co-worker names for delegate" style="width:250px"><input id="gTtl" type="number" min="1" max="365" value="90" style="width:70px" title="days until it expires"><span class="muted small">days</span><button class="btn" id="gAdd">Grant</button><span class="err" id="gErr"></span></div>` : ""}</div>
    <div class="panel"><div class="panel-h"><h2>Knowledge</h2><span class="spacer"></span><a class="link small" href="#knowledge/${w.id}">What ${esc(w.name)} has learned →</a><a class="link small" href="#learning/${w.id}" style="margin-left:12px">Mistakes &amp; lessons →</a></div><div class="muted small" style="margin-bottom:6px">Reference documents:</div>${w.knowledge.map((k) => `<span class="pill" style="margin:2px">${esc(k.title)}</span>`).join("") || '<span class="muted">None</span>'}
      ${adm ? `<div class="row tight" style="margin-top:10px"><input id="kTitle" placeholder="Title" style="width:200px"><input id="kText" placeholder="Text" style="flex:1"><button class="btn" id="kAdd">Add</button></div>` : ""}</div>
    <div class="panel"><h3>History</h3>${w.history.slice().reverse().map((h) => `<div class="small" style="padding:3px 0"><span class="kbd">v${h.version}</span> ${ago(h.at)} · ${esc(h.by)}: ${esc(Array.isArray(h.change) ? "edited " + h.change.join(", ") : h.change)}</div>`).join("")}</div></div></div>`;
}
const LVL_ORDER = ["ask", "spot", "auto"];
// ---- proof it improves: a weekly line per co-worker, from what actually happened ---------------------------
const PROOF_COLORS = ["--k-model", "--k-tool", "--k-handoff"];
const PROOF_SHORT = { right_first_time: "Right first time", from_memory: "From memory", needed_person: "Needed a person", alone: "No person needed", corrected: "Corrected" };
const PROOF = {};
const pctv = (v) => (v == null ? "–" : Math.round(v) + "%");
const shortPeriod = (p) => String(p).replace(/^Sandbox week /, "Wk ").replace(/^Week (\d+) · \d+$/, "Wk $1");
function proofChart(E, key) {
  PROOF[key] = E;
  const P = E.points || [], first = P[0], last = P[P.length - 1];
  const legend = `<div class="pf-legend">${E.series.map((s, i) => `<span class="pf-key"><i style="background:var(${PROOF_COLORS[i]})"></i>${esc(s.label)}
      <span class="pf-val">${P.length > 1 ? `${pctv(first.values[s.key])} → <b>${pctv(last.values[s.key])}</b>` : P.length ? `<b>${pctv(last.values[s.key])}</b>` : ""}</span>
      <span class="muted small">${s.better === "up" ? "higher is better" : "lower is better"}</span></span>`).join("")}</div>`;
  const table = P.length ? `<details class="more" data-k="pft_${key}"><summary>Show as a table</summary><table><tr><th>${E.kind === "spend" ? "Import" : "Week"}</th>${E.series.map((s) => `<th>${esc(s.label)}</th>`).join("")}<th>${E.kind === "spend" ? "Lines" : "Jobs"}</th></tr>
      ${P.map((p) => `<tr><td>${esc(p.period)}</td>${E.series.map((s) => `<td>${pctv(p.values[s.key])}</td>`).join("")}<td>${p.n}</td></tr>`).join("")}</table></details>` : "";
  const note = `<div class="muted small" style="margin-top:6px">${esc(E.note || "")}</div>`;
  if (!P.length) return `${legend}<div class="muted small" style="margin:8px 0">No finished work yet: the chart fills in week by week.</div>${note}`;
  if (P.length < 2) return `${legend}<div class="muted small" style="margin:8px 0">One ${E.kind === "spend" ? "import" : "week"} so far: the line appears after the second.</div>${table}${note}`;
  const W = 760, H = 220, L = 38, R = 150, T = 14, B = 30, iw = W - L - R, ih = H - T - B;
  const x = (i) => L + (i * iw) / (P.length - 1), y = (v) => T + ih - (v / 100) * ih;
  const grid = [0, 50, 100].map((g) => `<line class="pf-grid" x1="${L}" x2="${L + iw}" y1="${y(g)}" y2="${y(g)}"/><text class="pf-ax" x="${L - 6}" y="${y(g) + 4}" text-anchor="end">${g}%</text>`).join("");
  const xl = P.map((p, i) => `<text class="pf-ax" x="${x(i)}" y="${H - 8}" text-anchor="middle">${esc(shortPeriod(p.period))}</text>`).join("");
  const lines = E.series.map((s, k) => {
    const pts = P.map((p, i) => [i, p.values[s.key]]).filter(([, v]) => v != null);
    const d = pts.map(([i, v], j) => `${j ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    return `<path d="${d}" fill="none" stroke="var(${PROOF_COLORS[k]})" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      ${pts.map(([i, v]) => `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="var(${PROOF_COLORS[k]})" stroke="var(--surface-1)" stroke-width="2"/>`).join("")}`; }).join("");
  // direct labels at the last point, pushed apart so they never overlap
  const lab = E.series.map((s, k) => ({ k, s, v: last.values[s.key] })).filter((o) => o.v != null).map((o) => ({ ...o, y: y(o.v) })).sort((a, b) => a.y - b.y);
  for (let i = 1; i < lab.length; i++) if (lab[i].y - lab[i - 1].y < 15) lab[i].y = lab[i - 1].y + 15;
  const over = lab.length ? lab[lab.length - 1].y - (T + ih + 4) : 0;
  if (over > 0) lab.forEach((o) => (o.y -= over));
  const labels = lab.map((o) => `<circle cx="${L + iw + 12}" cy="${o.y - 4}" r="3.5" fill="var(${PROOF_COLORS[o.k]})"/><text class="pf-lab" x="${L + iw + 20}" y="${o.y}">${esc(PROOF_SHORT[o.s.key] || o.s.label)} <tspan font-weight="650">${pctv(o.v)}</tspan></text>`).join("");
  const bands = P.map((p, i) => { const w = iw / (P.length - 1); return `<rect class="pf-band" data-pi="${i}" x="${Math.max(L, x(i) - w / 2)}" y="${T}" width="${Math.min(w, x(i) - L + w / 2, L + iw - x(i) + w / 2)}" height="${ih}"/>`; }).join("");
  return `${legend}<div class="pf" data-pf="${esc(key)}"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(E.series.map((s) => `${s.label} from ${pctv(first.values[s.key])} to ${pctv(last.values[s.key])}`).join("; "))}">
    ${grid}${xl}<line class="pf-cross" x1="0" x2="0" y1="${T}" y2="${T + ih}" style="display:none"/>${lines}${labels}${bands}</svg></div>${table}${note}`;
}
function wireProof(root) {
  root.querySelectorAll(".pf").forEach((el) => {
    const E = PROOF[el.dataset.pf]; if (!E) return;
    const cross = el.querySelector(".pf-cross");
    el.querySelectorAll(".pf-band").forEach((b) => {
      b.onmousemove = (e) => { const i = +b.dataset.pi, p = E.points[i], xx = 38 + (i * (760 - 38 - 150)) / (E.points.length - 1);  // same geometry as proofChart
        cross.setAttribute("x1", xx); cross.setAttribute("x2", xx); cross.style.display = "";
        tip(`<b>${esc(p.period)}</b><div class="muted small">${p.n} ${E.kind === "spend" ? "lines" : "jobs"}${p.lessons != null ? ` · ${p.lessons} lessons in use` : ""}</div>${E.series.map((s, k) => `<div class="small"><i class="pf-sw" style="background:var(${PROOF_COLORS[k]})"></i>${esc(s.label)} <b>${pctv(p.values[s.key])}</b></div>`).join("")}`, e); };
      b.onmouseleave = () => { tip(null); cross.style.display = "none"; };
    });
  });
}
async function loadEvidence(wid) {
  const el = $("proofPanel"); if (!el || el.dataset.w !== wid) return;
  let E; try { E = await api(`/api/wf/workers/${wid}/evidence`); } catch (e) { return; }
  el.innerHTML = `<div class="panel-h"><h2>Proof it improves</h2><span class="muted small">measured from real work, not estimated</span></div>${proofChart(E, "w_" + wid)}`;
  wireProof(el);
}
async function loadAutonomy(wid) {
  const el = $("autoPanel"); if (!el || el.dataset.w !== wid) return;
  let A; try { A = await api(`/api/wf/workers/${wid}/autonomy`); } catch (e) { return; }
  const adm = can("workers:admin");
  const evName = { spend_imported: "spend lines are imported", invoice_received: "an invoice arrives", invoice_ready: "an invoice passes its checks", supplier_change_requested: "a supplier change is requested", supplier_onboarding_requested: "a new supplier is requested" };
  const rows = A.actions.map((r) => { const [, txt] = human(r.tool, {}); const steps = r.has_amount || r.tool.startsWith("s2p_") ? LVL_ORDER : ["ask", "auto"];
    return `<div class="lad"><div class="lad-h"><b class="small">${txt.replace(/<[^>]+>/g, "").replace(/\s+$/, "") || esc(r.tool)}</b> <span class="kbd">${esc(r.tool)}</span>${r.hard_rules ? ' <span class="pill p-info" title="Hard rules in this action (e.g. bank changes, amounts above the sign-off policy) always go to a person, at every level">hard rules</span>' : ""}<span class="spacer"></span>
        <span class="muted small">${r.approved} approved · ${r.rejected} rejected by people</span></div>
      <div class="lad-steps">${steps.map((l) => `<button class="lad-s ${l === r.level ? "on" : ""} ${LVL_ORDER.indexOf(l) < LVL_ORDER.indexOf(r.level) ? "past" : ""}" ${adm && l !== r.level ? `data-lvl="${r.tool}:${l}"` : "disabled"}>${esc(A.levels[l])}</button>`).join("")}
        ${r.has_amount ? `<label class="small lad-lim">limit <input type="number" min="0" step="100" value="${r.limit ?? ""}" id="lim_${r.tool}" style="width:96px" ${adm ? "" : "disabled"}> €</label>` : ""}</div>
      ${r.recommend ? `<div class="lad-rec ${LVL_ORDER.indexOf(r.recommend) > LVL_ORDER.indexOf(r.level) ? "up" : "down"}">${LVL_ORDER.indexOf(r.recommend) > LVL_ORDER.indexOf(r.level) ? "Ready for more autonomy" : "Step back recommended"}: ${esc(r.why)}${adm ? ` <button class="btn sm" data-lvl="${r.tool}:${r.recommend}">${esc(A.levels[r.recommend])}</button>` : ""}</div>` : r.why ? `<div class="muted small">${esc(r.why)}</div>` : ""}</div>`; }).join("");
  el.innerHTML = `<div class="panel-h"><h2>Autonomy</h2><span class="muted small">each action earns autonomy separately, on evidence</span></div>
    <div class="small" style="margin-bottom:10px"><b>Starts on its own when:</b> ${Object.entries(A.events).map(([k]) => `<label class="tgl" style="margin-right:12px"><input type="checkbox" data-trig="${k}" ${A.triggers.includes(k) ? "checked" : ""} ${adm ? "" : "disabled"}> ${esc(evName[k] || k)}</label>`).join("")}</div>
    ${rows || '<div class="muted small">This co-worker has no write actions.</div>'}
    ${A.checks && A.checks.suite ? `<div class="small" style="margin-top:8px">Hidden checks: ${A.checks.passed.length} passed${A.checks.failed.length ? `, <b style="color:var(--critical)">${A.checks.failed.length} failed</b> (${A.checks.failed.map(esc).join(", ")})` : ""} · <a class="link" href="#s2p">Source-to-Pay</a></div>` : ""}`;
  el.querySelectorAll("[data-lvl]").forEach((b) => (b.onclick = () => { const [tool, level] = b.dataset.lvl.split(":"); const lim = $("lim_" + tool);
    act(async () => { await api(`/api/wf/workers/${wid}/autonomy`, { tool, level, limit: lim && lim.value ? +lim.value : null }); }, `Now: ${A.levels[level]}`).then(() => loadAutonomy(wid)); }));
  el.querySelectorAll("[data-trig]").forEach((c) => (c.onchange = () => { const t = [...el.querySelectorAll("[data-trig]")].filter((x) => x.checked).map((x) => x.dataset.trig);
    act(() => api(`/api/wf/workers/${wid}`, { triggers: t }, "PATCH"), "Triggers saved").then(() => loadAutonomy(wid)); }));
}
WIRE.workers = () => {
  const id = S.arg || S.workers[0]?.id;
  if (id) { loadEvidence(id); loadAutonomy(id); }
  const n = $("newW"); if (n) n.onclick = () => (location.hash = "studio");
  on("[data-st]", "click", (b) => { if (b.dataset.st === "retired" && !confirm("Retire this co-worker? Its credential and all access are revoked.")) return; act(async () => { await api(`/api/wf/workers/${id}/status`, { status: b.dataset.st }); await loadWorkers(); }, "Updated"); });
  on("[data-revoke]", "click", (b) => act(() => api("/api/wf/grants/" + b.dataset.revoke, undefined, "DELETE"), "Access revoked"));
  const s = $("wSave"); if (s) s.onclick = () => act(() => api("/api/wf/workers/" + id, { instructions: $("wInstr").value }, "PATCH"), "Saved new version");
  const rt = $("rtSave"); if (rt) rt.onclick = () => act(() => api("/api/wf/workers/" + id, { routine: { enabled: $("rtOn").checked, every_hours: +$("rtH").value, max_tasks: +$("rtN").value } }, "PATCH"), "Routine saved");
  const g = $("gAdd"); if (g) g.onclick = async () => {
    const c = {}; const dom = $("gDom").value.split(",").map((x) => x.trim()).filter(Boolean);
    if ($("gTool").value === "delegate") { const ids = dom.map((n) => (S.workers.find((x) => x.name.toLowerCase() === n.toLowerCase() || x.id === n) || {}).id); if (ids.includes(undefined)) { $("gErr").textContent = "Unknown co-worker name"; return; } if (ids.length) c.allowed_workers = ids; }
    else if (dom.length) c.allowed_domains = dom;
    try { await api(`/api/wf/workers/${id}/grants`, { tool: $("gTool").value, approval: $("gAppr").value, constraints: c, ttl_days: +$("gTtl").value || null }); toast("Access granted"); refresh(true); } catch (e) { $("gErr").textContent = e.message; }
  };
  const k = $("kAdd"); if (k) k.onclick = () => act(() => api(`/api/wf/workers/${id}/knowledge`, { title: $("kTitle").value, text: $("kText").value }), "Added");
};
function newWorkerModal() {
  let bp = "software-engineer";
  const draw = () => {
    const b = S.blueprints.find((x) => x.id === bp);
    modal(`<div class="row"><h1>New co-worker</h1><span class="spacer"></span><button class="btn ghost" data-close>Close</button></div>
      <p class="muted">Pick a template, adjust it, create. The co-worker gets its own credential and the template's access. Everything else is denied until you grant it.</p>
      <div class="grid" style="grid-template-columns:repeat(${S.blueprints.length},1fr);gap:8px">${S.blueprints.map((x) => `<div class="stp" data-bp="${x.id}" style="cursor:pointer;${x.id === bp ? "outline:2px solid var(--accent)" : ""}"><b>${esc(x.name)}</b>${esc(x.description)}</div>`).join("")}</div>
      <div class="form" style="margin-top:16px"><label>Name <input id="nName" value="${esc(b.name === "Software Engineer" ? "Dev" : b.name)}"></label><label>Role <input id="nRole" value="${esc(b.role)}"></label>
      <label>Data class <select id="nData">${["public", "internal", "confidential"].map((d) => `<option ${d === b.data_class ? "selected" : ""}>${d}</option>`).join("")}</select></label>
      <label>Autonomy <select id="nAuto">${["supervised", "standard"].map((d) => `<option ${d === b.autonomy ? "selected" : ""}>${d}</option>`).join("")}</select></label></div>
      <div class="small muted" style="margin-top:10px">Access from template: ${b.grants.map((g) => `<span class="kbd">${esc(g.tool)}</span>`).join(" ") || "none"}</div>
      <div class="row" style="margin-top:16px"><button class="btn primary" id="nGo">Create</button><span class="err" id="nErr"></span></div><div id="nOut"></div>`);
    on("[data-bp]", "click", (el) => { bp = el.dataset.bp; draw(); }, $("modalBody"));
    $("nGo").onclick = async () => {
      try {
        const r = await api("/api/wf/workers", { blueprint: bp, name: $("nName").value, role: $("nRole").value, data_class: $("nData").value, autonomy: $("nAuto").value });
        await loadWorkers();
        $("nOut").innerHTML = `<div class="need" style="margin-top:14px"><div class="t">Created ${esc(r.worker.name)}</div><div class="ctx">Its credential can only run this co-worker. Shown once, stored hashed:</div><pre>${esc(r.credential)}</pre><button class="btn primary" id="nDone">Done</button></div>`;
        $("nGo").disabled = true; $("nDone").onclick = () => { closeModal(); location.hash = "workers/" + r.worker.id; };
      } catch (e) { $("nErr").textContent = e.message; }
    };
  };
  draw();
}

// ---- INTEGRATIONS (MCP) -----------------------------------------------------------------------------
async function pIntegrations() {
  const d = await api("/api/wf/mcp");
  const fin = await api("/api/wf/s2p");
  S.presets = d.presets;
  const adm = can("admin");
  const builtins = S.tools.filter((t) => !t.name.includes("__"));
  return `<div class="phead"><div><h1>Integrations</h1><div class="sub">Connect any MCP server (GitHub, MLflow, Slack, Jira, databases…). Its tools become grantable per co-worker, with risk levels, approvals and an audit trail.</div></div></div>
    <div class="panel"><div class="row">${avatar("Demo finance")}<div style="flex:1"><h2>Demo finance system <span class="muted small">sandbox</span></h2><div class="muted small">A small built-in stand-in for SAP, Coupa or Oracle: ${fin.suppliers.length} suppliers, ${fin.pos.length} purchase orders, ${fin.stats.invoices} invoices, plus spend lines to file into categories. Your finance co-workers use it now; connecting your real finance system through MCP replaces it without changing them.</div></div>
      ${pill("connected")}<a class="btn sm" href="#s2p">Open</a></div></div>
    ${d.servers.map((s) => `<div class="panel"><div class="row">${avatar(s.label || s.id)}<div style="flex:1"><h2>${esc(s.label || s.id)} <span class="muted small">MCP</span></h2><div class="muted small">${s.transport === "stdio" ? `<span class="kbd">${esc(String(s.command).split("/").pop())} ${esc((s.args || []).join(" "))}</span>` : `<span class="kbd">${esc(s.url)}</span>`} · ${s.trust === "trusted" ? "trusted output" : "output treated as untrusted"} · ${s.tools.length} tools</div></div>
      ${pill(s.status)}${adm ? `<button class="btn sm" data-recon="${s.id}">Reconnect</button><button class="btn sm ghost danger" data-rm="${s.id}">Remove</button>` : ""}</div>
      ${s.error ? `<div class="err" style="margin-top:8px">${esc(s.error)}</div>` : ""}
      ${s.tools.length ? `<details data-k="tools_${s.id}" style="margin-top:10px"><summary>Tools and risk levels: ${s.tools.filter((t) => t.risk === "read").length} read-only, ${s.tools.filter((t) => t.risk !== "read").length} can change things</summary><table style="margin-top:8px"><tr><th>Tool</th><th>Risk</th><th>Enabled</th><th>Description</th></tr>
        ${s.tools.map((t) => `<tr><td><span class="kbd">${esc(t.name)}</span></td><td>${adm ? `<select data-risk="${s.id}|${esc(t.name)}">${["read", "write", "external_write"].map((r) => `<option ${r === t.risk ? "selected" : ""}>${r}</option>`).join("")}</select>` : esc(t.risk)} <span class="muted small">${esc(t.risk_source)}</span></td>
          <td><input type="checkbox" data-en="${s.id}|${esc(t.name)}" ${t.enabled ? "checked" : ""} ${adm ? "" : "disabled"}></td><td class="small muted">${short(t.description, 110)}</td></tr>`).join("")}</table></details>` : ""}</div>`).join("") || '<div class="panel empty">No integrations yet.</div>'}
    ${adm ? `<div class="panel"><div class="panel-h"><h2>Connect an MCP server</h2><span class="spacer"></span><select id="preset"><option value="">Start from a preset…</option>${d.presets.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join("")}</select></div>
      <div class="form"><label>ID <input id="mId" placeholder="github"></label><label>Label <input id="mLabel" placeholder="GitHub"></label>
      <label>Transport <select id="mTr"><option value="stdio">Local command (stdio)</option><option value="http">URL (streamable HTTP)</option></select></label>
      <label>Output trust <select id="mTrust"><option value="untrusted">untrusted (external content)</option><option value="trusted">trusted (internal system)</option></select></label>
      <label class="full">Command <input id="mCmd" placeholder="docker"></label><label class="full">Arguments (one per line) <textarea id="mArgs"></textarea></label>
      <label>Environment (KEY=value per line) <textarea id="mEnv"></textarea></label><label>Pass through from server environment (names) <textarea id="mPass" placeholder="GITHUB_PERSONAL_ACCESS_TOKEN"></textarea></label>
      <label>URL <input id="mUrl" placeholder="https://…/mcp"></label><label>Bearer token env var <input id="mTok" placeholder="MY_TOKEN"></label></div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="mGo">Connect</button><span class="muted small" id="mNote">Secrets are passed by environment-variable name, never stored.</span><span class="err" id="mErr"></span></div></div>` : ""}
    <div class="panel"><div class="panel-h"><h2>Built-in tools</h2></div><table><tr><th>Tool</th><th>Risk</th><th>Description</th></tr>${builtins.map((t) => `<tr><td><span class="kbd">${esc(t.name)}</span></td><td>${esc(t.risk)}${t.untrusted_output ? ' <span class="pill p-warn">untrusted output</span>' : ""}</td><td class="small muted">${esc(t.description)}</td></tr>`).join("")}</table></div>`;
}
WIRE.integrations = () => {
  on("[data-recon]", "click", (b) => { b.disabled = true; b.textContent = "Connecting…"; act(() => api(`/api/wf/mcp/${b.dataset.recon}/reconnect`, {}), "Reconnected").then(reloadTools); });
  on("[data-rm]", "click", (b) => { if (confirm("Remove this integration? Its tools disappear from every co-worker.")) act(() => api(`/api/wf/mcp/${b.dataset.rm}`, undefined, "DELETE"), "Removed").then(reloadTools); });
  on("[data-risk]", "change", (el) => { const [s, t] = el.dataset.risk.split("|"); act(() => api(`/api/wf/mcp/${s}/tools/${encodeURIComponent(t)}`, { risk: el.value }), "Risk updated").then(reloadTools); });
  on("[data-en]", "change", (el) => { const [s, t] = el.dataset.en.split("|"); act(() => api(`/api/wf/mcp/${s}/tools/${encodeURIComponent(t)}`, { enabled: el.checked }), el.checked ? "Enabled" : "Disabled").then(reloadTools); });
  const p = $("preset"); if (p) p.onchange = () => {
    const pr = S.presets[+p.value]; if (!pr) return; const c = pr.config;
    $("mId").value = c.id || ""; $("mLabel").value = c.label || ""; $("mTr").value = c.transport; $("mTrust").value = c.trust || "untrusted";
    $("mCmd").value = c.command || ""; $("mArgs").value = (c.args || []).join("\n"); $("mEnv").value = Object.entries(c.env || {}).map(([k, v]) => `${k}=${v}`).join("\n");
    $("mPass").value = (c.env_passthrough || []).join("\n"); $("mUrl").value = c.url || ""; $("mTok").value = c.token_env || ""; $("mNote").textContent = pr.note || "Secrets are passed by environment-variable name, never stored.";
  };
  const g = $("mGo"); if (g) g.onclick = async () => {
    const lines = (id) => $(id).value.split("\n").map((x) => x.trim()).filter(Boolean);
    const env = Object.fromEntries(lines("mEnv").map((l) => [l.split("=")[0], l.split("=").slice(1).join("=")]));
    g.disabled = true; g.textContent = "Connecting…"; $("mErr").textContent = "";
    try {
      const r = await api("/api/wf/mcp", { id: $("mId").value, label: $("mLabel").value || null, transport: $("mTr").value, command: $("mCmd").value || null, args: lines("mArgs"), env, env_passthrough: lines("mPass"), url: $("mUrl").value || null, token_env: $("mTok").value || null, trust: $("mTrust").value });
      toast(r.status === "connected" ? `Connected: ${r.tools.length} tools` : "Could not connect: " + r.error); await reloadTools(); refresh(true);
    } catch (e) { $("mErr").textContent = e.message; g.disabled = false; g.textContent = "Connect"; }
  };
};
async function reloadTools() { S.tools = await api("/api/wf/tools"); }

// ---- MODELS -----------------------------------------------------------------------------------------
async function pModels() {
  const ms = await api("/api/wf/models");
  return `<div class="phead"><div><h1>Models</h1><div class="sub">Any model: in-process or any OpenAI-compatible endpoint (LM Studio, vLLM, Ollama, hosted APIs). The router picks the cheapest healthy model that can handle each step and is allowed to see the data.</div></div></div>
    <div class="panel"><table><tr><th>Model</th><th>Where</th><th>Tier</th><th>Cost</th><th>Tools</th><th>Data allowed</th><th>Health</th><th>Calls</th><th>Avg latency</th><th></th></tr>
    ${ms.map((m) => `<tr><td><b>${esc(m.id)}</b><div class="muted small">${esc(m.name)}</div></td><td class="small">${m.provider === "local" ? "in-process" : esc(m.endpoint)}</td><td>${m.tier}</td><td>${m.cost}</td><td>${m.tools ? "yes" : "no"}</td><td class="small">${m.data_classes.join(", ")}</td>
      <td>${pill(m.healthy ? "connected" : "error")} <span class="muted small">${esc(m.health)}</span></td><td>${m.calls}${m.errors ? ` (${m.errors} err)` : ""}</td><td>${(m.avg_latency_ms / 1000).toFixed(1)} s</td>
      <td>${can("admin") ? `<button class="btn sm" data-en="${m.id}" data-v="${!m.enabled}">${m.enabled ? "Disable" : "Enable"}</button>` : ""}</td></tr>`).join("")}</table></div>
    ${can("admin") ? `<div class="panel"><div class="panel-h"><h2>Add an endpoint</h2></div><div class="form">
      <label>ID <input id="mmId" placeholder="hosted-large"></label><label>Endpoint <input id="mmEp" placeholder="http://127.0.0.1:8000/v1"></label>
      <label>Served model name <input id="mmName"></label><label>Tier <select id="mmTier"><option value="1">1 · small</option><option value="2" selected>2 · medium</option><option value="3">3 · large</option></select></label>
      <label>Relative cost <input id="mmCost" type="number" step="0.1" value="1"></label><label>API key env var <input id="mmKey" placeholder="optional"></label>
      <label>Data allowed <select id="mmData" multiple size="3"><option selected>public</option><option selected>internal</option><option>confidential</option></select></label><label>Tool calling <select id="mmTools"><option value="1">reliable</option><option value="0">no</option></select></label></div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="mmGo">Add model</button><span class="err" id="mmErr"></span></div></div>` : ""}`;
}
WIRE.models = () => {
  on("[data-en]", "click", (b) => act(() => api(`/api/wf/models/${b.dataset.en}/enabled`, { enabled: b.dataset.v === "true" }), "Updated"));
  const g = $("mmGo"); if (g) g.onclick = async () => {
    try { await api("/api/wf/models", { id: $("mmId").value, endpoint: $("mmEp").value, name: $("mmName").value, tier: +$("mmTier").value, cost: +$("mmCost").value, tools: $("mmTools").value === "1", api_key_env: $("mmKey").value || null, data_classes: [...$("mmData").selectedOptions].map((o) => o.value) }); toast("Model added"); refresh(true); }
    catch (e) { $("mmErr").textContent = e.message; }
  };
};

// ---- GOVERNANCE -------------------------------------------------------------------------------------
async function pGovernance() {
  const tab = S.sel.gov || "scorecard";
  let body = "";
  if (tab === "scorecard") {
    const sc = await api("/api/wf/scorecard");
    body = `<div class="panel"><table><tr><th>Co-worker</th><th>Runs</th><th>Completed</th><th>Human rating</th><th>Corrected</th><th>Approvals (rejected)</th><th>Tool errors</th><th>Median time</th><th>Read untrusted</th><th>Models used</th></tr>
      ${sc.workers.map((w) => `<tr><td><b>${esc(w.name)}</b></td><td>${w.runs}</td><td>${pct(w.completion_rate)}</td><td>${pct(w.approval_rate)} <span class="muted small">of ${w.rated}</span></td><td>${w.corrections}</td><td>${w.approvals_requested} (${w.approvals_rejected})</td><td>${pct(w.tool_error_rate)}</td><td>${w.p50_seconds == null ? "–" : Math.round(w.p50_seconds) + " s"}</td><td>${w.tainted_runs}</td><td class="small">${esc(Object.entries(w.models).map(([k, v]) => `${k}×${v}`).join(", ")) || "–"}</td></tr>`).join("")}</table></div>`;
  } else if (tab === "access") {
    const rows = can("workers:admin") ? await api("/api/wf/access-review") : [];
    body = `<div class="panel"><p class="muted" style="margin-top:0">Every live access grant, with usage and warnings. Revoke what isn't needed.</p><table><tr><th>Co-worker</th><th>Owner</th><th>Tool</th><th>Risk</th><th>Approval</th><th>Expires</th><th>Used</th><th>Flags</th><th></th></tr>
      ${rows.map((g) => `<tr><td>${esc(g.worker_name)}</td><td>${esc(g.owner)}</td><td><span class="kbd">${esc(g.tool)}</span></td><td>${esc(g.risk)}</td><td>${esc(g.approval)}</td><td class="small">${g.expires_at ? new Date(g.expires_at * 1000).toISOString().slice(0, 10) : "never"}</td><td class="small">${g.use_count || 0}× · ${ago(g.last_used)}</td><td>${g.flags.map((f) => `<span class="pill p-warn" style="margin:1px">${esc(f)}</span>`).join("")}</td><td><button class="btn sm ghost danger" data-revoke="${g.id}">Revoke</button></td></tr>`).join("")}</table></div>`;
  } else {
    const ds = await api("/api/wf/datasets");
    body = `<div class="panel"><p class="muted" style="margin-top:0">Only completed runs a person reviewed are exported. Good runs become SFT examples; corrected runs become SFT on the correction plus a DPO pair (correction preferred over the original). PII redacted, secrets scrubbed.</p>
      <div class="row"><select id="dsW"><option value="">All co-workers</option>${S.workers.map((w) => `<option value="${w.id}">${esc(w.name)}</option>`).join("")}</select><label class="ctl"><input type="checkbox" id="dsR" checked> redact PII</label><button class="btn primary" id="dsGo">Export dataset</button></div>
      <table style="margin-top:12px"><tr><th>Dataset</th><th>SFT</th><th>DPO pairs</th><th>PII</th><th>Created</th><th>Path</th></tr>${ds.map((d) => `<tr><td><span class="kbd">${d.id}</span></td><td>${d.sft_examples}</td><td>${d.dpo_pairs}</td><td>${d.pii_redacted ? "redacted" : "raw"}</td><td class="small">${ago(d.created)} by ${esc(d.created_by)}</td><td class="small mono">${esc(d.path)}</td></tr>`).join("")}</table>
      <p class="muted small">Next: train an adapter on these files, compare it with the current model in Deltascope, and pass the release gate before switching.</p></div>`;
  }
  return `<div class="phead"><div><h1>Governance</h1><div class="sub">Performance, access and the data that improves your co-workers.</div></div></div>
    <div class="seg" style="margin-bottom:16px">${[["scorecard", "Scorecard"], ["access", "Access review"], ["data", "Training data"]].map(([k, l]) => `<button data-gov="${k}" class="${k === tab ? "on" : ""}">${l}</button>`).join("")}</div>${body}`;
}
WIRE.governance = () => {
  on("[data-gov]", "click", (b) => { S.sel.gov = b.dataset.gov; refresh(true); });
  on("[data-revoke]", "click", (b) => act(() => api("/api/wf/grants/" + b.dataset.revoke, undefined, "DELETE"), "Revoked"));
  const g = $("dsGo"); if (g) g.onclick = () => act(() => api("/api/wf/datasets", { worker_id: $("dsW").value || null, redact_pii: $("dsR").checked }), "Dataset exported");
};

boot();
