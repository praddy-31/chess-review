"use strict";

const POS = new Map();
async function getPos(fen) {
  if (POS.has(fen)) return POS.get(fen);
  const p = await api("POST", "/api/position", { fen });
  if (POS.size > 400) POS.clear();
  POS.set(fen, p);
  return p;
}
async function playLineFrom(fen, ucis) { return (await api("POST", "/api/line", { fen, moves: ucis })).steps; }

const LIVE = { fen: null, timer: null, data: null, cb: null, startTimer: null, n: 0 };
function liveWatch(fen, cb) {
  LIVE.cb = cb;
  if (LIVE.fen === fen) { if (LIVE.data) cb(LIVE.data); return; }
  LIVE.fen = fen; LIVE.data = null;
  const n = ++LIVE.n;
  clearTimeout(LIVE.timer); clearTimeout(LIVE.startTimer);
  cb(null);
  LIVE.startTimer = setTimeout(async () => {
    try {
      const d = await api("POST", "/api/live/start", { fen, multipv: 3 });
      if (LIVE.n !== n) return;
      LIVE.data = d; LIVE.cb && LIVE.cb(d);
      if (d.running) LIVE.timer = setTimeout(livePoll, 300);
    } catch (e) { if (LIVE.n === n) { LIVE.data = { error: e.message, lines: [] }; LIVE.cb && LIVE.cb(LIVE.data); } }
  }, 160);
}
async function livePoll() {
  const fen = LIVE.fen, n = LIVE.n;
  if (!fen) return;
  try {
    const d = await api("GET", "/api/live?fen=" + encodeURIComponent(fen));
    if (LIVE.n !== n) return;
    if (!d.stale) { LIVE.data = d; LIVE.cb && LIVE.cb(d); }
    if (d.running || d.stale) LIVE.timer = setTimeout(livePoll, 450);
  } catch (e) { if (LIVE.n === n) LIVE.timer = setTimeout(livePoll, 1500); }
}
function liveStop() {
  clearTimeout(LIVE.timer); clearTimeout(LIVE.startTimer);
  if (LIVE.fen) api("POST", "/api/live/stop").catch(() => {});
  LIVE.fen = null; LIVE.data = null; LIVE.cb = null; LIVE.n++;
}

function liveHtml(d, opts = {}) {
  const cur = S.settings?.live_strength || "medium";
  const seg = `<span class="seg" role="group" aria-label="Engine strength">${[["low", "Low"], ["medium", "Medium"], ["high", "High"]].map(([k, l]) => `<button class="seg-b ${cur === k ? "on" : ""}" aria-pressed="${cur === k}" data-str="${k}" title="${STRENGTH_HELP[k]}">${l}</button>`).join("")}</span>`;
  const head = t => `<div class="ll-head"><span class="ll-title">Engine</span>${seg}${t}</div>`;
  if (!d) return head(`<span class="muted small">starting…</span>`) + `<div class="ll-body"><div class="ll skel"></div><div class="ll skel"></div><div class="ll skel"></div></div>`;
  if (d.error) return head("") + `<div class="ll-body"><span class="status-no small">${esc(d.error)}</span></div>`;
  if (d.game_over) return head("") + `<div class="ll-body"><span class="ink2">${d.reason === "checkmate" ? `Checkmate (${d.game_over})` : "Draw"}</span></div>`;
  const lines = d.lines || [];
  const status = `<span class="muted small">depth ${d.depth || 0}${d.target_depth ? ` of ${d.target_depth}` : ""}${d.running ? ` <span class="pulse" aria-label="thinking"></span>` : ""}</span>`;
  return head(status) + `<div class="ll-body">${lines.map((l, li) => `<div class="ll">
      <span class="ll-ev ${evalWhite(l) >= 0 ? "w" : "b"}">${evalStr(l)}</span>
      <span class="ll-moves">${l.san.slice(0, opts.max || 10).map((s, mi) => `<a class="ll-mv" data-li="${li}" data-mi="${mi}" role="button" tabindex="0">${esc(s)}</a>`).join(" ")}</span></div>`).join("")
    || `<div class="ll skel"></div>`}</div>`;
}
const STRENGTH_HELP = { low: "Depth 14, 1 core, at most 15 s: cool and quiet", medium: "Depth 20, 2 cores, at most 45 s",
  high: "Depth 30, all the cores in Settings, at most 90 s: strongest, warms the Mac" };
function bindLive(el, onPlay) {
  el.onclick = e => {
    const sb = e.target.closest("[data-str]");
    if (sb) {
      S.settings.live_strength = sb.dataset.str;
      api("POST", "/api/settings", { live_strength: sb.dataset.str }).catch(() => {});
      const fen = LIVE.fen, cb = LIVE.cb;
      if (fen && cb) { LIVE.fen = null; liveWatch(fen, cb); }
      return;
    }
    const a = e.target.closest(".ll-mv");
    if (!a || !LIVE.data) return;
    const l = LIVE.data.lines[+a.dataset.li];
    if (l) run(a, () => onPlay(l.uci.slice(0, +a.dataset.mi + 1)));
  };
}

function reviewPlayable() {
  if (!R.board || R.retry || R.line) return;
  const fen = R.board.state && R.board.state.fen;
  if (!fen) return;
  getPos(fen).then(p => {
    if (!R.board || R.board.state?.fen !== fen || R.retry || R.line) return;
    R.board.setMoves(p.moves, (uci, m) => whatifPlay(uci, m));
  }).catch(() => {});
}
function whatifPlay(uci, m) {
  const rv = S.review.review;
  if (!R.whatif) {
    const p = R.idx ? rv.plies[R.idx - 1] : null;
    const fen = R.board.state.fen;
    const before = p && shows_before(p) && fen === p.fen_before;
    R.whatif = { base: fen, gameMoves: before ? R.idx - 1 : R.idx, steps: [], pos: 0, eval0: R.shownEval };
  }
  const w = R.whatif;
  const from = w.pos ? w.steps[w.pos - 1].fen : w.base;
  w.steps = w.steps.slice(0, w.pos);
  w.steps.push({ uci, san: m.san, fen: m.fen, label: labelFrom(from) + m.san });
  w.pos = w.steps.length;
  R.whatifAnimate = true;
  draw();
}
function whatifFen() { const w = R.whatif; return w.pos ? w.steps[w.pos - 1].fen : w.base; }
function whatifGo(d) {
  const w = R.whatif;
  if (d === -1) { if (w.pos > 0) w.pos--; else { R.whatif = null; } }
  else if (d === 1 && w.pos < w.steps.length) { w.pos++; R.whatifAnimate = true; }
  draw();
}
function whatifCard() {
  const w = R.whatif;
  const chipsH = w.steps.map((s, i) => `<a class="mchip ${i + 1 === w.pos ? "cur" : ""}" data-wi="${i + 1}" role="button" tabindex="0">${esc(i === 0 || turnOf(w.steps[i - 1].fen) === "White" ? s.label : s.san)}</a>`).join("");
  return `<div class="coach whatif">
    <div class="coach-head"><span class="mv-big">Your idea</span><span class="muted small">from ${esc(w.gameMoves ? S.review.review.plies[w.gameMoves - 1].label + S.review.review.plies[w.gameMoves - 1].san : "the start")}</span><span class="fill"></span>
      <span class="muted small">${turnOf(whatifFen())} to play</span></div>
    <div class="coach-rows"><span class="muted">Moves</span><span>${chipsH || `<span class="muted small">Move a piece on the board.</span>`}</span></div>
    <div class="live" id="wi-live">${liveHtml(LIVE.fen === whatifFen() ? LIVE.data : null)}</div>
    <div class="coach-actions">
      <button class="sm" id="wi-back">Back to the game (Esc)</button>
      <button class="sm" id="wi-board">Open on the Board</button>
      <span class="muted small">← → step through your line · click an engine move to play it</span>
    </div></div>`;
}
function bindWhatif() {
  const w = R.whatif;
  $$("[data-wi]").forEach(a => a.onclick = () => { w.pos = +a.dataset.wi; draw(); });
  if ($("#wi-back")) $("#wi-back").onclick = () => { R.whatif = null; draw(); };
  if ($("#wi-board")) $("#wi-board").onclick = () => openBoardFromReview();
  const box = $("#wi-live");
  if (box) bindLive(box, async ucis => {
    const fen = whatifFen();
    const steps = await playLineFrom(fen, ucis);
    if (!$("#wi-live") || R.whatif !== w || whatifFen() !== fen) return;
    w.steps = w.steps.slice(0, w.pos);
    let f = fen;
    for (const s of steps) { w.steps.push({ uci: s.uci, san: s.san, fen: s.fen, label: labelFrom(f) + s.san }); f = s.fen; }
    w.pos = w.steps.length; R.whatifAnimate = true; draw();
  });
  liveWatch(whatifFen(), d => {
    const el = $("#wi-live");
    if (el && R.whatif) el.innerHTML = liveHtml(d);
    if (d && d.lines && d.lines.length && R.whatif) {
      R.shownEval = evalWhite(d.lines[0]);
      paintEvalBar(R.shownEval, R.flipped);
      if (R.board && R.board.state && R.board.state.fen === whatifFen())
        R.board.state.arrows = [[d.lines[0].uci[0], cssv("--sev-best")]], R.board._overlay();
    }
  });
}
function paintEvalBar(e, flipped) {
  const bar = $("#evalbar");
  if (!bar) return;
  const white = winPct(e) / 100;
  bar.classList.toggle("flip", flipped);
  $("i", bar).style.height = ((flipped ? 1 - white : white) * 100) + "%";
  $("b", bar).textContent = Math.abs(e) >= 10 ? "M" : (e >= 0 ? "+" : "") + e.toFixed(1);
}
function openBoardFromReview() {
  const rv = S.review.review;
  const w = R.whatif;
  let upto;
  if (w) upto = w.gameMoves;
  else { const p = R.idx ? rv.plies[R.idx - 1] : null; upto = p && shows_before(p) ? R.idx - 1 : R.idx; }
  S.boardSeed = {
    fen: rv.start_fen, game: rv.plies.map(p => p.played_uci), at: upto,
    extra: w ? w.steps.slice(0, w.pos).map(s => s.uci) : [],
    flipped: R.flipped, title: `${rv.white} vs ${rv.black}`, game_id: S.review.id,
  };
  location.hash = "#/board";
}

