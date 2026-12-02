const LIB = { q: "", outcome: "all", tc: "all", status: "all", side: "all", period: "all", oppMin: "", oppMax: "", fresh: false, shown: 100, more: false };
const SEL = new Set();
let syncTimer = null;

VIEWS.library = async function () {
  const n = visit("library");
  await loadGames();
  if (stale(n)) return;
  const m = $("#main");
  const hasUser = !!(S.settings.chesscom_user || S.settings.lichess_user);
  m.innerHTML = `<div class="page">
    <div class="page-head"><h1>Library</h1><span class="muted">${S.games.length} game${S.games.length === 1 ? "" : "s"}</span>
      <span class="spacer"></span>
      <span class="muted small" id="sync-last"></span>
      <button id="lib-sync" title="${hasUser ? "Fetch new games from your accounts" : "Add your usernames in Settings first"}">⟳ Sync</button>
      <button class="primary" id="lib-add">+ Add games</button></div>
    ${S.status?.engines?.stockfish ? "" : `<div class="card lib-nosf"><b>Stockfish isn't installed yet,</b> so games can't be analysed. You can still sync, paste and browse them. <a href="#/setup">Set it up</a></div>`}
    <div id="sync-box"></div>
    <div id="lib-body"></div></div>`;
  $("#lib-add").onclick = openImport;
  onPress($("#lib-sync"), startSync);
  renderLibrary();
  pollJobs();
  pollSync(true);
};

async function startSync() {
  if (!S.settings.chesscom_user && !S.settings.lichess_user) { toast("Add your chess.com / Lichess username in Settings first", true); location.hash = "#/settings"; return; }
  await api("POST", "/api/sync");
  pollSync();
}

async function pollSync(once) {
  clearTimeout(syncTimer);
  let st;
  try { st = await api("GET", "/api/sync"); } catch (e) { return; }
  S.sync = st;
  const box = $("#sync-box"), last = $("#sync-last"), btn = $("#lib-sync");
  if (!box) return;
  if (st.last) last.textContent = `Synced ${ago(st.last.finished || st.last.at)}`;
  if (st.state === "running") {
    btn.disabled = true;
    box.innerHTML = `<div class="mb12 g10 card row"><span class="spin"></span>
      <span>${esc(st.step)} <span class="muted">· ${st.added} new so far</span></span><span class="fill spacer"></span>
      <button class="sm" id="sync-stop">Stop</button></div>`;
    onPress($("#sync-stop"), () => api("POST", "/api/sync/cancel"));
    syncTimer = setTimeout(() => pollSync(), 700);
    return;
  }
  btn.disabled = false;
  if (!once && (st.state === "done" || st.state === "cancelled" || st.state === "error")) {
    await loadGames();
    LIB.fresh = st.added > 0; LIB.shown = 100;
    if (!box.isConnected) return;
    box.innerHTML = `<div class="mb12 g10 card row">
      <span>${st.state === "cancelled" ? "Sync stopped" : "Sync finished"}: <b>${st.added}</b> new game${st.added === 1 ? "" : "s"}${st.added ? " - showing them below. Nothing is analysed until you pick games." : "."}${st.filtered ? ` <span class="muted">${st.filtered.toLocaleString()} skipped by your <a href="#/settings">sync filters</a>.</span>` : ""}</span>
      ${st.errors.length ? `<span class="status-no small">${esc(st.errors.join(" · "))}</span>` : ""}
      <span class="fill spacer"></span><button class="sm ghost" id="sync-x">✕</button></div>`;
    $("#sync-x").onclick = () => (box.innerHTML = "");
    $(".page-head .muted").textContent = nGames(S.games.length);
    renderLibrary();
  }
}

const LIB_PERIODS = [["all", "Any date"], ["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 3 months"], ["365", "Last year"]];
const libOptions = (list, picked) => list.map(([v, l]) => `<option value="${v}" ${picked === v ? "selected" : ""}>${l}</option>`).join("");
const libChip = (key, val, label) => chipHtml(LIB[key] === val, `data-k="${key}" data-v="${val}"`, label);

