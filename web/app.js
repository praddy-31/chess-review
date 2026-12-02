"use strict";

const TOKEN = (location.hash.match(/^#([A-Za-z0-9_\-]{8,})/) || [])[1] || sessionStorage.getItem("token") || "";
if (TOKEN) { try { sessionStorage.setItem("token", TOKEN); } catch (e) {} }
if (/^#[A-Za-z0-9_\-]{8,}$/.test(location.hash)) history.replaceState(null, "", "#/library");

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const SEV = ["Brilliant", "Great", "Best", "Book", "Good", "Inaccuracy", "Mistake", "Blunder"];
const SEV_VAR = { Brilliant: "--sev-brilliant", Great: "--sev-great", Best: "--sev-best", Book: "--sev-book", Good: "--sev-good",
  Inaccuracy: "--sev-inacc", Mistake: "--sev-mistake", Blunder: "--sev-blunder" };
const GLYPH = { Brilliant: "!!", Great: "!", Inaccuracy: "?!", Mistake: "?", Blunder: "??" };
const ERRS = ["Inaccuracy", "Mistake", "Blunder"];
const INITIATIVE = { Attack: "Attacking", Defense: "Defending", Neutral: "Neutral" };
const SEV_HELP = {
  Brilliant: "a sound sacrifice: the engine's move, and it leaves a piece (2+ points) that can be taken, counting the whole exchange. Not when you were already winning, and not a recapture",
  Great: "critical: the only good move (the next best costs 20+ points of win chance), or the move that turns the game after the opponent's mistake (losing to equal, or equal to winning)",
  Best: "the engine's move", Book: "known opening theory", Good: "close to the engine's move (under 5 points lost)",
  Inaccuracy: "5-10 points of win chance lost", Mistake: "10-20 points lost", Blunder: "20+ points lost",
};
const marked = q => q.severity && (q.flagged || q.severity === "Brilliant" || q.severity === "Great");
const estMin = plies => Math.max(1, Math.round(plies * 0.45 * Math.pow(1.35, (S.settings?.depth || 16) - 16) / 60));
const cssv = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const sevColor = s => cssv(SEV_VAR[s] || "--muted");

async function api(method, path, body) {
  const r = await fetch(path, {
    method, headers: { "X-Token": TOKEN, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

let toastTimer;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = err ? "err" : ""; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), err ? 6000 : 2600);
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
  }
  toast("Copied");
}

const S = { settings: null, status: null, games: [], jobs: {}, view: null, review: null };

function applyCollapsed() {
  const on = !!S.settings?.sidebar_collapsed;
  $("#app").classList.toggle("collapsed", on);
  const b = $("#nav-toggle");
  if (b) {
    b.setAttribute("aria-label", on ? "Expand sidebar" : "Collapse sidebar");
    b.title = (on ? "Expand" : "Collapse") + " sidebar (⌘\\)";
    b.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${on ? "M9 6l6 6-6 6" : "M15 6l-6 6 6 6"}"/></svg>`;
  }
  $$("#nav a.item").forEach(x => x.title = on ? x.textContent.trim() : "");
}
async function toggleSidebar() {
  S.settings.sidebar_collapsed = !S.settings.sidebar_collapsed;
  applyCollapsed();
  if (S.view === "review" && S.review?.review) setTimeout(() => { drawGraph(); if (R.tab === "summary") renderTab(); }, 180);
  try { await api("POST", "/api/settings", { sidebar_collapsed: S.settings.sidebar_collapsed }); } catch (e) {}
}
document.addEventListener("keydown", e => { if ((e.metaKey || e.ctrlKey) && e.key === "\\") { e.preventDefault(); toggleSidebar(); } });

function applyLook() {
  const root = document.documentElement, v = S.settings?.follow_palette && PAL.s?.valid ? PAL.s.vars : null;
  root.dataset.board = S.settings?.board || "green";
  root.dataset.theme = v ? (PAL.s.mode === "light" ? "latte" : "mocha") : (S.settings?.theme || "mocha");
  PAL_VARS.forEach(k => v ? root.style.setProperty(k, v[k]) : root.style.removeProperty(k));
}

const PAL = { s: null, timer: null };
const PAL_VARS = ["--page", "--surface", "--surface-2", "--ink", "--ink-2", "--muted", "--grid", "--axis", "--border",
  "--good", "--critical", "--warning", "--accent", "--accent-soft", "--on-accent"];
async function paletteSync() {
  clearTimeout(PAL.timer); PAL.timer = null;
  if (!S.settings?.follow_palette) { PAL.s = null; applyLook(); return; }
  try {
    const s = await api("GET", "/api/palette"), was = PAL.s;
    PAL.s = s;
    if (!was || was.modified !== s.modified || was.valid !== s.valid) {
      applyLook();
      if (was && s.valid && was.theme !== s.theme) toast("Palette: " + s.theme);
      if (S.view === "settings") paletteSettings();
    }
  } catch (e) {}
  if (S.settings?.follow_palette) PAL.timer = setTimeout(paletteSync, 2000);
}

function oppCounts() {
  const c = {};
  for (const g of S.games || []) if (g.opponent && g.source !== "maia") c[g.opponent.toLowerCase()] = (c[g.opponent.toLowerCase()] || 0) + 1;
  return c;
}

const chipHtml = (on, attrs, label, cls = "") => `<button type="button" class="chip ${cls} ${on ? "on" : ""}" aria-pressed="${!!on}" ${attrs}>${label}</button>`;
const pickHtml = (on, attrs, label) => chipHtml(on, attrs, label, "pick");
function markOn(list, on) {
  list.forEach(x => {
    x.classList.toggle("on", x === on);
    if (x.getAttribute("role") === "tab") { x.setAttribute("aria-selected", x === on); x.tabIndex = x === on ? 0 : -1; }
    else x.setAttribute("aria-pressed", x === on);
  });
}
const tabAttrs = on => `role="tab" aria-selected="${on}" tabindex="${on ? 0 : -1}" class="${on ? "on" : ""}"`;
let KEYED = null;
document.addEventListener("keydown", e => {
  const t = e.target;
  if (t !== KEYED || e.metaKey || e.ctrlKey || e.altKey || !t.matches("button, a[href], summary, [role=button], [role=tab]")) return;
  const press = el => el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  if (e.key === "Enter" || e.key === " ") {
    if (e.key === " " && t.matches("a[href]:not([role])")) return;
    e.stopPropagation();
    if (t.matches("button, summary") || (e.key === "Enter" && t.matches("a[href]"))) return;
    e.preventDefault(); press(t);
  } else if (t.getAttribute("role") === "tab") {
    const tabs = $$("[role=tab]", t.closest("[role=tablist]")), i = tabs.indexOf(t), n = tabs.length;
    const to = { ArrowLeft: (i + n - 1) % n, ArrowRight: (i + 1) % n, Home: 0, End: n - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault(); e.stopPropagation();
    tabs[to].focus(); press(tabs[to]);
  }
}, true);
let HELD = null;
const marks = el => el.id ? "#" + CSS.escape(el.id) : [...el.attributes]
  .filter(a => (a.name.startsWith("data-") && a.name !== "data-armed") || a.name === "href")
  .map(a => `[${a.name}="${CSS.escape(a.value)}"]`).join("");
function holdFocus(el) {
  HELD = null;
  if (el.matches("input:not([type=checkbox]), textarea, select") || !el.matches(":focus-visible") || !marks(el)) return;
  const row = el.parentElement?.closest("[data-id], [data-i]");
  const find = (row ? `${row.localName}${marks(row)} ` : "") + el.localName + marks(el);
  HELD = { el, find, at: $$(find).indexOf(el) };
}
document.addEventListener("focusin", e => { KEYED = e.target.matches(":focus-visible") ? e.target : null; holdFocus(e.target); });
document.addEventListener("pointerdown", () => (HELD = KEYED = null), true);
document.addEventListener("keydown", e => { if (e.key === "Tab") HELD = null; }, true);
new MutationObserver(() => {
  if (!HELD || HELD.el.isConnected || document.activeElement !== document.body) return;
  const all = $$(HELD.find);
  (all[HELD.at] || all[0])?.focus({ preventScroll: true });
}).observe(document.body, { childList: true, subtree: true });

const VIEWS = {};
async function run(btn, fn) {
  if (!btn || btn.disabled) return;
  const held = btn === KEYED && btn === document.activeElement;
  btn.disabled = true;
  const done = busy(btn);
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally {
    done(); btn.disabled = false;
    if (held && document.activeElement === document.body && btn.isConnected) btn.focus({ preventScroll: true });
  }
}
function busy(btn) {
  const t = setTimeout(() => btn.setAttribute("aria-busy", "true"), 250);
  return () => { clearTimeout(t); btn.removeAttribute("aria-busy"); };
}
const onPress = (el, fn) => { if (el) el.onclick = () => run(el, fn); };

let LEAVE = null;
const onLeave = fn => { LEAVE = fn; };

let VISIT = 0;
const visit = view => S.view === view ? ++VISIT : -1;
const stale = n => n !== VISIT;
async function route() {
  const h = location.hash || "#/library";
  const [, name, arg] = h.match(/^#\/(\w+)(?:\/(.+))?/) || [, "library"];
  S.view = VIEWS[name] ? name : "library";
  const leave = LEAVE; LEAVE = null;
  if (leave) leave(S.view);
  $$("#nav a.item").forEach(a => a.classList.toggle("on", a.dataset.nav === name));
  const v = VIEWS[name] || VIEWS.library;
  document.onkeydown = null;
  let n = visit(S.view);
  try {
    const p = v(arg ? decodeURIComponent(arg) : null);
    n = VISIT;
    await p;
    if (!stale(n)) showTip(name === "puzzles" && arg === "convert" ? "convert" : name === "review" && !arg ? "" : name);
  }
  catch (e) { if (!stale(n)) $("#main").innerHTML = `<div class="page"><div class="card status-no">${esc(e.message)}</div></div>`; }
}

const TIPS = {
  library: ["Your games", "<b>Sync</b> fetches new games from your accounts, only when you press it; <b>+ Add games</b> takes a PGN or game links. Nothing is analysed until you tick games and press <b>Analyse</b>. Click a game to open its review."],
  review: ["How to read a review", () => {
    const t = S.settings.thresholds, chip = s => `<button type="button" class="tip-sev" style="color:var(${SEV_VAR[s]})" data-rule="${esc(s)}" title="${esc(SEV_HELP[s])}">${GLYPH[s] ? `<b>${GLYPH[s]}</b> ` : ""}${s}</button>`;
    return `Every move is graded by how much <b>win chance</b> it gave away against the engine's best move, in <b>points</b>: from 60% to 45% costs 15 points.
      <div class="tip-sevs">${chip("Inaccuracy")} ${t.inaccuracy_pp}-${t.mistake_pp} points ${chip("Mistake")} ${t.mistake_pp}-${t.blunder_pp} ${chip("Blunder")} ${t.blunder_pp}+
      · ${chip("Great")} the only good move ${chip("Brilliant")} a sound sacrifice</div>
      <div class="tip-rule muted" hidden></div>
      Click a move, a sentence or the graph and the board goes there. <b>Retry this move</b> lets you try a flagged move again. Click a label above for its full rule.`;
  }],
  board: ["Analysis board", "Load any position or game and the engine shows its best lines as you move. A move opened from a review comes here, with a way back."],
  puzzles: ["Puzzles from your games", "Each puzzle is a moment from your analysed games where a better move was there: your mistakes and your opponents'. Solve a few a day; the ones you miss come back sooner."],
  convert: ["Convert the win", "Positions from games you drew or lost while clearly winning. Play them out against an opponent at their rating until the win is safe."],
  openings: ["Your openings", "What you play, move by move, with how each line scores for you. Star moves to build a repertoire, or pick an opening to <b>learn</b>: its lines come back a few at a time until you know them."],
  insights: ["Where your points go", "Built from your analysed games: where your points go, your skills, tilt, clock and endgames, and how they change over the months. The more games you analyse, the steadier the numbers."],
  play: ["Play against Maia", "Maia plays like people at the rating you pick, not like an engine. Finished games go to your Library, ready to analyse."],
};
function showTip(id) {
  const tip = TIPS[id], head = $("#main .page-head");
  if (!tip || !head || (S.settings.tips_seen || []).includes(id)) return;
  const body = typeof tip[1] === "function" ? tip[1]() : tip[1];
  head.insertAdjacentHTML("afterend", `<div class="card tip" data-tip="${id}"><button class="sm ghost x" data-tip-off title="Got it, don't show again" aria-label="Dismiss">×</button><h3>${tip[0]}</h3><div class="small">${body}</div></div>`);
  $$("#main .tip [data-rule]").forEach(b => b.onclick = () => {
    const r = $("#main .tip-rule"), s = b.dataset.rule;
    r.hidden = r.dataset.on === s && !r.hidden; r.dataset.on = s;
    r.innerHTML = `<b>${esc(s)}</b>: ${esc(SEV_HELP[s])}.`;
  });
  const off = $("#main [data-tip-off]");
  onPress(off, async () => {
    off.closest(".tip").remove();
    S.settings = await api("POST", "/api/settings", { tips_seen: [...(S.settings.tips_seen || []), id] });
  });
}
window.addEventListener("hashchange", () => { if (HELD?.el.getAttribute("role") !== "tab") HELD = null; route(); });

let pollTimer = null;
async function pollJobs() {
  clearTimeout(pollTimer);
  try {
    const { jobs } = await api("GET", "/api/jobs");
    const before = S.jobs;
    S.jobs = Object.fromEntries(jobs.map(j => [j.id, j]));
    const active = jobs.filter(j => j.state === "queued" || j.state === "running");
    renderQueue(active);
    const justFinished = jobs.filter(j => j.state === "done" && before[j.id] && before[j.id].state !== "done");
    const justFailed = jobs.filter(j => j.state === "error" && before[j.id] && before[j.id].state !== "error");
    justFailed.forEach(j => toast(j.error, true));
    if (S.view === "library") updateLibraryJobs(justFinished.length > 0 || justFailed.length > 0);
    if (S.view === "review" && S.review) {
      const j = S.jobs[S.review.id];
      if (justFinished.some(x => x.id === S.review.id)) VIEWS.review(S.review.id, { keepPly: false });
      else if (j) updateReviewJob(j);
    }
    if (active.length) pollTimer = setTimeout(pollJobs, 800);
  } catch (e) { pollTimer = setTimeout(pollJobs, 3000); }
}
function renderQueue(active) {
  const q = $("#queue");
  if (!active.length) { q.hidden = true; return; }
  const run = active.find(j => j.state === "running");
  const pct = run ? jobPct(run) : 0;
  const g = run && S.games.find(x => x.id === run.id);
  q.hidden = false;
  q.innerHTML = `Analysing ${run ? (g ? "vs " + esc(g.opponent || g.black) : "game") + ` · ${pct}%` : "…"}${active.length > 1 ? ` <span class="muted">+${active.length - 1} queued</span>` : ""}
    <div class="bar"><i style="width:${pct}%"></i></div>`;
}

async function analyse(id, color) {
  await api("POST", `/api/games/${encodeURIComponent(id)}/analyse`, color ? { color } : {});
  pollJobs();
}

function dialog(label, html, { cls = "", bgCls = "", style = "" } = {}) {
  const from = document.activeElement;
  const bg = document.createElement("div");
  bg.className = `modal-bg ${bgCls}`;
  bg.innerHTML = `<div class="modal ${cls}" role="dialog" aria-modal="true" aria-label="${esc(label)}" tabindex="-1" style="${style}">${html}</div>`;
  const close = () => {
    bg.remove(); document.removeEventListener("keydown", onKey, true);
    const back = from?.isConnected ? from : from?.id ? document.getElementById(from.id) : null;
    if (back) back.focus();
  };
  const onKey = e => {
    if ($$(".modal-bg").pop() !== bg) return;
    if (e.key === "Escape") close();
    else if (e.key === "Tab") {
      const stops = $$("a[href], button, input, select, textarea, [tabindex]", bg).filter(x => !x.disabled && x.tabIndex >= 0 && x.getClientRects().length);
      const i = stops.indexOf(document.activeElement), n = stops.length;
      if (n) stops[e.shiftKey ? (i < 0 ? n - 1 : (i + n - 1) % n) : (i + 1) % n].focus();
    } else return;
    e.preventDefault(); e.stopPropagation();
  };
  document.addEventListener("keydown", onKey, true);
  bg.addEventListener("mousedown", e => { if (e.target === bg) { e.preventDefault(); close(); } });
  document.body.appendChild(bg);
  $(".modal", bg).focus();
  return { bg, close };
}

function openImport() {
  const { bg, close } = dialog("Add games", `<h2>Add games</h2>
    <div class="muted small">Paste a PGN (one or many games), a move list, or chess.com / Lichess game links - one per line.
      ${S.settings.chesscom_user ? "" : "chess.com links need your chess.com username in Settings."}</div>
    <textarea id="imp-text" placeholder="https://www.chess.com/game/live/…&#10;https://lichess.org/…&#10;&#10;or [Event &quot;…&quot;] 1. e4 e5 …"></textarea>
    <div class="row"><span class="muted small" id="imp-msg"></span><span class="fill"></span>
      <button class="ghost" id="imp-cancel">Cancel</button><button class="primary" id="imp-go">Add to Library</button></div>`);
  $("#imp-cancel", bg).onclick = close;
  $("#imp-text", bg).focus();
  $("#imp-go", bg).onclick = async () => {
    const btn = $("#imp-go", bg); btn.disabled = true; $("#imp-msg", bg).textContent = "Adding…";
    const done = busy(btn);
    try {
      const r = await api("POST", "/api/import", { text: $("#imp-text", bg).value });
      const parts = [];
      if (r.added.length) parts.push(`${r.added.length} added`);
      if (r.existing.length) parts.push(`${r.existing.length} already in the Library`);
      if (r.errors.length) parts.push(`${r.errors.length} problem${r.errors.length > 1 ? "s" : ""}: ${r.errors.join("; ")}`);
      if (r.errors.length && !r.added.length && !r.existing.length) { $("#imp-msg", bg).textContent = parts.join(" · "); btn.disabled = false; return; }
      close(); toast(parts.join(" · "), r.errors.length > 0);
      await loadGames();
      if (r.added.length === 1 && !r.existing.length) location.hash = `#/review/${encodeURIComponent(r.added[0])}`;
      else route();
    } catch (e) { $("#imp-msg", bg).textContent = e.message; btn.disabled = false; }
    finally { done(); }
  };
}

async function loadGames() { S.games = (await api("GET", "/api/games")).games; return S.games; }