const BV = { root: null, cur: null, flipped: false, board: null, title: "", game_id: null, engine: true, animate: false };
const mkNode = (fen, parent = null, step = null) => ({ fen, parent, kids: [], uci: step?.uci || null, san: step?.san || null,
  label: parent ? labelFrom(parent.fen) : "", opening: step?.opening || null });
function openingOf(n) { for (let x = n; x; x = x.parent) if (x.opening) return x.opening; return null; }
function addChild(node, step) {
  let k = node.kids.find(c => c.uci === step.uci);
  if (!k) { k = mkNode(step.fen, node, step); node.kids.push(k); }
  return k;
}
function pathTo(node) { const out = []; for (let n = node; n && n.parent; n = n.parent) out.unshift(n); return out; }

async function boardFromSeed(seed) {
  BV.root = mkNode(seed.fen);
  BV.title = seed.title || ""; BV.game_id = seed.game_id || null; BV.flipped = !!seed.flipped;
  let n = BV.root;
  const steps = seed.game?.length ? await playLineFrom(seed.fen, seed.game) : [];
  let atNode = BV.root;
  steps.forEach((s, i) => { n = addChild(n, s); n.game = true; if (i + 1 === seed.at) atNode = n; });
  if (!seed.at) atNode = BV.root;
  BV.cur = atNode;
  if (seed.extra?.length) {
    const ex = await playLineFrom(atNode.fen, seed.extra);
    let m = atNode;
    for (const s of ex) m = addChild(m, s);
    BV.cur = m;
  }
}

VIEWS.board = async function () {
  onLeave(() => { liveStop(); clearTimeout(bvPracTimer); });
  const n = visit("board");
  if (S.boardSeed) { const sd = S.boardSeed; S.boardSeed = null; await boardFromSeed(sd); if (stale(n)) return; }
  else if (!BV.root) { BV.root = mkNode("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"); BV.cur = BV.root; BV.title = ""; }
  const m = $("#main");
  m.innerHTML = `<div class="page page-wide">
    <div class="page-head rv-head"><div><div class="crumb">Board${BV.title ? ` / ${esc(BV.title)}` : ""}</div><h1>Analysis board</h1>
      <div class="mt2 small ink2">Play any moves; the engine follows along.${BV.game_id ? ` <a href="#/review/${encodeURIComponent(BV.game_id)}">Back to the review</a>` : ""}</div></div>
      <span class="spacer"></span><button class="ghost" id="bv-new">New board</button></div>
    <div class="rv">
      <div class="rv-left">
        <div class="boardwrap"><div class="evalbar" id="evalbar"><i></i><b></b></div><svg class="board" id="board" role="img" aria-label="Analysis board"></svg></div>
        <div class="navbar">
          <button class="nb" data-bgo="start" aria-label="Start" title="Start (Home)">⏮</button><button class="nb" data-bgo="-1" aria-label="Back" title="Back (←)">◀</button>
          <button class="nb" data-bgo="1" aria-label="Forward" title="Forward (→)">▶</button><button class="nb" data-bgo="end" aria-label="End" title="End of line (End)">⏭</button>
          <button class="nb" id="bv-flip" title="Flip (F)">Flip</button><button class="nb" id="bv-del" title="Delete this move and what follows (Delete)">Delete move</button>
          <span class="hint">drag or click to move · ← → · F flip</span>
        </div>
        <div class="card fenrow"><label class="muted small" for="bv-fen">FEN</label><input id="bv-fen" class="mono small" spellcheck="false"><button class="sm" id="bv-load">Load</button><button class="sm ghost" id="bv-copy">Copy</button></div>
      </div>
      <div class="rv-right">
        <div class="card live" id="bv-live"></div>
        <div class="bv-prac small" id="bv-prac" hidden></div>
        <div class="card"><div class="ll-head"><span class="ll-title">Moves</span><span class="muted small" id="bv-turn"></span></div><div class="opening-name" id="bv-opening"></div><div class="tree" id="bv-tree"></div>
          <div class="mt10 g8 row"><input class="fill" id="bv-name" placeholder="Name this line…"><button class="sm" id="bv-save">Save line</button></div></div>
        <div class="card coach-ask" id="bv-coach"></div>
        <div class="card"><div class="ll-head"><span class="ll-title">Saved lines</span></div><div id="bv-saved" class="saved"></div></div>
      </div>
    </div></div>`;
  BV.board = new ChessBoard($("#board"));
  $$("[data-bgo]").forEach(b => b.onclick = () => bvGo(b.dataset.bgo === "start" || b.dataset.bgo === "end" ? b.dataset.bgo : +b.dataset.bgo));
  $("#bv-flip").onclick = () => { BV.flipped = !BV.flipped; bvDraw(); };
  $("#bv-del").onclick = bvDelete;
  $("#bv-new").onclick = () => { BV.root = mkNode("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"); BV.cur = BV.root; BV.title = ""; BV.game_id = null; VIEWS.board(); };
  $("#bv-load").onclick = async () => {
    const fen = $("#bv-fen").value.trim();
    try { const p = await api("POST", "/api/position", { fen }); if (!$("#bv-fen")) return; BV.root = mkNode(p.fen); BV.cur = BV.root; BV.title = ""; BV.game_id = null; bvDraw(); }
    catch (e) { toast("That FEN isn't a legal position", true); }
  };
  $("#bv-fen").onkeydown = e => { if (e.key === "Enter") $("#bv-load").click(); };
  $("#bv-copy").onclick = () => copyText(BV.cur.fen);
  onPress($("#bv-save"), async () => {
    const path = pathTo(BV.cur);
    if (!path.length) return toast("Play some moves first");
    const box = $("#bv-name");
    const name = box.value.trim() || `${BV.title || "Line"} · ${path[0].label}${path[0].san}`;
    await api("POST", "/api/variations", { name, fen: BV.root.fen, moves: path.map(n => n.uci), game_id: BV.game_id });
    box.value = ""; toast("Line saved"); bvSaved();
  });
  bindLive($("#bv-live"), async ucis => {
    const from = BV.cur;
    const steps = await playLineFrom(from.fen, ucis);
    if (!$("#bv-live") || BV.cur !== from) return;
    let n = from;
    for (const s of steps) n = addChild(n, s);
    BV.cur = n; BV.animate = true; bvDraw();
  });
  document.onkeydown = e => {
    if (e.target.closest("input,textarea,select")) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key;
    if (k === "ArrowRight") bvGo(1); else if (k === "ArrowLeft") bvGo(-1);
    else if (k === "Home") bvGo("start"); else if (k === "End") bvGo("end");
    else if (k === "f") { BV.flipped = !BV.flipped; bvDraw(); }
    else if (k === "Delete" || k === "Backspace") bvDelete();
    else return;
    e.preventDefault();
  };
  bvDraw();
  bvSaved();
};
function bvGo(d) {
  if (d === "start") BV.cur = BV.root;
  else if (d === "end") { while (BV.cur.kids.length) BV.cur = BV.cur.kids[0]; }
  else if (d === -1) { if (BV.cur.parent) BV.cur = BV.cur.parent; }
  else if (d === 1 && BV.cur.kids.length) { BV.cur = BV.cur.kids[0]; BV.animate = true; }
  bvDraw();
}
function bvDelete() {
  const n = BV.cur;
  if (!n.parent) return;
  n.parent.kids = n.parent.kids.filter(k => k !== n);
  BV.cur = n.parent; bvDraw();
}
function bvDraw() {
  const n = BV.cur;
  BV.board.draw({ fen: n.fen, lastUci: n.uci, flipped: BV.flipped, animate: BV.animate });
  BV.animate = false;
  $("#bv-fen").value = n.fen;
  $("#bv-turn").textContent = `${turnOf(n.fen)} to play`;
  const op = openingOf(n);
  $("#bv-opening").textContent = op || (BV.root.fen.startsWith("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR") && n === BV.root ? "Starting position" : "");
  $("#bv-opening").title = op ? "Opening name from the Lichess list (by position)" : "";
  getPos(n.fen).then(p => {
    if (BV.cur !== n) return;
    BV.board.setMoves(p.moves, (uci, m) => { BV.cur = addChild(BV.cur, { uci, san: m.san, fen: m.fen, opening: m.opening }); BV.animate = true; bvDraw(); });
  }).catch(() => {});
  bvCoachCard(n);
  $("#bv-tree").innerHTML = BV.root.kids.length ? treeHtml(BV.root.kids[0], true) : `<span class="muted small">No moves yet. Drag a piece, or click it and then a square.</span>`;
  $$("#bv-tree [data-node]").forEach(a => a.onclick = () => { BV.cur = NODE_BY_ID.get(+a.dataset.node); bvDraw(); });
  bvPractical(n);
  const live = $("#bv-live");
  liveWatch(n.fen, d => {
    if (BV.cur !== n || !$("#bv-live")) return;
    live.innerHTML = liveHtml(d);
    if (d && d.lines && d.lines.length) {
      paintEvalBar(evalWhite(d.lines[0]), BV.flipped);
      BV.board.state.arrows = [[d.lines[0].uci[0], cssv("--sev-best")]]; BV.board._overlay();
    }
  });
}
let bvPracTimer = null;
function bvPractical(n) {
  const box = $("#bv-prac");
  if (!box) return;
  clearTimeout(bvPracTimer);
  box.hidden = true;
  if (typeof PRAC_OFF !== "undefined" && PRAC_OFF) return;
  const show = r => {
    if (BV.cur !== n || !$("#bv-prac")) return;
    if (!r || r === "pending" || r.same) { box.hidden = true; return; }
    box.hidden = false;
    box.innerHTML = `<span class="muted" title="The most likely move for players at your level that is within 5 points of win chance of the best">Practical</span> <a class="mchip" id="bv-prac-mv" role="button" tabindex="0">${esc(r.san)}</a> ${r.p}% at your level${r.gap ? `, ${r.gap} points off ${esc(r.best_san)}` : ", as good as the best"} · ${esc(r.best_san)} is found by ${r.p_best}%`;
    $("#bv-prac-mv").onclick = () => { BV.board.state.arrows = [[r.uci, "#4a8fd4"]]; BV.board._overlay(); };
  };
  if (PRAC.has(n.fen)) return show(PRAC.get(n.fen));
  bvPracTimer = setTimeout(() => {
    if (BV.cur !== n) return;
    PRAC.set(n.fen, "pending");
    api("GET", "/api/practical?fen=" + encodeURIComponent(n.fen)).then(d => {
      if (!d.available) PRAC_OFF = true;
      PRAC.set(n.fen, d.practical || null); show(d.practical);
    }).catch(() => PRAC.delete(n.fen));
  }, 900);
}