function emptyLibrary(body) {
  const hasUser = !!(S.settings.chesscom_user || S.settings.lichess_user);
  const how = hasUser ? "Press <b>Sync</b> to fetch your game list, or paste a game."
    : "Add your chess.com / Lichess username in <a href='#/settings'>Settings</a> to sync your games, or paste a PGN or link.";
  body.innerHTML = `<div class="card empty"><h2>No games yet</h2>
      <p class="muted">${how}</p>
      <div class="row" style="justify-content:center">${hasUser ? `<button class="primary" id="emp-sync">⟳ Sync my games</button>` : ""}<button id="emp-add">+ Add games</button></div></div>`;
  $("#emp-add").onclick = openImport;
  onPress($("#emp-sync"), startSync);
}

function chipRow(fresh, tcs) {
  const tc = `<select id="lib-tc" aria-label="Time control"><option value="all">All time controls</option>${libOptions(tcs.map(t => [t, cap(t)]), LIB.tc)}</select>`;
  return `<div class="filters">
      <input type="search" id="lib-q" placeholder="Opponent, opening, ECO…" value="${esc(LIB.q)}">
      ${libChip("outcome", "all", "All")}${libChip("outcome", "win", "Wins")}${libChip("outcome", "loss", "Losses")}${libChip("outcome", "draw", "Draws")}
      <span class="sep"></span>
      ${libChip("side", "all", "Both colours")}${libChip("side", "White", "White")}${libChip("side", "Black", "Black")}
      <span class="sep"></span>
      ${libChip("status", "all", "Any")}${libChip("status", "analysed", "Analysed")}${libChip("status", "new", "Not analysed")}
      ${fresh ? chipHtml(LIB.fresh, `id="f-fresh"`, "New from last sync") : ""}
      <span class="oppr">${tcs.length > 1 ? tc : ""}
        <button type="button" class="chip" id="lib-morebtn" aria-expanded="${LIB.more}" aria-controls="lib-more"></button></span>
    </div>`;
}
function moreRow(tags) {
  const tag = `<select id="lib-tag" aria-label="Tag"><option value="">Any tag</option>${libOptions(tags.map(t => [esc(t), esc(t)]), esc(LIB.tag))}</select>`;
  const rating = (id, hint, value) => `<input class="w80" type="number" id="${id}" placeholder="${hint}" aria-label="Opponent rating, ${hint}" value="${esc(value)}">`;
  return `<div class="filters" id="lib-more" ${LIB.more ? "" : "hidden"}>
      <select id="lib-period" aria-label="Date">${libOptions(LIB_PERIODS, LIB.period)}</select>
      ${tags.length ? tag : ""}
      <span class="oppr"><span class="muted small">Opponent rating</span>${rating("opp-min", "min", LIB.oppMin)}<span class="muted">–</span>${rating("opp-max", "max", LIB.oppMax)}</span>
    </div>`;
}
function showMoreCount() {
  const b = $("#lib-morebtn"), n = [LIB.period !== "all", !!LIB.tag, LIB.oppMin !== "" || LIB.oppMax !== ""].filter(Boolean).length;
  b.textContent = n ? `More filters · ${n} on` : "More filters";
  b.classList.toggle("on", n > 0);
}
function tickedRow() {
  return `<div class="filters" id="sel-bar" ${SEL.size ? "" : "hidden"}>
      <span class="muted small" id="sel-count"></span>
      <a class="small" id="sel-matching" role="button" tabindex="0" hidden></a>
      <span class="sel-acts">
        <button class="ghost danger" id="sel-del" disabled>Delete</button>
        <button class="ghost" id="sel-pgn" disabled title="Annotated PGN of the ticked games, saved to Downloads">Export PGN</button>
        <button class="primary" id="sel-go" disabled>Analyse selected</button></span>
    </div>`;
}
const LIB_TABLE = `<div class="tight card fitwrap"><table class="list fit games"><thead><tr>
      <th class="c-sel"><input type="checkbox" id="sel-all" title="Select all shown"></th>
      <th class="c-date">Date</th><th class="c-who">Opponent</th><th class="c-side"></th><th class="c-res">Result</th><th class="c-tc">Time</th>${
        ""}<th class="c-op">Opening</th><th class="num c-acc">You</th><th class="num c-opp">Opp.</th><th class="c-err">Errors</th><th class="c-st">Status</th>
    </tr></thead><tbody id="lib-rows"></tbody></table></div>
    <div class="mt10 row" style="justify-content:center" id="more-box"></div>`;

function showFrom(key, value) { LIB[key] = value; LIB.shown = 100; }
function bindSearch() {
  let nt;
  $("#lib-q").oninput = e => {
    showFrom("q", e.target.value); renderRows();
    clearTimeout(nt);
    const q = LIB.q.trim();
    if (!q) { LIB.noteIds = null; return; }
    const found = r => { if (LIB.q.trim() === q) { LIB.noteIds = new Set(r.ids); renderRows(); } };
    nt = setTimeout(() => api("GET", "/api/notes/search?q=" + encodeURIComponent(q)).then(found).catch(() => {}), 200);
  };
}
function bindFilters(body) {
  $("#lib-morebtn").onclick = e => {
    LIB.more = !LIB.more; $("#lib-more").hidden = !LIB.more; e.currentTarget.setAttribute("aria-expanded", LIB.more);
  };
  if ($("#lib-tag")) $("#lib-tag").onchange = e => { showFrom("tag", e.target.value); renderRows(); };
  $$(".chip[data-k]", body).forEach(c => c.onclick = () => { showFrom(c.dataset.k, c.dataset.v); renderLibrary(); });
  if ($("#f-fresh")) $("#f-fresh").onclick = () => { LIB.fresh = !LIB.fresh; renderLibrary(); };
  for (const [sel, key] of [["#lib-period", "period"], ["#lib-tc", "tc"], ["#opp-min", "oppMin"], ["#opp-max", "oppMax"]]) {
    if ($(sel)) $(sel).onchange = e => { LIB[key] = e.target.value; renderRows(); };
  }
}

const nGames = n => `${n} game${n === 1 ? "" : "s"}`;
async function deleteTicked() {
  const b = $("#sel-del"), n = SEL.size;
  if (!n) return;
  if (!b.dataset.armed) {
    b.dataset.armed = "1"; b.textContent = `Delete ${nGames(n)}? Click again`;
    setTimeout(() => { if (b.isConnected) { delete b.dataset.armed; updateSel(); } }, 5000);
    return;
  }
  delete b.dataset.armed;
  await run(b, async () => {
    b.textContent = "Deleting…";
    const r = await api("POST", "/api/games/delete-many", { ids: [...SEL] });
    toast(`Deleted ${nGames(r.deleted)}. Sync won't bring them back (see Settings).`);
    SEL.clear();
  });
  await loadGames(); renderLibrary();
}
async function exportTicked() {
  const b = $("#sel-pgn");
  if (!SEL.size) return;
  await run(b, async () => {
    b.textContent = "Exporting…";
    const r = await api("POST", "/api/export/pgn", { ids: [...SEL] });
    const day = new Date().toISOString().slice(0, 10);
    const f = await api("POST", "/api/save-download", { name: `${day} chess review ${nGames(r.count)}.pgn`, text: r.pgn });
    toast(`Saved ${nGames(r.count)} (${r.analysed} with analysis) to ${f.path.replace(/^.*[\/\\]Downloads[\/\\]/, "Downloads/")}`);
  });
  b.textContent = "Export PGN"; updateSel();
}
const analysable = () => [...SEL].map(id => S.games.find(x => x.id === id)).filter(g => g && !g.analysed && g.player_color);
async function analyseTicked(e) {
  await run(e.currentTarget, async () => {
    const r = await api("POST", "/api/analyse-many", { ids: analysable().map(g => g.id) });
    SEL.clear();
    toast(`${nGames(r.queued)} queued`);
    pollJobs();
  });
  if ($("#sel-go")) renderRows();
}
function bindTicks() {
  $("#sel-all").onchange = e => {
    const ids = filteredGames().slice(0, LIB.shown).map(g => g.id);
    ids.forEach(id => e.target.checked ? SEL.add(id) : SEL.delete(id));
    renderRows();
  };
  $("#sel-matching").onclick = e => { e.preventDefault(); filteredGames().forEach(g => SEL.add(g.id)); renderRows(); };
  $("#sel-del").onclick = deleteTicked;
  $("#sel-pgn").onclick = exportTicked;
  $("#sel-go").onclick = analyseTicked;
}