const NODE_BY_ID = new Map();
let nodeSeq = 0;
function nodeId(n) { if (!n._id) { n._id = ++nodeSeq; } NODE_BY_ID.set(n._id, n); return n._id; }
function treeHtml(start, top) {
  let h = "", n = start, needNum = true;
  while (n) {
    const white = turnOf(n.parent.fen) === "White";
    const num = white ? n.label : (needNum ? n.label : "");
    h += `<a class="tm ${n === BV.cur ? "cur" : ""}" data-node="${nodeId(n)}" role="button" tabindex="0">${num ? `<span class="muted">${esc(num)}</span>` : ""}${esc(n.san)}</a> `;
    needNum = false;
    const sibs = n.parent.kids;
    if (sibs[0] === n && sibs.length > 1) {
      for (const v of sibs.slice(1)) h += `<span class="tv">(${treeHtml(v, false)})</span> `;
      needNum = true;
    }
    n = n.kids[0];
  }
  return top ? `<div class="tline">${h}</div>` : h.trim();
}
async function bvSaved() {
  const box = $("#bv-saved");
  if (!box) return;
  let vs = [];
  try { vs = (await api("GET", "/api/variations")).variations; } catch (e) {}
  box.innerHTML = vs.length ? vs.map(v => `<div class="sv"><a data-load="${v.id}" role="button" tabindex="0"><b>${esc(v.name)}</b> <span class="muted small">${esc(v.san.slice(0, 6).join(" "))}${v.san.length > 6 ? " …" : ""}</span></a><button class="ghost sm" data-delv="${v.id}" aria-label="Delete">✕</button></div>`).join("")
    : `<span class="muted small">Lines you save show up here.</span>`;
  $$("[data-load]", box).forEach(a => onPress(a, async () => {
    const v = vs.find(x => x.id === +a.dataset.load);
    await boardFromSeed({ fen: v.fen, game: v.moves, at: v.moves.length, title: v.name, game_id: v.game_id });
    if ($("#bv-saved")) VIEWS.board();
  }));
  $$("[data-delv]", box).forEach(b => onPress(b, async () => { await api("DELETE", `/api/variations/${b.dataset.delv}`); bvSaved(); }));
}

const PZ = { q: null, item: null, filter: { motif: "", kind: "" }, more: false, board: null };
const MOTIF_NAME = { "fork": "Fork", "pin": "Pin", "hanging piece": "Undefended piece", "material": "Win material", "mate": "Mate",
  "back-rank mate": "Back-rank mate", "discovered check": "Discovered check", "promotion": "Promotion", "advantage": "Better move" };
const ARROW = { best: () => cssv("--sev-best"), reply: () => "#7c8aa5", mine: () => cssv("--sev-mistake"), threat: () => cssv("--sev-blunder") };

const pzModes = cur => `<div class="tabs pz-modes" role="tablist"><a ${tabAttrs(cur === "puzzles")} href="#/puzzles">Puzzles</a><a ${tabAttrs(cur === "convert")} href="#/puzzles/convert">Convert the win</a></div>`;
VIEWS.puzzles = async function (arg) {
  onLeave(() => { clearInterval(PZ.tick); PZ.tick = null; });
  if (arg === "convert") return cvView();
  const m = $("#main");
  m.innerHTML = `<div class="page page-wide pz-page">${pzModes("puzzles")}
    <div class="rv">
      <div class="rv-left">
        <div class="boardwrap"><svg class="board" id="board" role="img" aria-label="Puzzle board"></svg></div>
      </div>
      <div class="rv-right" id="pz-side"></div>
    </div></div>`;
  PZ.board = new ChessBoard($("#board"));
  document.onkeydown = e => {
    if (e.target.closest("input,textarea,select")) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const p = PZ.item, k = e.key;
    if (k === "Enter" && p?.done) $("#pz-next")?.click();
    else if ((k === "1" || k === "2") && p && p.asking) pzGuess(k === "1" ? "one" : "several");
    else if (k === "h" && p && !p.done && !p.locked && !p.asking) pzHint();
    else if (k === "r" && p?.locked) pzRetry();
    else if (k === "f") { PZ.board.flipped = !PZ.board.flipped; p?.done ? pzWhyDraw() : pzDraw(); }
    else if (p?.done && (k === "ArrowRight" || k === "ArrowLeft")) pzWhyStep(k === "ArrowRight" ? 1 : -1);
    else if (p?.done && k === "Home") pzWhyGo(0);
    else return;
    e.preventDefault();
  };
  await pzLoad();
};
async function pzLoad() {
  const f = PZ.filter;
  if (S.pzSet) { PZ.set = S.pzSet; S.pzSet = null; }
  const qs = new URLSearchParams({ motif: f.motif, kind: f.kind, more: PZ.more ? "1" : "0", ids: PZ.set ? PZ.set.ids.join(",") : "" });
  const n = visit("puzzles");
  let pq;
  try { pq = await api("GET", "/api/puzzles?" + qs); }
  catch (e) { if (!stale(n)) $("#pz-side").innerHTML = `<div class="card status-no">${esc(e.message)}</div>`; return; }
  if (stale(n)) return;
  PZ.q = pq;
  refreshPuzzleBadge();
  pzStart(PZ.q.queue[0] || null);
}
function updatePuzzleBadge(q) {
  const b = $("#pz-badge");
  if (!b || !q) return;
  const left = Math.max(0, q.per_day - q.done_today);
  const avail = q.due_count + q.new_count;
  b.textContent = Math.min(left, avail);
  b.hidden = !Math.min(left, avail);
}
function pzStart(item) {
  clearInterval(PZ.tick);
  PZ.item = item ? { ...item, idx: 0, cur: item.fen, wrong: false, misses: 0, hints: 0, done: false, msg: null, last: item.last_uci,
    busy: false, locked: false, alt: null, why: item.why || null, view: null,
    asking: !!(PZ.q && PZ.q.ask_judgement), guess: null, truth: item.kind === "tactic" ? "one" : "several",
    clock: !!(PZ.q && PZ.q.clock && item.budget), t0: null, slow: false } : null;
  if (!item) { PZ.board.setMoves(null); PZ.board.draw({ fen: "8/8/8/8/8/8/8/8 w - - 0 1" }); pzSide(); return; }
  const flipped = item.color === "Black";
  if (item.prev_fen && item.last_uci) {
    PZ.board.draw({ fen: item.prev_fen, flipped });
    PZ.item.busy = true;
    pzSide();
    setTimeout(() => { if (!PZ.item || PZ.item.id !== item.id) return; PZ.item.busy = false; PZ.board.draw({ fen: item.fen, lastUci: item.last_uci, flipped, animate: true }); pzArm(); pzSide(); }, 450);
  } else { PZ.board.draw({ fen: item.fen, flipped }); pzArm(); pzSide(); }
}
function pzDraw(extra = {}) {
  const p = PZ.item;
  if (!p) return;
  PZ.board.draw({ fen: p.cur, lastUci: p.last, marks: p.marks || [], arrows: p.arrows || [], ...extra });
  pzArm();
}
function pzArm() {
  const p = PZ.item;
  if (!p || p.done || p.busy || p.locked || p.asking) { PZ.board.setMoves(null); return; }
  if (p.clock && !p.t0 && $("#pz-side")) pzClockStart(p);
  const fen = p.cur;
  getPos(fen).then(pos => { if (PZ.item === p && p.cur === fen && !p.done && !p.busy && !p.locked) PZ.board.setMoves(pos.moves, pzMove); });
}
async function pzMove(uci, m) {
  const p = PZ.item;
  if (!p || p.done || p.busy || p.locked) return;
  const want = p.solution[p.idx];
  p.marks = []; p.arrows = [];
  return uci === want ? pzRight(p, uci, m) : pzOther(p, uci, m);
}
function pzRight(p, uci, m) {
  const from = p.cur, was = p.last;
  p.cur = m.fen; p.last = uci; p.idx++;
  p.msg = null;
  pzDraw({ animate: true });
  if (p.idx >= p.solution.length) return pzFinish();
  p.busy = true; pzSide();
  setTimeout(async () => {
    let st;
    try { [st] = await playLineFrom(p.cur, [p.solution[p.idx]]); }
    catch (e) {
      toast(e.message, true); p.cur = from; p.last = was; p.idx--; p.busy = false;
      if (PZ.item === p) { pzDraw(); pzSide(); }
      return;
    }
    if (PZ.item !== p) return;
    p.cur = st.fen; p.last = st.uci; p.idx++; p.busy = false;
    p.msg = { kind: "ok", text: `Good. They reply ${esc(st.san)}; keep going.` };
    if (p.idx >= p.solution.length) return pzFinish();
    pzDraw({ animate: true }); pzSide();
  }, 420);
}
async function pzOther(p, uci, m) {
  p.busy = true; p.msg = { kind: "wait", text: `Checking ${esc(m.san)}…` };
  const before = p.cur;
  p.cur = m.fen; p.last = uci; pzDraw({ animate: true }); pzSide();
  let res = null;
  try { res = await api("POST", "/api/grade", { fen: before, uci, record: false, fastest: true }); } catch (e) { toast(e.message, true); }
  if (PZ.item !== p) return;
  p.busy = false;
  if (res && res.solved) {
    p.alt = m.san;
    p.msg = { kind: "ok", text: `<b>${esc(m.san)}</b> works too${res.label === "Best" ? "" : ` (${pzPoints(res)} off ${esc(p.solution_san[p.idx])})`}.` };
    return pzFinish();
  }
  if (res && res.slower) {
    p.cur = before; p.last = null;
    p.msg = { kind: "hint", text: `<b>${esc(m.san)}</b> mates too, but slower (mate in ${res.mate_after + 1} instead of ${res.mate_before}). Find the fastest.` };
    pzDraw({ animate: false }); pzSide();
    return;
  }
  pzMiss(p, m, before, res);
}
const pzPoints = res => `${Math.round(res.pp)} point${Math.round(res.pp) === 1 ? "" : "s"}`;
function pzMiss(p, m, before, res) {
  p.wrong = true; p.misses++;
  p.locked = true; p.retryFen = before;
  p.arrows = res && res.reply_uci ? [[res.reply_uci, ARROW.threat(), { label: "!" }]] : [];
  p.msg = { kind: "no", text: pzMissText(m, res) };
  pzDraw(); pzSide();
}
function pzMissText(m, res) {
  if (!res) return "That's not it.";
  const reply = res.reply_line?.length ? res.reply_line : [];
  const answer = more => reply.length ? ` The red arrow is their answer, <b>${esc(reply[0])}</b>${more}.` : "";
  if (res.mate_before && !res.mate_after) return `<b>${esc(m.san)}</b> isn't it: you had mate in ${res.mate_before}, and this lets it go.${answer("")}`;
  const how = res.label === "Good" ? "playable, but" : `a${res.label === "Inaccuracy" ? "n" : ""} ${res.label.toLowerCase()},`;
  const then = reply.length > 1 ? ` (then ${esc(reply.slice(1, 4).join(" "))})` : "";
  return `<b>${esc(m.san)}</b> isn't it: ${how} it costs ${pzPoints(res)} of win chance.${answer(then)}`;
}
function pzRetry() {
  const p = PZ.item;
  if (!p || !p.locked) return;
  p.locked = false; p.cur = p.retryFen; p.last = null; p.arrows = []; p.msg = { kind: "hint", text: "Try again." };
  pzDraw({ animate: false }); pzSide();
}
function pzHint() {
  const p = PZ.item;
  if (!p || p.done || p.busy || p.locked) return;
  const want = p.solution[p.idx];
  p.hints = Math.max(p.hints, Math.min(3, p.hints + 1));
  const accent = cssv("--accent");
  if (p.hints === 1) { p.marks = [{ sq: want.slice(0, 2), color: accent }]; p.msg = { kind: "hint", text: "This piece moves." }; }
  else if (p.hints === 2) { p.marks = [{ sq: want.slice(0, 2), color: accent }, { sq: want.slice(2, 4), color: accent }]; p.msg = { kind: "hint", text: "From here to there." }; }
  else return pzShow();
  pzDraw(); pzSide();
}
async function pzShow() {
  const p = PZ.item;
  p.hints = 3; p.wrong = true; p.busy = true; p.marks = [];
  pzSide();
  const rest = p.solution.slice(p.idx);
  let steps;
  try { steps = await playLineFrom(p.cur, rest); }
  catch (e) {
    toast(e.message, true); p.busy = false; p.hints = 2;
    if (PZ.item === p) { pzDraw(); pzSide(); }
    return;
  }
  for (const st of steps) {
    if (PZ.item !== p) return;
    p.cur = st.fen; p.last = st.uci; p.idx++;
    p.arrows = [];
    pzDraw({ animate: true });
    await new Promise(r => setTimeout(r, 650));
  }
  p.busy = false;
  p.shown = true;
  pzFinish();
}
function pzClockStart(p) {
  p.t0 = Date.now();
  clearInterval(PZ.tick);
  PZ.tick = setInterval(() => {
    if (PZ.item !== p || p.done) { clearInterval(PZ.tick); return; }
    const used = (Date.now() - p.t0) / 1000, left = p.budget - used;
    if (left <= 0 && !p.slow) { p.slow = true; pzSide(); }
    const el = $("#pz-clock");
    if (el) { el.querySelector("i").style.width = `${Math.max(0, Math.min(100, 100 * left / p.budget))}%`; el.querySelector("span").textContent = left > 0 ? `${Math.ceil(left)} s` : "over time"; el.classList.toggle("over", left <= 0); }
  }, 200);
}
function pzGuess(g) {
  const p = PZ.item;
  if (!p || !p.asking) return;
  p.guess = g; p.asking = false;
  pzSide(); pzArm();
}
async function pzFinish() {
  const p = PZ.item;
  p.done = true; PZ.board.setMoves(null); clearInterval(PZ.tick);
  const result = p.wrong || p.hints >= 3 ? "failed" : p.slow ? "slow" : "solved";
  p.result = result === "slow" ? "solved" : result;
  if (p.shown) p.msg = null;
  else if (!p.alt) p.msg = null;
  const judged = p.guess ? p.guess === p.truth : undefined;
  try { p.sched = await api("POST", `/api/puzzles/${encodeURIComponent(p.id)}/result`, { result, hints: p.hints, judged }); } catch (e) { toast(e.message, true); }
  if (judged !== undefined && PZ.q && PZ.q.judgement) { PZ.q.judgement.asked++; PZ.q.judgement.right += judged ? 1 : 0; }
  if (PZ.q) { PZ.q.done_today++; PZ.q.queue = PZ.q.queue.filter(x => x.id !== p.id); }
  refreshPuzzleBadge();
  pzSide();
  const line = (p.why?.line || []).slice(0, 10);
  const [steps, threat] = await Promise.all([
    line.length ? playLineFrom(p.fen, line.map(s => s.uci)).catch(() => []) : Promise.resolve([]),
    api("POST", "/api/threat", { fen: p.fen }).catch(() => null),
  ]);
  if (PZ.item !== p) return;
  p.view = { pos: 0, steps, threat: threat && threat.real && threat.uci && threat.uci !== p.solution[0] && !/mate/.test(p.motif || "") ? threat : null,
    show: { line: true, mine: true, threat: true } };
  setTimeout(() => { if (PZ.item === p) { pzWhyDraw(); pzSide(); } }, 700);
}