function holdCursor(body) {
  const at = body.contains(document.activeElement) ? document.activeElement : null;
  const sel = at && at.selectionStart != null ? [at.selectionStart, at.selectionEnd] : null;
  if (at?.id === "opp-min") LIB.oppMin = at.value;
  if (at?.id === "opp-max") LIB.oppMax = at.value;
  return () => {
    const again = at?.id ? $("#" + at.id) : null;
    if (again) { again.focus(); if (sel) again.setSelectionRange(...sel); }
  };
}

function renderLibrary() {
  const body = $("#lib-body");
  if (!body) return;
  if (!S.games.length) return emptyLibrary(body);
  const putBack = holdCursor(body);
  const tcs = [...new Set(S.games.map(g => g.tc_category).filter(x => x && x !== "unknown"))];
  const tags = [...new Set(S.games.flatMap(g => g.tags || []))].sort();
  const fresh = S.sync?.last && S.games.some(g => g.imported_at >= S.sync.last.at);
  if (!fresh) LIB.fresh = false;
  if (tcs.length < 2 || !tcs.includes(LIB.tc)) LIB.tc = "all";
  if (!tags.includes(LIB.tag)) LIB.tag = "";
  body.innerHTML = `${chipRow(fresh, tcs)}
    ${moreRow(tags)}
    ${LIB_TABLE}
    ${tickedRow()}`;
  bindSearch();
  bindFilters(body);
  bindTicks();
  renderRows();
  putBack();
}

function filterGames(list, f, { now, syncedAt }) {
  const words = normSearch(f.q).split(" ").filter(Boolean);
  const since = f.period === "all" ? "" : new Date(now - (+f.period) * 86400e3).toISOString().slice(0, 10);
  const lo = f.oppMin === "" ? -1 : +f.oppMin, hi = f.oppMax === "" ? 1e9 : +f.oppMax;
  const freshAt = f.fresh ? syncedAt : null;
  const found = g => {
    if (!words.length || f.noteIds?.has(g.id)) return true;
    const hay = normSearch([g.white, g.black, g.opening, g.eco, ...(g.tags || [])].join(" "));
    return words.every(w => hay.includes(w));
  };
  return list.filter(g =>
    (f.outcome === "all" || g.outcome === f.outcome) &&
    (f.tc === "all" || g.tc_category === f.tc) &&
    (f.side === "all" || g.me === f.side) &&
    (f.status === "all" || (f.status === "analysed") === g.analysed) &&
    (!since || (g.played_at || "") >= since) &&
    ((lo < 0 && hi >= 1e9) || (g.opp_elo != null && g.opp_elo >= lo && g.opp_elo <= hi)) &&
    (!freshAt || g.imported_at >= freshAt) &&
    (!f.tag || (g.tags || []).includes(f.tag)) &&
    found(g));
}
const filteredGames = () => filterGames(S.games, LIB, { now: Date.now(), syncedAt: S.sync?.last?.at });