function pzWhyArrows() {
  const p = PZ.item, v = p.view, out = [];
  if (!v) return out;
  if (v.pos === 0) {
    if (v.show.line) {
      const ln = v.steps.slice(0, 3);
      ln.forEach((s, i) => out.push([s.uci, i % 2 === 0 ? ARROW.best() : ARROW.reply(), { label: String(i + 1) }]));
    }
    const pl = p.why?.played;
    if (v.show.mine && pl?.uci && pl.uci !== p.solution[0]) out.push([pl.uci, ARROW.mine(), { label: "✗" }]);
    if (v.show.threat && v.threat) out.push([v.threat.uci, ARROW.threat(), { dash: true }]);
  } else {
    const s = v.steps[v.pos - 1];
    out.push([s.uci, (v.pos - 1) % 2 === 0 ? ARROW.best() : ARROW.reply()]);
    const nx = v.steps[v.pos];
    if (nx) out.push([nx.uci, v.pos % 2 === 0 ? ARROW.best() : ARROW.reply(), { dash: true }]);
  }
  return out;
}
function pzWhyDraw() {
  const p = PZ.item, v = p?.view;
  if (!v) return;
  const fen = v.pos === 0 ? p.fen : v.steps[v.pos - 1].fen;
  const last = v.pos === 0 ? p.last_uci : v.steps[v.pos - 1].uci;
  PZ.board.setMoves(null);
  PZ.board.draw({ fen, lastUci: last, arrows: pzWhyArrows(), animate: v.anim });
  v.anim = false;
}
function pzWhyGo(i) { const v = PZ.item?.view; if (!v) return; v.anim = i === v.pos + 1; v.pos = Math.max(0, Math.min(v.steps.length, i)); pzWhyDraw(); pzSide(); }
function pzWhyStep(d) { const v = PZ.item?.view; if (v) pzWhyGo(v.pos + d); }

function pzNext() { pzStart(PZ.q?.queue[0] || null); if (!PZ.q?.queue.length) pzLoad(); }
const dayWord = d => { const n = Math.round((new Date(d) - new Date(new Date().toISOString().slice(0, 10))) / 864e5); return n <= 1 ? "tomorrow" : `in ${n} days`; };

function pzWhyHtml(p) {
  const v = p.view, w = p.why || {};
  if (!v) return `<div class="pz-why muted small">Working out why…</div>`;
  const chipsH = v.steps.map((s, i) => {
    const fb = i === 0 ? p.fen : v.steps[i - 1].fen;
    const lab = i === 0 || turnOf(fb) === "White" ? labelFrom(fb) : "";
    return `<a class="mchip ${i + 1 === v.pos ? "cur" : ""} ${i < p.solution.length ? "strong" : ""}" data-pw="${i + 1}" role="button" tabindex="0">${esc(lab + s.san)}</a>`;
  }).join("");
  const sw = (k, label, color, on) => `<button class="sm ghost pw-sw ${on ? "on" : ""}" aria-pressed="${on}" data-sw="${k}"><i style="background:${color}"></i>${label}</button>`;
  const pl = w.played;
  return `<div class="pz-why">
    <div class="pw-row"><span class="pw-k" style="color:${ARROW.best()}">Why</span><span>${esc(w.best || `${p.solution_san[0]} is the move.`)}</span></div>
    ${pl && pl.text ? `<div class="pw-row"><span class="pw-k" style="color:${ARROW.mine()}">${p.source === "mine" ? "In the game" : "Their move"}</span><span>${esc(pl.text)}</span></div>` : ""}
    ${v.threat ? `<div class="pw-row"><span class="pw-k" style="color:${ARROW.threat()}">Threat</span><span>If it were their move: <b>${esc(v.threat.san)}</b>${v.threat.mate ? `, mate in ${v.threat.mate}` : v.threat.text ? `, which ${esc(v.threat.text.replace(/^\S+\s/, ""))}` : v.threat.gain_cp != null ? `, worth about ${(v.threat.gain_cp / 100).toFixed(1)} pawns to them` : ""}.</span></div>` : ""}
    <div class="pw-row"><span class="pw-k">Line</span><span>${chipsH || `<span class="muted small">no engine line stored</span>`}</span></div>
    <div class="pw-ctl">
      <button class="sm ghost" id="pw-start" ${v.pos === 0 ? "disabled" : ""}>Start position</button>
      ${v.pos === 0 ? `${sw("line", "Line (1, 2, 3)", ARROW.best(), v.show.line)}${pl?.uci && pl.uci !== p.solution[0] ? sw("mine", "Your move", ARROW.mine(), v.show.mine) : ""}${v.threat ? sw("threat", "Their threat", ARROW.threat(), v.show.threat) : ""}` : `<span class="muted small">move ${v.pos} of ${v.steps.length} · ← →</span>`}
    </div></div>`;
}