function statusCell(g) {
  const j = S.jobs[g.id] || g.job;
  if (j && j.state === "running") {
    const pct = jobPct(j);
    return `<span class="prog sm" title="Analysing: ${pct}%"><i style="width:${pct}%"></i></span><button class="sm ghost x" data-act="cancel" title="Stop">×</button>`;
  }
  if (j && j.state === "queued") return `<span class="muted small" title="Queued">Queued</span><button class="sm ghost x" data-act="cancel" title="Cancel">×</button>`;
  if (g.analysed) return `<span class="st-done" title="Analysed · depth ${g.depth}">✓ <span class="muted small">d${g.depth}</span></span>`;
  if (!g.player_color) return `<span class="muted small" title="Which side were you?">Side?</span> <button class="sm" data-act="White" title="I was White"><span class="side White"></span></button><button class="sm" data-act="Black" title="I was Black"><span class="side Black"></span></button>`;
  return `<button class="sm" data-act="analyse">Analyse</button>${j && j.state === "error" ? ` <span class="status-no small" title="${esc(j.error)}">!</span>` : ""}`;
}

function opponentCell(g, seen) {
  const opp = g.opponent ?? `${g.white} – ${g.black}`, tags = g.tags || [];
  const title = `${esc(opp)}${g.opp_elo ? ` (${g.opp_elo})` : ""}${tags.length ? " · " + esc(g.tags.join(", ")) : ""}${g.notes ? " · has notes" : ""}`;
  const n = g.opponent ? seen[g.opponent.toLowerCase()] : 0;
  const name = n >= 2 ? `<a class="who-name opp-link" href="#/opponent/${encodeURIComponent(g.opponent)}" title="${esc(opp)}: ${n} games against them, open their page"><b>${esc(opp)}</b></a>` : `<b class="who-name">${esc(opp)}</b>`;
  const elo = g.opp_elo ? `<span class="who-elo muted">(${g.opp_elo})</span>` : "";
  const mark = g.notes ? `<span class="who-elo mnote" aria-label="has notes">✎</span>` : "";
  const more = tags.length > 2 ? `<span class="who-more tag sm">+${tags.length - 2}</span>` : "";
  const chips = tags.slice(0, 2).map(t => `<span class="tag sm">${esc(t)}</span>`).join("") + more;
  return `<td title="${title}"><div class="who"><span class="who-line">${name}${elo}${mark}</span>${chips ? `<span class="who-tags">${chips}</span>` : ""}</div></td>`;
}
function moveCounts(g) {
  if (!g.analysed) return "";
  const kinds = [["brilliant", "br", "!!", "Brilliant"], ["great", "gr", "!", "Great"], ["blunders", "b", "B"], ["mistakes", "m", "M"], ["inaccuracies", "i", "I"]];
  const shown = kinds.filter(([k]) => g[k]).map(([k, cls, mark, title]) => `<span class="${cls}"${title ? ` title="${title}"` : ""}>${g[k]}${mark}</span>`);
  return `<span class="counts">${shown.join("") || `<span class="z">none</span>`}</span>`;
}
function gameRow(g, seen) {
  const timed = g.tc_category && g.tc_category !== "unknown";
  const tc = timed ? cap(g.tc_category) + (g.tc_category === "daily" ? "" : " " + fmtTC(g.time_control)) : "—";
  return `<tr class="click ${SEL.has(g.id) ? "sel" : ""}" data-id="${esc(g.id)}">
      <td class="c-sel"><input type="checkbox" class="sel" ${SEL.has(g.id) ? "checked" : ""}></td>
      <td class="muted"><a class="rowlink" href="#/review/${encodeURIComponent(g.id)}">${esc((g.played_at || "").slice(0, 10) || "—")}</a></td>
      ${opponentCell(g, seen)}
      <td>${g.me ? `<span class="side ${g.me}" title="You played ${g.me}"></span>` : ""}</td>
      <td><span class="res ${g.outcome}">${g.outcome === "unknown" ? esc(g.result) : cap(g.outcome)}</span></td>
      <td class="muted c-tc">${esc(tc)}</td>
      <td class="muted c-op" title="${esc(g.opening || "")}">${esc(g.opening || g.eco || "")}</td>
      <td class="num">${g.analysed ? `<b>${g.accuracy.toFixed(1)}</b>` : `<span class="muted">—</span>`}</td>
      <td class="num muted c-opp">${g.analysed && g.opp_accuracy != null ? g.opp_accuracy.toFixed(1) : ""}</td>
      <td class="c-err">${moveCounts(g)}</td>
      <td class="st">${statusCell(g)}</td></tr>`;
}
function rowButton(b, id) {
  if (b.dataset.act === "cancel") return run(b, () => api("POST", `/api/games/${encodeURIComponent(id)}/cancel`).then(pollJobs));
  const side = b.dataset.act === "analyse" ? null : b.dataset.act, g = S.games.find(x => x.id === id);
  if (side && g) g.player_color = side;
  run(b, () => analyse(id, side)).then(() => updateLibraryJobs(false));
}
function rowClick(e, tr) {
  const id = tr.dataset.id, b = e.target.closest("button");
  if (e.target.classList.contains("sel")) {
    e.stopPropagation();
    e.target.checked ? SEL.add(id) : SEL.delete(id);
    tr.classList.toggle("sel", e.target.checked); updateSel(); return;
  }
  if (e.target.closest(".opp-link")) { e.stopPropagation(); return; }
  if (b) { e.stopPropagation(); rowButton(b, id); return; }
  if (e.target.closest("td") === tr.firstElementChild) return;
  location.hash = `#/review/${encodeURIComponent(id)}`;
}
function moreRows(total, shown) {
  const more = $("#more-box");
  more.innerHTML = total > shown ? `<button id="more">Show ${Math.min(200, total - shown)} more</button><span class="muted small">${shown} of ${total}</span>`
    : (total > 20 ? `<span class="muted small">${total} games</span>` : "");
  if ($("#more")) $("#more").onclick = () => { LIB.shown += 200; renderRows(); };
}

function renderRows() {
  const tb = $("#lib-rows");
  if (!tb) return;
  const all = filteredGames(), rows = all.slice(0, LIB.shown);
  const seen = oppCounts();
  tb.innerHTML = rows.map(g => gameRow(g, seen)).join("") || `<tr><td colspan="11" class="muted" style="text-align:center;padding:20px">No games match.</td></tr>`;
  $$("tr.click", tb).forEach(tr => tr.onclick = e => rowClick(e, tr));
  moreRows(all.length, rows.length);
  showMoreCount();
  updateSel();
}

function updateSel() {
  for (const id of [...SEL]) { if (!S.games.some(x => x.id === id)) SEL.delete(id); }
  const btn = $("#sel-go"), c = $("#sel-count"), del = $("#sel-del"), mt = $("#sel-matching");
  if (!btn) return;
  const toAnalyse = analysable(), n = toAnalyse.length;
  $("#sel-bar").hidden = !SEL.size;
  btn.disabled = !n;
  btn.textContent = n ? `Analyse ${n} selected` : "Analyse selected";
  const px = $("#sel-pgn");
  if (px && px.textContent === "Export PGN") px.disabled = !SEL.size;
  if (del && !del.dataset.armed) { del.disabled = !SEL.size; del.textContent = SEL.size ? `Delete ${SEL.size}` : "Delete"; }
  const plies = toAnalyse.reduce((a, g) => a + (g.n_plies || 80), 0);
  c.textContent = `${SEL.size} selected${n ? ` · analysing ${n} takes about ${estMin(plies)} min at depth ${S.settings.depth}` : ""}`;
  if (mt) {
    const all = filteredGames().length;
    mt.hidden = !(SEL.size && SEL.size < all);
    mt.textContent = `Select all ${all.toLocaleString()} matching`;
  }
}

async function updateLibraryJobs(reload) {
  if (reload) { await loadGames(); renderRows(); return; }
  $$("#lib-rows tr.click").forEach(tr => {
    const g = S.games.find(x => x.id === tr.dataset.id);
    if (g) $(".st", tr).innerHTML = statusCell(g);
  });
}

if (typeof module === "object") module.exports = { filterGames };