function pzSide() {
  const side = $("#pz-side");
  if (!side) return;
  const q = PZ.q || { per_day: 10, done_today: 0, queue: [], motifs: {}, kinds: {} };
  const p = PZ.item;
  const total = Math.max(q.per_day, q.done_today + (PZ.more ? q.queue.length : 0));
  const dots = Array.from({ length: Math.min(total, 30) }, (_, i) => `<i class="${i < q.done_today ? "done" : i === q.done_today && p && !p.done ? "now" : ""}"></i>`).join("");
  if (!p) return pzNone(side, q, dots);
  const g = p.game || {};
  side.innerHTML = `<div class="pz-card card">
      <div class="pz-top"><span class="pz-title">Puzzle ${Math.min(q.done_today + (p.done ? 0 : 1), total)} of ${total}</span><span class="muted small">${q.streak ? `${q.streak}-day streak` : ""}</span></div>
      <div class="pz-dots">${dots}</div>
      <div class="pz-head">${pzHead(p)}<span class="fill"></span>${p.motif && p.done ? `<span class="tag">${esc(MOTIF_NAME[p.motif] || p.motif)}</span>` : ""}${p.from_retry ? `<span class="tag">your retry</span>` : ""}</div>
      <p class="pz-ctx">${pzContext(p)}</p>
      ${pzJudge(p)}${p.clock && !p.done && !p.asking ? `<div class="pz-clock" id="pz-clock"><i></i><span>${Math.ceil(p.budget)} s</span></div>` : ""}
      ${p.msg ? `<div class="pz-msg ${p.msg.kind}">${p.msg.text}</div>` : ""}
      ${p.done ? pzAfter(p) : p.locked ? pzLocked() : pzHints(p)}
      <div class="pz-src muted small">From your game vs ${esc(g.opponent || "?")}${g.date ? ` · ${esc(g.date)}` : ""} · move ${esc(p.label.replace(/\.+$/, ""))}</div>
    </div>${pzFilters(q)}`;
  bindPzSide(side, p);
}
function pzNone(side, q, dots) {
  const left = q.due_count + q.new_count;
  const empty = `<h2>No puzzles yet</h2><p class="muted">Analyse a few games in the Library; your mistakes become puzzles.</p><a class="btn" href="#/library">Open the Library</a>`;
  const rest = () => `<h2>${q.done_today >= q.per_day ? "Done for today" : "Nothing due right now"}</h2>
           <p class="muted">${left ? "You've reached today's number." : "Every puzzle is scheduled for a later day."} Misses return tomorrow.</p>
           ${left || q.new_count ? `<button class="primary" id="pz-more">Keep going</button>` : ""}`;
  side.innerHTML = `<div class="pz-card card">
      <div class="pz-top"><span class="pz-title">Puzzles</span><span class="muted small">${q.done_today} of ${q.per_day} today${q.streak ? ` · ${q.streak}-day streak` : ""}</span></div>
      <div class="pz-dots">${dots}</div>
      ${!q.total ? empty : rest()}
      <div class="mt12 muted small">${q.total} puzzles from your games. Per-day number in <a href="#/settings">Settings</a>.</div>
    </div>${q.total ? pzFilters(q) : ""}`;
  if ($("#pz-more")) $("#pz-more").onclick = () => { PZ.more = true; pzLoad(); };
  bindPzFilters();
}
function pzFilters(q) {
  if (PZ.set) return `<div class="pz-filters"><span class="tag rep">Practising: ${esc(PZ.set.title)}</span><a class="small" id="pz-allset" role="button" tabindex="0">all puzzles</a></div>`;
  const opt = (value, on, text) => `<option value="${value}" ${on ? "selected" : ""}>${text}</option>`;
  const motifs = Object.entries(q.motifs || {}).map(([k, n]) => opt(esc(k), PZ.filter.motif === k, `${esc(MOTIF_NAME[k] || k)} (${n})`)).join("");
  return `<div class="pz-filters">
      <select id="pz-motif" aria-label="Theme"><option value="">All themes</option>${motifs}</select>
      <select id="pz-kind" aria-label="Kind"><option value="">Tactics and better moves</option>${opt("tactic", PZ.filter.kind === "tactic", "Tactics only")}${opt("better", PZ.filter.kind === "better", "Better moves only")}</select>
    </div>`;
}
function pzContext(p) {
  const g = p.game || {};
  const sevG = { Blunder: "??", Mistake: "?", Inaccuracy: "?!" }[p.severity] || "";
  const glyph = sevG ? ` <span class="sev-inline" style="color:${sevColor(p.severity)}">${sevG}</span>` : "";
  if (p.source !== "mine") return `${esc(g.opponent || "Your opponent")} just played <b>${esc(p.played_san)}</b>${glyph}. Punish it.`;
  const asks = PZ.q && PZ.q.ask_judgement;
  let find = asks && !p.done ? " - find a better move" : "";
  if (p.kind === "better" && (p.done || !asks)) find = /mate/.test(p.motif || "") ? " - more than one move mates, find one" : " - several moves are fine, find one";
  return `You played <b>${esc(p.label + p.played_san)}</b>${glyph} here${find}.`;
}
function pzHead(p) {
  let head;
  if (!p.done) head = `<span class="pz-turn"><span class="side ${p.color}"></span>${p.color} to play</span>`;
  else if (p.shown) head = `<span class="pz-res no">Not this time</span>`;
  else if (p.misses) head = `<span class="pz-res ok">Solved</span><span class="tag">on try ${p.misses + 1}</span>`;
  else head = `<span class="pz-res ok">Solved</span>${p.hints ? `<span class="tag">with a hint</span>` : ""}`;
  if (p.slow) head += `<span class="tag">over time</span>`;
  return head;
}
function pzJudge(p) {
  if (p.asking) return `<div class="pz-judge"><div><b>Before you move:</b> is there one critical move here, or are several moves fine?</div>
        <div class="g8 row"><button class="sm" id="pz-one">One move (1)</button><button class="sm" id="pz-several">Several are fine (2)</button></div></div>`;
  if (!p.guess) return "";
  if (!p.done) return `<div class="muted small">You said: ${p.guess === "one" ? "one critical move" : "several are fine"}.</div>`;
  const jd = PZ.q && PZ.q.judgement, right = p.guess === p.truth;
  const score = jd && jd.asked ? ` <span class="muted small">${jd.right} of ${jd.asked} right so far</span>` : "";
  return `<div class="pz-msg ${right ? "ok" : "no"}">${right ? "Good judgement" : "Not quite"}: ${p.truth === "one" ? "only one move works here" : "several moves are fine here"}.${score}</div>`;
}
function pzAfter(p) {
  let back = "";
  if (p.sched && p.result === "solved") back = `Back ${dayWord(p.sched.due)}${p.slow ? " (over time, so soon)" : p.hints ? " (you used a hint, so soon)" : ""}.`;
  else if (p.sched) back = p.shown ? "Back tomorrow." : "Back tomorrow, since it took more than one try.";
  return `${pzWhyHtml(p)}<div class="pz-after">
          <div class="muted small">${back}</div>
          <div class="g8 mt12 row"><button class="primary" id="pz-next">Next puzzle (Enter)</button>
          <button id="pz-game">Open in the game</button><button class="ghost" id="pz-board">Analyse on the Board</button></div></div>`;
}
const pzLocked = () => `<div class="pz-hints"><button class="primary sm" id="pz-retry">Retry (R)</button><button class="sm ghost" id="pz-give">Show the answer</button><span class="muted small">take your time - the board waits</span></div>`;
const pzHints = p => `<div class="pz-hints">
          <button class="sm" id="pz-hint" ${p.busy ? "disabled" : ""}>${["Hint: which piece", "Hint: which square", "Show the answer"][Math.min(2, p.hints)]}</button>
          <span class="ladder">${[0, 1, 2].map(i => `<i class="${i < p.hints ? "on" : ""}"></i>`).join("")}</span>
          <span class="muted small">H for a hint</span></div>`;
function bindPzSide(side, p) {
  const on = (id, f) => { const el = $("#" + id); if (el) el.onclick = f; };
  on("pz-hint", pzHint);
  on("pz-retry", pzRetry);
  on("pz-give", () => { pzRetry(); p.hints = 2; pzShow(); });
  on("pz-next", pzNext);
  on("pz-one", () => pzGuess("one"));
  on("pz-several", () => pzGuess("several"));
  on("pz-game", () => { S.reviewJump = { id: p.game_id, ply: p.ply }; location.hash = `#/review/${encodeURIComponent(p.game_id)}`; });
  on("pz-board", () => {
    const ext = p.view?.steps?.length ? p.view.steps.map(s => s.uci) : p.solution;
    S.boardSeed = { fen: p.fen, game: [], at: 0, extra: ext, flipped: p.color === "Black", title: `Puzzle vs ${p.game?.opponent || "?"}`, game_id: p.game_id };
    location.hash = "#/board";
  });
  $$("[data-pw]", side).forEach(a => a.onclick = () => pzWhyGo(+a.dataset.pw));
  on("pw-start", () => pzWhyGo(0));
  $$("[data-sw]", side).forEach(b => b.onclick = () => { const v = p.view; v.show[b.dataset.sw] = !v.show[b.dataset.sw]; pzWhyDraw(); pzSide(); });
  bindPzFilters();
}
function bindPzFilters() {
  if ($("#pz-allset")) $("#pz-allset").onclick = () => { PZ.set = null; PZ.more = false; pzLoad(); };
  if ($("#pz-motif")) $("#pz-motif").onchange = e => { PZ.filter.motif = e.target.value; PZ.more = false; pzLoad(); };
  if ($("#pz-kind")) $("#pz-kind").onchange = e => { PZ.filter.kind = e.target.value; PZ.more = false; pzLoad(); };
}

async function refreshPuzzleBadge() { try { updatePuzzleBadge(await api("GET", "/api/puzzles")); } catch (e) {} }


const COACH = { key: null, busy: false, res: null, err: null, chat: [], chatBusy: false };
const QUICK = [["threats", "What's their threat?"], ["plan", "What's the plan?"], ["changes", "Why is the best move better?"], ["position", "What matters in this position?"], ["level", "What do players at my level play?"]];
function bvCoachCard(n) {
  const box = $("#bv-coach");
  if (!box) return;
  const parent = n.parent;
  const key = (parent ? parent.fen : n.fen) + "|" + (n.uci || "");
  if (COACH.key !== key && !COACH.busy) { COACH.key = key; COACH.res = null; COACH.err = null; COACH.chat = []; }
  const mv = parent ? `${labelFrom(parent.fen)}${n.san}` : null;
  const r = COACH.res, words = !!(S.settings.coach_ollama && S.settings.coach_model);
  const off = COACH.busy ? "disabled" : "";
  box.innerHTML = `<div class="ll-head"><span class="ll-title">Ask the coach</span><span class="muted small">${words ? `engine facts, in words by ${esc(S.settings.coach_model)}` : "engine facts about the position"}</span></div>
    <div class="row coach-q">${mv ? `<button class="sm primary" id="co-last" ${off}>Why ${esc(mv)}?</button><span class="muted small">or</span>` : ""}
      <input id="co-move" placeholder="a move, e.g. Nf3" style="width:130px" ${off}><input class="fill" id="co-q" placeholder="your question (optional)" style="min-width:120px" ${off}><button class="sm" id="co-go" ${off}>Ask</button></div>
    ${COACH.busy ? `<div class="muted small"><span class="spin"></span> Stockfish is looking at the move, the best move and the threats${words ? ", then the model writes it up" : ""}… (about 10 seconds)</div>` : ""}
    ${COACH.err ? `<div class="status-no small">${esc(COACH.err)}</div>` : ""}
    ${r ? coachAnswer(r, words) : ""}`;
  bindCoachAsk(n, mv);
  if (r) bindCoachAnswer(box, r, words);
}
const coachHtml = t => `<div class="coach-text">${esc(t).replace(/\n+/g, "<br>")}</div>`;
const coachNote = t => t ? `<div class="small muted">${esc(t)}</div>` : "";
function coachAnswer(r, words) {
  const sec = sc => `<div class="co-sec" data-sec="${sc.key}"><div class="co-sec-t">${esc(sc.title)}</div><ul>${sc.lines.map(l => `<li>${esc(l)}</li>`).join("")}</ul></div>`;
  const quick = QUICK.filter(([k]) => r.sections.some(x => x.key === k)).map(([k, l]) => `<button class="sm" data-quick="${k}">${l}</button>`).join("");
  const off = COACH.chatBusy ? "disabled" : "";
  const buttons = [r.best_uci && r.best_uci !== r.asked_uci ? `<button class="sm" id="co-best">Play the best move, ${esc(r.best)}</button>` : "",
    r.reply_uci ? `<button class="sm ghost" id="co-reply">Show their reply</button>` : "",
    r.threat_uci ? `<button class="sm ghost" id="co-threat">Show their threat</button>` : ""].join("");
  return `${r.text ? coachHtml(r.text) : ""}
      ${coachNote(r.note)}
      <div class="co-quick">${quick}</div>
      ${COACH.chat.map(coachTurn).join("")}
      ${words ? `<div class="row coach-q"><input class="fill" id="co-follow" placeholder="Ask a follow-up about this position…" ${off}><button class="sm" id="co-send" ${off}>Ask</button></div>` : ""}
      <div class="co-secs ${r.text ? "quiet" : ""}">${r.sections.map(sec).join("")}</div>
      <div class="g6 row">${buttons}</div>`;
}
const coachTurn = c => `<div class="co-chat"><div class="co-q-t">${esc(c.q)}</div>${c.a ? coachHtml(c.a) : c.pending ? `<div class="muted small"><span class="spin"></span> thinking…</div>` : ""}${coachNote(c.note)}</div>`;
async function coachAsk(base, uci, from) {
  const k = BV.game_id && base.kids.find(x => x.game);
  const game = k ? { played_san: k.san } : null;
  COACH.busy = true; COACH.err = null; COACH.res = null; COACH.chat = []; bvCoachCard(BV.cur);
  try { COACH.res = { ...(await api("POST", "/api/coach/ask", { fen: base.fen, uci, question: $("#co-q") ? $("#co-q").value : "", game })), asked_uci: uci, from }; }
  catch (e) { COACH.err = e.message; }
  COACH.busy = false;
  bvCoachCard(BV.cur);
}
function bindCoachAsk(n, mv) {
  const parent = n.parent;
  if ($("#co-last")) $("#co-last").onclick = () => coachAsk(parent, n.uci, "last");
  const typed = async () => {
    const t = ($("#co-move").value || "").trim().replace(/[!?]+$/, "");
    if (!t) return;
    const p = await getPos(n.fen);
    if (BV.cur !== n) return;
    const m = p.moves.find(x => x.san === t || x.san.replace(/[+#]/g, "") === t.replace(/[+#]/g, "") || x.uci === t.toLowerCase());
    if (!m) { COACH.err = `${t} isn't a legal move here (${turnOf(n.fen)} to play)`; return bvCoachCard(n); }
    coachAsk(n, m.uci, "typed");
  };
  onPress($("#co-go"), () => ($("#co-move").value.trim() ? typed() : mv ? coachAsk(parent, n.uci, "last") : null));
  $("#co-move").onkeydown = e => { if (e.key === "Enter") run($("#co-go"), typed); };
}
async function coachFollow(r, q) {
  if (!q.trim()) return;
  const item = { q, pending: true };
  COACH.chat.push(item); COACH.chatBusy = true; bvCoachCard(BV.cur);
  try {
    const x = await api("POST", "/api/coach/chat", { facts: r.facts, history: COACH.chat.filter(c => c.a).map(c => ({ q: c.q, a: c.a })), question: q });
    item.a = x.text; item.note = x.note;
  } catch (e) { item.note = e.message; }
  item.pending = false; COACH.chatBusy = false; bvCoachCard(BV.cur);
  const f = $("#co-follow"); if (f) f.focus();
}
function bindCoachAnswer(box, r, words) {
  $$("[data-quick]", box).forEach(b => b.onclick = () => {
    const k = b.dataset.quick;
    if (words) return coachFollow(r, b.textContent);
    const el = box.querySelector(`[data-sec="${k}"]`);
    $$(".co-sec", box).forEach(x => x.classList.toggle("hl", x === el));
    if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
  if ($("#co-send")) $("#co-send").onclick = () => coachFollow(r, $("#co-follow").value);
  if ($("#co-follow")) $("#co-follow").onkeydown = e => { if (e.key === "Enter") coachFollow(r, e.target.value); };
  const base = () => (r.from === "last" ? BV.cur.parent : BV.cur);
  const jump = async ucis => {
    const at = BV.cur, b0 = base();
    const steps = await playLineFrom(b0.fen, ucis);
    if (!$("#bv-coach") || BV.cur !== at) return;
    let x = b0;
    for (const st of steps) x = addChild(x, st);
    BV.cur = x; BV.animate = true; bvDraw();
  };
  onPress($("#co-best"), () => jump([r.best_uci]));
  onPress($("#co-reply"), () => jump([r.asked_uci, r.reply_uci]));
  if ($("#co-threat")) $("#co-threat").onclick = () => {
    const b0 = base(); const t = r.threat_uci;
    BV.board.draw({ fen: b0.fen, lastUci: null, flipped: BV.flipped, arrows: [[t, cssv("--sev-blunder"), { label: "!" }]] });
  };
}


const CV = { q: null, d: null, s: null, board: null, busy: false, moves: [], res: null, win: null };
async function cvView() {
  const m = $("#main");
  m.innerHTML = `<div class="page page-wide pz-page">${pzModes("convert")}
    <div class="rv"><div class="rv-left"><div class="boardwrap"><svg class="board" id="board" role="img" aria-label="Convert board"></svg></div><div class="op-path" id="cv-path"></div></div>
      <div class="rv-right" id="cv-side"></div></div></div>`;
  CV.board = new ChessBoard($("#board"));
  document.onkeydown = e => { if (e.target.closest("input,textarea,select")) return; if (e.key === "Enter" && CV.res) { cvNext(); e.preventDefault(); } };
  await cvLoad();
}
async function cvLoad(more) {
  const n = visit("puzzles");
  let q;
  try { q = await api("GET", "/api/convert" + (more ? "?more=1" : "")); } catch (e) { if (!stale(n)) $("#cv-side").innerHTML = `<div class="card status-no">${esc(e.message)}</div>`; return; }
  if (stale(n)) return;
  CV.q = q;
  CV.d = CV.q.queue[0] || null; CV.s = null; CV.res = null; CV.moves = [];
  cvIntro();
}
function cvNext() { if (CV.q) { CV.q.queue = CV.q.queue.filter(x => !CV.d || x.id !== CV.d.id); CV.q.done_today++; } CV.d = CV.q && CV.q.queue[0] || null; CV.s = null; CV.res = null; CV.moves = []; cvIntro(); }
const cvPct = w => `<div class="cv-win"><i style="width:${w}%"></i><span>${w}% win chance</span></div>`;
function cvIntro() {
  const side = $("#cv-side"), q = CV.q, d = CV.d;
  if (!side) return;
  CV.busy = false;
  if (!d) {
    CV.board.setMoves(null); CV.board.draw({ fen: "8/8/8/8/8/8/8/8 w - - 0 1" }); $("#cv-path").innerHTML = "";
    side.innerHTML = `<div class="pz-card card"><div class="pz-top"><span class="pz-title">Convert the win</span><span class="muted small">${q.done_today} of ${q.per_day} today</span></div>
      <h2>${q.total ? (q.done_today >= q.per_day ? "Done for today" : "Nothing due right now") : "No lost wins yet"}</h2>
      <p class="muted">${q.total ? "Slipped drills come back tomorrow." : "Analysed games where you were +3 or better and didn't win show up here."}</p>
      ${q.due_count + q.new_count ? `<button class="primary" id="cv-more">Keep going</button>` : ""}</div>`;
    if ($("#cv-more")) $("#cv-more").onclick = () => cvLoad(true);
    return;
  }
  const flipped = d.color === "Black";
  CV.board.setMoves(null); CV.board.draw({ fen: d.fen, flipped }); $("#cv-path").innerHTML = "";
  const ev = d.start_cp >= 10000 ? "a forced mate" : `+${(d.start_cp / 100).toFixed(1)}`;
  side.innerHTML = `<div class="pz-card card"><div class="pz-top"><span class="pz-title">Convert the win</span><span class="muted small">${q.done_today} of ${q.per_day} today</span></div>
    <div class="pz-head"><span class="pz-turn"><span class="side ${d.color}"></span>${d.color} to play</span>${d.last_result ? `<span class="tag">last time: ${esc(d.last_result)}</span>` : ""}</div>
    <p class="pz-ctx">You were ${ev} against <b>${esc(d.opponent || "?")}</b>${d.opp_elo ? ` (${d.opp_elo})` : ""} on ${esc((d.played_at || "").slice(0, 10))}, and ${d.outcome === "draw" ? "drew" : "lost"}. Win it this time.</p>
    <p class="muted small" title="Stockfish judges: you win at 95% or more (or mate); the win has slipped under 60%. ${q.maia ? "Maia plays like a human, and not the same way twice." : "Setup shows how to add Maia."}">${q.maia ? "Maia defends at their rating." : "No Maia: Stockfish defends."} Win at 95%; it slips under 60%.</p>
    <div class="g8 row"><button class="primary" id="cv-go">Play it out</button><button class="ghost" id="cv-skip">Skip</button><a class="small" href="#/review/${encodeURIComponent(d.game_id)}">your game</a></div></div>`;
  $("#cv-go").onclick = cvStart;
  $("#cv-skip").onclick = () => { CV.q.queue.push(CV.q.queue.shift()); CV.d = CV.q.queue[0]; cvIntro(); };
}
async function cvStart() {
  const d = CV.d, b = $("#cv-go");
  await run(b, async () => {
    b.textContent = "Starting the engines…";
    let started;
    try { started = await api("POST", `/api/convert/${encodeURIComponent(d.id)}/start`); } catch (e) { cvIntro(); throw e; }
    if (!b.isConnected) return;
    CV.s = started; CV.fen = CV.s.fen; CV.win = CV.s.win; CV.moves = []; CV.last = null;
    cvDraw(); cvSide();
  });
}
function cvDraw(anim) {
  const flipped = CV.d.color === "Black";
  CV.board.draw({ fen: CV.fen, lastUci: CV.last, flipped, animate: anim });
  CV.board.setMoves(null);
  $("#cv-path").innerHTML = CV.moves.map(x => `<span class="mchip ${x.by === "you" && x.drop >= 8 ? "slip" : ""}" title="${x.win}% after it">${esc(x.san)}</span>`).join("");
  if (CV.res || CV.busy) return;
  const f = CV.fen;
  getPos(f).then(p => { if (CV.fen === f && !CV.busy && !CV.res) CV.board.setMoves(p.moves, cvMove); }).catch(() => {});
}
async function cvMove(uci, m) {
  if (CV.busy) return;
  const d = CV.d, side = $("#cv-side");
  const gone = () => !side.isConnected || CV.d !== d || !!CV.res;
  const from = CV.fen, was = CV.last;
  CV.busy = true; CV.fen = m.fen; CV.last = uci; cvDraw(true); cvSide();
  let r;
  try { r = await api("POST", `/api/convert/${encodeURIComponent(d.id)}/move`, { uci }); }
  catch (e) { toast(e.message, true); if (gone()) return; CV.busy = false; CV.fen = from; CV.last = was; cvDraw(); return cvSide(); }
  if (gone()) return;
  CV.moves.push(r.you);
  if (r.reply) { CV.moves.push(r.reply); }
  CV.win = r.win;
  if (r.reply) {
    await new Promise(res => setTimeout(res, 250));
    if (gone()) return;
    CV.fen = r.fen; CV.last = r.reply.uci;
  }
  CV.busy = false;
  if (r.status) CV.res = r.summary;
  cvDraw(true); cvSide();
}
function cvSide() {
  const side = $("#cv-side"), d = CV.d, r = CV.res;
  if (!side) return;
  const mine = CV.moves.filter(x => x.by === "you").length;
  const word = { won: "Converted", slipped: "The win slipped", drawn: "It ended in a draw", lost: "Lost", unfinished: "Not finished", "gave up": "You stopped" };
  side.innerHTML = `<div class="pz-card card"><div class="pz-top"><span class="pz-title">Convert the win</span><span class="muted small">vs ${esc(CV.s.defender || "")}</span></div>
    ${cvPct(CV.win ?? 0)}
    ${!r ? `<div class="pz-msg">${CV.busy ? "They're thinking…" : `Your move. ${mine ? `${mine} played.` : ""}`}</div>
      <div class="g8 row"><button class="sm ghost" id="cv-stop">Give up</button></div>`
      : `<div class="pz-head"><span class="pz-res ${r.won ? "ok" : "no"}">${word[r.status] || r.status}</span><span class="muted small">${mine} of your moves</span></div>
        ${r.worst ? `<div class="pz-msg no">Your costliest move: <b>${esc(r.worst.san)}</b> (−${r.worst.drop} points of win chance, down to ${r.worst.win}%).</div>` : r.won ? `<div class="pz-msg ok">Clean: no move of yours gave away more than a few points.</div>` : ""}
        <div class="muted small">${r.won ? `Back in ${Math.max(1, Math.round((new Date(r.due) - new Date()) / 864e5))} days.` : "Back tomorrow."} <a href="#/review/${encodeURIComponent(d.game_id)}">Compare with your game</a></div>
        <div class="g8 row"><button class="primary" id="cv-next">Next (Enter)</button></div>`}
  </div>`;
  onPress($("#cv-stop"), async () => {
    const res = await api("POST", `/api/convert/${encodeURIComponent(d.id)}/resign`);
    if (!side.isConnected || CV.d !== d) return;
    CV.res = res; cvDraw(); cvSide();
  });
  if ($("#cv-next")) $("#cv-next").onclick = cvNext;
}
