"""
Headless check of every screen: starts the engine process on a throwaway
data folder, loads the sample games, analyses them, then drives the UI with
Playwright (Chromium) and saves a screenshot per screen. Fails on any
JavaScript error.

    python3 tools/ui_test.py [out_dir]

The screenshots repeat from run to run, so two folders can be compared: the
server and the page share a fixed clock (UI_NOW, UTC) and seeded random numbers,
CSS motion and the text caret are off, and shot() waits until the page has
stopped loading and drawing. Parts that show a running engine or a running clock
are covered by a mask.

    UI_ONLY=races,notes python3 tools/ui_test.py [out_dir]

runs the shared start (paste and analyse the sample games) and then only the named
focused checks (races, notes, play, buttons, leaving, failures, pieces, silent,
badge, dialogs, review-late, library-late, tabs, library, oplate, opolder, opcolour, opscan, study, trboard,
trpuzzle, trconvert, train, inlate, setlate, startlate, reset, screens, cvfail, opsearch, opadd, livepoll, oppick, coachname, coachhint, keyboard, sizes, p47, stress, libmore, p49, graph): no pictures, no clean-computer
pass. A quick way to prove one fix; check.sh still runs everything.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLOW = float(os.environ.get("UI_SLOW") or 0)
ONLY = [n for n in (os.environ.get("UI_ONLY") or "").split(",") if n]


def errline(e) -> str:
    where = (getattr(e, "stack", "") or "").splitlines()[1:2]
    return f"{e} @ {where[0].strip() if where else '?'}"


NOW = dt.datetime.fromisoformat(os.environ.get("UI_NOW") or "2026-11-20T12:00:00").replace(tzinfo=dt.timezone.utc).timestamp()
CLOCK_OFFSET = time.time() - NOW

STEADY = """(() => {
  const Real = Date, now = () => Real.now() - %d;
  window.Date = class extends Real {
    constructor(...a) { if (a.length) super(...a); else super(now()); }
    static now() { return now(); }
  };
  let seed = 1;
  Math.random = () => (seed = seed * 16807 %% 2147483647) / 2147483647;
  // requests in flight and when that last changed; the ones that repeat while a screen is open don't count.
  // Counted in the page, so a new document starts at none (Playwright may never report a cut-off request's end).
  window.__net = { busy: 0, at: performance.now() };
  const get = window.fetch.bind(window), count = n => { __net.busy += n; __net.at = performance.now(); };
  window.fetch = (url, opts) => {
    if (/\/api\/(live|palette|jobs)/.test(url)) return get(url, opts);
    count(1);
    return get(url, opts).finally(() => count(-1));
  };
  addEventListener("DOMContentLoaded", () => {
    const s = document.createElement("style");
    s.textContent = "*,*::before,*::after{transition:none!important;animation:none!important;caret-color:transparent!important;scroll-behavior:auto!important}";
    document.head.appendChild(s);
  });
})()""" % round(CLOCK_OFFSET * 1000)

LIVE_ENGINE = {"mask": ["#wi-live", "#bv-live", "#evalbar"], "style": "#board .ar{visibility:hidden}"}


RASTER = ["--disable-partial-raster", "--num-raster-threads=1", "--disable-skia-runtime-opts", "--disable-gpu"]


def new_page(br):
    page = br.new_page(viewport={"width": 1320, "height": 900}, locale="en-GB", timezone_id="UTC")
    page.add_init_script(STEADY)
    if SLOW > 1:
        page.context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": SLOW})
    return page


def settle(page):
    page.wait_for_function("""!document.querySelector('#toast:not([hidden]):not(.err)')
        && !(document.querySelector('#saved') || {}).textContent""", timeout=10000)
    page.wait_for_function("!__net.busy && performance.now() - __net.at > 250", timeout=30000)
    page.evaluate("""async () => {
        await Promise.all([...document.fonts].map(f => f.load()));
        await document.fonts.ready;
        await Promise.all([...document.querySelectorAll('svg image')].map(e => { const i = new Image(); i.src = e.getAttribute('href'); return i.decode(); }));
        await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    }""")


def shot(page, name, el=None, mask=(), **kw):
    if ONLY:
        return
    settle(page)
    page.evaluate("""folders => {
        const fix = t => folders.reduce((s, f) => s.split(f).join('/chess-review-data'), t);
        const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let n; (n = walk.nextNode());) if (fix(n.data) !== n.data) n.data = fix(n.data);
        for (const i of document.querySelectorAll('input, textarea')) if (fix(i.value) !== i.value) i.value = fix(i.value);
    }""", FOLDERS)
    last = None
    for _ in range(20):
        png = (el or page).screenshot(mask=[page.locator(m) for m in mask], **kw)
        if png == last:
            break
        last = png
        page.wait_for_timeout(100)
    with open(f"{OUT}/{name}.png", "wb") as f:
        f.write(png)


OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "shots")
os.makedirs(OUT, exist_ok=True)
DATA = tempfile.mkdtemp(prefix="cr-ui-")
FOLDERS = [os.path.realpath(DATA), DATA]
PALDIR = os.path.join(DATA, "palette")
env = dict(os.environ, CHESS_REVIEW_DATA=DATA, CHESS_REVIEW_PALETTE_DIR=PALDIR, TZ="UTC",
           PYTHONPATH=os.path.join(ROOT, "engine", "tests", "clock"), CR_CLOCK_OFFSET=str(CLOCK_OFFSET), https_proxy="http://127.0.0.1:9", http_proxy="http://127.0.0.1:9",
           HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9", no_proxy="127.0.0.1,localhost", NO_PROXY="127.0.0.1,localhost")
proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "server.py"), "--token", "uitoken123"],
                        stdout=subprocess.PIPE, text=True, env=env)
port = int(proc.stdout.readline().split()[1])
BASE = f"http://127.0.0.1:{port}"
failures = []


def api(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Token": "uitoken123", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


def held_then_left(page, held_url, first, second, ready, label):
    held = []
    page.route(held_url, lambda r: held.append(r))
    page.evaluate("h => { location.hash = h; }", first)
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.evaluate("h => { location.hash = h; }", second)
    page.wait_for_selector(ready, timeout=10000)
    for r in held:
        r.continue_()
    page.unroute(held_url)
    page.wait_for_timeout(600)
    view = second.split("/")[1]
    check(bool(held) and page.evaluate("S.view") == view and page.locator(ready).count() >= 1,
          f"newest screen wins: {label} answering late leaves {second} on screen ({len(held)} held)")


def go(page, hash, ready):
    page.evaluate("h => { if (location.hash === h) route(); else location.hash = h; }", hash)
    page.wait_for_selector(ready, timeout=10000)


def note_survives(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    gid = next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"])
    go(page, f"#/review/{q(gid)}", ".coach")
    page.wait_for_function("S.review && S.review.id === " + json.dumps(gid) + " && R.notesId === S.review.id")
    page.click(".tabs a[data-tab='move']")
    held = []
    pred = lambda u: urllib.parse.urlparse(u).path == "/api/practical"
    page.route(pred, lambda r: held.append(r))
    ply = page.evaluate("(S.review.review.plies.filter(p => p.mine && p.played_uci !== p.best_uci && !(R.notes.notes[p.ply])).pop() || {}).ply")
    page.evaluate(f"setIdx({ply})"); page.wait_for_selector("#mv-note")
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    typed = "half typed, not saved yet"
    page.fill("#mv-note", typed); page.focus("#mv-note")
    page.evaluate("document.querySelector('#mv-note').setSelectionRange(4, 9)")
    for r in held:
        r.fulfill(status=200, content_type="application/json",
                  body=json.dumps({"available": True, "practical": {"uci": "a2a3", "san": "a3", "same": False, "p": 30, "gap": 2, "best_san": "e4", "p_best": 10}}))
    page.unroute(pred)
    page.wait_for_timeout(400)
    state = lambda: page.evaluate("(() => { const t = document.querySelector('#mv-note'); return t && [t.value, document.activeElement === t, t.selectionStart, t.selectionEnd]; })()")
    check(bool(held) and state() == [typed, True, 4, 9] and page.locator("[data-prac='a2a3']").count() == 1,
          f"a note being typed survives the practical move arriving, with the focus and selection ({len(held)} held, {state()})")
    page.evaluate("loadNotes(S.review.id)"); page.wait_for_timeout(400)
    check(state() == [typed, True, 4, 9], f"... and the notes loading again ({state()})")
    page.evaluate("VIEWS.review(S.review.id)"); page.wait_for_timeout(800)
    check((state() or [None])[0] == typed, f"... and the review redrawing when an analysis finishes ({state()})")
    page.evaluate(f"setIdx({ply} - 1)"); page.wait_for_timeout(600)
    saved = api("GET", f"/api/games/{q(gid)}/notes")["notes"].get(str(ply))
    check(saved == typed, f"moving to another move saves the note on its own move ({saved!r})")
    api("POST", f"/api/games/{q(gid)}/notes", {"ply": ply, "text": ""})


def once_and_says(page):
    path = lambda u: urllib.parse.urlparse(u).path
    n_err = len(errors)

    def press(label, button, pred, prepare, ok_body):
        seen, mode = [], {"fail": True}

        def answer(r):
            seen.append(r.request.method)
            time.sleep(0.3)
            if mode["fail"]:
                r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "engine fell over"}))
            else:
                r.fulfill(status=200, content_type="application/json", body=json.dumps(ok_body))
        page.route(pred, answer)
        prepare()
        page.evaluate("b => { const e = document.querySelector(b); e.click(); e.click(); }", button)
        page.wait_for_timeout(900)
        msg = page.evaluate("(() => { const t = document.querySelector('#toast'); return t && !t.hidden && t.classList.contains('err') ? t.textContent : ''; })()")
        usable = page.evaluate("b => { const e = document.querySelector(b); return !!e && !e.disabled; }", button)
        check(len(seen) == 1, f"{label}: a double click sends one request ({len(seen)})")
        check("engine fell over" in msg and usable, f"{label}: a failure shows a message and the button works again ({msg!r}, usable {usable})")
        mode["fail"] = False
        page.evaluate("b => document.querySelector(b).click()", button)
        page.wait_for_timeout(900)
        page.unroute(pred)
        check(len(seen) == 2, f"{label}: the next press goes through ({len(seen)})")

    games = api("GET", "/api/games")["games"]
    todo = [g["id"] for g in games if not g["analysed"] and g.get("player_color")]
    go(page, "#/library", "#lib-rows tr.click")
    if todo:
        press("Library: Analyse selected", "#sel-go", lambda u: path(u) == "/api/analyse-many",
              lambda: page.evaluate("id => { SEL.add(id); updateSel(); }", todo[0]), {"queued": 1})
    else:
        check(False, "Library: an unanalysed game to select for the button test")
    gid = next(g["id"] for g in games if g["analysed"])
    go(page, "#/review/" + urllib.parse.quote(gid, safe=""), "#rv-del")
    page.wait_for_function("S.review && S.review.id === " + json.dumps(gid))
    press("Review: Delete", "#rv-del", lambda u: path(u) == "/api/games/" + urllib.parse.quote(gid, safe=""),
          lambda: page.click("#rv-del"), {"ok": True})
    go(page, "#/play", "#pl-side")
    page.wait_for_function("PL.o !== null")
    saved = page.evaluate("JSON.stringify({g: PL.g, over: PL.over})")

    def over():
        page.evaluate("PL.g = { id: 'test', color: 'White', band: 1500, clock: 'none' }; PL.over = { result: '1-0', outcome: 'win', termination: 'checkmate' }; plSide()")
        page.wait_for_selector("#pl-new")
    press("Play: Change settings", "#pl-new", lambda u: path(u) == "/api/play", over, page.evaluate("PL.o"))
    page.evaluate("s => { const v = JSON.parse(s); PL.g = v.g; PL.over = v.over; }", saved)
    if page.evaluate("S.view") == "review":
        go(page, "#/library", "#lib-rows tr.click")
    errors[n_err:] = [e for e in errors[n_err:] if "status of 500" not in e]


def leaving_stops(page):
    n_err = len(errors)
    api("POST", "/api/settings", {"puzzle_clock": True})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    go(page, "#/puzzles", "#pz-side")
    page.wait_for_function("PZ.q !== null", timeout=10000)
    has = page.evaluate("(() => { const it = PZ.q.clock && PZ.q.queue.find(x => x.budget); if (it) pzStart(it); return !!it; })()")
    if has:
        page.wait_for_function("PZ.item && !PZ.item.busy", timeout=10000)
        if page.evaluate("PZ.item.asking"):
            page.keyboard.press("1")
        page.wait_for_function("PZ.tick !== null && PZ.tick !== undefined", timeout=10000)
        go(page, "#/library", "#lib-rows tr.click")
        page.wait_for_timeout(300)
        check(page.evaluate("PZ.tick === null || PZ.tick === undefined"), "leaving Puzzles stops the puzzle clock")
    else:
        check(False, "a puzzle from a timed game, with the clock on, for the clock test")
    api("POST", "/api/settings", {"puzzle_clock": False})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    stops = []
    page.on("request", lambda r: stops.append(r.url) if r.url.endswith("/api/live/stop") else None)
    go(page, "#/board", "svg.board")
    page.wait_for_function("LIVE.fen !== null", timeout=10000)
    go(page, "#/library", "#lib-rows tr.click")
    page.wait_for_timeout(300)
    check(page.evaluate("LIVE.fen === null && LIVE.cb === null") and len(stops) >= 1, f"leaving the Board stops its engine ({len(stops)} stop)")
    for screen, ready in (("#/review", "#main"), ("#/insights", "#main"), ("#/openings", "#main"), ("#/puzzles", "#main"),
                          ("#/play", "#main"), ("#/settings", "#main"), ("#/board", "#main"), ("#/setup", "#main")):
        page.evaluate("h => { location.hash = h; }", screen)
        page.wait_for_timeout(30)
        go(page, "#/library", "#lib-rows tr.click")
    page.wait_for_timeout(1500)
    new = errors[n_err:]
    check(not new, "leaving each screen mid-request leaves no page error" + (f": {new[:2]}" if new else ""))


def races(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    a, b = [g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"]][:2]
    go(page, "#/library", "#lib-rows tr.click")
    path = lambda u: urllib.parse.urlparse(u).path
    held_then_left(page, lambda u: path(u) == f"/api/games/{q(a)}", f"#/review/{q(a)}", f"#/review/{q(b)}",
                   ".rv-head h1", "review A")
    check(page.evaluate("S.review.id") == b and page.evaluate("decodeURIComponent(location.hash.split('/')[2])") == b,
          "newest screen wins: the review shown, its notes and Delete are the game in the address")
    lib = "#lib-rows tr.click"
    for held_path, first in (("/api/games", "#/library"), ("/api/profile", "#/insights"), ("/api/play", "#/play"),
                             ("/api/settings", "#/settings"), ("/api/puzzles", "#/puzzles"), ("/api/status", "#/setup")):
        go(page, "#/board", "svg.board")
        held_then_left(page, lambda u, hp=held_path: path(u) == hp, first,
                       "#/board" if first == "#/library" else "#/library", "svg.board" if first == "#/library" else lib, first)
    go(page, "#/board", "svg.board")
    page.evaluate("OP.tab = 'study'")
    held_then_left(page, lambda u: path(u) == "/api/study", "#/openings", "#/library", lib, "openings study")
    page.evaluate("OP.tab = 'games'; OP.path = []")
    held_then_left(page, lambda u: path(u) == "/api/openings/tree", "#/openings", "#/library", lib, "openings tree")
    g0 = api("GET", "/api/games")["games"][0]
    held_then_left(page, lambda u: path(u).startswith("/api/opponents/"), "#/opponent/" + q(g0["opponent"] or g0["black"]),
                   "#/library", lib, "opponent page")
    go(page, "#/insights", "#in-filters .chip")
    days = page.evaluate("IN.days")
    other = 30 if days != 30 else 365
    held = []
    pred = lambda u: path(u) == "/api/profile" and f"days={other}" in u
    page.route(pred, lambda r: held.append(r))
    page.evaluate(f"IN.days = {other}; void inLoad()")
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.evaluate(f"IN.days = {days}; void inLoad()")
    page.wait_for_timeout(800)
    for r in held:
        r.continue_()
    page.unroute(pred)
    page.wait_for_timeout(600)
    same = page.evaluate("async () => JSON.stringify(await api('GET', `/api/profile?tc=${IN.tc}&days=${IN.days}`)) === JSON.stringify(IN.data)")
    check(bool(held) and same,
          f"newest screen wins: an older Insights filter answering late is dropped ({len(held)} held)")
    page.evaluate("OP.tab = 'games'; OP.path = []"); go(page, "#/openings", "#op-moves")
    page.wait_for_function("OP.data && OP.data.moves.length && !OP.path.length")
    first = page.evaluate("OP.data.moves[0].uci")
    held = []
    pred = lambda u: path(u) == "/api/openings/tree" and first in u
    page.route(pred, lambda r: held.append(r))
    page.evaluate("u => opGo([{uci: u}])", first)
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.evaluate("opGo([])")
    page.wait_for_timeout(800)
    for r in held:
        r.continue_()
    page.unroute(pred)
    page.wait_for_timeout(600)
    check(bool(held) and page.evaluate("OP.path.length") == 0 and page.evaluate("OP.data.path.length") == 0,
          f"newest screen wins: an older Openings move answering late is dropped ({len(held)} held)")
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    page.evaluate("OP.tab = 'study'; OP.sess = null"); go(page, "#/openings", "#st-cards .st-op")
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li='1']", timeout=10000); settle(page)
    held = []
    pred = lambda u: path(u) == "/api/line"
    page.route(pred, lambda r: held.append(r) if not held else r.continue_())
    page.click("#lv-list [data-li='1']")
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.click("#lv-list [data-li='0']")
    page.wait_for_timeout(600)
    for r in held:
        r.continue_()
    page.wait_for_timeout(600)
    page.unroute(pred)
    got = page.evaluate("({ sel: OP.lv.sel, shown: OP.lv.steps.map(s => s.uci).join(), want: OP.lv.lines[0].moves.join() })")
    check(bool(held) and got["sel"] == 0 and got["shown"] == got["want"],
          f"newest line wins: an older line answering late leaves the one picked last on the board ({len(held)} held)")
    go(page, f"#/review/{q(a)}", ".rv-head h1")
    page.evaluate("h => { location.hash = h; }", f"#/review/{q(b)}"); page.wait_for_function("S.review && S.review.id === " + json.dumps(b))
    for _ in range(10):
        page.evaluate("history.back()"); page.wait_for_timeout(15); page.evaluate("history.forward()"); page.wait_for_timeout(15)
    page.wait_for_timeout(1500)
    shown = page.evaluate("decodeURIComponent(location.hash.split('/')[2])")
    check(page.evaluate("S.review.id") == shown, f"newest screen wins: back and forward ten times, the review matches the address ({shown[-6:]})")


def play_clock_errors(page):
    path = lambda u: urllib.parse.urlparse(u).path
    page.evaluate("PL.over = null; PL.g = null; PL.color = 'White'; PL.clock = '5+0'")
    go(page, "#/play", "#pl-go")
    page.click("#pl-go")
    page.wait_for_function("PL.g && PL.clocks && !PL.busy && PL.board.moves && PL.board.moves.length === 20", timeout=15000)
    labels = page.evaluate("[...document.querySelectorAll('.pl-time')].map(e => e.getAttribute('aria-label'))")
    check(labels[-1:] == ["Your clock"] and labels[0].startswith("Maia"), f"play: the clocks are read out as Maia's and yours ({labels})")
    gid = page.evaluate("PL.g.id")
    is_move = lambda u: path(u) == f"/api/play/{gid}/move"
    play_one = "void getPos(PL.fen).then(p => plMove(p.moves[0].uci, p.moves[0]))"
    held = []
    page.route(is_move, lambda r: held.append(r))
    page.evaluate(play_one)
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    left_at = page.evaluate("plLeft(PL.g.color)")
    shown_at = page.inner_text("#pl-bot .pl-time")
    page.evaluate("location.hash = '#/library'"); page.wait_for_selector("#lib-rows tr.click", timeout=10000)
    for r in held:
        r.continue_()
    page.unroute(is_move)
    page.wait_for_function("!PL.busy", timeout=20000)
    page.wait_for_timeout(1000)
    page.evaluate("(() => { const n = Date.now; window.__realNow = n; Date.now = () => n() + 10000; })()")
    page.evaluate("location.hash = '#/play'"); page.wait_for_selector("#pl-bot .pl-time", timeout=10000)
    back_at, shown_back = page.evaluate("plLeft(PL.g.color)"), page.inner_text("#pl-bot .pl-time")
    page.evaluate("Date.now = window.__realNow")
    check(bool(held) and page.evaluate("PL.paused") and abs(back_at - left_at) < 2,
          f"Play: leaving while Maia thinks pauses your clock (left at {shown_at}, back 10 s later at {shown_back}; {len(held)} held)")
    if page.locator("#pl-unpause").count():
        page.click("#pl-unpause")
    page.wait_for_function("PL.g && !PL.paused && !PL.busy && PL.board.moves && PL.board.moves.length > 0", timeout=10000)
    before = page.evaluate("({ fen: PL.fen, sans: PL.sans.length })")
    n_err = len(errors)
    page.route(is_move, lambda r: r.fulfill(status=500, content_type="application/json", body='{"error": "Maia stopped"}'))
    page.evaluate(play_one)
    page.wait_for_function("!PL.busy", timeout=10000)
    page.unroute(is_move)
    page.wait_for_timeout(300)
    given_back = page.evaluate("PL.fen") == before["fen"]
    check(not page.evaluate("!!PL.over") and page.locator(".pz-res").count() == 0 and page.evaluate("plMyTurn()")
          and given_back and page.evaluate("PL.sans.length") == before["sans"] and "Your move" in page.inner_text("#pl-side"),
          "Play: a failed move shows no result and gives the move back (your turn)")
    check("Maia stopped" in page.inner_text("#toast") and page.locator("#toast.err:not([hidden])").count() == 1,
          "Play: a failed move says why")
    errors[n_err:] = [e for e in errors[n_err:] if "status of 500" not in e]
    if page.evaluate("!!PL.over") or not given_back:
        check(False, "Play: after a failed move the next move works (not reached)")
        return
    page.wait_for_function("PL.board.moves && PL.board.moves.length > 0", timeout=10000)
    page.evaluate(play_one)
    page.wait_for_function(f"!PL.busy && PL.sans.length >= {before['sans'] + 2}", timeout=20000)
    check(not page.evaluate("!!PL.over") and page.evaluate("plMyTurn()"), "Play: after a failed move the next move works")
    sans = page.evaluate("PL.sans.slice()")
    page.evaluate("location.hash = '#/library'"); page.wait_for_selector("#lib-rows tr.click", timeout=10000)
    page.wait_for_function("PL.paused", timeout=5000)
    page.reload(); page.evaluate("location.hash = '#/play'"); page.wait_for_selector("#pl-resume", timeout=10000)
    page.click("#pl-resume"); page.wait_for_function("PL.g && !PL.paused && PL.sans.length > 0", timeout=10000)
    check(page.evaluate("PL.sans") == sans and page.evaluate("PL.g.id") == gid, "Play: after a failed move the saved game resumes")
    page.click("#pl-resign"); page.click("#pl-resign"); page.wait_for_selector(".pz-res", timeout=10000)


def fails_aloud(page, label, selector, url_path, method="POST"):
    pred = lambda u: urllib.parse.urlparse(u).path == url_path
    seen = []

    def answer(r):
        if r.request.method != method:
            return r.continue_()
        seen.append(1)
        r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "engine fell over"}))
    page.evaluate("(() => { const t = document.querySelector('#toast'); t.hidden = true; t.textContent = ''; })()")
    n_err = len(errors)
    page.route(pred, answer)
    try:
        page.wait_for_selector(selector, timeout=10000)
        page.click(selector, timeout=5000)
    except Exception as e:
        page.unroute(pred)
        return check(False, f"{label}: {selector} can't be pressed ({str(e).splitlines()[0]})")
    page.wait_for_timeout(700)
    msg = page.evaluate("(() => { const t = document.querySelector('#toast'); return !t.hidden && t.classList.contains('err') ? t.textContent : ''; })()")
    stuck = page.evaluate("s => !!(document.querySelector(s) || {}).disabled", selector)
    page.unroute(pred)
    new = [e for e in errors[n_err:] if "status of 500" not in e]
    errors[n_err:] = []
    check(bool(seen) and "engine fell over" in msg and not stuck and not new,
          f"{label}: a failure is shown and the button works again (sent {len(seen)}, message {msg!r}, stuck {stuck}, errors {new[:1]})")


def failures_shown(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    games = api("GET", "/api/games")["games"]
    todo = next(g["id"] for g in games if not g["analysed"] and g.get("player_color"))
    api("POST", "/api/settings", {"chesscom_user": "someone", "tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    go(page, "#/library", "#lib-sync")
    fails_aloud(page, "Library: Sync", "#lib-sync", "/api/sync")
    go(page, "#/review/" + q(todo), "#rv-go")
    fails_aloud(page, "Review: Analyse", "#rv-go", f"/api/games/{q(todo)}/analyse")
    page.evaluate("PL.over = null; PL.g = null")
    go(page, "#/play", "#pl-go")
    fails_aloud(page, "Play: Start the game", "#pl-go", "/api/play/start")
    check(page.inner_text("#pl-go") == "Start the game", "Play: the Start button gets its words back")
    go(page, "#/board", "svg.board")
    page.wait_for_function("BV.board.moves && BV.board.moves.length")
    page.evaluate("(() => { const m = BV.board.moves[0]; BV.board.onMove(m.uci, m); })()")
    fails_aloud(page, "Board: Save line", "#bv-save", "/api/variations")
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    page.evaluate("OP.tab = 'study'; OP.sess = null")
    go(page, "#/openings", "#st-cards .st-op")
    fails_aloud(page, "Openings: study", "#st-cards [data-act='study']", "/api/study/queue", "GET")
    fails_aloud(page, "Openings: Lines", "#st-cards [data-act='lines']", "/api/study/lines", "GET")
    go(page, "#/settings", "#bk-now")
    fails_aloud(page, "Settings: Back up now", "#bk-now", "/api/backups")


def every_board_pieces(page):
    api("POST", "/api/settings", {"pieces": "merida"})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    gid = next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"])

    def look(label, board="#board"):
        page.wait_for_selector(f"{board} image", timeout=15000)
        refs = page.eval_on_selector_all(f"{board} image", "els => els.map(e => e.getAttribute('href'))")
        check(bool(refs) and all(r.startswith("pieces/merida/") for r in refs), f"pieces: {label} uses the set picked in Settings ({refs[:1]})")
    go(page, "#/library", "#lib-rows tr.click")
    go(page, "#/review/" + urllib.parse.quote(gid, safe=""), ".rv-head h1"); look("Review")
    go(page, "#/board", "svg.board"); look("Board")
    go(page, "#/puzzles", "#pz-side"); look("Puzzles")
    go(page, "#/puzzles/convert", "#cv-side")
    page.wait_for_function("CV.q !== null")
    page.evaluate("CV.board.draw({ fen: START_FEN })"); look("Convert the win")
    page.evaluate("PL.over = null; PL.g = null")
    go(page, "#/play", "#pl-go"); look("Play")
    page.evaluate("OP.tab = 'games'; OP.path = []"); go(page, "#/openings", "#op-moves"); look("Openings, your games")
    page.evaluate("OP.tab = 'study'; OP.sess = null"); go(page, "#/openings", "#st-cards .st-op")
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list", timeout=10000); look("Openings, lines")
    page.click("#lv-study"); page.wait_for_selector("#ss-side", timeout=10000); look("Openings, study session")
    page.evaluate("openLearn()"); look("Learn an opening", "#ln-board")
    page.keyboard.press("Escape")
    api("POST", "/api/settings", {"pieces": "cburnett"})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")


def badge_counts_all(page):
    api("POST", "/api/settings", {"puzzles_per_day": 100})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); PZ.set = null; PZ.filter = { motif: '', kind: '' }; PZ.more = false; }")

    def full():
        q = api("GET", "/api/puzzles")
        return min(q["per_day"] - q["done_today"], q["due_count"] + q["new_count"])

    def shown(label):
        want = full()
        page.wait_for_timeout(500)
        got = page.evaluate("(() => { const b = document.querySelector('#pz-badge'); return b.hidden ? 0 : +b.textContent; })()")
        check(got == want, f"puzzle badge: {label} it shows all {want} left today (shows {got})")
    go(page, "#/puzzles", "#pz-side .pz-card")
    page.wait_for_function("PZ.q !== null")
    one = page.evaluate("PZ.q.queue[0] && PZ.q.queue[0].id")
    if not one or full() < 2:
        return check(False, f"puzzle badge: two puzzles to tell a filtered count from the full one ({full()})")
    page.evaluate("id => { S.pzSet = { ids: [id], title: 'one' }; return pzLoad(); }", one)
    shown("in a practice set of one")
    page.wait_for_function("PZ.item && !PZ.item.busy")
    page.evaluate("() => { PZ.item.asking = false; return pzFinish(); }")
    shown("after solving it in the set")
    motifs = api("GET", "/api/puzzles")["motifs"]
    least = min(motifs, key=motifs.get)
    page.evaluate("m => { PZ.set = null; PZ.filter.motif = m; return pzLoad(); }", least)
    shown(f"filtered to '{least}'")
    page.evaluate("PZ.filter.motif = ''")
    api("POST", "/api/settings", {"puzzles_per_day": 10})


def dialogs_by_keyboard(page):
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    api("POST", "/api/settings", {"tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    ev = page.evaluate
    inside = "!!document.activeElement.closest('.modal[role=dialog][aria-modal=true]')"
    isopen = "!!document.querySelector('.modal-bg')"

    def walk(label, opener, open_it):
        ev("s => document.querySelector(s).focus()", opener)
        back = lambda: ev("s => document.activeElement === document.querySelector(s)", opener)
        open_it()
        page.wait_for_selector(".modal-bg", timeout=5000)
        page.wait_for_timeout(500)
        check(ev(inside) and bool(ev("document.querySelector('.modal-bg [role=dialog]')?.getAttribute('aria-label')")),
              f"dialog: {label} opens as a named dialog with the focus inside")
        seen, out = set(), 0
        for key in ["Tab"] * 30 + ["Shift+Tab"] * 30:
            page.keyboard.press(key)
            out += not ev(inside)
            seen.add(ev("document.activeElement.outerHTML.slice(0, 80)"))
        check(not out and len(seen) > 1, f"dialog: {label} keeps Tab and Shift+Tab inside ({out} outside, {len(seen)} stops)")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        check(not ev(isopen) and back(), f"dialog: {label} closes on Escape and gives the focus back")
        ev(f"{isopen} && document.querySelectorAll('.modal-bg').forEach(x => x.remove())")
        ev("s => document.querySelector(s).focus()", opener)
        open_it()
        page.wait_for_selector(".modal-bg", timeout=5000)
        page.wait_for_timeout(300)
        ev("document.activeElement.blur()")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        check(not ev(isopen), f"dialog: {label} still closes on Escape once the focused part is gone")
        ev(f"{isopen} && document.querySelectorAll('.modal-bg').forEach(x => x.remove())")
        open_it()
        page.wait_for_selector(".modal-bg", timeout=5000)
        page.mouse.click(8, 890)
        page.wait_for_timeout(200)
        check(not ev(isopen), f"dialog: {label} closes on a click outside")
        ev(f"{isopen} && document.querySelectorAll('.modal-bg').forEach(x => x.remove())")

    press = lambda s: lambda: (ev("s => document.querySelector(s).focus()", s), page.keyboard.press("Enter"))
    go(page, "#/library", "#lib-rows tr.click")
    walk("Add games", "#lib-add", press("#lib-add"))
    walk("Weekly study plan", "#lib-add", lambda: ev("planPrompt()"))
    go(page, "#/insights", "#in-body .in-focus")
    walk("Weekly note", "#in-week", press("#in-week"))
    ev("OP.tab = 'study'; OP.sess = null")
    go(page, "#/openings", "#st-cards .st-op")
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li]", timeout=10000); settle(page)
    walk("Learn an opening", "#op-learn", press("#op-learn"))
    check(ev("!!OP.lv && !!document.querySelector('#lv-list')"), "dialog: Escape closes the dialog only, the lines under it stay")


def silent_buttons(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    games = api("GET", "/api/games")["games"]
    todo = next(g["id"] for g in games if not g["analysed"] and g.get("player_color"))
    done = next(g["id"] for g in games if g["analysed"])
    ev = page.evaluate

    def settings(patch):
        api("POST", "/api/settings", patch)
        ev("async () => { S.settings = await api('GET', '/api/settings'); }")
    seen_all = ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]

    def mocked(path, body):
        pred = lambda u: urllib.parse.urlparse(u).path == path
        page.route(pred, lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(body)) if r.request.method == "GET" else r.continue_())
        return pred
    settings({"tips_seen": []})
    go(page, "#/library", "#main [data-tip-off]")
    fails_aloud(page, "Tip: dismiss", "#main [data-tip-off]", "/api/settings")
    settings({"tips_seen": seen_all})
    m = mocked("/api/sync", {"state": "running", "step": "Fetching", "added": 0})
    go(page, "#/library", "#sync-stop")
    fails_aloud(page, "Library: stop Sync", "#sync-stop", "/api/sync/cancel")
    page.unroute(m)
    go(page, "#/library", "#lib-rows tr.click")
    page.wait_for_timeout(500)
    ev("id => { S.jobs[id] = { state: 'running', done: 1, total: 2 }; renderRows(); }", todo)
    fails_aloud(page, "Library: stop an analysis", "#lib-rows button[data-act='cancel']", f"/api/games/{q(todo)}/cancel")
    ev("id => { delete S.jobs[id]; }", todo)
    go(page, "#/review/" + q(todo), "#rv-swap")
    fails_aloud(page, "Review: switch side", "#rv-swap", f"/api/games/{q(todo)}/side")
    page.wait_for_timeout(300)
    ev("updateReviewJob({ state: 'running', done: 1, total: 2 })")
    fails_aloud(page, "Review: cancel an analysis", "#rv-cancel", f"/api/games/{q(todo)}/cancel")
    go(page, "#/review/" + q(done), ".tabs a[data-tab='export']")
    fails_aloud(page, "Review: open Export", ".tabs a[data-tab='export']", f"/api/games/{q(done)}/export", "GET")
    page.wait_for_selector("#ex-save")
    fails_aloud(page, "Review: save to Downloads", "#ex-save", "/api/save-download")
    fails_aloud(page, "Review: an export option", "#ex-com", "/api/settings")
    ev("R.tab = 'move'")

    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    m = mocked("/api/study/deviations", {"deviations": [{"color": "White", "who": "you", "played": "d4", "planned": "e4", "san": [],
                                                         "moves": [], "uci": "d2d4", "opponent": "x", "played_at": "2026-11-01", "game_id": done}]})
    ev("OP.tab = 'study'; OP.sess = null")
    go(page, "#/openings", "#st-dev [data-dact='due']")
    fails_aloud(page, "Openings: review it now", "#st-dev [data-dact='due']", "/api/study/due")
    page.unroute(m)
    page.click("#st-cards [data-act='del']")
    fails_aloud(page, "Openings: remove an opening", "#st-cards [data-act='del']", "/api/repertoire/forget")
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li]", timeout=10000); settle(page)
    fails_aloud(page, "Openings: pick a line", "#lv-list [data-li='0']", "/api/line")
    page.click("#lv-study"); page.wait_for_selector("#ss-side .pz-card", timeout=10000); settle(page)
    ev("(() => { OP.sess.cur.phase = 'recall'; OP.sess.cur.res = {}; sessRender(true); window.__left = OP.sess.items.length; })()")
    if ev("__left"):
        fails_aloud(page, "Openings: next line", "#ss-next", "/api/line")
        check(ev("OP.sess.items.length === __left"), "Openings: a next line that failed to load stays in the session")
    else:
        check(False, "a session with a second line, for the Next button")

    api("POST", "/api/variations", {"name": "kept", "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "moves": ["e2e4"]})
    go(page, "#/board", "[data-delv]")
    fails_aloud(page, "Board: open a saved line", "#bv-saved [data-load], [data-load]", "/api/line")
    fails_aloud(page, "Board: delete a saved line", "[data-delv]", "/api/variations/" + str(api("GET", "/api/variations")["variations"][0]["id"]), "DELETE")
    page.wait_for_selector("#co-go")
    ev("""() => { const m = BV.board.moves[0];
        COACH.key = (BV.cur.parent ? BV.cur.parent.fen : BV.cur.fen) + '|' + (BV.cur.uci || ''); COACH.res = { sections: [], best_uci: m.uci, best: m.san, asked_uci: null, reply_uci: m.uci }; bvCoachCard(BV.cur); }""")
    fails_aloud(page, "Coach: play the best move", "#co-best", "/api/line")
    fails_aloud(page, "Coach: show their reply", "#co-reply", "/api/line")
    ev("COACH.res = null; POS.clear(); document.querySelector('#co-move').value = 'e4'")
    fails_aloud(page, "Coach: ask about a typed move", "#co-go", "/api/position")
    page.wait_for_function("BV.board.moves && BV.board.moves.length")
    ev("""() => { LIVE.data = { lines: [{ uci: [BV.board.moves[0].uci], san: [BV.board.moves[0].san], cp: 0 }] };
        document.querySelector('#bv-live').innerHTML = '<a class="ll-mv" data-li="0" data-mi="0">move</a>'; clearTimeout(LIVE.timer); }""")
    fails_aloud(page, "Board: play an engine line", "#bv-live .ll-mv", "/api/line")

    go(page, "#/puzzles", "#pz-side .pz-card")
    page.wait_for_function("PZ.q !== null")
    if ev("!!PZ.item"):
        page.wait_for_function("!PZ.item.busy")
        ev("(() => { PZ.item.asking = false; PZ.item.locked = false; PZ.item.hints = 2; pzSide(); })()")
        fails_aloud(page, "Puzzles: show the answer", "#pz-hint", "/api/line")
        check(ev("!PZ.item.busy"), "Puzzles: a failed answer leaves the puzzle usable")
    else:
        check(False, "a puzzle, for the Show the answer button")
    go(page, "#/puzzles/convert", "#cv-side")
    page.wait_for_function("CV.q !== null")
    ev("(() => { CV.d = { id: 'x', color: 'White', game_id: 'x' }; CV.s = { defender: 'Maia' }; CV.res = null; CV.moves = []; cvSide(); })()")
    fails_aloud(page, "Convert: give up", "#cv-stop", "/api/convert/x/resign")
    check(ev("CV.res === null"), "Convert: a failed give up leaves the drill running")

    prof = api("GET", "/api/profile?tc=all&days=90")
    sug = {"key": "blunders", "title": "Blunder check", "why": "x", "how": "x"}
    m = mocked("/api/profile", dict(prof, focus={"active": None, "history": []}, suggestions=[sug]))
    go(page, "#/insights", "#in-body [data-ar]")
    fails_aloud(page, "Insights: analyse recent games", "#in-body [data-ar]", "/api/analyse-recent")
    fails_aloud(page, "Insights: set a focus", "[data-focus]", "/api/focus")
    page.unroute(m)
    for week_done, button in ((False, "#fo-clear"), (True, "#fo-new")):
        running = dict(sug, days=8 if week_done else 1, week_done=week_done, better="lower", baseline={"value": 2}, now={"value": 1, "games": 3})
        m = mocked("/api/profile", dict(prof, focus={"active": running, "history": []}))
        go(page, "#/insights", button)
        fails_aloud(page, f"Insights: clear the focus ({button})", button, "/api/focus/clear")
        page.unroute(m)

    go(page, "#/settings", "#bk-show")
    fails_aloud(page, "Settings: show backups", "#bk-show", "/api/backups/reveal")
    fails_aloud(page, "Settings: show the tips again", "#tips-again", "/api/settings")
    m = mocked("/api/backups", {"pending": True, "backups": []})
    n = mocked("/api/sync/outside", {"active": True, "games": 2, "analysed": 1})
    go(page, "#/settings", "#bk-cancel")
    fails_aloud(page, "Settings: cancel a restore", "#bk-cancel", "/api/backups/cancel")
    page.click("[data-trim='0']")
    fails_aloud(page, "Settings: trim synced games", "[data-trim='0']", "/api/sync/trim")
    page.unroute(m); page.unroute(n)

    go(page, "#/setup", "#recheck")
    fails_aloud(page, "Setup: check again", "#recheck", "/api/status", "GET")
    ev("S.status.setup_done = false")
    m = mocked("/api/status", dict(api("GET", "/api/status"), setup_done=False, engines=dict(api("GET", "/api/status")["engines"], stockfish="/x/stockfish")))
    go(page, "#/setup", "#done")
    fails_aloud(page, "Setup: done", "#done", "/api/setup-done")
    page.unroute(m)
    status = api("GET", "/api/status")
    m = mocked("/api/status", dict(status, engines=dict(status["engines"], stockfish=None)))
    go(page, "#/welcome", "#wl-recheck")
    page.unroute(m)
    fails_aloud(page, "Welcome: check again", "#wl-recheck", "/api/welcome", "GET")
    go(page, "#/welcome", "#wl-done")
    fails_aloud(page, "Welcome: save and sync", "#wl-sync", "/api/settings")
    ev("document.querySelector('#wl-an').disabled = false")
    fails_aloud(page, "Welcome: analyse my last 10", "#wl-an", "/api/analyse-recent")
    fails_aloud(page, "Welcome: open the Library", "#wl-done", "/api/welcome/done")
    fails_aloud(page, "Welcome: skip", "#wl-skip", "/api/welcome/done")
    api("POST", "/api/settings", {"tips_seen": seen_all})


def hold(page, pred):
    held = []
    page.route(pred, lambda r: held.append(r) if not held else r.continue_())
    return held


def arrived(page, held):
    for _ in range(250):
        if held:
            return True
        page.wait_for_timeout(20)
    return False


def release(page, pred, held, **answer):
    for r in held:
        r.fulfill(**answer) if answer else r.continue_()
    page.wait_for_timeout(600)
    page.unroute(pred)


def review_late(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    path = lambda u: urllib.parse.urlparse(u).path
    ev = page.evaluate
    games = api("GET", "/api/games")["games"]
    a, b = [g["id"] for g in games if g["analysed"]][:2]
    n_err = len(errors)
    new_errors = lambda: [e for e in errors[n_err:] if "status of 500" not in e]

    def open_review(gid):
        go(page, "#/review/" + q(gid), ".rv-head h1")
        page.wait_for_function("S.review && S.review.id === " + json.dumps(gid) + " && !!document.querySelector('#rv-tab')")
    api("POST", f"/api/games/{q(a)}/notes", {"ply": 0, "text": "note of game A"})
    api("POST", f"/api/games/{q(a)}/tags", {"tags": ["tag-of-a"]})
    go(page, "#/library", "#lib-rows tr.click")
    pred = lambda u: path(u) == f"/api/games/{q(a)}/notes"
    held = hold(page, pred)
    open_review(a); arrived(page, held)
    open_review(b); page.wait_for_function("R.notesId === " + json.dumps(b))
    release(page, pred, held)
    page.click(".tabs a[data-tab='notes']")
    meta = page.inner_text("#rv-meta") + page.input_value("#gnote")
    check(bool(held) and "note of game A" not in meta and "tag-of-a" not in meta,
          f"review: game A's notes answering late don't show on game B ({meta[:60]!r})")
    api("POST", f"/api/games/{q(a)}/notes", {"ply": 0, "text": ""})
    api("POST", f"/api/games/{q(a)}/tags", {"tags": []})

    open_review(a)
    ply = ev("(S.review.review.plies.find(p => p.mine && p.severity) || {}).ply")
    ev(f"R.tab = 'move'; setIdx({ply}); startRetry()")
    page.wait_for_function("R.retry && R.retry.moves.length")
    open_review(b)
    check(ev("!R.retry && !document.querySelector('.coach.retry')"), "review: a retry left open on one game doesn't follow you to the next")
    ev("R.retry = null; draw()")

    open_review(a)
    ply = ev("S.review.review.plies.find(p => p.mine && p.severity).ply")
    ev(f"R.tab = 'move'; setIdx({ply}); startRetry()")
    page.wait_for_function("R.retry && R.retry.moves.length")
    pred = lambda u: path(u) == "/api/grade"
    held = hold(page, pred)
    ev("void retryMove(R.retry.moves[0].uci, R.retry.moves[0])"); arrived(page, held)
    go(page, "#/library", "#lib-rows tr.click")
    release(page, pred, held)
    check(bool(held) and not new_errors(), f"review: a retried move graded after you left is no page error ({new_errors()[:1]})")
    ev("R.retry = null")
    del errors[n_err:]

    open_review(a)
    page.click(".tabs a[data-tab='notes']")
    pred = lambda u: path(u) == f"/api/games/{q(a)}/notes"
    held = hold(page, pred)
    ev("void saveNote(0, 'saved on the way out')"); arrived(page, held)
    go(page, "#/library", "#lib-rows tr.click")
    release(page, pred, held)
    check(bool(held) and not new_errors(), f"review: a note saved after you left the Notes tab is no page error ({new_errors()[:1]})")
    api("POST", f"/api/games/{q(a)}/notes", {"ply": 0, "text": ""})
    del errors[n_err:]

    open_review(a)
    pred = lambda u: path(u) == f"/api/games/{q(a)}"
    held = []
    page.route(pred, lambda r: held.append(r) if r.request.method == "DELETE" else r.continue_())
    page.click("#rv-del"); page.click("#rv-del"); arrived(page, held)
    open_review(b)
    release(page, pred, held, status=200, content_type="application/json", body='{"ok": true}')
    check(bool(held) and ev("S.view === 'review' && !!S.review && S.review.id === " + json.dumps(b)),
          "review: a Delete answering late leaves you on the game you opened since")

    open_review(a)
    page.click(".tabs a[data-tab='notes']")
    page.fill("#gnote", "half typed game note")
    ev("document.querySelector('#gnote').setSelectionRange(5, 10); VIEWS.review(S.review.id)")
    page.wait_for_timeout(1200)
    state = ev("(() => { const t = document.querySelector('#gnote'); return [t && t.value, document.activeElement === t]; })()")
    check(state == ["half typed game note", True], f"review: a game note being typed survives the review redrawing ({state})")
    page.keyboard.type("!")
    ev("document.activeElement.blur()"); page.wait_for_timeout(500)
    kept = api("GET", f"/api/games/{q(a)}/notes")["notes"].get("0", "")
    check("!" in kept, f"review: ... and is saved when you click away ({kept!r})")
    page.click("#tag-in"); page.keyboard.type("half a tag")
    ev("VIEWS.review(S.review.id)"); page.wait_for_timeout(1200)
    state = ev("(() => { const t = document.querySelector('#tag-in'); return [t && t.value, document.activeElement === t]; })()")
    check(state == ["half a tag", True], f"review: ... and so does a tag being typed ({state})")
    ev("document.activeElement.blur()")
    page.click(".tabs a[data-tab='move']")
    ply = ev("R.idx || (setIdx(1), R.idx)"); page.wait_for_selector("#mv-note")
    page.fill("#mv-note", "half typed move note"); page.focus("#mv-note")
    ev("document.querySelector('#mv-note').setSelectionRange(5, 10); VIEWS.review(S.review.id)"); page.wait_for_timeout(1200)
    state = ev("(() => { const t = document.querySelector('#mv-note'); return t && [t.value, document.activeElement === t, t.selectionStart, t.selectionEnd]; })()")
    check(state == ["half typed move note", True, 5, 10], f"review: ... and a move note keeps its cursor too ({state})")
    ev("document.activeElement.blur()"); page.wait_for_timeout(500)
    api("POST", f"/api/games/{q(a)}/notes", {"ply": ply, "text": ""})
    api("POST", f"/api/games/{q(a)}/notes", {"ply": 0, "text": ""})
    go(page, "#/library", "#lib-rows tr.click")


def library_late(page):
    path = lambda u: urllib.parse.urlparse(u).path
    ev = page.evaluate
    n_err = len(errors)
    go(page, "#/library", "#lib-rows tr.click")
    page.wait_for_timeout(500)
    gid = ev("S.games[0].id")
    pred = lambda u: path(u) == "/api/games/delete-many"
    page.route(pred, lambda r: r.fulfill(status=500, content_type="application/json", body='{"error": "engine fell over"}'))
    ev("id => { SEL.clear(); SEL.add(id); renderRows(); }", gid)
    page.click("#sel-del"); page.click("#sel-del"); page.wait_for_timeout(900)
    page.unroute(pred)
    check(ev("SEL.size") == 1 and page.locator("input.sel:checked").count() == 1, f"library: a delete that failed keeps your ticks ({ev('SEL.size')})")
    ev("SEL.clear(); renderRows()")
    del errors[n_err:]

    total = page.locator("#lib-rows tr.click").count()
    for key, value in (("tag", "gone"), ("tc", "gone"), ("fresh", True)):
        ev("([k, v]) => { S.sync = null; LIB[k] = v; renderLibrary(); }", [key, value])
        n = page.locator("#lib-rows tr.click").count()
        if key == "fresh":
            ev("() => { S.sync = { last: { at: 9e12 } }; LIB.fresh = true; renderLibrary(); }")
            n = page.locator("#lib-rows tr.click").count()
        check(n == total, f"library: a '{key}' filter that is no longer offered doesn't hide every game ({n} of {total})")
        ev("() => { LIB.tag = ''; LIB.tc = 'all'; LIB.fresh = false; S.sync = null; renderLibrary(); }")

    done = {"state": "done", "added": 0, "errors": [], "last": {"at": 1, "finished": 1}}
    sync = lambda u: path(u) == "/api/sync"
    page.route(sync, lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(done)))
    page.fill("#lib-q", "a"); page.focus("#lib-q"); ev("document.querySelector('#lib-q').setSelectionRange(0, 1)")
    ev("pollSync()"); page.wait_for_selector("#sync-x")
    page.wait_for_timeout(400)
    state = ev("(() => { const t = document.querySelector('#lib-q'); return [t.value, document.activeElement === t, t.selectionStart, t.selectionEnd]; })()")
    check(state == ["a", True, 0, 1], f"library: Sync finishing keeps the search box's focus and selection ({state})")
    page.fill("#lib-q", "")
    page.unroute(sync)
    done = {"state": "done", "added": 0, "errors": [], "last": {"at": 1, "finished": 1}}
    sync = lambda u: path(u) == "/api/sync"
    page.route(sync, lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(done)))
    games = lambda u: path(u) == "/api/games"
    held = hold(page, games)
    ev("void pollSync()"); arrived(page, held)
    go(page, "#/review", "#rp-q")
    release(page, games, held)
    page.unroute(sync)
    head = page.inner_text(".page-head")
    check(bool(held) and "Choose a game" in head and not errors[n_err:],
          f"library: Sync finishing after you left doesn't write on the screen you're on ({head!r} {errors[n_err:][:1]})")
    del errors[n_err:]
    go(page, "#/library", "#lib-rows tr.click")


def review_tabs(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    ev = page.evaluate
    gid = next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"])
    n_err = len(errors)
    go(page, "#/library", "#lib-rows tr.click")
    go(page, "#/review/" + q(gid), ".rv-head h1")
    page.wait_for_function("S.review && S.review.id === " + json.dumps(gid) + " && R.notesId === S.review.id")
    tab = lambda name: page.click(f".tabs a[data-tab='{name}']")
    has = lambda sel: page.locator("#rv-tab " + sel).count()
    ev("R.side = 'me'; R.flaggedOnly = false; R.exportFmt = 'md'")
    moves = ev("S.review.review.plies.filter(p => p.severity)")
    mine, flagged = [p for p in moves if p["mine"]], [p for p in moves if p["mine"] and p["flagged"]]
    tab("move")
    check(has(".mlist a.mc") == ev("S.review.review.plies.length") and has(".coach") == 1, "tabs: Moves lists every move under the card")
    tab("summary")
    check(has(".fo .fo-row") == 9 and "depth" in page.inner_text("#rv-tab"), "tabs: Summary compares both sides")
    clock = {"base": 600, "inc": 0, "tc": "10+0", "quick": 5.0, "long": 40, "budget": 15, "expected_moves": 40, "moves_source": "your games", "notes": ["one note"],
             "me": {"moves": 2, "end_clock": 500, "by_phase": {"Opening": {"secs": 100}}, "per_move": [{"ply": moves[0]["ply"], "label": "1.", "spent": 90, "clock": 500}]}, "opp": None}
    ev("c => { S.review.review.clock = c; renderTab(); }", clock)
    check(has(".clock .bud") == 1 and has("svg.tpm rect[data-ply]") == 1 and has("ul.notes li") == 1, "tabs: Summary with clocks draws your clock bar, a bar per move and the notes")
    page.click("#rv-tab svg.tpm rect[data-ply]")
    check(ev("R.tab === 'move' && R.idx") == moves[0]["ply"] and page.locator(".tabs a[data-tab='move'].on").count() == 1, "tabs: a click on a clock bar opens that move")
    for has_clocks, said in ((False, 1), (True, 0)):
        ev("v => { S.review.review.clock = null; S.review.review.has_clocks = v; R.tab = 'summary'; renderTab(); }", has_clocks)
        check(has(".clock") == 0 and page.inner_text("#rv-tab").count("No clock times") == said, f"tabs: Summary without clock analysis (clock times in the game: {has_clocks})")
    tab("table")
    heads = lambda: page.locator("#rv-tab thead th").all_inner_texts()
    check(has("tbody tr") == len(mine) and "TIME" in [h.upper() for h in heads()], f"tabs: Table lists your {len(mine)} labelled moves, with a Time column")
    page.check("#fl-only")
    check(has("tbody tr") == len(flagged), f"tabs: Table, flagged only ({len(flagged)})")
    page.uncheck("#fl-only"); page.click("#rv-tab [data-side='both']")
    check(has("tbody tr") == len(moves), f"tabs: Table, both sides ({len(moves)})")
    ev("() => { S.review.review.has_clocks = false; renderTab(); }")
    check("TIME" not in [h.upper() for h in heads()], "tabs: Table without clocks has no Time column")
    ev("() => { S.review.review.plies.forEach(p => { p.was = p.severity; p.severity = null; }); renderTab(); }")
    check(has("tbody tr") == 0, "tabs: Table with no labels is empty")
    ev("() => { S.review.review.plies.forEach(p => p.severity = p.was); R.side = 'me'; R.notes = { notes: {}, tags: [] }; }")
    tab("notes")
    check(page.input_value("#gnote") == "" and "No move notes yet" in page.inner_text("#rv-tab"), "tabs: Notes with nothing written")
    ev("ply => { R.notes = { notes: { 0: 'whole <game>', [ply]: 'that move' }, tags: [] }; renderTab(); }", moves[1]["ply"])
    check(page.input_value("#gnote") == "whole <game>" and has(".notes-row") == 1, "tabs: Notes shows the game note and the move note")
    page.click("#rv-tab .notes-row")
    check(ev("R.tab === 'move' && R.idx") == moves[1]["ply"], "tabs: a click on a move note opens that move")
    tab("export")
    page.wait_for_function("document.querySelector('#ex-md').value.length > 0")
    check("chess" in page.input_value("#ex-md") and page.locator("#ex-copy").count() == 1, "tabs: Export gives the Obsidian note")
    page.click("#rv-tab [data-fmt='pgn']")
    page.wait_for_function("document.querySelector('#ex-md').value.startsWith('[')")
    check("Verdict comments" in page.inner_text("#rv-tab"), "tabs: Export gives the PGN")
    ev("R.exportFmt = 'md'; R.tab = 'move'")
    check(not errors[n_err:], f"tabs: no page error ({errors[n_err:][:1]})")
    go(page, "#/library", "#lib-rows tr.click")


def library_thousand(page):
    ev = page.evaluate
    n_err = len(errors)
    go(page, "#/review", "#rp-q")
    go(page, "#/library", "#lib-rows tr.click")
    page.wait_for_timeout(500)
    ev("""() => { const one = S.games.find(g => g.analysed);
        S.games = Array.from({ length: 1000 }, (_, i) => ({ ...one, id: 'k' + i, opponent: 'rival' + i, white: 'me', black: 'rival' + i, job: null,
          outcome: ['win', 'loss', 'draw'][i % 3], me: i % 2 ? 'Black' : 'White', analysed: i % 5 === 0, player_color: i % 2 ? 'Black' : 'White',
          tc_category: i % 4 ? 'rapid' : 'blitz', opp_elo: 800 + i, played_at: new Date(Date.now() - i * 86400e3).toISOString(),
          opening: i % 8 ? 'Italian Game' : "King's Indian Defense", tags: i % 100 ? [] : ['flagged'] }));
        SEL.clear(); Object.assign(LIB, { q: '', outcome: 'all', tc: 'all', status: 'all', side: 'all', period: 'all', oppMin: '', oppMax: '', fresh: false, tag: '', noteIds: null, shown: 100 });
        renderLibrary(); }""")
    rows = lambda: page.locator("#lib-rows tr.click").count()
    total = lambda: ev("filteredGames().length")

    def expect(label, want):
        got = (total(), rows())
        check(got == (want, min(want, 100)), f"library, 1000 games: {label} leaves {want} (found {got[0]}, shows {got[1]})")
    expect("no filter", 1000)
    page.click("#more")
    check(rows() == 300, f"library, 1000 games: Show more adds 200 ({rows()})")
    page.click(".chip[data-k='outcome'][data-v='loss']"); expect("Losses", 333)
    page.click(".chip[data-k='outcome'][data-v='all']")
    page.click(".chip[data-k='side'][data-v='Black']"); expect("Black", 500)
    page.click(".chip[data-k='status'][data-v='analysed']"); expect("Black and analysed", 100)
    page.click(".chip[data-k='side'][data-v='all']"); page.click(".chip[data-k='status'][data-v='all']")
    page.select_option("#lib-tc", "blitz"); expect("Blitz", 250)
    page.select_option("#lib-tc", "all")
    page.click("#lib-morebtn")
    page.select_option("#lib-tag", "flagged"); expect("a tag", 10)
    page.select_option("#lib-tag", "")
    page.select_option("#lib-period", "30"); expect("the last 30 days", 31)
    page.select_option("#lib-period", "all")
    page.fill("#opp-min", "1700"); page.press("#opp-min", "Tab"); expect("opponents 1700 up", 100)
    page.fill("#opp-max", "1709"); page.press("#opp-max", "Tab"); expect("opponents 1700 to 1709", 10)
    for box in ("#opp-min", "#opp-max"):
        page.fill(box, ""); page.press(box, "Tab")
    t0 = time.time()
    page.fill("#lib-q", "INDIAN king’s"); expect("a search", 125)
    page.fill("#lib-q", "rival99"); expect("a name", 11)
    page.fill("#lib-q", "nothing like it")
    check("No games match" in page.inner_text("#lib-rows"), "library, 1000 games: a search with no match says so")
    page.fill("#lib-q", ""); expect("an emptied search", 1000)
    page.check("#sel-all")
    check(ev("SEL.size") == 100 and "Delete 100" in page.inner_text("#sel-del"), "library, 1000 games: select all ticks the rows shown")
    page.click("#sel-matching")
    check(ev("SEL.size") == 1000 and "Analyse 800 selected" in page.inner_text("#sel-go"), "library, 1000 games: select all matching ticks every game")
    page.click("#sel-del")
    check("Delete 1000 games? Click again" == page.inner_text("#sel-del"), "library, 1000 games: Delete asks first")
    took = ev("(() => { const t = performance.now(); for (const q of ['', 'indian', 'rival9', 'zzz', '']) { LIB.q = q; renderRows(); } return (performance.now() - t) / 5; })()")
    check(took < 200, f"library, 1000 games: a redraw of the rows takes {took:.1f} ms")
    check(not errors[n_err:], f"library, 1000 games: no page error ({errors[n_err:][:1]})")
    ev("async () => { SEL.clear(); LIB.shown = 100; LIB.q = ''; await loadGames(); renderLibrary(); }")


def hold_h(page, path, first_only=False):
    pred = lambda u: urllib.parse.urlparse(u).path == path
    held = []

    def keep(r):
        if first_only and held:
            return r.continue_()
        held.append(r)
    page.route(pred, keep)

    def release(body=None):
        for _ in range(250):
            if held:
                break
            page.wait_for_timeout(20)
        for r in held:
            r.continue_() if body is None else r.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        page.unroute(pred)
        page.wait_for_timeout(700)

    def wait():
        for _ in range(250):
            if held:
                break
            page.wait_for_timeout(20)
    release.wait = wait
    return held, release


def fresh_repertoire(page):
    for o in api("GET", "/api/repertoire/openings")["openings"]:
        api("POST", "/api/repertoire/forget", {"color": o["color"], "name": o["opening"]})
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    api("POST", "/api/settings", {"tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")


def openings_left(page):
    fresh_repertoire(page)
    lib = "#lib-rows tr.click"

    def study():
        page.evaluate("OP.tab = 'study'")
        go(page, "#/openings", "#st-cards .st-op")
        settle(page)

    def leave_then(label, path, start, body=None):
        n_err = len(errors)
        page.evaluate("(() => { const t = document.querySelector('#toast'); t.hidden = true; t.className = ''; })()")
        held, release = hold_h(page, path)
        start()
        release.wait()
        go(page, "#/library", lib)
        release(body)
        said = page.evaluate("(() => { const t = document.querySelector('#toast'); return !t.hidden && t.classList.contains('err') ? t.textContent : ''; })()")
        ok = page.evaluate("S.view === 'library' && !!document.querySelector('#lib-rows') && !document.querySelector('.op-page')")
        new = errors[n_err:]
        errors[n_err:] = []
        check(bool(held) and ok and not new and not said,
              f"openings: {label} answering after you left changes nothing ({len(held)} held, library kept {ok}, error {new[:1]}, message {said!r})")

    study()
    leave_then("a new line length", "/api/study/level", lambda: page.click("#st-cards [data-len='2']"),
               {"opening": "King's Pawn", "lines": {"lines": 1}, "trimmed": 0})
    study()
    leave_then("removing an opening", "/api/repertoire/forget",
               lambda: (page.click("#st-cards [data-act='del']"), page.click("#st-cards [data-act='del']")), {})
    study()
    page.evaluate("""() => { OP.dev = [{ who: 'you', color: 'White', played: 'd4', planned: 'e4', moves: [], uci: 'd2d4', san: [],
        opponent: 'x', played_at: '2026-11-19 10:00:00', game_id: 'x' }]; stDev(); }""")
    leave_then("'Review it now'", "/api/study/due", lambda: page.click("[data-dact='due']"), {"lines": 1})
    study()
    leave_then("the list of lines", "/api/study/lines", lambda: page.click("#st-cards [data-act='lines']"))
    study()
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li='1']"); settle(page)
    leave_then("a picked line", "/api/line", lambda: page.click("#lv-list [data-li='1']"))
    study()
    leave_then("starting a study session", "/api/study/queue", lambda: page.click("#st-cards [data-act='study']"))
    study()
    page.evaluate("sessStart({ more: 3 })"); page.wait_for_function("OP.sess && OP.sess.cur")
    leave_then("the end of a session", "/api/study/queue",
               lambda: page.evaluate("() => { OP.sess.opts.practice = false; OP.sess.items = []; void run(document.querySelector('#ss-quit'), sessNext); }"),
               {"queue": [], "waiting": 0, "new_left": 0})
    study()
    page.evaluate("sessStart({ more: 3 })"); page.wait_for_selector("#ss-skip"); settle(page)
    n_err = len(errors)
    page.click("#ss-skip"); page.click("#ss-recall")
    page.wait_for_function("OP.sess.cur && !OP.sess.cur.busy && sideAt(OP.sess.cur.idx) === OP.sess.cur.L.color")
    page.evaluate("sessMove(OP.sess.cur.L.moves[OP.sess.cur.idx])")
    go(page, "#/library", lib); page.wait_for_timeout(900)
    new = errors[n_err:]
    errors[n_err:] = []
    check(not new, f"openings: leaving a session before their reply is played is no error ({new[:1]})")
    page.evaluate("OP.tab = 'games'; OP.path = []; OP.color = 'White'")
    go(page, "#/openings", "#op-build"); settle(page)
    held, build = hold_h(page, "/api/repertoire/build")
    page.click("#op-build"); build.wait()
    held2, overview = hold_h(page, "/api/study")
    page.click("[data-optab='study']"); overview.wait()
    build({"added": 0, "cap": 8, "floor": 3})
    overview()
    cards = page.locator("#st-cards .st-op").count()
    check(bool(held) and bool(held2) and cards >= 1, f"openings: a repertoire built meanwhile leaves the Study overview loading ({cards} cards)")


def openings_older(page):
    fresh_repertoire(page)
    api("POST", "/api/settings", {"explorer_lookup": True})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    page.evaluate("OP.tab = 'study'"); go(page, "#/openings", "#st-cards .st-op"); settle(page)
    answer = lambda n: {"explorer": {"bands": [1200, 1400], "games": n, "moves": [{"san": "e5", "share": 50}]}}
    both = lambda u: urllib.parse.urlparse(u).path == "/api/study/explorer"
    held = []

    def reply(r):
        if held:
            return r.fulfill(status=200, content_type="application/json", body=json.dumps(answer(222)))
        held.append(r)
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li]"); settle(page)
    page.route(both, reply)
    ask = "stExplorer(document.querySelector('#lv-exp'), '%s', 'White')"
    page.evaluate("() => { void " + ask % "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1" + "; }")
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.evaluate("() => { void " + ask % "rnbqkbnr/pppppppp/8/8/3P4/8/PPP1PPPP/RNBQKBNR b KQkq - 0 1" + "; }")
    page.wait_for_timeout(500)
    for r in held:
        r.fulfill(status=200, content_type="application/json", body=json.dumps(answer(111)))
    page.wait_for_timeout(500)
    page.unroute(both)
    said = page.inner_text("#lv-exp")
    check(bool(held) and "222 games" in said, f"openings: an older explorer answer is dropped ({'222' if '222' in said else '111'} shown)")
    api("POST", "/api/settings", {"explorer_lookup": False})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    page.evaluate("openLearn()")
    page.fill("#ln-q", "italian game"); page.wait_for_function("document.querySelectorAll('.learn-item[data-ln]').length > 1")
    settle(page)
    held, release = hold_h(page, "/api/line", first_only=True)
    page.locator(".learn-item").nth(0).click(); release.wait()
    page.locator(".learn-item").nth(1).click(); page.wait_for_timeout(500)
    release()
    got = page.evaluate("""() => { const items = [...document.querySelectorAll('.learn-item')];
        return { shown: document.querySelector('#ln-info b').textContent, want: opName(items[1].dataset.name), on: items.findIndex(a => a.classList.contains('on')) }; }""")
    check(bool(held) and got["shown"] == got["want"] and got["on"] == 1, f"openings: the picker shows the opening picked last ({got})")
    page.keyboard.press("Escape")
    page.evaluate("OP.tab = 'games'; OP.path = []; OP.color = 'White'")
    go(page, "#/openings", "#op-due"); settle(page)
    held, release = hold_h(page, "/api/study/queue", first_only=True)
    page.evaluate("opRender()"); release.wait()
    page.evaluate("opRender()"); page.wait_for_timeout(500)
    want = page.inner_text("#op-due")
    release({"queue": [1] * 7})
    check(bool(held) and page.inner_text("#op-due") == want, f"openings: an older count doesn't replace the Study button's ({want!r} -> {page.inner_text('#op-due')!r})")


def learn_colour(page):
    fresh_repertoire(page)
    page.evaluate("OP.tab = 'study'; OP.color = 'White'"); go(page, "#/openings", "#st-cards .st-op"); settle(page)
    page.evaluate("openLearn()")
    page.fill("#ln-q", "italian game"); page.wait_for_function("document.querySelector('.learn-item[data-ln]')"); settle(page)
    page.locator(".learn-item").nth(0).click(); page.wait_for_selector("#ln-add")
    page.click("[data-lc='White']")
    held, release = hold_h(page, "/api/repertoire/learn")
    page.click("#ln-add"); release.wait()
    page.click("[data-lc='Black']")
    release({"opening": "Italian Game", "added": 2, "theory": 2, "engine": 0, "replaced": 0, "lines": {"lines": 1}})
    text = page.inner_text("#ln-info")
    sent = []
    page.on("request", lambda r: sent.append(r.url) if "/api/study/queue" in r.url else None)
    page.click("#ln-drill"); page.wait_for_selector("#ss-side", timeout=10000); settle(page)
    check(bool(held) and "as White" in text and "as Black" not in text and bool(sent) and "color=White" in sent[0],
          f"openings: after adding as White, the message and 'Study it now' say White ({'as White' in text}, {sent[:1]})")


def tree_scan(page):
    scan = lambda u: urllib.parse.urlparse(u).path == "/api/openings/scan"
    held = []

    def answer(r):
        black = "color=Black" in r.request.url
        body = json.dumps({"games": 1, "worst": [], "best": [], "min_games": 3, "overall": 22 if black else 11})
        if black and not held:
            return held.append((r, body))
        r.fulfill(status=200, content_type="application/json", body=body)
    page.route(scan, answer)
    page.evaluate("OP.tab = 'games'; OP.path = []; OP.color = 'White'")
    go(page, "#/openings", "#op-scan .op-scan-note")
    page.wait_for_function("!OP.data.index || OP.data.index.state !== 'running'")
    page.wait_for_timeout(1700); settle(page)
    page.click("[data-ov='Black']")
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.wait_for_function("OP.data && OP.data.my_turn === false")
    page.evaluate("opGo([{ uci: OP.data.moves[0].uci }])"); page.wait_for_timeout(800)
    for r, body in held:
        r.fulfill(status=200, content_type="application/json", body=body)
    page.wait_for_timeout(700)
    page.unroute(scan)
    note = page.inner_text("#op-scan .op-scan-note")
    check(bool(held) and "Black: 22%" in note, f"openings: the weakest lines belong to the colour picked ({note[-40:]!r})")


def study_session(page):
    fresh_repertoire(page)
    trace = []

    def snap(label, *sels):
        settle(page)
        for sel in sels:
            html = page.evaluate("s => (document.querySelector(s) || {}).innerHTML || ''", sel)
            trace.append(f"== {label} {sel}\n" + re.sub(r"\d\d:\d\d|in \d+ min", "T", re.sub(r">\s+<", ">\n<", html)))

    page.evaluate("OP.tab = 'study'"); go(page, "#/openings", "#st-cards .st-op")
    snap("overview", "#op-sub", "#st-today", "#st-cards", "#st-dev")
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li]")
    snap("lines", "#main")
    page.keyboard.press("ArrowLeft"); snap("lines back", "#lv-path")
    page.keyboard.press("Escape"); page.wait_for_selector("#st-go, #st-more")
    page.click("#st-go, #st-more"); page.wait_for_selector("#ss-side .pz-card")
    snap("session", "#main")
    watched = missed = finished = 0
    state = "(() => { const c = OP.sess && OP.sess.cur; return c && { phase: c.phase, res: !!c.res, mine: !c.busy && sideAt(c.idx) === c.L.color, idx: c.idx }; })()"
    for _ in range(120):
        c = page.evaluate(state)
        if not c:
            break
        if c["phase"] == "watch":
            watched += 1
            page.keyboard.press("ArrowRight"); page.keyboard.press("ArrowLeft"); snap("watch", "#ss-side", "#ss-path")
            while page.locator("#ss-fwd").count():
                page.keyboard.press("ArrowRight")
            snap("watched", "#ss-side", "#ss-path")
            page.keyboard.press("Enter")
        elif c["res"]:
            finished += 1
            snap("result", "#ss-side", "#ss-path")
            page.keyboard.press("Enter")
            page.wait_for_function("!OP.sess || !OP.sess.cur || !OP.sess.cur.res", timeout=10000)
        else:
            if not c["mine"]:
                page.wait_for_timeout(150)
                continue
            page.wait_for_function("OP.board.moves && OP.board.moves.some(m => m.uci === OP.sess.cur.L.moves[OP.sess.cur.idx])", timeout=10000)
            if not missed:
                missed = 1
                snap("recall", "#ss-side", "#ss-path")
                page.evaluate("(() => { const w = OP.sess.cur.L.moves[OP.sess.cur.idx], m = OP.board.moves.find(x => x.uci !== w); OP.board.onMove(m.uci, m); })()")
                snap("wrong", "#ss-side")
                check("Your line plays" in page.inner_text("#ss-side"), "study: a wrong move says what the line plays")
                page.click("#ss-show"); snap("shown", "#ss-side")
            page.evaluate("(() => { const w = OP.sess.cur.L.moves[OP.sess.cur.idx], m = OP.board.moves.find(x => x.uci === w); OP.board.onMove(m.uci, m); })()")
            page.wait_for_timeout(100)
    page.wait_for_selector("#ss-home", timeout=10000)
    snap("end", "#ss-side")
    end = page.inner_text("#ss-side")
    check(watched >= 1 and missed == 1 and finished >= 1 and "Done for now" in end and f"of {finished} clean" in end,
          f"study: a whole session runs to its end ({watched} watched, {finished} lines)")
    page.click("#ss-prac"); page.wait_for_function("OP.sess && OP.sess.cur && OP.sess.opts.practice"); snap("practice", "#main")
    page.keyboard.press("Escape"); page.wait_for_selector("#st-cards .st-op")
    snap("back", "#op-sub", "#st-today", "#st-cards")
    page.click("#op-learn"); page.fill("#ln-q", "italian game"); page.wait_for_function("document.querySelector('.learn-item[data-ln]')")
    settle(page); page.locator(".learn-item").nth(0).click(); page.wait_for_selector("#ln-add"); snap("picker", ".modal-bg")
    page.click("#ln-add"); page.wait_for_selector("#ln-drill", timeout=30000); snap("added", "#ln-info")
    page.click("#ln-done"); page.wait_for_selector("#st-cards .st-op")
    page.evaluate("OP.color = 'White'; OP.flipped = false; OP.path = []")
    page.click("[data-optab='games']"); page.wait_for_selector("#op-moves [data-star]")
    page.wait_for_function("!OP.data.index || OP.data.index.state !== 'running'")
    page.evaluate("OP.path = []; opLoad(true)")
    snap("tree", "#op-sub", "#op-path", "#op-moves", "#op-scan", "#op-rep", "#op-left")
    page.locator("#op-moves [data-star]").first.click(); page.wait_for_timeout(500)
    snap("starred", "#op-moves", "#op-rep", "#op-left")
    page.locator("#op-moves [data-go]").first.click(); page.wait_for_function("OP.data.path.length === 1")
    snap("moved", "#op-sub", "#op-path", "#op-moves", "#op-rep")
    with open(f"{OUT}/study-trace.txt", "w") as f:
        f.write("\n".join(trace) + "\n")


def late_after(page, label, path, start, body=None, leave="#/library", ready="#lib-rows tr.click", still="true"):
    n_err = len(errors)
    page.evaluate("(() => { const t = document.querySelector('#toast'); t.hidden = true; t.className = ''; })()")
    held, release = hold_h(page, path)
    start()
    release.wait()
    go(page, leave, ready)
    release(body)
    said = page.evaluate("(() => { const t = document.querySelector('#toast'); return !t.hidden && t.classList.contains('err') ? t.textContent : ''; })()")
    ok = page.evaluate(f"!!document.querySelector({json.dumps(ready)}) && ({still})")
    new = errors[n_err:]
    errors[n_err:] = []
    check(bool(held) and ok and not new and not said,
          f"{label} answering late changes nothing on the newer screen ({len(held)} held, screen kept {ok}, error {new[:1]}, message {said!r})")


def board_late(page):
    api("POST", "/api/settings", {"tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    start_fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    api("POST", "/api/variations", {"name": "held line", "fen": start_fen, "moves": ["e2e4", "e7e5"]})
    count = "(function n(x) { return 1 + x.kids.reduce((a, k) => a + n(k), 0); })(BV.root)"

    def board():
        page.evaluate("BV.root = null; COACH.key = null; COACH.res = null")
        go(page, "#/board", "#bv-saved [data-load]")
        page.wait_for_function("BV.board.moves && BV.board.moves.length === 20")
        settle(page)

    def play_e4():
        page.evaluate("(() => { const m = BV.board.moves.find(x => x.uci === 'e2e4'); BV.board.onMove(m.uci, m); })()")
        settle(page)
    board()
    late_after(page, "board: a saved line", "/api/line", lambda: page.click("#bv-saved [data-load]"))
    board()
    page.fill("#bv-fen", "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
    late_after(page, "board: a pasted FEN", "/api/position", lambda: page.click("#bv-load"))
    board(); play_e4()
    late_after(page, "board: saving a line", "/api/variations", lambda: page.click("#bv-save"))
    board(); page.wait_for_selector("#bv-live .ll-mv", timeout=15000)
    late_after(page, "board: an engine line", "/api/line", lambda: page.click("#bv-live .ll-mv"))
    board(); play_e4(); page.wait_for_selector("#bv-live .ll-mv", timeout=15000)
    held, release = hold_h(page, "/api/line")
    page.click("#bv-live .ll-mv"); release.wait()
    page.keyboard.press("Home")
    before = page.evaluate(count)
    release()
    check(bool(held) and page.evaluate("BV.cur === BV.root") and page.evaluate(count) == before,
          f"board: an engine line answering after you moved adds nothing under the new position ({before} -> {page.evaluate(count)} positions)")
    answer = {"sections": [{"key": "threats", "title": "Threats", "lines": ["none"]}], "best_uci": "d2d4", "best": "d4", "facts": {}}
    board(); play_e4()
    held, release = hold_h(page, "/api/coach/ask")
    page.click("#co-last"); release.wait()
    page.keyboard.press("ArrowLeft"); page.wait_for_timeout(300)
    release(answer)
    check(bool(held) and page.locator("#bv-coach .co-secs").count() == 0,
          f"board: a coach answer arriving after you moved isn't shown under the new position ({page.locator('#bv-coach .co-secs').count()} shown)")
    board(); play_e4()
    held, release = hold_h(page, "/api/coach/ask")
    page.click("#co-last"); release.wait(); release(answer)
    late_after(page, "board: the coach's best move", "/api/line", lambda: page.click("#co-best"))
    gid = next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"])
    go(page, "#/review/" + urllib.parse.quote(gid, safe=""), ".coach")
    page.wait_for_function("S.review && R.board && R.board.moves && R.board.moves.length")
    page.evaluate("(() => { const m = R.board.moves[0]; R.board.onMove(m.uci, m); })()")
    page.wait_for_selector("#wi-live .ll-mv", timeout=15000)
    late_after(page, "what if: an engine line", "/api/line", lambda: page.click("#wi-live .ll-mv"))


def puzzle_late(page):
    api("POST", "/api/settings", {"puzzle_clock": True, "puzzle_judgement": False, "puzzles_per_day": 100,
                                  "tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); PZ.set = null; PZ.filter = { motif: '', kind: '' }; PZ.more = true; }")

    def puzzles():
        go(page, "#/library", "#lib-rows tr.click")
        go(page, "#/puzzles", "#pz-side .pz-card")
        page.wait_for_function("PZ.q && PZ.item && !PZ.item.busy", timeout=10000)
        settle(page)
    puzzles()
    n_err = len(errors)
    found = page.evaluate("""() => { const it = PZ.q.queue.find(x => x.budget && x.prev_fen && x.last_uci);
        if (it) { pzStart(it); location.hash = '#/library'; } return !!it; }""")
    page.wait_for_timeout(1000)
    check(found and page.evaluate("PZ.tick === null || PZ.tick === undefined"), "puzzles: leaving as a puzzle opens starts no clock")
    puzzles()
    pid = page.evaluate("PZ.item.id")
    held, release = hold_h(page, "/api/puzzles/" + urllib.parse.quote(pid, safe="") + "/result")
    page.evaluate("void pzFinish()"); release.wait()
    page.keyboard.press("Enter"); page.wait_for_timeout(300)
    stayed = page.evaluate("PZ.item.id === %s && PZ.item.done" % json.dumps(pid))
    release()
    page.keyboard.press("Enter"); page.wait_for_timeout(600)
    check(bool(held) and stayed and page.evaluate("PZ.item && PZ.item.id !== %s" % json.dumps(pid)),
          f"puzzles: Enter before the result is saved doesn't start the same puzzle again (stayed {stayed})")
    puzzles()
    n_err = len(errors)
    before = page.evaluate("PZ.item.cur")
    page.route(lambda u: urllib.parse.urlparse(u).path == "/api/line",
               lambda r: r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "engine fell over"})))
    page.evaluate("""async () => { const p = PZ.item, pos = await getPos(p.cur), m = pos.moves.find(x => x.uci === p.solution[0]);
        p.solution = [p.solution[0], 'a7a6', 'a2a3']; pzMove(m.uci, m); }""")
    page.wait_for_timeout(1200)
    page.unroute_all()
    got = page.evaluate("({ busy: PZ.item.busy, idx: PZ.item.idx, cur: PZ.item.cur })")
    said = page.evaluate("(() => { const t = document.querySelector('#toast'); return !t.hidden && t.classList.contains('err') ? t.textContent : ''; })()")
    new = [e for e in errors[n_err:] if "status of 500" not in e]
    errors[n_err:] = []
    check(not got["busy"] and got["idx"] == 0 and got["cur"] == before and "engine fell over" in said and not new,
          f"puzzles: when their reply can't be fetched it says so and gives your move back ({got['busy']=}, {got['idx']=}, {said!r}, {new[:1]})")
    api("POST", "/api/settings", {"puzzle_clock": False, "puzzle_judgement": True, "puzzles_per_day": 10})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); PZ.more = false; }")


DRILL_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def fake_drills(page):
    drill = lambda i: {"id": f"drill{i}", "color": "White", "fen": DRILL_FEN, "start_cp": 400, "opponent": f"Foe{i}", "opp_elo": 1200,
                       "game_id": "x", "played_at": "2026-11-01 10:00:00", "outcome": "draw"}
    queue = {"queue": [drill(1), drill(2)], "done_today": 0, "per_day": 3, "total": 2, "due_count": 0, "new_count": 2, "maia": True}
    after = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
    return {"queue": queue, "start": {"fen": DRILL_FEN, "win": 90, "defender": "Maia 1200"},
            "move": {"you": {"by": "you", "san": "e4", "win": 91, "drop": 0}, "reply": {"by": "them", "san": "e5", "uci": "e7e5", "win": 90}, "fen": after, "win": 90},
            "resign": {"status": "gave up", "won": False, "due": "2026-11-21", "worst": None}}


def convert_late(page):
    api("POST", "/api/settings", {"tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    d = fake_drills(page)
    answer = lambda body: lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route(lambda u: urllib.parse.urlparse(u).path == "/api/convert", answer(d["queue"]))
    start, move, resign = [f"/api/convert/drill1/{k}" for k in ("start", "move", "resign")]
    started = lambda u: urllib.parse.urlparse(u).path == start

    def convert(still=True):
        go(page, "#/library", "#lib-rows tr.click")
        page.evaluate("CV.busy = false")
        go(page, "#/puzzles/convert", "#cv-go")
        if still:
            settle(page)

    def playing():
        convert()
        page.route(started, answer(d["start"]))
        page.click("#cv-go"); page.wait_for_function("CV.board.moves && CV.board.moves.length === 20")
        page.unroute(started)

    def my_move():
        page.evaluate("(() => { const m = CV.board.moves.find(x => x.uci === 'e2e4'); CV.board.onMove(m.uci, m); })()")
    convert()
    late_after(page, "convert: starting a drill", start, lambda: page.click("#cv-go"), d["start"])
    convert()
    held, release = hold_h(page, start)
    page.click("#cv-go"); release.wait(); page.click("#cv-skip")
    release(d["start"])
    check(bool(held) and page.locator("#cv-go").count() == 1 and "Foe2" in page.inner_text("#cv-side"),
          "convert: a drill skipped while starting doesn't take over the next one")
    playing()
    late_after(page, "convert: their reply", move, my_move, d["move"])
    playing()
    held, release = hold_h(page, move)
    my_move(); release.wait()
    convert(still=False)
    release(d["move"])
    check(bool(held) and page.locator("#cv-go").count() == 1 and page.evaluate("CV.moves.length") == 0 and not page.evaluate("CV.busy"),
          f"convert: a reply from before you left isn't added to the drill opened again ({page.evaluate('CV.moves.length')} moves)")
    playing()
    late_after(page, "convert: giving up", resign, lambda: page.click("#cv-stop"), d["resign"])
    playing()
    held, release = hold_h(page, move)
    my_move(); release.wait()
    page.route(lambda u: urllib.parse.urlparse(u).path == resign, answer(d["resign"]))
    page.click("#cv-stop"); page.wait_for_selector("#cv-next"); page.click("#cv-next"); page.wait_for_selector("#cv-go")
    release(d["move"])
    check(bool(held) and page.locator("#cv-go").count() == 1 and page.evaluate("CV.moves.length === 0 && !CV.busy"),
          f"convert: a reply arriving after you gave up and moved on leaves the next drill alone ({page.evaluate('({ moves: CV.moves.length, busy: CV.busy })')})")
    page.unroute_all()


def answering(body):
    return lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def train_walk(page):
    api("POST", "/api/settings", {"puzzle_clock": True, "puzzle_judgement": True, "puzzles_per_day": 100,
                                  "tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); PZ.set = null; PZ.filter = { motif: '', kind: '' }; PZ.more = true; }")
    trace = []

    def snap(label, *sels):
        settle(page)
        for sel in sels:
            html = page.evaluate("s => (document.querySelector(s) || {}).innerHTML || ''", sel)
            html = re.sub(r'(<div class="pz-clock[^>]*>).*?</div>', r"\1CLOCK</div>", html, flags=re.S)
            trace.append(f"== {label} {sel}\n" + re.sub(r">\s+<", ">\n<", html))
    go(page, "#/library", "#lib-rows tr.click")
    go(page, "#/puzzles", "#pz-side .pz-card")
    ready = "PZ.item && !PZ.item.busy && !PZ.item.done"
    page.wait_for_function(ready, timeout=10000)
    count = page.evaluate("(window.__walk = PZ.q.queue.slice()).length")
    check(count >= 1, f"train: puzzles to walk ({count})")

    def open_item(i):
        page.evaluate("i => { const it = __walk[i % __walk.length]; pzStart({ ...it, budget: it.budget || 30 }); }", i)
        page.wait_for_function(ready, timeout=10000)

    def move(right):
        page.wait_for_function("""right => PZ.board.moves && !PZ.item.busy
            && PZ.board.moves.some(x => (x.uci === PZ.item.solution[PZ.item.idx]) === right)""", arg=right, timeout=10000)
        page.evaluate("""right => { const w = PZ.item.solution[PZ.item.idx];
            const m = PZ.board.moves.find(x => (x.uci === w) === right); PZ.board.onMove(m.uci, m); }""", right)

    def solve():
        for _ in range(12):
            if page.evaluate("PZ.item.done"):
                break
            move(True); page.wait_for_function("PZ.item.done || !PZ.item.busy", timeout=15000)
        page.wait_for_function("PZ.item.done && PZ.item.view && PZ.item.sched", timeout=20000)
        page.wait_for_timeout(900)
    open_item(0); snap("asking", "#pz-side")
    page.click("#pz-several"); snap("guessed", "#pz-side")
    check(page.locator("#pz-clock").count() == 1, "train: the puzzle clock runs once you've judged it")
    solve(); snap("solved", "#pz-side")
    check("Solved" in page.inner_text("#pz-side"), "train: a puzzle solved")
    page.keyboard.press("ArrowRight"); snap("why 1", "#pz-side")
    page.click("#pw-start")
    page.locator("#pz-side [data-sw]").first.click(); snap("why switched", "#pz-side")
    open_item(1); page.keyboard.press("1")
    page.keyboard.press("h"); snap("hint 1", "#pz-side")
    page.click("#pz-hint"); snap("hint 2", "#pz-side")
    solve(); snap("solved with hints", "#pz-side")
    check("with a hint" in page.inner_text("#pz-side"), "train: a puzzle solved with a hint")
    open_item(2); page.keyboard.press("2")
    page.route(lambda u: urllib.parse.urlparse(u).path == "/api/grade",
               answering({"solved": False, "label": "Blunder", "pp": 31, "reply_uci": "a7a6", "reply_line": ["a6", "a3", "a5"]}))
    move(False); page.wait_for_function("!PZ.item.busy", timeout=20000)
    if page.evaluate("PZ.item.locked"):
        snap("missed", "#pz-side")
        page.keyboard.press("r"); snap("retry", "#pz-side")
        move(False); page.wait_for_function("!PZ.item.busy", timeout=20000)
    check(page.evaluate("PZ.item.misses >= 1"), "train: a puzzle missed")
    page.unroute_all()
    if page.evaluate("!PZ.item.done"):
        page.click("#pz-give" if page.locator("#pz-give").count() else "#pz-hint")
        for _ in range(4):
            if page.locator("#pz-hint").count() and page.evaluate("!PZ.item.done && !PZ.item.busy"):
                page.click("#pz-hint")
        page.wait_for_function("PZ.item.done && PZ.item.view && PZ.item.sched", timeout=30000)
        page.wait_for_timeout(900)
    snap("gave up", "#pz-side")
    open_item(3); page.keyboard.press("1")
    page.evaluate("PZ.item.t0 -= 1000 * (PZ.item.budget + 5)"); page.wait_for_function("PZ.item.slow")
    snap("over time", "#pz-side")
    solve(); snap("solved slowly", "#pz-side")
    check("over time" in page.inner_text("#pz-side"), "train: a puzzle solved over time")
    page.evaluate("PZ.q.queue = []; pzSide()")
    page.evaluate("pzStart(null)"); snap("none left", "#pz-side")
    api("POST", "/api/settings", {"puzzle_clock": False, "puzzles_per_day": 10})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); PZ.more = false; }")
    d = fake_drills(page)
    for path, body in (("/api/convert", d["queue"]), ("/api/convert/drill1/start", d["start"]), ("/api/convert/drill1/move", d["move"]),
                       ("/api/convert/drill1/resign", d["resign"])):
        page.route(lambda u, p=path: urllib.parse.urlparse(u).path == p,
                   answering(body))
    go(page, "#/puzzles/convert", "#cv-go"); snap("drill", "#cv-side")
    page.click("#cv-go"); page.wait_for_function("CV.board.moves && CV.board.moves.length"); snap("drill started", "#cv-side", "#cv-path")
    page.evaluate("(() => { const m = CV.board.moves.find(x => x.uci === 'e2e4'); CV.board.onMove(m.uci, m); })()")
    page.wait_for_function("CV.moves.length === 2 && !CV.busy"); snap("drill moved", "#cv-side", "#cv-path")
    page.click("#cv-stop"); page.wait_for_selector("#cv-next")
    snap("drill over", "#cv-side")
    check("You stopped" in page.inner_text("#cv-side"), "train: a convert drill played and given up")
    page.click("#cv-next"); snap("next drill", "#cv-side")
    page.unroute_all()
    page.evaluate("BV.root = null; COACH.key = null; COACH.res = null")
    api("POST", "/api/settings", {"coach_ollama": True, "coach_model": "test-model"})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    go(page, "#/board", "#bv-coach #co-go"); page.wait_for_function("BV.board.moves && BV.board.moves.length === 20")
    page.evaluate("(() => { const m = BV.board.moves.find(x => x.uci === 'e2e4'); BV.board.onMove(m.uci, m); })()")
    snap("coach", "#bv-coach", "#bv-tree", "#bv-turn", "#bv-opening")
    full = {"sections": [{"key": "threats", "title": "Threats", "lines": ["one", "two"]}, {"key": "plan", "title": "Plan", "lines": ["three"]}],
            "text": "First.\n\nSecond.", "note": "a note", "best_uci": "d2d4", "best": "d4", "reply_uci": "c7c5", "threat_uci": "d7d5", "facts": {}}
    for path, body in (("/api/coach/ask", full), ("/api/coach/chat", {"text": "Because.", "note": "n"})):
        page.route(lambda u, p=path: urllib.parse.urlparse(u).path == p,
                   answering(body))
    page.click("#co-last"); page.wait_for_selector("#bv-coach .co-secs"); snap("coach answered", "#bv-coach")
    page.locator("#bv-coach [data-quick]").first.click(); page.wait_for_selector("#bv-coach .co-chat .coach-text"); snap("coach followed up", "#bv-coach")
    check("Because." in page.inner_text("#bv-coach"), "train: the coach answers and takes a follow-up")
    page.click("#co-threat"); page.click("#co-reply"); page.wait_for_timeout(500); snap("coach reply", "#bv-coach", "#bv-tree")
    page.fill("#co-move", "zz9"); page.click("#co-go"); page.wait_for_timeout(300); snap("coach bad move", "#bv-coach")
    page.unroute_all()
    api("POST", "/api/settings", {"coach_ollama": False})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    with open(f"{OUT}/train-trace.txt", "w") as f:
        f.write("\n".join(trace) + "\n")


def quiet_screens(page):
    api("POST", "/api/settings", {"tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")


def fulfil(route, body, status=200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def insights_late(page):
    quiet_screens(page)
    go(page, "#/insights", "#in-week"); settle(page)
    page.evaluate("IN.days = 90; IN.tc = 'all'")
    held, release = hold_h(page, "/api/phases", first_only=True)
    page.evaluate("IN.days = 30; void inLoad()"); release.wait()
    page.evaluate("IN.days = 90; void inLoad()"); page.wait_for_timeout(1200)
    n_err = len(errors)
    for r in held:
        fulfil(r, {"error": "OLD PERIOD"}, 500)
    page.wait_for_timeout(500)
    page.unroute_all()
    errors[n_err:] = [e for e in errors[n_err:] if "status of 500" not in e]
    check(bool(held) and "OLD PERIOD" not in page.inner_text("#in-phase"), "insights: an older period's phases are dropped")
    held, release = hold_h(page, "/api/weekly", first_only=True)
    page.click("#in-week"); release.wait()
    page.click("[data-wk='-1']"); page.wait_for_function("!document.querySelector('#wk-md').value.startsWith('Loading')")
    release({"markdown": "OLD WEEK", "span": "x", "games": 1})
    got = page.input_value("#wk-md")
    check(bool(held) and got != "OLD WEEK", f"insights: the weekly note shows the week picked last ({got[:30]!r})")
    page.keyboard.press("Escape")
    empty = api("GET", "/api/profile?tc=all&days=90")
    for p in empty["periods"].values():
        p["games"] = 0
    page.route(lambda u: urllib.parse.urlparse(u).path == "/api/profile", lambda r: fulfil(r, empty))
    go(page, "#/library", "#lib-rows tr.click")
    keep = page.evaluate("(() => { const g = S.games; S.games = []; window.__games = g; return g.length; })()")
    held, release = hold_h(page, "/api/games")
    page.evaluate("location.hash = '#/insights'"); release.wait()
    n_err = len(errors)
    page.evaluate("location.hash = '#/board'"); page.wait_for_selector("svg.board")
    release({"games": []})
    page.unroute_all()
    new = errors[n_err:]
    errors[n_err:] = []
    page.evaluate("S.games = window.__games")
    check(bool(held) and keep > 0 and not new, f"insights: the empty-Library answer arriving after you left is no error ({new[:1]})")


def settings_late(page):
    quiet_screens(page)
    go(page, "#/settings", "#sy-win"); settle(page)
    held, release = hold_h(page, "/api/sync/outside", first_only=True)
    pick = "v => { const s = document.querySelector('#sy-win'); s.value = v; s.onchange({ target: s }); }"
    page.evaluate(pick, "3m"); release.wait()
    page.evaluate(pick, "all"); page.wait_for_timeout(600)
    release({"active": True, "games": 99, "analysed": 1})
    check(bool(held) and "99" not in page.inner_text("#sy-out"),
          f"settings: an older count of games outside the filters is dropped ({page.inner_text('#sy-out')[:60]!r})")
    go(page, "#/settings", "[data-th]"); settle(page)
    held = []

    def late_answer(r):
        if r.request.method != "POST" or held:
            return r.continue_()
        held.append((r, r.fetch()))
    pred = lambda u: urllib.parse.urlparse(u).path == "/api/settings"
    page.route(pred, late_answer)
    edit = "([k, v]) => { const i = document.querySelector(`[data-th='${k}']`); i.value = v; i.dispatchEvent(new Event('change')); }"
    page.evaluate(edit, ["inaccuracy_pp", "6"])
    for _ in range(250):
        if held:
            break
        page.wait_for_timeout(20)
    page.evaluate(edit, ["mistake_pp", "12"]); page.wait_for_timeout(1500)
    for r, resp in held:
        r.fulfill(response=resp)
    page.wait_for_timeout(500)
    page.unroute(pred)
    th = api("GET", "/api/settings")["thresholds"]
    check(bool(held) and th["inaccuracy_pp"] == 6 and th["mistake_pp"] == 12,
          f"settings: a second threshold changed while the first saves keeps both ({th['inaccuracy_pp']}, {th['mistake_pp']})")


def start_late(page):
    quiet_screens(page)
    status = api("GET", "/api/status")
    bare = dict(status, setup_done=False, engines=dict(status["engines"], stockfish=None))
    status_is = lambda body: page.route(lambda u: urllib.parse.urlparse(u).path == "/api/status", lambda r: fulfil(r, body))
    status_is(bare)
    go(page, "#/welcome", "#wl-recheck"); settle(page)
    typed = {"#wl-cc": "half typed", "#wl-li": "li name", "#wl-r": "1450"}
    for sel, v in typed.items():
        page.fill(sel, v)
    page.select_option("#wl-win", "24m"); page.select_option("#pl-sel", "custom"); page.fill("#pl-custom", "95")
    page.evaluate("window.__old = document.querySelector('#wl-cc')")
    page.click("#wl-recheck"); page.wait_for_function("!window.__old.isConnected"); settle(page)
    got = {s: page.input_value(s) for s in [*typed, "#wl-win", "#pl-sel", "#pl-custom"]}
    want = {**typed, "#wl-win": "24m", "#pl-sel": "custom", "#pl-custom": "95"}
    check(got == want and page.is_visible("#pl-custom"), f"welcome: Check again keeps what you typed ({got})")
    page.unroute_all()

    def late(label, path, start, body, screen="#/welcome", ready="#wl-sync", also=None):
        go(page, "#/board", "svg.board"); go(page, screen, ready); settle(page)
        if screen == "#/welcome":
            page.fill("#wl-cc", "someone")
        page.evaluate("(() => { const t = document.querySelector('#toast'); t.hidden = true; t.className = ''; })()")
        n_err = len(errors)
        held, release = hold_h(page, path)
        if also:
            also()
        start(); release.wait()
        go(page, "#/board", "svg.board")
        release(body)
        new = errors[n_err:]
        errors[n_err:] = []
        view = page.evaluate("S.view")
        check(bool(held) and not new and view == "board", f"{label} answering after you left is no error and leaves you there ({view}, {new[:1]})")
        page.unroute_all()
    syncs = []
    page.on("request", lambda r: syncs.append(1) if r.method == "POST" and r.url.endswith("/api/sync") else None)
    answer_sync = lambda: page.route(lambda u: urllib.parse.urlparse(u).path == "/api/sync", lambda r: fulfil(r, {"state": "done", "added": 0, "errors": []}))
    late("welcome: saving before a sync", "/api/settings", lambda: page.click("#wl-sync"), None, also=answer_sync)
    check(bool(syncs), "welcome: the sync you asked for still starts")
    go(page, "#/board", "svg.board"); go(page, "#/welcome", "#wl-sync"); settle(page)
    page.fill("#wl-cc", "someone")
    asked = []

    def sync(route):
        if route.request.method == "GET":
            return asked.append(route)
        fulfil(route, {"state": "running"})
    page.route(lambda u: urllib.parse.urlparse(u).path == "/api/sync", sync)
    n_err = len(errors)
    page.click("#wl-sync")
    for _ in range(250):
        if asked:
            break
        page.wait_for_timeout(20)
    go(page, "#/board", "svg.board")
    go(page, "#/welcome", "#wl-sync"); page.wait_for_timeout(500)
    for route in asked:
        fulfil(route, {"state": "done", "added": 3, "errors": []})
    page.wait_for_timeout(700)
    new = errors[n_err:]
    errors[n_err:] = []
    check(bool(asked) and not new and "fetched" not in page.inner_text("#wl-msg"),
          f"welcome: an earlier visit's sync progress doesn't write on the new one ({page.inner_text('#wl-msg')!r}, {new[:1]})")
    page.unroute_all()

    def analyse():
        page.evaluate("(() => { const b = document.querySelector('#wl-an'); b.disabled = false; b.click(); })()")
    late("welcome: analysing the last 10", "/api/analyse-recent", analyse, {"queued": 0, "plies": 0})
    late("welcome: Open the Library", "/api/welcome/done", lambda: page.click("#wl-done"), {"ok": True})
    status_is_done = lambda: None
    go(page, "#/board", "svg.board")
    ready = dict(status, setup_done=False)
    held_status = lambda: status_is(ready)
    held_status()
    go(page, "#/setup", "#done"); settle(page)
    held, release = hold_h(page, "/api/setup-done")
    page.click("#done"); release.wait()
    go(page, "#/settings", "#th-reset")
    release({"ok": True})
    page.unroute_all()
    check(bool(held) and page.evaluate("S.view") == "settings", f"setup: Done answering after you left leaves you there ({page.evaluate('S.view')})")
    page.evaluate("async () => { S.status = await api('GET', '/api/status'); }")
    api("POST", "/api/settings", {"chesscom_user": ""})


def settings_reset(page):
    quiet_screens(page)
    import dataclasses
    sys.path.insert(0, os.path.join(ROOT, "engine"))
    from chess_analysis import Thresholds
    want = dataclasses.asdict(Thresholds())
    api("POST", "/api/settings", {"thresholds": {**want, "blunder_pp": 33, "endgame_material": 3}})
    go(page, "#/library", "#lib-rows tr.click")
    go(page, "#/settings", "#th-reset"); settle(page)
    sent = []
    note = lambda r: sent.append(r.post_data_json) if r.method == "POST" and r.url.endswith("/api/settings") else None
    page.on("request", note)
    page.click("#th-reset"); settle(page)
    page.remove_listener("request", note)
    got = api("GET", "/api/settings")["thresholds"]
    shown = page.evaluate("Object.fromEntries([...document.querySelectorAll('[data-th]')].map(i => [i.dataset.th, +i.value]))")
    check(got == want and all(shown[k] == want[k] for k in shown) and len(shown) > 10,
          f"settings: reset thresholds gives the engine's defaults ({len(shown)} boxes)")
    check(sent == [{"thresholds": {}}], f"settings: reset keeps no copy of the defaults in the page (sent {str(sent)[:80]})")


def screens_walk(page):
    quiet_screens(page)
    api("POST", "/api/settings", {"plan_minutes": 120})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    trace = []

    def snap(label, sel="#main"):
        settle(page)
        html = page.evaluate("s => (document.querySelector(s) || {}).innerHTML || ''", sel)
        for f in FOLDERS:
            html = html.replace(f, "DATA")
        html = re.sub(r"[\d.]+ MB|\d+ \w{3},? \d\d:\d\d", "N", html)
        trace.append(f"== {label} {sel}\n" + re.sub(r">\s+<", ">\n<", html))
    for tc, days in (("all", 90), ("all", 365), ("blitz", 365)):
        page.evaluate("([tc, d]) => { IN.tc = tc; IN.days = d; PH.sq = null; PH.heat = 'land'; }", [tc, days])
        go(page, "#/library", "#lib-rows tr.click")
        go(page, "#/insights", "#in-phase .ll-head")
        snap(f"insights {tc} {days}")
    page.evaluate("IN.tc = 'all'; IN.days = 365")
    go(page, "#/library", "#lib-rows tr.click"); go(page, "#/insights", "#in-phase .ll-head"); settle(page)
    squares = page.locator("#ph-heat g[data-sq]:has(text)")
    if squares.count():
        squares.first.click(); snap("heat square", "#ph-heat")
        page.locator("#ph-heat [data-heat='lost']").click(); snap("heat lost", "#ph-heat")
    page.click("#in-week"); page.wait_for_selector("#wk-md"); snap("weekly note", ".modal-bg"); page.keyboard.press("Escape")
    page.evaluate("planPrompt()"); snap("plan prompt", ".modal-bg"); page.keyboard.press("Escape")
    focus = page.locator("[data-focus]")
    check(page.locator("#in-body .in-focus").count() == 1 and page.locator("#in-body .card").count() >= 8, "screens: Insights draws its cards")
    if focus.count():
        focus.first.click(); page.wait_for_selector("#fo-clear, #fo-new"); page.wait_for_selector("#in-phase .ll-head"); snap("focus set", "#in-body .in-focus")
        page.click("#fo-clear, #fo-new"); page.wait_for_selector("[data-focus]")
    opp = next(g for g in api("GET", "/api/games")["games"] if g["source"] != "maia")
    go(page, "#/opponent/" + urllib.parse.quote(opp["opponent"] or opp["black"]), ".op-page .page-head"); snap("opponent")
    go(page, "#/settings", "#th-reset"); page.wait_for_selector("#backups .row"); snap("settings")
    api("POST", "/api/settings", {"rating_auto": False, "plan_minutes": 95, "sync_window": "since", "follow_palette": True})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    go(page, "#/library", "#lib-rows tr.click"); go(page, "#/settings", "#th-reset"); page.wait_for_selector("#backups .row"); page.wait_for_selector("#pal-box .pal-checks")
    snap("settings, other choices")
    check(page.locator(".settings .card").count() == 10, "screens: Settings draws its ten cards")
    api("POST", "/api/settings", {"rating_auto": True, "plan_minutes": 120, "sync_window": "all", "follow_palette": False})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); await paletteSync(); }")
    go(page, "#/setup", "#recheck"); snap("setup")
    go(page, "#/welcome", "#wl-sync"); snap("welcome")
    status = api("GET", "/api/status")
    bare = dict(status, setup_done=False, engines=dict(status["engines"], stockfish=None, lc0=None, book=None, maia_weights={}, maia_missing=[1100, 1500]))
    page.route(lambda u: urllib.parse.urlparse(u).path == "/api/status", lambda r: fulfil(r, bare))
    go(page, "#/setup", "#done"); snap("setup, nothing installed")
    go(page, "#/welcome", "#wl-recheck"); snap("welcome, no engine")
    page.unroute_all()
    page.evaluate("async () => { S.status = await api('GET', '/api/status'); updateBadge(); }")
    with open(f"{OUT}/screens-trace.txt", "w") as f:
        f.write("\n".join(trace) + "\n")


def convert_failed_move(page):
    api("POST", "/api/settings", {"tips_seen": ["library", "review", "board", "puzzles", "convert", "openings", "insights", "play"]})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    d = fake_drills(page)
    at = lambda path: lambda u: urllib.parse.urlparse(u).path == path
    page.route(at("/api/convert"), answering(d["queue"]))
    page.route(at("/api/convert/drill1/start"), answering(d["start"]))
    page.route(at("/api/convert/drill1/move"),
               lambda r: r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "engine fell over"})))
    go(page, "#/puzzles/convert", "#cv-go")
    page.click("#cv-go"); page.wait_for_function("CV.board.moves && CV.board.moves.length === 20")
    n_err = len(errors)
    e4 = "(() => { const m = CV.board.moves.find(x => x.uci === 'e2e4'); CV.board.onMove(m.uci, m); })()"
    page.evaluate(e4); page.wait_for_timeout(900)
    said = page.evaluate("(() => { const t = document.querySelector('#toast'); return !t.hidden && t.classList.contains('err') ? t.textContent : ''; })()")
    check("engine fell over" in said, f"convert: a failed move says what failed ({said!r})")
    check(page.locator("#cv-stop").count() == 1 and page.locator("#cv-go").count() == 0,
          f"convert: a failed move stays on the drill (Give up {page.locator('#cv-stop').count()}, intro {page.locator('#cv-go').count()})")
    got = page.evaluate("({ fen: CV.board.state.fen, last: CV.board.state.lastUci || null, can: (CV.board.moves || []).length, moves: CV.moves.length })")
    check(got == {"fen": DRILL_FEN, "last": None, "can": 20, "moves": 0}, f"convert: a failed move is taken back and can be played again ({got})")
    page.unroute(at("/api/convert/drill1/move"))
    page.route(at("/api/convert/drill1/move"), answering(d["move"]))
    if got["can"] == 20:
        page.evaluate(e4); page.wait_for_function("CV.moves.length === 2 && !CV.busy", timeout=5000)
    new = [e for e in errors[n_err:] if "status of 500" not in e]
    errors[n_err:] = []
    check(not new, f"convert: a failed move is no JavaScript error ({new[:1]})")
    page.unroute_all()


def openings_search_failed(page):
    fresh_repertoire(page)
    page.evaluate("OP.tab = 'study'"); go(page, "#/openings", "#st-cards .st-op"); settle(page)
    page.click("#op-learn"); page.wait_for_selector("#ln-list .learn-sec, #ln-list .muted"); settle(page)
    pred = lambda u: urllib.parse.urlparse(u).path == "/api/theory/search"
    fail = {"status": 500, "content_type": "application/json", "body": json.dumps({"error": "engine fell over"})}
    n_err = len(errors)
    page.route(pred, lambda r: r.fulfill(**fail))
    page.fill("#ln-q", "sicilian"); page.wait_for_timeout(900)
    text = page.inner_text("#ln-list")
    check("engine fell over" in text, f"openings: a failed opening search says what failed ({text[:80]!r})")
    page.unroute(pred)
    held = hold(page, pred)
    page.fill("#ln-q", "french"); arrived(page, held)
    page.fill("#ln-q", "caro-kann"); page.wait_for_selector("#ln-list .learn-item[data-name*='Caro-Kann']", timeout=5000)
    release(page, pred, held, **fail)
    check(bool(held) and page.locator("#ln-list .learn-item").count() > 0 and "engine fell over" not in page.inner_text("#ln-list"),
          f"openings: an older search failing late leaves the newer results ({len(held)} held)")
    new = [e for e in errors[n_err:] if "status of 500" not in e]
    errors[n_err:] = []
    check(not new, f"openings: a failed search is no unhandled error ({new[:1]})")
    page.keyboard.press("Escape")


def openings_added_after_close(page):
    fresh_repertoire(page)
    page.evaluate("OP.tab = 'study'"); go(page, "#/openings", "#st-cards .st-op"); settle(page)
    before = page.locator("#st-cards .st-op").count()
    page.click("#op-learn"); page.fill("#ln-q", "caro-kann")
    page.click("#ln-list .learn-item[data-name*='Caro-Kann'] >> nth=0")
    page.click("#ln-info [data-lvl='1']")
    held, add = hold_h(page, "/api/repertoire/learn")
    page.click("#ln-add"); add.wait(); page.click("#ln-close")
    add()
    try:
        page.wait_for_function(f"document.querySelectorAll('#st-cards .st-op').length > {before}", timeout=30000)
    except Exception:
        pass
    after = page.locator("#st-cards .st-op").count()
    saved = len(api("GET", "/api/study")["openings"])
    check(bool(held) and saved > before and after == saved,
          f"openings: an add finishing after the picker closed shows on the Study overview ({before} cards before, {after} after, {saved} saved)")


def openings_picker_says(page):
    for how, name in (("✕", "Caro-Kann"), ("Escape", "French")):
        fresh_repertoire(page)
        page.evaluate("OP.tab = 'study'"); go(page, "#/openings", "#st-cards .st-op"); settle(page)
        before = page.locator("#st-cards .st-op").count()
        page.click("#op-learn"); page.fill("#ln-q", name.lower())
        page.click(f"#ln-list .learn-item[data-name*='{name}'] >> nth=0")
        page.click("#ln-info [data-lvl='1']")
        page.click("#ln-add"); page.wait_for_selector("#ln-drill", timeout=30000)
        page.click("#ln-close") if how == "✕" else page.keyboard.press("Escape")
        settle(page)
        after = page.locator("#st-cards .st-op").count()
        saved = len(api("GET", "/api/study")["openings"])
        check(page.locator(".modal-bg").count() == 0 and saved > before and after == saved,
              f"openings: closing the picker with {how} after an add shows it on the overview ({before} before, {after} after, {saved} saved)")
        at = page.evaluate("document.activeElement && document.activeElement.id")
        check(at == "op-learn", f"openings: closing the picker with {how} after an add puts focus back on Learn an opening (on {at!r})")
    fresh_repertoire(page)
    page.evaluate("OP.tab = 'study'"); go(page, "#/openings", "#op-learn"); settle(page)
    page.click("#op-learn"); page.fill("#ln-q", "caro-kann")
    page.click("#ln-list .learn-item[data-name*='Caro-Kann'] >> nth=0")
    page.click("#ln-info [data-lvl='1']")
    page.click("#ln-add"); page.wait_for_selector("#ln-done", timeout=30000)
    page.click("#ln-done"); settle(page)
    at = page.evaluate("document.activeElement && document.activeElement.id")
    check(at == "op-learn", f"openings: Done after an add puts focus back on Learn an opening (on {at!r})")
    fail = {"status": 500, "content_type": "application/json", "body": json.dumps({"error": "engine fell over"})}
    n_err = len(errors)
    for label, path, then, box in (("list of what you play now", "/api/theory/recent", None, "#ln-list"),
                                   ("preview", "/api/line", "#ln-list .learn-item[data-name*='Caro-Kann'] >> nth=0", "#ln-info")):
        pred = lambda u, path=path: urllib.parse.urlparse(u).path == path
        page.route(pred, lambda r: r.fulfill(**fail))
        page.click("#op-learn")
        if then:
            page.fill("#ln-q", "caro-kann"); page.click(then)
        page.wait_for_timeout(900)
        text = page.inner_text(box)
        check("engine fell over" in text, f"openings: a failed {label} says what failed ({text[:80]!r})")
        page.unroute(pred); page.keyboard.press("Escape")
    new = [e for e in errors[n_err:] if "status of 500" not in e]
    errors[n_err:] = []
    check(not new, f"openings: a failed list or preview is no unhandled error ({new[:1]})")


def coach_name_plain(page):
    go(page, "#/settings", "#set-coach")
    intro = page.locator("#set-coach > div").first
    check("Ollama" in intro.inner_text() and intro.locator("a").count() == 0,
          f"settings: Ollama in the Coach card is plain text ({intro.locator('a').count()} links)")


def coach_start_hint(page):
    pred = lambda u: urllib.parse.urlparse(u).path == "/api/coach/status"
    page.route(pred, answering({"running": False, "models": []}))
    go(page, "#/library", "#lib-rows tr.click"); go(page, "#/settings", "#coach-re")
    text = " ".join(page.inner_text("#coach-models").split())
    check("Ollama" in text and "ollama serve" in text and "ollama pull <model>" in text and "check again" in text.lower(),
          f"settings: the Coach hint says how to start Ollama and get a model ({text!r})")
    page.unroute(pred)


def live_one_loop(page):
    go(page, "#/library", "#lib-rows tr.click")
    a = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    b = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
    running = {"running": True, "depth": 1, "lines": []}
    at = lambda path: lambda u: urllib.parse.urlparse(u).path == path
    watch = "f => liveWatch(f, () => {})"
    error = {"status": 500, "content_type": "application/json", "body": json.dumps({"error": "engine fell over"})}
    good = {"status": 200, "content_type": "application/json", "body": json.dumps(running)}
    page.route(at("/api/live/start"), answering(running))
    page.route(at("/api/live/stop"), answering({}))
    n_err = len(errors)
    for label, then, late in [("an error after you moved", [b], error),
                              ("an error after you moved away and back", [b, a], error),
                              ("an answer after you moved away and back", [b, a], good)]:
        polls = []
        page.route(at("/api/live"), lambda r: polls.append(r))
        page.evaluate(watch, a); arrived(page, polls)
        for f in then:
            page.evaluate(watch, f); page.wait_for_timeout(50)
        page.wait_for_timeout(800)
        first = polls[0]
        first.fulfill(**late); page.wait_for_timeout(2300)
        n = len(polls) - 1
        check(n == 1, f"live lines: {label} leaves one poll loop ({n} running)")
        page.evaluate("liveStop()")
        for r in polls[1:]:
            r.fulfill(**good)
        page.wait_for_timeout(200)
        page.unroute(at("/api/live"))
    polls = []
    page.route(at("/api/live"), lambda r: polls.append(r))
    page.evaluate(watch, a); arrived(page, polls)
    polls[0].fulfill(**error); page.wait_for_timeout(2300)
    check(len(polls) == 2, f"live lines: a poll that fails is tried again ({len(polls)} sent)")
    page.evaluate("liveStop()")
    for r in polls[1:]:
        r.fulfill(**good)
    page.wait_for_timeout(200)
    errors[n_err:] = [e for e in errors[n_err:] if "status of 500" not in e]
    page.unroute_all()


KB_JS = """() => {
  const root = document.querySelector('.modal-bg') || document.body;
  const out = 'svg.board, #graph, .tpm, rect[data-id], g[data-sq]:not([tabindex]), table.moves tr:not([data-ply]):not([data-plg]):not([data-opp])';
  const natural = 'a, button, input, select, textarea, summary, [role=button], [tabindex="0"]';
  const marks = e => e.localName + (e.id ? '#' + e.id : '') + [...e.attributes].filter(a => a.name.startsWith('data-') || a.name === 'href').map(a => `[${a.name}=${a.value}]`).join('');
  window.__key = e => {
    const row = e.parentElement && e.parentElement.closest('[data-id], [data-i], [data-plg]');
    const own = marks(e);
    return (row ? marks(row) + ' ' : '') + own + (own === e.localName ? ' ' + (e.textContent || e.placeholder || '').trim().slice(0, 30) : '');
  };
  const hand = e => getComputedStyle(e).cursor === 'pointer' && getComputedStyle(e.parentElement).cursor !== 'pointer';
  window.__controls = new Set([...root.querySelectorAll('*')].filter(e => (e.matches(natural) || e.onclick || hand(e))
    && !e.closest(out) && !e.disabled && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden'
    && !(e.getAttribute('role') === 'tab' && e.tabIndex < 0) && !(e.localName === 'label' && e.querySelector('input:disabled'))
    && !(e.matches('.modal'))));
  return [...window.__controls].map(window.__key);
}"""
KB_AT = """() => {
  const a = document.activeElement;
  if (!a || a === document.body) return null;
  const got = [];
  for (let e = a; e; e = e.parentElement) if (window.__controls.has(e) || e === a) got.push(window.__key(e));
  const s = getComputedStyle(a);
  return { got, me: a.outerHTML.slice(0, 90), ring: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0, box: a.matches('.modal') };
}"""


def keyboard(page):
    quiet_screens(page)
    q = lambda s: urllib.parse.quote(s, safe="")
    ev = page.evaluate
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    api("POST", "/api/settings", {"plan_minutes": 120})
    ev("async () => { S.settings = await api('GET', '/api/settings'); }")
    games = api("GET", "/api/games")["games"]
    done = next(g for g in games if g["analysed"])

    def walk(label):
        settle(page)
        want = set(ev(KB_JS))
        ev("""() => { const m = document.querySelector('.modal-bg .modal');
            if (m) m.focus(); else { const s = document.createElement('span'); s.tabIndex = -1; document.body.prepend(s); s.focus(); s.remove(); } }""")
        reached, unseen = set(), {}
        for _ in range(len(want) * 2 + 30):
            page.keyboard.press("Tab")
            at = ev(KB_AT)
            if not at:
                continue
            reached.update(at["got"])
            if not at["ring"] and not at["box"]:
                unseen[at["got"][-1] if at["got"] else at["me"]] = at["me"]
            if want <= reached:
                break
        missed = sorted(want - reached)
        check(want and not missed, f"keyboard: {label}: Tab reaches all {len(want)} controls" + (f"; {len(missed)} missed: {missed[:6]}" if missed else ""))
        check(not unseen, f"keyboard: {label}: every focused control shows a ring" + (f"; none on {len(unseen)}: {list(unseen.values())[:4]}" if unseen else ""))

    def press(sel, key="Enter"):
        page.focus(sel)
        page.keyboard.press("Shift+Tab"); page.keyboard.press("Tab")
        check(ev("s => document.activeElement === document.querySelector(s)", sel), f"keyboard: Tab lands on {sel}")
        page.keyboard.press(key)

    focused = lambda sel: ev("s => document.activeElement === document.querySelector(s)", sel)

    def arrows(label, first, second):
        page.focus(first); page.keyboard.press("Shift+Tab"); page.keyboard.press("Tab")
        for key, to in (("ArrowRight", second), ("ArrowLeft", first)):
            page.keyboard.press(key); settle(page)
            check(ev("s => { const t = document.querySelector(s); return !!t && t === document.activeElement && t.getAttribute('aria-selected') === 'true' && t.tabIndex === 0; }", to),
                  f"keyboard: {label}: {key} moves to the next tab, which is selected and keeps the focus")

    go(page, "#/library", "#lib-rows tr.click"); walk("Library")
    chip = ".chip[data-k='outcome'][data-v='loss']"
    for key in ("Enter", "Space"):
        press(chip, key); page.wait_for_timeout(100)
        check(page.get_attribute(chip, "aria-pressed") == "true" and focused(chip), f"keyboard: {key} presses a filter chip, which says it is pressed and keeps the focus")
        press(".chip[data-k='outcome'][data-v='all']")
    row = f"#lib-rows tr[data-id='{done['id']}'] a.rowlink"
    press(row); page.wait_for_selector(".rv-head h1", timeout=10000)
    check(ev("S.view") == "review", "keyboard: Enter on a row's link opens its review")
    page.wait_for_function("R.notesId === S.review.id")
    ev("() => { R.tab = 'move'; setIdx((S.review.review.plies.find(p => p.flagged && p.mine) || S.review.review.plies[0]).ply); }")
    for tab in ("move", "summary", "table", "notes", "export"):
        ev("t => document.querySelector(`.tabs a[data-tab='${t}']`).click()", tab)
        walk(f"Review, {tab} tab")
    ev("() => document.querySelector(\".tabs a[data-tab='move']\").click()")
    arrows("Review", ".tabs a[data-tab='move']", ".tabs a[data-tab='summary']")
    page.click(".tabs a[data-tab='move']"); ev("() => setIdx(1)")
    page.keyboard.press("ArrowRight")
    check(ev("R.tab === 'move' && R.idx === 2"), "keyboard: after a mouse click on a tab the arrow keys still step through the moves")
    before = ev("R.idx")
    press("#mv1"); page.wait_for_timeout(100)
    check(ev("R.idx") == 1 and focused("#mv1"), f"keyboard: Enter on a move goes to it and keeps the focus (was at {before})")
    go(page, "#/review", "#rp-rows tr.click"); walk("Review picker")
    ev("() => { S.boardSeed = { fen: START_FEN, game: ['e2e4', 'e7e5'], at: 2, extra: [], flipped: false, title: '' }; }")
    go(page, "#/board", "#bv-tree [data-node]"); page.wait_for_selector("#bv-live .ll-mv", timeout=20000)
    page.wait_for_function("LIVE.data && !LIVE.data.running", timeout=90000)
    walk("Board")
    go(page, "#/play", "#pl-side .card h2, #pl-go, #pl-resign"); walk("Play")
    if page.locator("[data-plc='Black']").count():
        press("[data-plc='Black']"); page.wait_for_timeout(100)
        check(page.get_attribute("[data-plc='Black']", "aria-pressed") == "true" and focused("[data-plc='Black']"), "keyboard: Enter picks your colour on Play and keeps the focus")
    go(page, "#/puzzles", "#pz-side .pz-card"); page.wait_for_timeout(900); walk("Puzzles")
    if page.locator("#pz-one").count():
        press("#pz-one"); page.wait_for_timeout(200)
    if page.locator("#pz-hint").count():
        for _ in range(3):
            page.wait_for_selector("#pz-hint:not([disabled]), #pz-next", timeout=15000)
            if page.locator("#pz-hint").count():
                page.click("#pz-hint")
        page.wait_for_selector("#pz-next", timeout=20000); page.wait_for_selector(".pz-why [data-pw]", timeout=20000); walk("Puzzles, solved")
    arrows("Puzzles", ".pz-modes a[href='#/puzzles']", ".pz-modes a[href='#/puzzles/convert']")
    go(page, "#/puzzles/convert", "#cv-side .pz-card"); walk("Convert the win")
    ev("() => { OP.tab = 'study'; OP.sess = null; }")
    go(page, "#/openings", "#st-cards .st-op"); walk("Openings, study")
    arrows("Openings", ".op-tabs a[data-optab='study']", ".op-tabs a[data-optab='games']")
    page.click(".op-tabs a[data-optab='study']"); page.wait_for_selector("#st-cards [data-act='lines']")
    page.click("#st-cards [data-act='lines']"); page.wait_for_selector("#lv-list [data-li]"); walk("Openings, lines")
    page.click(".op-tabs a[data-optab='games']"); page.wait_for_selector("#op-moves [data-go]", timeout=20000); walk("Openings, your games")
    go(page, "#/insights", "#in-phase .ll-head"); page.wait_for_selector("#in-opp .ll-head"); settle(page); walk("Insights")
    if page.locator("#ph-heat g[data-sq][tabindex]").count():
        sq = page.get_attribute("#ph-heat g[data-sq][tabindex] >> nth=0", "data-sq")
        press(f"#ph-heat g[data-sq='{sq}']"); page.wait_for_timeout(100)
        check(page.locator("#ph-heat .pat-ex a").count() > 0 and focused(f"#ph-heat g[data-sq='{sq}']"), "keyboard: Enter on a heatmap square lists its games and keeps the focus")
        walk("Insights, a square picked")
    go(page, "#/opponent/" + q(done["opponent"] or done["black"]), ".op-page .page-head"); walk("Opponent")
    go(page, "#/settings", "#th-reset"); page.wait_for_selector("#backups .row"); walk("Settings")
    check(ev("[...document.querySelectorAll('.board-tile i')].every(i => i.offsetWidth === 20 && i.offsetHeight === 20)"), "keyboard: the board colour buttons still show their four squares")
    press("[data-board-pick='blue']"); page.wait_for_timeout(300)
    check(api("GET", "/api/settings")["board"] == "blue" and page.get_attribute("[data-board-pick='blue']", "aria-pressed") == "true", "keyboard: Enter picks a board in Settings")
    api("POST", "/api/settings", {"board": "green"})
    go(page, "#/setup", "#recheck"); walk("Setup")
    go(page, "#/welcome", "#wl-sync"); walk("Welcome")
    ev("async () => { S.settings = await api('GET', '/api/settings'); }")
    closed = lambda: not page.locator(".modal-bg").count()
    go(page, "#/library", "#lib-rows tr.click")
    press("#lib-add"); walk("Add games dialog")
    press("#imp-cancel")
    check(closed() and focused("#lib-add"), "keyboard: Enter on Cancel closes Add games and returns the focus")
    ev("planPrompt()"); walk("Study plan dialog")
    page.fill("#pl-ask-n", "90"); page.keyboard.press("Enter"); page.wait_for_function("!document.querySelector('.modal-bg')", timeout=5000)
    check(api("GET", "/api/settings")["plan_minutes"] == 90, "keyboard: Enter in the study plan's minutes saves it")
    ev("planPrompt()"); page.keyboard.press("Escape")
    check(closed(), "keyboard: Escape closes the study plan dialog")
    go(page, "#/insights", "#in-week"); press("#in-week"); page.wait_for_selector("#wk-md"); walk("Weekly note dialog")
    press("[data-wk='-1']"); settle(page)
    check(page.get_attribute("[data-wk='-1']", "aria-pressed") == "true", "keyboard: Enter picks another week")
    page.keyboard.press("Escape")
    check(closed() and focused("#in-week"), "keyboard: Escape closes the weekly note and returns the focus")
    ev("() => { OP.tab = 'study'; }")
    go(page, "#/openings", "#st-cards .st-op"); press("#op-learn")
    page.fill("#ln-q", "italian game"); page.wait_for_selector(".learn-item[data-ln]"); settle(page); walk("Learn an opening dialog")
    press(".learn-item"); page.wait_for_selector("#ln-add"); settle(page)
    check(page.get_attribute(".learn-item", "aria-pressed") == "true", "keyboard: Enter picks an opening in the picker")
    press("[data-lc='Black']"); page.wait_for_timeout(100)
    check(page.get_attribute("[data-lc='Black']", "aria-pressed") == "true" and focused("[data-lc='Black']"), "keyboard: Enter picks the colour and keeps the focus")
    walk("Learn an opening dialog, one picked")
    page.keyboard.press("Escape")
    check(closed() and focused("#op-learn"), "keyboard: Escape closes the picker and returns the focus")
    held = []
    page.route("**/api/backups", lambda r: held.append(r) if r.request.method == "POST" else r.continue_())
    go(page, "#/settings", "#th-reset"); page.wait_for_selector("#bk-now")
    press("#bk-now"); page.wait_for_selector("#bk-now[aria-busy='true']", timeout=3000)
    check(ev("getComputedStyle(document.querySelector('#bk-now'), '::before').width") == "12px", "keyboard: a button still working shows a spinner")
    for r in held:
        r.fulfill(status=200, content_type="application/json", body="{}")
    page.unroute("**/api/backups")
    page.wait_for_selector("#bk-now:not([aria-busy])", timeout=5000)


SIZES_JS = """() => {
  const root = getComputedStyle(document.documentElement), tok = names => names.map(n => root.getPropertyValue(n).trim());
  const fs = tok(['--fs-xs', '--fs-sm', '--fs-md', '--fs-lg', '--fs-xl', '--fs-2xl', '--fs-3xl', '--fs-hero']);
  const fw = tok(['--fw-regular', '--fw-strong', '--fw-bold']), dur = tok(['--dur']);
  const r = tok(['--r-xs', '--r-sm', '--r-md', '--r-lg']).concat('0px', '999px', '50%');
  const gap = tok(['--gap-1', '--gap-2', '--gap-3', '--gap-4', '--gap-5', '--gap-board']).concat('normal', '0px');
  const bad = [];
  for (const e of [document.body, ...document.body.querySelectorAll('*')]) {
    // the board, the charts and the move labels keep their own sizes; a tick box shows no text
    if (e.closest('svg, .badge-sev, .badge-missed, .evalbar') || e.type === 'checkbox' || !e.getClientRects().length) continue;
    const s = getComputedStyle(e), say = (what, v) => bad.push(`${what} ${v} on ${e.tagName.toLowerCase()}.${e.getAttribute('class') || ''}`);
    if (!fs.includes(s.fontSize)) say('font size', s.fontSize);
    if (!fw.includes(s.fontWeight)) say('weight', s.fontWeight);
    for (const c of ['TopLeft', 'TopRight', 'BottomLeft', 'BottomRight']) { const v = s[`border${c}Radius`]; if (!r.includes(v)) { say('radius', v); break; } }
    if (/flex|grid/.test(s.display)) for (const v of [s.rowGap, s.columnGap]) if (!gap.includes(v)) { say('gap', v); break; }
  }
  const walk = rules => { for (const x of rules) {
    if (x.cssRules) walk(x.cssRules);
    const t = x.style?.getPropertyValue('transition');
    if (t && t !== 'none') for (const v of t.replace(/var\(--dur\)/g, '').match(/(?<![\w.-])[\d.]+m?s\b/g) || []) bad.push(`transition ${v} in ${x.selectorText}`);
  } };
  for (const sh of document.styleSheets) walk(sh.cssRules);
  return [...new Set(bad)];
}"""


def library_subtract(page):
    quiet_screens(page)
    ev = page.evaluate
    for w, h in ((1320, 900), (900, 620)):
        page.set_viewport_size({"width": w, "height": h})
        go(page, "#/library", "#lib-rows tr.click"); ev("() => { LIB.more = false; LIB.period = 'all'; LIB.tag = ''; LIB.oppMin = LIB.oppMax = ''; SEL.clear(); renderLibrary(); }"); settle(page)
        at = f"library {w}x{h}"
        # WebKit draws a tick box a few pixels wider than Chromium: its cell must never show the cut-off "…"
        check(ev("() => [...document.querySelectorAll('#lib-rows td:first-child, #lib-table th.c-sel, table.list.fit thead th:first-child')].every(c => getComputedStyle(c).textOverflow === 'clip')"),
              f"{at}: the tick-box cells never show a cut-off mark")
        hidden = ["#lib-period", "#opp-min", "#opp-max", "#sel-del", "#sel-pgn", "#sel-go"]
        check(not [s for s in hidden if page.is_visible(s)], f"{at}: date, rating and the ticked-game actions start out of sight")
        check(page.inner_text("#lib-morebtn") == "More filters" and page.get_attribute("#lib-morebtn", "aria-expanded") == "false", f"{at}: 'More filters', shut, with no count")
        top = lambda: ev("document.querySelector('#lib-rows tr').getBoundingClientRect().top")
        print(f"     {at}: first row starts {top():.0f} px down")
        page.click("#lib-morebtn")
        check(page.is_visible("#lib-period") and page.is_visible("#opp-min") and page.get_attribute("#lib-morebtn", "aria-expanded") == "true", f"{at}: it opens")
        page.select_option("#lib-period", "365"); page.fill("#opp-min", "100"); page.press("#opp-min", "Tab")
        page.fill("#opp-max", "3000"); page.press("#opp-max", "Tab")
        check(page.inner_text("#lib-morebtn") == "More filters · 2 on", f"{at}: date and rating (both ends) count as two ({page.inner_text('#lib-morebtn')!r})")
        page.click("#lib-morebtn")
        check(not page.is_visible("#lib-period") and page.inner_text("#lib-morebtn") == "More filters · 2 on", f"{at}: shut, the count stays")
        go(page, "#/insights", "#in-week"); go(page, "#/library", "#lib-morebtn")
        check(page.inner_text("#lib-morebtn") == "More filters · 2 on" and not page.is_visible("#opp-min"), f"{at}: and is there when you come back")
        page.click("#lib-morebtn"); page.select_option("#lib-period", "all"); page.fill("#opp-min", ""); page.press("#opp-min", "Tab")
        page.fill("#opp-max", ""); page.press("#opp-max", "Tab"); page.click("#lib-morebtn")
        check(page.inner_text("#lib-morebtn") == "More filters", f"{at}: no count once they are off")
        ev("""() => { const one = S.games[0]; S.games = Array.from({ length: 60 }, (_, i) => ({ ...one, id: 'm' + i, job: null })); renderLibrary(); }""")
        for scroll in (0, 500):
            ev("y => { document.querySelector('#main').scrollTop = y; }", scroll)
            box = page.locator("#lib-rows input.sel").nth(12)
            box.scroll_into_view_if_needed()
            y0 = box.bounding_box()["y"]
            box.check()
            y1 = box.bounding_box()["y"]
            bar = page.locator("#sel-bar").bounding_box()
            check(bar and 0 <= h - (bar["y"] + bar["height"]) <= 20 and abs(y1 - y0) < 1, f"{at}, scrolled {scroll}: a tick shows the actions at the foot of the window and the row stays put ({y0:.0f} to {y1:.0f}, bar {bar})")
            box.uncheck()
            check(not page.is_visible("#sel-go") and abs(box.bounding_box()["y"] - y0) < 1, f"{at}, scrolled {scroll}: unticking hides them, the row stays put")
        ev("async () => { await loadGames(); renderLibrary(); }")
    page.set_viewport_size({"width": 1320, "height": 900})


def sizes_snapped(page):
    quiet_screens(page)
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    api("POST", "/api/settings", {"plan_minutes": 120})
    page.evaluate("async () => { S.settings = await api('GET', '/api/settings'); }")
    done = urllib.parse.quote(next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"]), safe="")

    def look(label):
        settle(page)
        bad = page.evaluate(SIZES_JS)
        check(not bad, f"sizes: {label} uses the scale" + (f"; {len(bad)} off it: {bad[:8]}" if bad else ""))

    for name, hash, ready in [("Library", "#/library", "#lib-rows tr.click"), ("Review picker", "#/review", "#rp-rows tr"),
                              ("Review", f"#/review/{done}", ".mlist"), ("Puzzles", "#/puzzles", "#board"), ("Board", "#/board", "#board"),
                              ("Openings", "#/openings", "#main .page"), ("Insights", "#/insights", "#in-body .card"),
                              ("Settings", "#/settings", "#bk-now"), ("Play", "#/play", "#main .page"), ("Setup", "#/setup", ".setup-step")]:
        go(page, hash, ready)
        look(name)
    go(page, f"#/review/{done}", ".mlist")
    for tab in page.evaluate("[...document.querySelectorAll('.rv-right .tabs [data-tab]')].map(e => e.dataset.tab)"):
        page.click(f".rv-right .tabs [data-tab='{tab}']")
        look(f"Review, {tab} tab")
    ev = page.evaluate
    ev("() => { OP.tab = 'study'; }")
    go(page, "#/openings", "#op-learn"); page.click("#op-learn"); page.wait_for_selector(".learn-item[data-ln]")
    look("Learn an opening dialog")
    page.keyboard.press("Escape")


BREAKS_JS = """() => {
  const out = [], main = document.querySelector('#main');
  const clips = v => v === 'hidden' || v === 'clip', scrolls = v => v === 'auto' || v === 'scroll';
  const say = (rule, el, text) => out.push(`${rule} ${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}${[...el.classList].map(c => '.' + c).join('')}: ${(text || '').replace(/\\s+/g, ' ').trim().slice(0, 40)}`);
  // inside something (other than the page itself) that scrolls or cuts sideways
  const boxed = el => { for (let p = el.parentElement; p && p !== main && p !== document.body; p = p.parentElement) { const o = getComputedStyle(p).overflowX; if (scrolls(o) || clips(o)) return true; } return false; };
  const spill = el => { const edge = el.getBoundingClientRect().right; let far = edge;
    for (const n of el.childNodes) {
      if (n.nodeType === 3 && n.textContent.trim()) { const r = document.createRange(); r.selectNodeContents(n); for (const b of r.getClientRects()) far = Math.max(far, b.right); }
      else if (n.nodeType === 1 && !['absolute', 'fixed'].includes(getComputedStyle(n).position)) far = Math.max(far, n.getBoundingClientRect().right);
    }
    return Math.round(far - edge); };
  if (main.scrollWidth > main.clientWidth + 1) say('off-window', main, `the page is ${main.scrollWidth - main.clientWidth} px wider than the window`);
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest('svg, option, script, style')) continue;
    const cs = getComputedStyle(el), box = el.getBoundingClientRect();
    if (cs.visibility === 'hidden' || !box.width || !box.height) continue;
    const text = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' ').trim();
    const over = el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1 && !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName);
    if (over && el !== main) {
      if (cs.overflowX === 'visible' && spill(el) > 1) say('spills', el, `${spill(el)} px: ${el.textContent}`);
      else if (clips(cs.overflowX) && el.textContent.trim() && !el.closest('[title], [aria-label]')) say('no-full-text', el, el.textContent);
    }
    if (over && el.matches('.num, td.num *, .v, .pl-time, .clock')) say('cut-number', el, el.textContent);
    if (text && clips(cs.overflowY) && el.scrollHeight > el.clientHeight + 2 && !el.closest('[title], [aria-label]')) say('no-full-text', el, text);
    if (text && (box.right > innerWidth + 1 || box.left < -1) && !boxed(el)) say('off-window', el, text);
  }
  return out;
}"""

LONG_NAME, WIDE_NAME = "Krzysztofowicz_Brzęczyszczykiewicz_1987", "Ὀδυσσεύς Παπαδοπούλου-Ωραιοζήλη 国际象棋大师 ♞"
LONG_OPENING = "Sicilian Defense: Najdorf Variation, English Attack, Anti-English with an Extraordinarily Long Sideline Name"


def stress_pgn(white, black, moves, result="*", **tags):
    head = {"Event": "Stress", "Date": "2026.11.01", "White": white, "Black": black, "Result": result, **tags}
    return "".join(f'[{k} "{v}"]\n' for k, v in head.items()) + f"\n{moves} {result}\n\n\n"


def stress_data(page):
    shuffle = " ".join(f"{i}. {'Nf3 Nf6' if i % 2 else 'Ng1 Ng8'}" for i in range(1, 301))
    book = "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6"
    blunders = "1. e4 e5 2. Qh5 Nc6 3. Bc4 g6 4. Qf3 Nf6 5. g4 Nd4 6. Qd1 Nxg4 7. f3 Nf6 8. c3 Ne6"
    games = [stress_pgn("TestPlayer", LONG_NAME, blunders, "0-1", WhiteElo="2999", BlackElo="3000", TimeControl="10800+180", Opening=LONG_OPENING, ECO="B90"),
             stress_pgn("TestPlayer", LONG_NAME, book, "1/2-1/2", WhiteElo="1200", BlackElo="1210", TimeControl="600+0", Date="2026.11.02"),
             stress_pgn(WIDE_NAME, "TestPlayer", shuffle, "1/2-1/2", Date="2026.11.03"),
             stress_pgn("TestPlayer", WIDE_NAME, "1. d4 d5", Date="2026.11.04", Opening=LONG_OPENING)]
    games.append(stress_pgn(LONG_NAME, "TestPlayer", "1. c4 c5", Date="2026.11.06"))
    got = api("POST", "/api/import", {"text": "".join(games)})
    ids = got["added"]
    check(len(ids) == 5, f"stress: five awkward games imported ({got})")
    api("POST", "/api/settings", {"depth": 8, "threads": 1})
    api("POST", "/api/analyse-many", {"ids": ids[:3]})
    t0 = time.time()
    while time.time() - t0 < 600:
        jobs = [j for j in api("GET", "/api/jobs")["jobs"] if j["id"] in ids]
        if all(j["state"] in ("done", "error") for j in jobs):
            break
        time.sleep(1)
    q = lambda s: urllib.parse.quote(s, safe="")
    tags = [f"{i:02d} a tag of thirty-two characters" for i in range(12)]
    api("POST", f"/api/games/{q(ids[0])}/tags", {"tags": tags})
    api("POST", f"/api/games/{q(ids[2])}/tags", {"tags": ["time trouble", "w" * 32, "endgame"]})
    api("POST", f"/api/games/{q(ids[0])}/notes", {"ply": 0, "text": ("A long note. " + "x" * 200 + " ") * 18})
    page.evaluate("async () => { await loadGames(); }")
    return ids


def stress(page):
    quiet_screens(page)
    api("POST", "/api/settings", {"plan_minutes": 120})
    ids = stress_data(page)
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    q = lambda s: urllib.parse.quote(s, safe="")
    shots = os.environ.get("UI_STRESS_SHOTS")

    def look(state, label, size):
        settle(page)
        bad = page.evaluate(BREAKS_JS)
        check(not bad, f"stress ({state}) {label} at {size}: nothing spills or is cut" + (f"; {len(bad)}: {bad[:6]}" if bad else ""))
        if shots:
            os.makedirs(shots, exist_ok=True)
            page.screenshot(path=os.path.join(shots, f"{state}-{size}-{label.replace(' ', '-').replace(',', '')}.png"))

    def screens(state, size, games):
        for label, hash, ready in [("Library", "#/library", "#lib-rows tr.click" if games else ".empty"), ("Review picker", "#/review", "#main .page"),
                                   ("Puzzles", "#/puzzles", "#main .page"), ("Convert", "#/puzzles/convert", "#main .page"), ("Board", "#/board", "#board"),
                                   ("Insights", "#/insights", "#main .page"), ("Settings", "#/settings", "#bk-now"), ("Play", "#/play", "#main .page"),
                                   ("Setup", "#/setup", ".setup-step"), ("Welcome", "#/welcome", ".wl-step")]:
            go(page, hash, ready)
            look(state, label, size)
        for tab in ("study", "games"):
            page.evaluate(f"() => {{ OP.tab = '{tab}'; OP.sess = null; OP.lv = null; OP.path = []; }}")
            go(page, "#/openings", "#main .page")
            look(state, f"Openings {tab}", size)

    def review(state, size, gid, label, analysed=True):
        go(page, f"#/review/{q(gid)}", ".mlist" if analysed else "#rv-job")
        page.wait_for_function("S.review && S.review.id === " + json.dumps(gid))
        if not analysed:
            return look(state, label, size)
        page.wait_for_function("R.notesId === S.review.id")
        for tab in ("move", "summary", "table", "notes", "export"):
            page.click(f".rv-right .tabs [data-tab='{tab}']")
            look(state, f"{label} {tab}", size)
        page.click(".rv-right .tabs [data-tab='move']")

    for w, h in ((1320, 900), (900, 620)):
        page.set_viewport_size({"width": w, "height": h})
        size = f"{w}x{h}"
        screens("worst", size, True)
        page.evaluate("() => { OP.tab = 'study'; }")
        review("worst", size, ids[0], "Review long names")
        review("worst", size, ids[2], "Review 600 plies")
        go(page, f"#/review/{q(ids[2])}", ".mlist"); page.keyboard.press("End"); look("worst", "Review 600 plies, last move", size)
        review("worst", size, ids[3], "Review not analysed", False)
        go(page, f"#/review/{q(ids[0])}", ".mlist"); page.keyboard.press("End"); page.evaluate("openBoardFromReview(); location.hash = '#/board'")
        page.wait_for_selector("#board"); look("worst", "Board from a long game", size)
        go(page, "#/opponent/" + q(LONG_NAME), "#main h1"); look("worst", "Opponent page", size)
        mine = [x["id"] for x in api("GET", "/api/puzzles")["queue"] if x.get("game_id") == ids[0]]
        page.evaluate("ids => { S.pzSet = { ids, title: 'a pattern with a long name' }; }", mine)
        go(page, "#/puzzles", ".pz-src" if mine else "#main .page"); look("worst", f"Puzzle from a long game ({'found' if mine else 'none'})", size)
        go(page, "#/library", "#lib-rows tr.click")
        row = page.locator(f'#lib-rows tr.click[data-id="{ids[0]}"]')
        shown = row.locator(".tag:visible").all_inner_texts()
        check(len(shown) == 3 and shown[-1] == "+10", f"stress {size}: a game with 12 tags shows two and '+10' ({shown})")
        cut = page.evaluate("[...document.querySelectorAll('#lib-rows td.num, #lib-rows .c-side, #lib-rows td:nth-child(2)')].filter(e => e.offsetParent && e.scrollWidth > e.clientWidth).map(e => e.textContent)")
        check(not cut, f"stress {size}: no number or date in the Library is shortened ({cut[:3]})")
        name = row.evaluate("r => (r.querySelector('.who-name') || { offsetWidth: 0 }).offsetWidth")
        rating = row.evaluate("r => !!(r.querySelector('.who-elo') || {}).offsetWidth")
        check(name >= 90 and rating == (w > 900), f"stress {size}: the name keeps room ({name} px) and the rating {'shows' if w > 900 else 'hides'} ({rating})")
        go(page, f"#/review/{q(ids[0])}", "#evalbar b")
        bar = page.evaluate("""() => [0, 0.4, -0.4, 9.9, -9.9, 99].map(v => { paintEvalBar(v, false); const b = document.querySelector('#evalbar b'), r = b.getBoundingClientRect(), o = b.parentElement.getBoundingClientRect();
            return b.scrollWidth <= b.clientWidth && r.left >= o.left && r.right <= o.right && Math.abs((r.top + r.bottom) - (o.top + o.bottom)) < 3 ? '' : b.textContent; }).filter(Boolean)""")
        check(not bar, f"stress {size}: every eval fits the eval bar, centred ({bar})")
    go(page, "#/library", "#lib-rows tr.click")
    page.evaluate("""() => { const [g, h] = S.games.filter(x => x.analysed);
        Object.assign(g, { accuracy: 100, opp_accuracy: 100, brilliant: 12, great: 12, blunders: 12, mistakes: 12, inaccuracies: 12 });
        Object.assign(h, { analysed: false, player_color: null }); renderRows(); }""")
    for w, h in ((1320, 900), (900, 620)):
        page.set_viewport_size({"width": w, "height": h}); settle(page)
        cut = page.evaluate("""[...document.querySelectorAll('#lib-rows td')].filter(e => e.offsetParent && !e.querySelector('.who, input') && !e.classList.contains('c-op')
            && e.scrollWidth > e.clientWidth).map(e => e.cellIndex + ':' + e.textContent.trim() + ' ' + e.scrollWidth + '>' + e.clientWidth)""")
        check(not cut and "100.0" in page.inner_text("#lib-rows"), f"stress {w}x{h}: the widest numbers and buttons show whole ({cut})")
    page.evaluate("async () => { await loadGames(); }")
    api("POST", "/api/games/delete-many", {"ids": [g["id"] for g in api("GET", "/api/games")["games"]]})
    one = stress_pgn("TestPlayer", LONG_NAME, "1. e4 e5 2. Qh5 Ke7 3. Qxe5#", "1-0", Date="2026.11.05")
    for state, games in (("empty", False), ("one", True)):
        if games:
            gid = api("POST", "/api/import", {"text": one, })["added"]
            check(len(gid) == 1, f"stress: one game imported ({gid})")
        page.goto(f"{BASE}/#/library"); page.reload(); page.wait_for_selector("#lib-rows tr.click" if games else ".empty")
        for w, h in ((1320, 900), (900, 620)):
            page.set_viewport_size({"width": w, "height": h})
            screens(state, f"{w}x{h}", games)
    page.set_viewport_size({"width": 1320, "height": 900})


def review_subtract(page):
    q = lambda s: urllib.parse.quote(s, safe="")
    ev = page.evaluate
    quiet_screens(page)
    gid = next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"])
    notes = lambda: api("GET", f"/api/games/{q(gid)}/notes")["notes"]
    api("POST", f"/api/games/{q(gid)}/notes", {"ply": 0, "text": "an old game note"})
    go(page, "#/library", "#lib-rows tr.click")
    go(page, "#/review/" + q(gid), ".rv-game")
    page.wait_for_function("S.review && S.review.id === " + json.dumps(gid) + " && R.notesId === S.review.id")
    page.click(".tabs a[data-tab='move']")
    check(page.locator("#gnote").count() == 0 and page.locator("#rv-meta #tag-in").count() == 1, "p47: above the board there are tags and no note")
    check(str(len(notes())) in page.inner_text(".tabs a[data-tab='notes']"), "p47: the Notes tab counts the old game note")
    page.click(".tabs a[data-tab='notes']")
    check(page.input_value("#gnote") == "an old game note", "p47: an old game note shows in the Notes tab")
    page.fill("#gnote", "changed, then another tab")
    page.click(".tabs a[data-tab='summary']"); settle(page)
    check(notes().get("0") == "changed, then another tab", f"p47: the game note saves when you leave its box ({notes()})")
    page.click(".tabs a[data-tab='notes']"); page.click("#gnote"); page.keyboard.press("End"); page.keyboard.type(" half")
    ev("loadNotes(S.review.id)"); settle(page)
    state = ev("(() => { const t = document.querySelector('#gnote'); return [t.value.endsWith(' half'), document.activeElement === t]; })()")
    check(state == [True, True], f"p47: ... and a redraw under your cursor keeps what you typed ({state})")
    ev("document.activeElement.blur()"); settle(page)
    check(notes().get("0", "").endswith(" half"), f"p47: ... which is then saved ({notes()})")
    page.fill("#gnote", ""); ev("document.activeElement.blur()"); settle(page)
    check("0" not in notes(), "p47: an emptied game note is removed")

    check(page.locator("[data-flag]").count() == 0 and "flagged" not in " ".join(page.locator(".navbar button").all_inner_texts()).lower(),
          "p47: no Previous / Next flagged buttons")
    flagged = ev("S.review.review.plies.filter(p => p.flagged).map(p => p.ply)")
    ev("setIdx(0)")
    seen = []
    for _ in flagged:
        page.keyboard.press("ArrowDown"); seen.append(ev("R.idx"))
    check(bool(flagged) and seen == flagged, f"p47: down steps through every flagged move ({seen} / {flagged})")
    back = []
    for _ in flagged[:-1]:
        page.keyboard.press("ArrowUp"); back.append(ev("R.idx"))
    check(back == flagged[-2::-1], f"p47: up steps back through them ({back})")

    for w, h in ((900, 620), (900, 700), (1320, 900)):
        page.set_viewport_size({"width": w, "height": h}); ev("draw()"); settle(page)
        ev("document.querySelector('#main').scrollTop = 0")
        box = ev("""(() => { const r = s => document.querySelector(s).getBoundingClientRect();
            return { head: r('.rv-game').height, top: r('#pl-top').top, nav: r('.navbar .nb').bottom, board: r('#board').width, high: r('#board').height,
                     col: r('.rv-left').width, graph: r('.graphcard').bottom, wide: document.querySelector('#main').scrollWidth - document.querySelector('#main').clientWidth }; })()""")
        check(box["head"] <= 60 and box["wide"] <= 0 and abs(box["board"] - box["high"]) < 1, f"p47: low header, square board, nothing sideways at {w}x{h} ({box})")
        if w <= 1000:
            check(box["nav"] <= h and box["board"] >= 280, f"p47: the whole board and its buttons fit at {w}x{h} ({box})")
            check(box["graph"] <= h, f"p47: ... and the graph beside it is in view at {w}x{h} ({box})")
        else:
            check(abs(box["board"] + 26 - box["col"]) < 2, f"p47: the wide layout's board still fills its half ({box})")
    page.set_viewport_size({"width": 1320, "height": 900})


TIDY_JS = """one => {
  const out = [], seen = el => { const s = getComputedStyle(el), r = el.getBoundingClientRect(); return s.visibility !== 'hidden' && r.width > 0 && r.height > 0; };
  const say = (rule, el) => out.push(`${rule}: ${el.tagName.toLowerCase()}.${[...el.classList].join('.')} "${el.textContent.replace(/\\s+/g, ' ').trim().slice(0, 50)}"`);
  const TITLES = 'h1,h2,h3,h4,th,summary,button,.btn,label,.tabs a,.ll-title,.pz-title,.pw-k,.learn-sec,.co-sec-t,.pl-lab';
  const FILTERS = '[data-k],[data-itc],[data-idays],[data-ok],[data-heat],[data-side],#f-fresh,#lib-morebtn';
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest('svg') || !seen(el)) continue;
    const s = getComputedStyle(el);
    if (s.textTransform !== 'none' && el.textContent.trim()) say('text-transform', el);
    if (el.matches(TITLES)) { const letters = el.textContent.replace(/[^\\p{L}]/gu, ''); if (letters.length > 3 && letters === letters.toUpperCase() && letters !== letters.toLowerCase()) say('capitals', el); }
    if (el.matches('a, button, .chip') && parseFloat(s.borderTopLeftRadius) >= 99 && !el.matches(FILTERS)) say('pill', el);
    if (one && el.matches('.muted, .hint, .check') && !el.closest('.tip, td, .pat, .in-sug') && el.textContent.trim().length > 45) {
      const lines = [];   // the middle of each line of text
      const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let n; (n = walk.nextNode());) { if (!n.data.trim()) continue; const r = document.createRange(); r.selectNodeContents(n);
        for (const b of r.getClientRects()) { const y = (b.top + b.bottom) / 2; if (b.width > 1 && !lines.some(v => Math.abs(v - y) < 8)) lines.push(y); } }
      if (lines.length > 1) say(`${lines.length} lines`, el);
    }
  }
  return [...new Set(out)];
}"""


def small_tidy(page):
    quiet_screens(page)
    ev = page.evaluate
    q = lambda s: urllib.parse.quote(s, safe="")
    api("POST", "/api/settings", {"plan_minutes": 120, "depth": 8, "threads": 1})
    shots = os.environ.get("UI_TIDY_SHOTS")

    def clear_openings():
        for o in api("GET", "/api/repertoire/openings")["openings"]:
            api("POST", "/api/repertoire/forget", {"color": o["color"], "name": o["opening"]})

    def games(pgn):
        ids = [g["id"] for g in api("GET", "/api/games")["games"]]
        if ids:
            api("POST", "/api/games/delete-many", {"ids": ids})
        if not pgn:
            return []
        got = api("POST", "/api/import", {"text": pgn})["added"]
        api("POST", "/api/analyse-many", {"ids": got})
        t0 = time.time()
        while time.time() - t0 < 300 and not all(j["state"] in ("done", "error") for j in api("GET", "/api/jobs")["jobs"] if j["id"] in got):
            time.sleep(1)
        return got

    def look(state, label, one):
        settle(page)
        bad = page.evaluate(TIDY_JS, one)
        check(not bad, f"p49 ({state}) {label}{'' if one else ' at 900x620'}: no capitals, pills only for filters{', one-line explanations' if one else ''}" + (f"; {len(bad)}: {bad[:6]}" if bad else ""))
        if shots:
            os.makedirs(shots, exist_ok=True)
            page.screenshot(path=os.path.join(shots, f"{state}-{page.viewport_size['width']}-{label.replace(' ', '-')}.png"), full_page=True)

    def openings(state, one):
        ev("() => { OP.tab = 'study'; OP.sess = null; OP.lv = null; }")
        go(page, "#/openings", "#st-today .card"); look(state, "Openings study", one)
        lines = sum(o["lines"] for o in api("GET", "/api/study")["openings"])
        seen = [page.is_visible(s) for s in ("#op-learn", "#op-sub", "#st-dev")]
        if lines:
            check(all(seen), f"p49 ({state}) Openings with lines: the Learn button, the line count and the recent games ({seen})")
        else:
            learn = [b for b in page.locator("#main button:visible").all_inner_texts() if "learn" in b.lower()]
            check(not any(seen) and learn == ["Learn an opening"] and page.locator("#main .card.empty:visible").count() == 1,
                  f"p49 ({state}) an empty Openings: one card, one Learn button ({seen}, {learn})")

    def board_top(state, hash):
        go(page, hash, "#main .pz-card"); settle(page)
        board, side = page.locator("#board").bounding_box(), page.locator(".pz-page .rv-right").bounding_box()
        modes = page.locator(".pz-modes").bounding_box()
        check(board["y"] - (modes["y"] + modes["height"]) < 20 and (page.viewport_size["width"] <= 1000 or abs(side["y"] - board["y"]) < 2),
              f"p49 ({state}) {hash} at {page.viewport_size['width']}: the board starts under the tabs ({board['y']:.0f}, tabs end {modes['y'] + modes['height']:.0f}, panel {side['y']:.0f})")

    def screens(state, gid):
        for w, h in ((1320, 900), (900, 620)):
            page.set_viewport_size({"width": w, "height": h})
            one = w == 1320
            pages = [("Library", "#/library", "#lib-rows tr.click" if gid else ".empty"), ("Review picker", "#/review", "#main .page"), ("Board", "#/board", "#board"),
                     ("Insights", "#/insights", "#in-body .card"), ("Settings", "#/settings", "#bk-now"), ("Setup", "#/setup", ".setup-step"), ("Welcome", "#/welcome", ".wl-step")]
            for label, hash, ready in pages:
                go(page, hash, ready)
                if label == "Insights" and gid:
                    page.wait_for_selector("#in-phase .ll-head"); page.wait_for_selector("#in-pat .ll-head")
                look(state, label, one)
            if gid:
                go(page, f"#/review/{q(gid)}", ".mlist"); page.wait_for_function("S.review && R.notesId === S.review.id")
                for tab in ("move", "summary", "table", "notes", "export"):
                    page.click(f".rv-right .tabs [data-tab='{tab}']"); look(state, f"Review {tab}", one)
                page.click(".rv-right .tabs [data-tab='move']")
            openings(state, one)
            ev("() => { OP.tab = 'games'; OP.path = []; }"); go(page, "#/openings", "#op-moves .ll-head"); look(state, "Openings games", one)
            for hash in ("#/puzzles", "#/puzzles/convert"):
                board_top(state, hash); look(state, "Puzzles" if hash == "#/puzzles" else "Convert", one)
            go(page, "#/play", "#pl-go, #pl-side a[href='#/setup']"); look(state, "Play", one)
        page.set_viewport_size({"width": 1320, "height": 900})

    got = games(open(os.path.join(ROOT, "engine", "tests", "sample_games.pgn")).read())
    check(len(got) == 3, f"p49: the sample games are back ({got})")
    clear_openings()
    api("POST", "/api/repertoire/learn", {"color": "White", "moves": ["e2e4", "e7e5"], "level": 1})
    page.goto(f"{BASE}/#/library"); page.reload(); page.wait_for_selector("#lib-rows tr.click")
    screens("full", got[0])
    ev("() => { OP.tab = 'study'; }"); go(page, "#/openings", "#st-cards .st-op"); page.click("#op-learn"); page.wait_for_selector(".learn-sec, .learn-item")
    page.locator(".learn-item").first.click(); page.wait_for_selector("#ln-add"); look("full", "Learn dialog", True)
    page.keyboard.press("Escape")
    go(page, "#/puzzles", "#main .pz-card")
    if ev("!!PZ.item"):
        page.wait_for_function("PZ.item && !PZ.item.busy"); ev("() => { PZ.item.asking = false; PZ.item.hints = 2; pzShow(); }")
        page.wait_for_selector(".pw-k", timeout=20000); look("full", "Puzzle explained", True)
    go(page, "#/board", "#co-go"); page.fill("#co-move", "e4"); page.click("#co-go")
    page.wait_for_selector(".co-sec-t", timeout=60000); look("full", "Coach answer", True)
    go(page, "#/insights", "#in-phase [data-heat='lost']"); page.click("#ph-heat [data-heat='lost']"); look("full", "Insights, pieces lost", True)
    go(page, "#/settings", "#bk-now")
    look_of = "e => { const s = getComputedStyle(e); return [s.fontSize, s.padding, s.borderRadius, s.borderTopWidth, s.borderBottomWidth, s.backgroundColor]; }"
    nav = page.locator(".set-jump a").first.evaluate(look_of)
    go(page, f"#/review/{q(got[0])}", ".mlist")
    tab = page.locator(".rv-right .tabs a:not(.on)").first.evaluate(look_of)
    check(nav == tab, f"p49: Settings' section links look like tabs ({nav} / {tab})")
    go(page, "#/insights", "#in-body .in-focus")
    fills = "() => [getComputedStyle(document.querySelector('.in-focus')).backgroundColor, getComputedStyle(document.querySelector('#in-body .in-grid2 .card')).backgroundColor]"
    draw = "s => { IN.data.focus = { active: null, history: [] }; IN.data.suggestions = s; return inRender(); }"
    ev(draw, []); settle(page)
    a, b = ev(fills)
    check(a == b, f"p49: with no leak to pick, the focus card is plain ({a} / {b})")
    ev(draw, [{"key": "blunders", "title": "Blunder check", "why": "Often.", "how": "blunders a game"}]); settle(page)
    a, b = ev(fills)
    check(a != b, f"p49: with a leak to pick, it stands out ({a} / {b})")
    for there in (False, True):
        pred = lambda u: urllib.parse.urlparse(u).path == "/api/play"
        o = dict(api("GET", "/api/play"), available=there, saved=None)
        page.route(pred, lambda r: fulfil(r, o))
        page.goto(f"{BASE}/#/play"); page.reload(); page.wait_for_selector("#pl-go" if there else "#pl-side a[href='#/setup']")
        check(page.is_visible("#board") == there, f"p49: Play {'shows the board with' if there else 'has no board without'} Maia")
        go(page, "#/library", "#lib-rows tr.click"); go(page, "#/play", "#pl-go" if there else "#pl-side a[href='#/setup']")
        check(page.is_visible("#board") == there, f"p49: ... also when you come back")
        page.unroute(pred)
    for state, pgn in (("empty", ""), ("one", '[White "TestPlayer"]\n[Black "Someone"]\n[Date "2026.11.05"]\n[Result "1-0"]\n\n1. e4 e5 2. Qh5 Ke7 3. Qxe5# 1-0\n')):
        clear_openings()
        got = games(pgn)
        page.goto(f"{BASE}/#/library"); page.reload(); page.wait_for_selector("#lib-rows tr.click" if pgn else ".empty")
        screens(state, got[0] if got else None)


GRAPH_LABELS_JS = """f => {
  const rv = S.review.review, n = rv.plies.length, keep = rv.plies.map(p => p.game_phase);
  const open = Math.max(1, Math.round(n * 0.15)), end = Math.min(n - 1, Math.round(n * f));
  rv.plies.forEach((p, i) => { p.game_phase = i < open ? "Opening" : i < end ? "Middlegame" : "Endgame"; });
  drawGraph();
  const svg = document.querySelector('#graph').getBoundingClientRect();
  const ts = [...document.querySelectorAll('#graph text')].filter(t => /game|Opening/.test(t.textContent)).map(t => [t.textContent, t.getBoundingClientRect()]);
  rv.plies.forEach((p, i) => { p.game_phase = keep[i]; });
  drawGraph();
  const out = [];
  for (const [w, r] of ts) if (r.left < svg.left - 0.5 || r.right > svg.right + 0.5) out.push(w + ' cut off');
  for (let i = 0; i < ts.length; i++) for (let j = i + 1; j < ts.length; j++)
    if (ts[i][1].right > ts[j][1].left && ts[j][1].right > ts[i][1].left) out.push(ts[i][0] + ' over ' + ts[j][0]);
  return { out, has: ts.map(t => t[0]), room: (R.graphGeom.gw * (n - end) / n) >= 12, n, end, open, W: R.graphGeom.W };
}"""


def graph_labels(page):
    done = urllib.parse.quote(next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"]), safe="")
    go(page, f"#/review/{done}", ".mlist")
    for w in (1320, 1100, 900, 800):
        page.set_viewport_size({"width": w, "height": 900}); settle(page)
        for f in (0.5, 0.85, 0.93, 0.97, 0.995):
            r = page.evaluate(GRAPH_LABELS_JS, f)
            check(not r["out"] and ("Endgame" in r["has"]) == r["room"],
                  f"graph: phase labels inside and apart at {w} px, endgame from {f:.0%} ({r['has']}; {r['out']}; n={r['n']} end={r['end']} open={r['open']} W={r['W']})")
    page.set_viewport_size({"width": 1320, "height": 900})


FOCUS = {"races": races, "notes": note_survives, "play": play_clock_errors, "buttons": once_and_says, "leaving": leaving_stops,
         "failures": failures_shown, "pieces": every_board_pieces,
         "silent": silent_buttons, "badge": badge_counts_all,
         "dialogs": dialogs_by_keyboard,
         "review-late": review_late, "library-late": library_late,
         "tabs": review_tabs, "library": library_thousand,
         "oplate": openings_left, "opolder": openings_older, "opcolour": learn_colour, "opscan": tree_scan, "study": study_session,
         "trboard": board_late,
         "trpuzzle": puzzle_late,
         "trconvert": convert_late,
         "train": train_walk,
         "inlate": insights_late,
         "setlate": settings_late,
         "startlate": start_late,
         "reset": settings_reset,
         "screens": screens_walk,
         "cvfail": convert_failed_move, "opsearch": openings_search_failed, "opadd": openings_added_after_close, "livepoll": live_one_loop, "oppick": openings_picker_says, "coachname": coach_name_plain, "coachhint": coach_start_hint,
         "keyboard": keyboard, "sizes": sizes_snapped, "p47": review_subtract, "stress": stress, "libmore": library_subtract, "p49": small_tidy, "graph": graph_labels}
unknown = [n for n in ONLY if n not in FOCUS]
if unknown:
    sys.exit(f"UI_ONLY: unknown {unknown}; known: {', '.join(FOCUS)}")


def focus_setup(page):
    api("POST", "/api/import", {"text": '[White "TestPlayer"]\n[Black "Someone"]\n[Result "*"]\n\n1. d4 d5 2. c4 *'})
    fake = os.path.join(DATA, "fake_lc0")
    with open(fake, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.join(ROOT, "engine", "tests", "fake_lc0.py")}" "$@"\n')
    os.chmod(fake, 0o755)
    os.makedirs(os.path.join(DATA, "maia"), exist_ok=True)
    open(os.path.join(DATA, "maia", "maia-1500.pb.gz"), "w").close()
    api("POST", "/api/settings", {"lc0_path": fake})
    page.goto(f"{BASE}/#/library"); page.reload(); page.wait_for_selector("#lib-rows tr.click")


from playwright.sync_api import sync_playwright  # noqa: E402

try:
    with sync_playwright() as pw:
        br = pw.chromium.launch(args=RASTER)
        page = new_page(br)
        errors = []
        page.on("pageerror", lambda e: errors.append(errline(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        page.goto(f"{BASE}/#uitoken123")
        page.wait_for_selector(".wl-step")
        check(page.locator(".wl-step").count() == 5 and "Welcome" in page.inner_text("#main") and page.locator("#pl-sel").count() == 1, "first run: the welcome with 5 steps, one is the study plan")
        shot(page, "00-welcome", full_page=True)
        page.click("#wl-sync")
        page.wait_for_function("document.querySelector('#wl-msg').textContent.includes('username')", timeout=5000)
        check(True, "welcome: asks for a username before syncing")
        page.click("#wl-skip")
        page.wait_for_selector(".empty")
        shot(page, "01-empty-library")
        check("No games yet" in page.inner_text("#main"), "empty Library on first run")
        check(page.locator(".tip[data-tip='library']").count() == 1, "first visit: the Library explains Sync, Add games and Analyse")
        page.click(".tip[data-tip='library'] [data-tip-off]")
        page.wait_for_function("!document.querySelector('.tip')", timeout=5000); time.sleep(0.3)
        check(api("GET", "/api/settings")["tips_seen"] == ["library"], "dismissing a note remembers it")
        api("POST", "/api/settings", {"tips_seen": ["library", "board", "puzzles", "convert", "openings", "insights", "play"]})
        page.reload(); page.wait_for_selector(".empty"); page.wait_for_timeout(1200)
        check(page.locator(".pl-ask").count() == 0, "plan prompt: not asked on the Library")
        page.goto(f"{BASE}/#/insights")
        page.wait_for_selector(".pl-ask", timeout=5000)
        shot(page, "01b-plan-ask")
        page.click("#pl-later")
        check(page.locator(".pl-ask").count() == 0 and api("GET", "/api/settings")["plan_minutes"] is None, "plan prompt: 'ask me later' changes nothing")
        go(page, "#/library", ".empty"); go(page, "#/insights", "#main .page"); page.wait_for_timeout(800)
        check(page.locator(".pl-ask").count() == 0, "plan prompt: after 'ask me later', not asked again before the next start")
        page.reload(); page.wait_for_selector(".pl-ask", timeout=5000)
        page.click("[data-plv='120']")
        page.wait_for_function("!document.querySelector('.pl-ask')", timeout=5000)
        check(api("GET", "/api/settings")["plan_minutes"] == 120, "plan prompt: 2 hours saved")
        page.reload(); page.wait_for_timeout(1200)
        check(page.locator(".pl-ask").count() == 0, "plan prompt: not asked again once answered")

        page.goto(f"{BASE}/#/setup")
        page.wait_for_selector(".setup-step")
        shot(page, "02-setup", full_page=True)
        check(page.locator(".setup-step").count() >= 4, "Setup lists the steps")
        check("open Terminal" in page.inner_text("#main"), "Setup names this system's shell (engine/system.py)")

        page.goto(f"{BASE}/#/library")
        page.wait_for_selector("#lib-add")
        api("POST", "/api/settings", {"chesscom_user": "TestPlayer", "lichess_user": "testplayer", "depth": 10, "threads": 1})
        page.click("#lib-add")
        page.fill("#imp-text", open(os.path.join(ROOT, "engine", "tests", "sample_games.pgn")).read())
        shot(page, "03-import")
        page.click("#imp-go")
        page.wait_for_selector("#lib-rows tr.click")
        check(page.locator("#lib-rows tr.click").count() == 3, "3 games in the Library after paste")
        page.click("#sel-all")
        check(page.locator("input.sel:checked").count() == 3, "select all ticks every unanalysed game")
        check("Analyse 3 selected" in page.inner_text("#sel-go"), "button counts the selection")
        page.click("#sel-go")
        page.wait_for_selector("#queue:not([hidden])", timeout=10000)
        shot(page, "04-library-analysing")
        t0 = time.time()
        while time.time() - t0 < 300:
            jobs = api("GET", "/api/jobs")["jobs"]
            if jobs and all(j["state"] in ("done", "error") for j in jobs):
                break
            time.sleep(1)
        check(all(j["state"] == "done" for j in jobs), f"all analyses done in {time.time()-t0:.0f}s")
        time.sleep(1.5)
        page.goto(f"{BASE}/#/library")
        page.wait_for_selector("#lib-rows tr.click")
        shot(page, "05-library")
        check(page.locator("#lib-rows td.num b").count() == 3, "accuracy shown for every analysed game")
        if not ONLY:
            page.click(".chip[data-v='loss']")
            n_loss = page.locator("#lib-rows tr.click").count()
            page.click(".chip[data-k='outcome'][data-v='all']")
            check(n_loss <= 3, "outcome filter")
            check(page.locator("#sel-pgn").is_disabled(), "Export PGN waits for ticked games")
            page.locator("#lib-rows tr.click input[type=checkbox]").first.check()
            check(page.locator("#sel-pgn").is_enabled(), "Export PGN on once a game is ticked")
            page.locator("#lib-rows tr.click input[type=checkbox]").first.uncheck()

            page.reload(); page.wait_for_selector("#lib-rows tr.click")
            page.click("#lib-sync")
            page.wait_for_selector("#sync-x", timeout=60000)
            shot(page, "05b-library-sync")
            check("Sync finished" in page.inner_text("#sync-box"), "sync reports back")
            check(page.locator("#lib-rows tr.click").count() == 3, "sync added nothing and analysed nothing")
            page.click(".chip[data-k='side'][data-v='White']")
            nw = page.locator("#lib-rows tr.click").count()
            page.click(".chip[data-k='side'][data-v='all']")
            check(nw == 2, f"colour filter ({nw})")

            op = page.evaluate("S.games.find(g => g.opening)?.opening || ''")
            if op:
                words = op.split(":")[0].split()
                q = "’".join(words[:1]) + " " + " ".join(words[1:2])
                page.fill("#lib-q", (words[-1] + " " + words[0]).replace("'", "’").upper() if len(words) > 1 else op)
                time.sleep(0.4)
                check(page.locator("#lib-rows tr.click").count() >= 1, f"search finds '{op}' with mixed case, curly quotes and word order")
                page.fill("#lib-q", ""); time.sleep(0.3)
            page.locator("#lib-rows tr.click").first.click()
            page.wait_for_selector("svg.board image")
            page.wait_for_selector(".tip[data-tip='review']", timeout=5000)
            page.click(".tip[data-tip='review'] [data-rule='Blunder']")
            check("20+ points" in page.inner_text(".tip-rule"), "first review: clicking a label in the note shows its rule")
            tt = page.inner_text(".tip[data-tip='review']")
            check("win chance" in tt and "Blunder" in tt and "20+" in tt, "first review: the note explains points and the labels with this install's thresholds")
            shot(page, "06a-review-tip")
            page.click(".tip[data-tip='review'] [data-tip-off]")
            page.wait_for_function("!document.querySelector('.tip')", timeout=5000)
            shot(page, "06-review-move")
            check(page.locator("svg.board image").count() >= 2, "board draws pieces")
            before = page.inner_text(".coach-head")
            page.keyboard.press("ArrowRight")
            after = page.inner_text(".coach-head")
            check(before != after, "→ steps to the next move")
            page.keyboard.press("Home")
            check("Start" in page.inner_text(".coach"), "Home goes to the start")
            page.keyboard.press("ArrowDown")
            check(page.locator(".coach .badge-sev").count() >= 1, "↓ jumps to a flagged move, shown with its label badge")
            check(len(page.inner_text(".coach-text")) > 12, "the move has a verdict line")
            page.keyboard.press("b")
            check(page.locator("#exit-line").count() == 1, "b plays the best line")
            shot(page, "07-review-bestline")
            page.keyboard.press("Escape")
            check(page.locator("#exit-line").count() == 0, "Esc returns to the game")
            check(page.locator(".km-card").count() >= 1, "key moments shown")
            check(page.locator(".mlist .badge-sev").count() >= 1, "move list marks labelled moves with glyph badges")
            lw = page.evaluate("document.querySelector('.rv-left').getBoundingClientRect().width")
            rw = page.evaluate("document.querySelector('.rv-right').getBoundingClientRect().width")
            check(abs(lw - rw) < 2, f"board column and tab column are equal halves ({lw:.0f} vs {rw:.0f})")
            gh = page.evaluate("document.querySelector('.rv-left #graph') !== null")
            check(gh, "eval graph sits under the board")

            rid = page.evaluate("location.hash.split('/').pop()")
            gp = api("GET", "/api/games/" + rid)["review"]
            target = next((q for q in gp["plies"] if q.get("mine") and q.get("flagged")), None)
            if target:
                page.locator(f"#mv{target['ply']}").click()
                page.click("#retry-go")
                page.wait_for_function("typeof R !== 'undefined' && R.retry && R.retry.moves.length > 0")
                frm, to = target["best_uci"][:2], target["best_uci"][2:4]
                flipped = page.evaluate("R.flipped")
                box = page.locator("#board").bounding_box()
                def sq_xy(sq):
                    f, r = "abcdefgh".index(sq[0]), int(sq[1]) - 1
                    x, y = (7 - f, r) if flipped else (f, 7 - r)
                    return box["x"] + (x + .5) * box["width"] / 8, box["y"] + (y + .5) * box["height"] / 8
                page.mouse.click(*sq_xy(frm))
                check(page.evaluate("R.board.sel") == frm and page.locator("#board .dots circle").count() >= 1, "retry: clicking a piece selects it and shows where it can go")
                shot(page, "07b-retry-select")
                page.mouse.click(*sq_xy(to))
                page.wait_for_function("R.retry && R.retry.result && !R.retry.result.pending", timeout=60000)
                shot(page, "07c-retry-solved")
                rr = page.evaluate("R.retry.result")
                check(rr.get("solved"), f"retry: the engine's move is graded as solved ({ {k: rr.get(k) for k in ('san', 'label', 'pp', 'best_san')} })")
                page.click("#retry-exit")
            page.keyboard.press("Home")
            flipped = page.evaluate("R.flipped")
            box = page.locator("#board").bounding_box()
            def sqxy(sq, fl=None):
                fl = flipped if fl is None else fl
                f, r = "abcdefgh".index(sq[0]), int(sq[1]) - 1
                x, y = (7 - f, r) if fl else (f, 7 - r)
                return box["x"] + (x + .5) * box["width"] / 8, box["y"] + (y + .5) * box["height"] / 8
            page.wait_for_function("R.board && R.board.moves && R.board.moves.length === 20", timeout=10000)
            page.mouse.move(*sqxy("e2")); page.mouse.down()
            x2, y2 = sqxy("e4")
            page.mouse.move(x2, y2 - 20, steps=6); page.mouse.move(x2, y2, steps=2)
            page.mouse.up()
            page.wait_for_selector(".coach.whatif", timeout=5000)
            check(page.evaluate("R.whatif && R.whatif.steps.length === 1 && R.whatif.steps[0].san === 'e4'"), "what if: dragging e2-e4 on the Review board starts your own line")
            page.wait_for_function("document.querySelectorAll('#wi-live .ll-mv').length >= 3", timeout=20000)
            check(page.locator("#wi-live .ll").count() == 3, "what if: three live engine lines")
            shot(page, "15-whatif", **LIVE_ENGINE)
            page.locator("#wi-live .ll-mv").first.click()
            page.wait_for_function("R.whatif.steps.length === 2", timeout=5000)
            check(True, "what if: clicking an engine move plays it")
            page.keyboard.press("ArrowLeft")
            check(page.evaluate("R.whatif.pos") == 1, "what if: ← steps back through your line")
            page.click("#wi-board")
            page.wait_for_selector("#bv-tree .tm")
            check(page.locator("#bv-tree .tm").count() >= 1 and "e4" in page.inner_text("#bv-tree"), "Open on the Board carries the line over")
            page.wait_for_function("document.querySelectorAll('#bv-live .ll-mv').length >= 3", timeout=20000)
            box = page.locator("#board").bounding_box()
            page.wait_for_function("BV.board && BV.board.moves && BV.board.moves.length > 0", timeout=10000)
            fen0 = page.evaluate("BV.cur.fen")
            mv = page.evaluate("BV.board.moves[0]")
            fl = page.evaluate("BV.flipped")
            page.mouse.click(*sqxy(mv["from"], fl)); page.mouse.click(*sqxy(mv["to"], fl))
            page.wait_for_function(f"BV.cur.fen !== {json.dumps(fen0)}", timeout=5000)
            check(page.evaluate("BV.cur.san") == mv["san"], "Board: click a piece, then a square, to move")
            page.keyboard.press("ArrowLeft"); page.keyboard.press("ArrowLeft")
            mv2 = page.evaluate("BV.board.moves.find(m => !BV.cur.kids.some(k => k.uci === m.uci))")
            page.wait_for_function("BV.board && BV.board.moves", timeout=5000)
            page.mouse.click(*sqxy(mv2["from"], fl)); page.mouse.click(*sqxy(mv2["to"], fl))
            page.wait_for_selector("#bv-tree .tv")
            check(page.locator("#bv-tree .tv").count() >= 1, "Board: a different move makes a side line in brackets")
            page.fill("#bv-name", "ui test line"); page.click("#bv-save")
            page.wait_for_selector(".sv a")
            check("ui test line" in page.inner_text("#bv-saved"), "Board: saved line listed")
            shot(page, "16-board", **LIVE_ENGINE)
            page.fill("#bv-fen", "not a fen"); page.click("#bv-load")
            page.wait_for_function("document.querySelector('#toast').textContent.includes('FEN')", timeout=5000)
            check(True, "Board: a bad FEN is refused")
            page.wait_for_selector("#toast", state="hidden", timeout=8000)
            page.fill("#bv-fen", "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"); page.click("#bv-load")
            page.wait_for_function("document.querySelector('#bv-live .ll-ev') && document.querySelector('#bv-live .ll-ev').textContent === '#1'", timeout=20000)
            check(True, "Board: loading a FEN analyses it (mate in 1 found)")
            page.fill("#co-move", "Rd8+")
            page.click("#co-go")
            page.wait_for_selector(".co-sec li", timeout=40000)
            facts = page.inner_text(".co-secs")
            check("Rd8" in facts and "best move" in facts and page.locator(".co-sec").count() >= 4, f"Coach: sections for a typed move ({facts[:80]}…)")
            page.fill("#co-move", "Kh1")
            page.click("#co-go")
            page.wait_for_function("document.querySelector('.co-secs') && document.querySelector('.co-secs').textContent.includes('Kh1')", timeout=40000)
            secs = page.inner_text(".co-secs").lower()
            check("rd8" in secs and page.locator("#co-best").count() == 1 and "no escape square" in secs and "threatens rd8" in secs,
                  "Coach: the position (back rank), the threat the move keeps, and the best move to play")
            page.locator("[data-quick='plan']").click()
            check(page.locator(".co-sec.hl[data-sec='plan']").count() == 1, "Coach: without a model, a quick question points at the section that answers it")
            shot(page, "16b-coach", **LIVE_ENGINE)
            page.click("#nav a[data-nav='review']")
            page.wait_for_selector(".coach")
            page.wait_for_selector("#tag-in", timeout=10000)
            page.fill("#tag-in", "Revisit"); page.press("#tag-in", "Enter")
            page.wait_for_selector(".tagchip", timeout=5000)
            page.click(".tabs a[data-tab='notes']"); page.fill("#gnote", "Missed the fork on move 12"); page.locator("#gnote").blur()
            page.wait_for_function("document.querySelector('#toast').textContent.includes('Note saved')", timeout=5000)
            gid = page.evaluate("S.review.id")
            nts = api("GET", f"/api/games/{urllib.parse.quote(gid, safe='')}/notes")
            check(nts["tags"] == ["revisit"] and "fork" in nts["notes"].get("0", ""), "Review: a tag and a game note are saved")
            page.click(".tabs a[data-tab='move']"); page.locator(".tabs a[data-tab='move']").blur()
            page.keyboard.press("ArrowRight")
            page.wait_for_selector("#mv-note", timeout=5000)
            page.fill("#mv-note", "why not castle?"); page.locator("#mv-note").blur()
            page.wait_for_function("document.querySelector('#toast').textContent.includes('Note saved')", timeout=5000)
            check(len(api("GET", f"/api/games/{urllib.parse.quote(gid, safe='')}/notes")["notes"]) == 2, "Review: a note on a move")
            shot(page, "06c-notes")
            page.click(".tabs a[data-tab='notes']"); page.wait_for_selector(".notes-row", timeout=5000)
            check("castle" in page.inner_text("#rv-tab") and "fork" in page.input_value("#gnote") and "2" in page.inner_text(".tabs a[data-tab='notes']"),
                  "Review: the Notes tab lists the game note and the move note, with a count")
            shot(page, "06d-notes-tab")
            page.click(".notes-row"); page.wait_for_selector("#mv-note", timeout=5000)
            check(page.evaluate("R.tab") == "move" and "castle" in page.input_value("#mv-note"), "Review: clicking a note goes to its move")
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click")
            check(page.locator("#lib-rows .tag.sm").count() >= 1 and page.locator("#lib-tag").count() == 1, "Library: tags on the row and a tag filter")
            page.click("#lib-morebtn")
            page.select_option("#lib-tag", "revisit")
            page.wait_for_function("document.querySelectorAll('#lib-rows tr.click').length === 1", timeout=5000)
            check(True, "Library: the tag filter keeps the tagged game")
            page.select_option("#lib-tag", "")
            page.fill("#lib-q", "fork on move")
            page.wait_for_function("document.querySelectorAll('#lib-rows tr.click').length === 1", timeout=5000)
            check(True, "Library: search finds a game by its note")
            page.fill("#lib-q", "")
            page.click("#nav a[data-nav='review']")
            page.wait_for_selector(".coach")

            page.goto(f"{BASE}/#/puzzles")
            page.wait_for_selector(".pz-card")
            q = api("GET", "/api/puzzles")
            check(q["total"] >= 1, f"puzzles built from the sample games ({q['total']})")
            if q["queue"]:
                page.wait_for_selector("#pz-one", timeout=10000)
                check(page.evaluate("PZ.item.asking") and not page.evaluate("PZ.board.moves"), "Puzzles: asks 'one move or several?' before you can move")
                page.wait_for_function("PZ.item && !PZ.item.busy", timeout=5000)
                shot(page, "17a-judge")
                page.keyboard.press("1")
                page.wait_for_function("PZ.item && !PZ.item.busy && PZ.board.moves", timeout=10000)
                check(page.locator(".pz-turn").count() == 1 and "to play" in page.inner_text(".pz-turn"), "puzzle says who is to play")
                shot(page, "17-puzzle")
                page.click("#pz-hint")
                check(page.locator("#board .mk rect").count() == 1, "hint 1 marks the piece")
                page.click("#pz-hint")
                check(page.locator("#board .mk rect").count() == 2, "hint 2 marks the square too")
                box = page.locator("#board").bounding_box()
                fl = page.evaluate("PZ.board.flipped")
                for _ in range(4):
                    if page.evaluate("PZ.item.done"):
                        break
                    page.wait_for_function("PZ.item && !PZ.item.busy && PZ.board.moves", timeout=10000)
                    want = page.evaluate("PZ.item.solution[PZ.item.idx]")
                    page.mouse.click(*sqxy(want[:2], fl)); page.mouse.click(*sqxy(want[2:4], fl))
                    if want[4:]:
                        page.locator("#board .pr image[data-k='" + want[4] + "']").click()
                    page.wait_for_function("PZ.item.done || (!PZ.item.busy && PZ.item.idx % 2 === 0)", timeout=15000)
                page.wait_for_selector("#pz-next")
                check(page.locator(".pz-res.ok").count() == 1, "playing the solution solves it (with hints: back soon)")
                page.wait_for_selector(".pz-why .pw-row", timeout=20000)
                page.wait_for_function("PZ.item.view && PZ.board.state.arrows.length >= 1", timeout=10000)
                check(page.locator("#board .ar line").count() >= 1 and "why" in page.inner_text(".pz-why").lower(), "after solving: arrows on the puzzle position and a why line")
                if page.locator("[data-pw]").count() >= 2:
                    page.keyboard.press("ArrowRight"); page.keyboard.press("ArrowRight")
                    check(page.evaluate("PZ.item.view.pos") == 2, "→ steps through the engine line after the puzzle")
                    page.keyboard.press("Home")
                shot(page, "18-puzzle-solved")
                n_before = api("GET", "/api/puzzles")["done_today"]
                check(n_before == 1, "the attempt is recorded for today")
                page.keyboard.press("Enter")
                if api("GET", "/api/puzzles")["queue"]:
                    page.wait_for_selector("#pz-several", timeout=10000)
                    page.click("#pz-several")
                    page.wait_for_function("PZ.item && !PZ.item.done && !PZ.item.busy && PZ.board.moves", timeout=10000)
                    wrong = page.evaluate("PZ.board.moves.find(m => m.uci !== PZ.item.solution[0])")
                    fl = page.evaluate("PZ.board.flipped")
                    if wrong:
                        page.mouse.click(*sqxy(wrong["from"], fl)); page.mouse.click(*sqxy(wrong["to"], fl))
                        if wrong.get("promotion"):
                            page.locator("#board .pr image").first.click()
                        page.wait_for_function("PZ.item.msg && (PZ.item.msg.kind === 'no' || PZ.item.done)", timeout=30000)
                        page.wait_for_function("PZ.item.done ? !!document.querySelector('.pz-why .pw-row') && !!PZ.item.view : !PZ.item.busy && !!document.querySelector('#board .ar line')", timeout=20000)
                        shot(page, "19-puzzle-wrong")
                        check(page.evaluate("PZ.item.done || PZ.item.wrong"), "a weaker move is refused (or accepted when the engine says it works)")
                        if not page.evaluate("PZ.item.done"):
                            check(page.evaluate("PZ.item.locked && PZ.board.moves === null") and page.locator("#pz-retry").count() == 1,
                                  "a miss stays on the board (locked) until Retry")
                            check(page.locator("#board .ar line").count() >= 1, "their answer is drawn as an arrow")
                            page.keyboard.press("r")
                            page.wait_for_function("!PZ.item.locked && PZ.board.moves", timeout=5000)
                            check(True, "R resets the puzzle for another try")
                    if not page.evaluate("PZ.item.done"):
                        page.wait_for_function("!PZ.item.busy", timeout=10000)
                        for _ in range(3):
                            page.click("#pz-hint")
                        page.wait_for_selector("#pz-next", timeout=20000)
                        check(page.locator(".pz-res.no").count() == 1, "showing the answer counts as a miss")
            page.goto(f"{BASE}/#/puzzles"); page.reload()
            page.wait_for_selector(".pz-card")
            page.select_option("#pz-kind", "tactic")
            page.wait_for_selector(".pz-card")
            settle(page)
            check(True, "puzzle filters")
            page.goto(f"{BASE}/#/review/" + rid)
            page.wait_for_selector(".coach")

            page.click(".tabs a[data-tab='summary']")
            page.wait_for_selector(".fo-row")
            shot(page, "08-review-summary", full_page=True)
            check(page.locator(".fo-row").count() >= 9, "summary compares you and your opponent")
            check(len(page.inner_text(".story")) > 20, "summary opens with a sentence on how the game went")
            page.click(".tabs a[data-tab='table']")
            page.wait_for_selector("table.moves")
            shot(page, "09-review-table")
            page.click(".tabs a[data-tab='export']")
            page.wait_for_function("document.querySelector('#ex-md') && document.querySelector('#ex-md').value.includes('```chess')")
            shot(page, "10-review-export")
            check(True, "export text loads")
            page.click(".chip[data-fmt='pgn']")
            page.wait_for_function("document.querySelector('#ex-md') && document.querySelector('#ex-md').value.includes('[%eval')")
            shot(page, "10b-review-export-pgn")
            check("[Annotator" in page.input_value("#ex-md"), "export: annotated PGN with evals")
            page.click("#graph", position={"x": 300, "y": 50})
            check(True, "eval graph click")

            page.goto(f"{BASE}/#/review")
            page.wait_for_selector("#rp-rows tr.click")
            check(page.locator("#rp-rows tr.click").count() == 3, "Review with no game open lists analysed games to choose from")
            shot(page, "06b-review-picker")

            page.goto(f"{BASE}/#/insights")
            page.wait_for_selector(".in-skill")
            page.click("[data-idays='365']")
            page.wait_for_function("IN.days === 365 && document.querySelectorAll('.in-skill').length === 6")
            shot(page, "11-insights", full_page=True)
            check(page.locator(".in-skill").count() == 6, "Insights: six skill scores")
            check("this period vs the one before" in page.inner_text("#main").lower(), "Insights: period comparison")
            check(page.locator(".in-focus").count() == 1, "Insights: focus box (pick or active)")
            page.wait_for_selector("#in-phase table.moves", timeout=60000)
            check(page.locator("#in-phase tbody tr").count() == 3 and page.locator(".ph-heat g[data-sq]").count() == 64, "Insights: by phase, three rows and a 64-square heatmap")
            check("Darker" not in page.inner_text("#main") and "The number on a square is how many" in page.inner_text("#main"), "heatmap: the caption names the number, not a colour")
            hot = page.locator(".ph-heat g[data-sq]:has(text)")
            if hot.count():
                hot.first.click()
                page.wait_for_selector("#ph-heat [data-hex]")
                check(page.locator("#ph-heat [data-hex]").count() >= 1, "heatmap: a square lists its games")
            page.click("[data-heat='lost']")
            check("took on the move right after" in page.inner_text("#ph-heat"), "heatmap: switches to where you lose pieces")
            page.click("[data-heat='land']")
            shot(page, "11d-phases", el=page.locator("#in-phase"))
            page.wait_for_function("document.querySelector('#in-pat') && !document.querySelector('#in-pat').textContent.includes('Looking')", timeout=60000)
            check("mistakes you repeat" in page.inner_text("#in-pat").lower(), "Insights: the recurring-mistakes card")
            page.click("#in-week")
            page.wait_for_function("document.querySelector('#wk-md') && document.querySelector('#wk-md').value.startsWith('# Chess week')", timeout=10000)
            check(True, "Insights: the weekly note, ready to copy")
            shot(page, "11c-weekly")
            page.keyboard.press("Escape")
            pz = api("GET", "/api/puzzles")
            if pz["queue"]:
                page.evaluate("ids => { S.pzSet = { ids, title: 'You walk into forks' }; location.hash = '#/puzzles'; }", [pz["queue"][0]["id"]])
                page.wait_for_selector(".pz-filters .tag.rep", timeout=10000)
                check(page.evaluate("PZ.q.queue.length") == 1, "Puzzles: a practice set has exactly its puzzles")
                page.click("#pz-allset")
                page.wait_for_function("!PZ.set", timeout=5000)
            page.goto(f"{BASE}/#/insights")
            page.wait_for_selector(".in-skill")
            page.click(".in-more summary")
            check(page.locator(".in-more rect[data-id]").count() == 3, "Insights detail: one bar per analysed game")
            check("wins count 1 and draws ½" in page.inner_text("#main"), "Insights: Tilt says what the score is")
            check("By initiative" in page.inner_text(".in-more") and "Attack\n" not in page.inner_text(".in-more"), "Insights: attack/defence is shown as initiative, not a second 'phase'")
            page.click(".chip[data-itc='rapid']")
            page.wait_for_function("IN.tc === 'rapid' && IN.data && IN.data.tc === 'rapid'")
            shot(page, "11b-insights-rapid", full_page=True)
            check(True, "time-control chip narrows insights to rapid games")
            page.evaluate("api('POST', '/api/focus', {key: 'sessions'})")
            page.reload(); page.wait_for_selector(".in-focus-title")
            check("session" in page.inner_text(".in-focus-title").lower(), "Insights: an active focus shows before and now")
            page.click("#fo-clear"); page.wait_for_selector(".in-focus .ll-title")

            rapid = next(g for g in api("GET", "/api/games")["games"] if g["tc_category"] == "rapid")
            page.goto(f"{BASE}/#/review/{urllib.parse.quote(rapid['id'])}")
            page.wait_for_selector("svg.board image")
            page.click(".tabs a[data-tab='summary']")
            page.wait_for_selector("svg.tpm")
            shot(page, "08b-review-clock", full_page=True)
            shot(page, "08c-clock-card", el=page.locator(".card.clock"))
            txt = page.inner_text("#rv-tab")
            check("Clock" in txt and "10 minutes each" in txt and "snap move: under 5 s" in txt, "clock card judged on 10+0: 15 s a move, snap under 5 s")
            n_plies = len(api("GET", "/api/games/" + urllib.parse.quote(rapid["id"]))["review"]["plies"])
            check(page.locator("svg.tpm rect[data-ply]").count() >= n_plies - 1, f"time-per-move bars for both sides ({n_plies} moves)")

            page.goto(f"{BASE}/#/settings")
            page.wait_for_selector(".theme-tile")
            check(page.locator(".theme-tile").count() == 24, "20 dark and 4 light themes offered")
            check(page.locator(".piece-tile").count() == 4, "4 piece sets offered")
            page.click(".piece-tile[data-piece-pick='merida']")
            time.sleep(0.4)
            check(api("GET", "/api/settings")["pieces"] == "merida", "piece set saved")
            page.click(".theme-tile[data-pick='gruvbox']")
            time.sleep(0.4)
            check(page.evaluate("document.documentElement.dataset.theme") == "gruvbox", "theme applies at once")
            check(api("GET", "/api/settings")["theme"] == "gruvbox", "theme saved")
            page.fill("input[data-k='puzzles_per_day']", "12")
            page.dispatch_event("input[data-k='puzzles_per_day']", "change")
            time.sleep(0.4)
            check(api("GET", "/api/settings")["puzzles_per_day"] == 12, "puzzles per day saved")
            shot(page, "12-settings", full_page=True)
            check(page.inner_text("#bk-show") == "Show in Finder", "backups: Show in names this system's file manager")
            over = page.evaluate("""(() => { const c = document.querySelector('#set-look').getBoundingClientRect();
                return [...document.querySelectorAll('.theme-tile, .piece-tile, .board-tile')].filter(t => t.getBoundingClientRect().right > c.right + 1).length; })()""")
            check(over == 0, f"Settings: theme, piece and board tiles stay inside their card ({over} overflow)")
            sw = page.evaluate("document.querySelector('.theme-tile .sw i').getBoundingClientRect().width")
            check(sw > 8, f"Settings: theme tiles show their colour swatches ({sw:.0f}px)")
            check(page.locator(".set-jump a").count() == 10 and page.locator("#set-plan").count() == 1 and page.locator("#set-openings").count() == 1 and page.locator("#set-coach").count() == 1, "Settings: one column with section links, Openings and Coach sections")
            page.wait_for_function("document.querySelector('#coach-models') && !document.querySelector('#coach-models').textContent.startsWith('Looking')", timeout=8000)
            check("Ollama" in page.inner_text("#coach-models"), "Settings: says whether Ollama is running")
            page.wait_for_selector("#bk-now", timeout=5000)
            page.click("#bk-now")
            page.wait_for_selector("[data-restore]", timeout=20000)
            check(len(api("GET", "/api/backups")["backups"]) >= 1, "Settings: Back up now makes a backup")
            page.locator("[data-restore]").first.click(); page.locator("[data-restore]").first.click()
            page.wait_for_selector("#bk-cancel", timeout=10000)
            check(api("GET", "/api/backups")["pending"], "Settings: a restore is staged for the next start")
            page.click("#bk-cancel")
            page.wait_for_function("!document.querySelector('#bk-cancel')", timeout=5000)
            check(not api("GET", "/api/backups")["pending"], "Settings: a staged restore can be cancelled")
            page.select_option("#sy-win", "6m")
            page.wait_for_function("document.querySelector('#sy-out') && !document.querySelector('#sy-out').textContent.startsWith('…')", timeout=5000)
            page.locator("[data-tc=bullet]").uncheck()
            page.wait_for_timeout(400)
            ss = api("GET", "/api/settings")
            check(ss["sync_window"] == "6m" and "bullet" not in ss["sync_tcs"] and len(ss["sync_tcs"]) == 4, "Settings: sync period and time controls saved")
            check(api("GET", "/api/sync/outside")["active"], "Settings: sync filter active")
            api("POST", "/api/settings", {"sync_window": "all", "sync_tcs": []})
            page.wait_for_function("document.querySelector('#storage') && !document.querySelector('#storage').textContent.startsWith('…')", timeout=5000)
            check("MB" in page.inner_text("#storage"), "Settings: storage size shown")
            for th in ("tokyo", "latte", "github"):
                api("POST", "/api/settings", {"theme": th})
                g = api("GET", "/api/games")["games"][0]
                page.goto(f"{BASE}/#/review/{urllib.parse.quote(g['id'])}")
                page.reload()
                page.wait_for_selector("svg.board image")
                shot(page, f"13-review-{th}")
            api("POST", "/api/settings", {"theme": "mocha", "pieces": "cburnett"})
            page.reload(); page.wait_for_selector("svg.board image")
            w0 = page.evaluate("document.querySelector('.rv-left').getBoundingClientRect().width")
            page.click("#nav-toggle")
            time.sleep(0.6)
            w1 = page.evaluate("document.querySelector('.rv-left').getBoundingClientRect().width")
            check(page.evaluate("document.querySelector('#app').classList.contains('collapsed')") and w1 > w0, f"collapsing the sidebar gives the board more room ({w0:.0f} -> {w1:.0f})")
            shot(page, "13b-review-collapsed")
            check(api("GET", "/api/settings")["sidebar_collapsed"] is True, "collapsed sidebar remembered")
            page.click("#nav-toggle"); time.sleep(0.3)
            page.goto(f"{BASE}/#/openings")
            page.wait_for_selector(".op-tabs")
            check(page.locator(".op-tabs a.on").inner_text().strip() == "Study", "Openings: opens on Study")
            shot(page, "20a-study-empty")
            page.click("[data-optab='games']")
            page.wait_for_selector("#op-moves")
            end = time.monotonic() + 30
            while not api("GET", "/api/openings/tree?color=White")["games"] and time.monotonic() < end:
                time.sleep(0.3)
            page.evaluate("opLoad(true)")
            try:
                page.wait_for_function("OP.data && OP.data.games && OP.data.index.state !== 'running' && document.querySelectorAll('.op-row[data-uci]').length >= 1", timeout=30000)
            except Exception:
                shot(page, "20-openings-fail")
                print("DEBUG", errors[-5:], page.evaluate("JSON.stringify({ix: OP.data && OP.data.index, n: OP.data && OP.data.moves.length, color: OP.color})"))
                raise
            check(page.locator(".op-row[data-uci]").count() >= 1, "Your games: your moves from the start position")
            shot(page, "20-openings")
            first = page.evaluate("OP.data.moves[0].uci")
            page.locator(f".op-row[data-uci='{first}'] .op-star").click()
            page.wait_for_function("OP.data.rep && OP.data.rep.uci === " + json.dumps(first), timeout=5000)
            check(True, "Your games: starring a move puts it in your repertoire")
            page.locator(f".op-row[data-uci='{first}'] .op-mv").click()
            page.wait_for_function("OP.data.path.length === 1", timeout=5000)
            check(not page.evaluate("OP.data.my_turn") and "their replies" in page.inner_text("#op-moves").lower(), "Your games: after your move, their replies")
            page.keyboard.press("ArrowLeft")
            page.wait_for_function("OP.data.path.length === 0", timeout=5000)
            page.click("#op-learn")
            page.wait_for_selector(".modal.learn")
            page.fill("#ln-q", "caro kann advance")
            page.wait_for_selector(".learn-item:has-text('Caro-Kann')", timeout=10000)
            page.locator(".learn-item:has-text('Caro-Kann')").first.click()
            page.wait_for_selector("#ln-add")
            page.wait_for_selector("[data-lvl]", timeout=5000)
            check("Caro-Kann" in page.inner_text("#ln-info") and page.evaluate("document.querySelector('[data-lc].on').dataset.lc") == "Black",
                  "Learn: search finds the Caro-Kann Advance and suggests Black")
            check(page.locator("[data-lvl]").count() == 5 and page.locator("[data-lvl='3'].on").count() == 1, "Learn: a 1-5 length scale, 3 recommended")
            page.click("[data-lvl='2']")
            shot(page, "22-learn")
            page.click("#ln-add")
            page.wait_for_selector("#ln-done", timeout=60000)
            check("Added" in page.inner_text("#ln-info") and "line" in page.inner_text("#ln-info"), "Learn: the opening is added, with its lines")
            page.click("#ln-done")
            page.wait_for_selector(".st-op", timeout=10000)
            card = page.locator(".st-op:has-text('Caro-Kann')")
            check(card.count() == 1 and card.locator("[data-len='2'].on").count() == 1, "Study: a card for the Caro-Kann at length 2")
            shot(page, "23-study", full_page=True)
            card.locator("[data-act='lines']").click()
            page.wait_for_selector(".lv-line", timeout=10000)
            check(page.locator(".lv-line").count() >= 1, "Study: the opening's lines listed")
            page.wait_for_function("OP.lv && OP.lv.steps.length > 0 && OP.lv.w === OP.lv.steps.length", timeout=8000)
            page.keyboard.press("Home"); page.keyboard.press("ArrowRight")
            page.wait_for_function("OP.lv && OP.lv.w === 1", timeout=5000)
            shot(page, "23b-lines")
            page.click("#lv-study")
            page.wait_for_selector(".pz-card", timeout=10000)
            check(page.evaluate("OP.sess && OP.sess.cur && OP.sess.cur.phase") == "watch", "Study: a new line starts by showing it")
            shot(page, "21-watch")
            for _ in range(60):
                if page.locator("#ss-recall").count():
                    break
                page.keyboard.press("ArrowRight")
            page.keyboard.press("Enter")
            page.wait_for_function("OP.sess.cur.phase === 'recall'", timeout=5000)
            box = page.locator("#board").bounding_box(); fl = page.evaluate("OP.flipped")
            def oxy(sq):
                f, r = "abcdefgh".index(sq[0]), int(sq[1]) - 1
                x, y = (7 - f, r) if fl else (f, 7 - r)
                return box["x"] + (x + .5) * box["width"] / 8, box["y"] + (y + .5) * box["height"] / 8
            for _ in range(40):
                if page.evaluate("!!OP.sess.cur.res"):
                    break
                page.wait_for_function("OP.sess.cur.res || (OP.board.moves && !OP.sess.cur.busy)", timeout=8000)
                if page.evaluate("!!OP.sess.cur.res"):
                    break
                want = page.evaluate("OP.sess.cur.L.moves[OP.sess.cur.idx]")
                i0 = page.evaluate("OP.sess.cur.idx")
                page.mouse.click(*oxy(want[:2])); page.mouse.click(*oxy(want[2:4]))
                page.wait_for_function(f"OP.sess.cur.idx > {i0} || OP.sess.cur.res", timeout=5000)
            page.wait_for_function("OP.sess.cur.res && OP.sess.cur.res.state", timeout=8000)
            check(page.evaluate("OP.sess.cur.res.state") == "learning" and page.evaluate("OP.sess.cur.res.step") == 1 and not page.evaluate("OP.sess.cur.missed"),
                  "Study: a clean recall moves the line to its first same-day step")
            check("10 minutes" in page.inner_text("#ss-side"), "Study: it says when the line comes back")
            shot(page, "21b-recalled")
            page.keyboard.press("Escape")
            page.wait_for_selector(".st-op", timeout=10000)
            check("learning" in page.inner_text(".st-op:has-text('Caro-Kann')"), "Study: the card counts the line as learning")
            page.goto(f"{BASE}/#/insights"); page.wait_for_selector(".pl-card", timeout=15000)
            check(page.locator(".pl-part").count() == 4 and "this week's plan" in page.inner_text(".pl-card").lower(), "plan: the Insights card shows four parts")
            shot(page, "40-plan")
            check(page.locator("#in-opp").count() == 1 and "opponents you meet again" in page.inner_text("#in-opp").lower(), "Insights: the opponents card")
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click"); page.wait_for_timeout(600)
            check(page.locator("#main .pl-card, #main .pl-part").count() == 0 and "This week" not in page.inner_text("#main"), "plan on: nothing about it on the Library")
            page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#pl-sel")
            check(page.eval_on_selector("#pl-sel", "e => e.value") == "120", "Settings: the plan shows 2 hours")
            page.select_option("#pl-sel", "custom")
            check(page.is_visible("#pl-custom"), "Settings: custom shows a minutes box")
            page.fill("#pl-custom", "200"); page.press("#pl-custom", "Tab"); page.wait_for_timeout(400)
            check(api("GET", "/api/settings")["plan_minutes"] == 200, "Settings: a custom plan is saved")
            page.select_option("#pl-sel", "0"); page.wait_for_timeout(400)
            check(api("GET", "/api/settings")["plan_minutes"] == 0, "Settings: 'No plan' switches it off")
            page.goto(f"{BASE}/#/insights"); page.wait_for_selector("#in-plan", state="attached", timeout=15000); page.wait_for_timeout(800)
            check(page.locator(".pl-card").count() == 0, "plan off: no card on Insights")
            import sqlite3, chess, chess.engine
            con = sqlite3.connect(os.path.join(DATA, "chess.sqlite"))
            api("GET", "/api/convert")
            con.execute("INSERT INTO convert_drills (id, game_id, ply, fen, color, start_cp, opp_elo, outcome, opponent, played_at, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        ("ui:1", api("GET", "/api/games")["games"][0]["id"], 41, "4k3/8/8/8/8/8/8/3QK3 w - - 0 1", "White", 900, 1500, "draw", "Opp", "2026-01-01", time.time() - CLOCK_OFFSET))
            con.commit(); con.close()
            page.goto(f"{BASE}/#/puzzles/convert"); page.wait_for_selector("#cv-go", timeout=10000)
            check(page.locator(".pz-modes a.on").inner_text() == "Convert the win", "Puzzles: the Convert mode tab")
            shot(page, "41-convert-intro")
            page.click("#cv-go"); page.wait_for_selector(".cv-win", timeout=15000)
            eng = chess.engine.SimpleEngine.popen_uci(shutil.which("stockfish"))
            for _ in range(30):
                page.wait_for_function("CV.res || (!CV.busy && CV.board.moves)", timeout=20000)
                if page.evaluate("!!CV.res"):
                    break
                mv = eng.play(chess.Board(page.evaluate("CV.fen")), chess.engine.Limit(depth=10)).move.uci()
                page.evaluate("u => getPos(CV.fen).then(p => cvMove(u, p.moves.find(m => m.uci === u)))", mv)
                page.wait_for_function("!CV.busy", timeout=20000)
            eng.quit()
            page.wait_for_selector(".pz-res", timeout=20000)
            check(page.inner_text(".pz-res") == "Converted" and page.locator("#cv-path .mchip").count() >= 6, "Convert: played out to a win")
            shot(page, "42-convert-done", mask=["#board", "#cv-path"])
            page.goto(f"{BASE}/#/play"); page.wait_for_selector("#pl-side h2, #pl-go", timeout=10000)
            if page.locator("#pl-side h2").count():
                check("Maia isn't installed" in page.inner_text("#pl-side") and page.locator("#pl-side a[href='#/setup']").count() == 1, "Play without Maia: says so and points to Setup")
            fake = os.path.join(DATA, "fake_lc0")
            with open(fake, "w") as f:
                f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.join(ROOT, "engine", "tests", "fake_lc0.py")}" "$@"\n')
            os.chmod(fake, 0o755)
            os.makedirs(os.path.join(DATA, "maia"), exist_ok=True)
            open(os.path.join(DATA, "maia", "maia-1500.pb.gz"), "w").close()
            api("POST", "/api/settings", {"lc0_path": fake})
            page.reload(); page.wait_for_selector("#pl-go", timeout=10000)
            check(page.locator("[data-plk]").count() >= 13, "Play: bullet to classical clocks, plus Custom")
            page.click("[data-plk='custom']"); page.fill("#pl-cm", "7"); page.fill("#pl-cs", "3"); page.click("#pl-cset")
            check("7+3" in page.inner_text("[data-plk='custom']"), "Play: a custom clock (7+3)")
            page.click("[data-plc='White']"); page.click("[data-plk='3+2']")
            shot(page, "50-play-setup")
            page.click("#pl-go"); page.wait_for_selector("#pl-bot .pl-time", timeout=15000)
            check(any(t in page.inner_text("#pl-bot") for t in ("3:00", "2:59", "2:58")) and "3:00" in page.inner_text("#pl-top") and "Maia 1500" in page.inner_text("#pl-top"), "Play: clocks for you (running) and Maia 1500")
            page.wait_for_function("PL.board && PL.board.moves && PL.board.moves.length === 20", timeout=10000)
            box = page.locator("#board").bounding_box()
            page.mouse.click(*sqxy("e2", False)); page.mouse.click(*sqxy("e4", False))
            page.wait_for_function("PL.sans.length >= 2 && !PL.busy", timeout=15000)
            check(page.evaluate("PL.sans[0]") == "e4" and page.locator("#pl-path .mchip").count() >= 2, "Play: your move on the board, Maia answers")
            shot(page, "51-play-game", mask=[".pl-time"])
            page.click("#pl-pause"); page.wait_for_selector(".boardwrap.pl-paused", timeout=5000)
            t1 = page.inner_text("#pl-bot"); time.sleep(1.2)
            check(page.inner_text("#pl-bot") == t1 and "Paused" in page.inner_text("#pl-side"), "Play: Pause stops your clock and covers the board")
            shot(page, "51b-play-paused", mask=[".pl-time"])
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click")
            page.reload(); page.goto(f"{BASE}/#/play"); page.wait_for_selector("#pl-resume", timeout=10000)
            check("paused game" in page.inner_text("#pl-saved"), "Play: after a restart the paused game is offered")
            page.click("#pl-resume"); page.wait_for_function("PL.g && !PL.paused && PL.sans.length >= 2", timeout=10000)
            check(page.locator(".boardwrap.pl-paused").count() == 0 and page.locator("#pl-pause").count() == 1, "Play: Resume carries on the same game")
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click"); time.sleep(0.5)
            check(page.evaluate("PL.paused"), "Play: leaving Play pauses a timed game")
            page.goto(f"{BASE}/#/play"); page.wait_for_selector("#pl-unpause", timeout=5000)
            page.click("#pl-unpause"); page.wait_for_function("PL.g && !PL.paused", timeout=10000)
            for _ in range(60):
                if page.evaluate("!!PL.over"):
                    break
                page.wait_for_function("PL.over || (!PL.busy && PL.board.moves)", timeout=20000)
                if page.evaluate("!!PL.over"):
                    break
                page.evaluate("getPos(PL.fen).then(p => { const m = p.moves[Math.floor(Math.random() * p.moves.length)]; return plMove(m.uci, m); })")
                page.wait_for_function("!PL.busy", timeout=20000)
            if not page.evaluate("!!PL.over"):
                page.click("#pl-resign"); page.click("#pl-resign")
            page.wait_for_selector("#pl-an", timeout=15000)
            check(page.locator(".pz-res").count() == 1 and "Saved to your Library" in page.inner_text("#pl-side"), "Play: the result, saved to the Library")
            shot(page, "52-play-over", mask=[".pl-time"])
            check(any(g["source"] == "maia" for g in api("GET", "/api/games")["games"]), "Play: the game is in the Library")
            g2 = api("POST", "/api/play/start", {"band": 1500, "color": "White", "clock": "none"})
            api("POST", f"/api/play/{g2['id']}/resign")
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click")
            mrow = page.locator("#lib-rows tr.click", has_text="Maia 1500").first
            check(mrow.locator(".opp-link").count() == 0, "Library: no opponent link for Maia, even after two games (it opened an empty page)")
            mrow.locator("td").nth(3).click(); page.wait_for_function("location.hash.startsWith('#/review/')", timeout=10000)
            page.wait_for_selector("#rv-job", timeout=10000)
            check("opponent" not in page.inner_text("#main").lower()[:200] and "no games against" not in page.inner_text("#main"), "Library: clicking a game against Maia opens its review, not an empty opponent page")
            check(page.locator(".opp-link", has_text="Maia").count() == 0, "Review: Maia's name in the header isn't an opponent link either")
            page.goto(f"{BASE}/#/opponent/" + urllib.parse.quote("Maia 1500")); page.wait_for_selector(".status-no", timeout=5000)
            check("Play lists them" in page.inner_text("#main") and page.locator("#main a[href='#/play']").count() == 1, "Opponent page for Maia (an old link): points to Play")
            pal = {"theme": "retro-82", "mode": "dark", "background": "#05182e", "dark_background": "#031222", "lighter_background": "#0a2540",
                   "selection": "#134e5a", "muted": "#2a6b78", "foreground": "#f6dcac", "dark_foreground": "#3f8f8a", "light_foreground": "#a7c9c6",
                   "bright_foreground": "#f6dcac", "accent": "#faa968", "red": "#f85525", "orange": "#faa968", "yellow": "#e97b3c", "green": "#028391",
                   "cyan": "#8cbfb8", "blue": "#3f8f8a", "magenta": "#3f8f8a"}
            page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#pal-on")
            check(page.locator("[data-rtc='rapid']").count() == 1 and "1300" in page.inner_text("[data-rtc='rapid']"), "Settings: your rating per time control, from your games")
            check(api("GET", "/api/settings")["rating_used"] == 1300, "Settings: the rating in use is your main time control's")
            page.click("#pal-on"); page.wait_for_selector(".pal-checks", timeout=5000)
            check(page.locator(".pal-checks .bad").count() == 4 and "Install Palette" in page.inner_text("#pal-box"), "Palette: without Palette, the check says what's missing")
            os.makedirs(os.path.join(PALDIR, "current"), exist_ok=True)
            with open(os.path.join(PALDIR, "current", "chess-review.json"), "w") as f:
                json.dump(pal, f)
            page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--page').trim() === '#05182e'", timeout=6000)
            page.wait_for_selector(".pal-now", timeout=5000)
            check(page.locator(".pal-checks .ok").count() == 4 and "swapped" in page.inner_text("#pal-box")
                  and page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()") == "#3f8f8a",
                  "Palette: its colours apply within seconds; the orange accent is swapped")
            shot(page, "27-palette", full_page=True)
            with open(os.path.join(PALDIR, "current", "chess-review.json"), "w") as f:
                json.dump(dict(pal, theme="light-one", mode="light", background="#fafafa", lighter_background="#ffffff", foreground="#222222", accent="#3366cc"), f)
            os.utime(os.path.join(PALDIR, "current", "chess-review.json"), (time.time() + 5, time.time() + 5))
            page.wait_for_function("getComputedStyle(document.documentElement).getPropertyValue('--page').trim() === '#fafafa'", timeout=6000)
            check(page.evaluate("document.documentElement.dataset.theme") == "latte", "Palette: a switch shows up live; a light theme uses the light rules")
            page.goto(f"{BASE}/#/library"); page.reload(); page.wait_for_selector("#lib-rows tr.click"); time.sleep(0.8)
            check(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--page').trim()") == "#fafafa", "Palette: still followed after a restart")
            page.goto(f"{BASE}/#/settings"); page.wait_for_selector("[data-pick='mocha']")
            page.click("[data-pick='mocha']"); time.sleep(0.6)
            check(not api("GET", "/api/settings")["follow_palette"] and page.evaluate("document.documentElement.style.getPropertyValue('--page')") == "",
                  "Palette: picking one of the app's themes stops following")
            page.goto(f"{BASE}/#/opponent/" + urllib.parse.quote("nobody here")); page.wait_for_selector(".status-no", timeout=5000)
            check("no games" in page.inner_text("#main"), "Opponent page: unknown name says so")
            g0 = api("GET", "/api/games")["games"][0]
            page.goto(f"{BASE}/#/opponent/" + urllib.parse.quote(g0["opponent"] or g0["black"])); page.wait_for_selector(".op-page, .status-no", timeout=5000)
            if page.locator(".op-page").count():
                check(page.locator(".op-page tr[data-id]").count() >= 1, "Opponent page: lists your games against them")
            page.goto(f"{BASE}/#/library")
            page.wait_for_selector("#lib-rows tr.click")
            n0 = page.locator("#lib-rows tr.click").count()
            page.locator("#lib-rows tr.click input.sel").last.check()
            page.click("#sel-del"); page.click("#sel-del")
            page.wait_for_function(f"document.querySelectorAll('#lib-rows tr.click').length === {n0 - 1}", timeout=10000)
            check(api("GET", "/api/storage")["deleted"] == 1, "Library: delete selected removes the game and remembers it")
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click")
            for w in (1400, 1240, 1100, 980, 900, 800):
                page.set_viewport_size({"width": w, "height": 900}); page.wait_for_timeout(150)
                wide = page.evaluate("(() => { const t = document.querySelector('table.list'); return t.getBoundingClientRect().right - t.parentElement.getBoundingClientRect().right; })()")
                check(wide <= 1, f"Library: no column cut off at {w} px ({wide:.0f}px over)")
            page.set_viewport_size({"width": 900, "height": 900})
            page.goto(f"{BASE}/#/library"); page.reload(); page.wait_for_selector("#lib-rows tr.click")
            aid = next(g["id"] for g in api("GET", "/api/games")["games"] if g["analysed"])
            page.locator(f'#lib-rows tr.click[data-id="{aid}"] td').nth(3).click()
            page.wait_for_selector("svg.board image")
            shot(page, "14-review-narrow", full_page=True)
        else:
            focus_setup(page)
        for name, fn in FOCUS.items():
            if not ONLY or name in ONLY:
                fn(page)
        errors = [e for e in errors if "status of 400" not in e and "status of 404" not in e]
        check(not errors, "no JavaScript errors" + (f": {errors[:3]}" if errors else ""))
        br.close()
finally:
    proc.kill(); proc.wait()
    shutil.rmtree(DATA, ignore_errors=True)

if not ONLY:
    DATA2 = tempfile.mkdtemp(prefix="cr-ui-clean-")
    FOLDERS[:0] = [os.path.realpath(DATA2), DATA2]
    env2 = dict(env, CHESS_REVIEW_DATA=DATA2, CHESS_REVIEW_ENGINE_DIRS="", PATH=os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"]))
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "server.py"), "--token", "uitoken123"], stdout=subprocess.PIPE, text=True, env=env2)
    BASE = f"http://127.0.0.1:{int(proc.stdout.readline().split()[1])}"
    try:
        st = api("GET", "/api/status")
        check(st["engines"]["stockfish"] is None and st["engines"]["lc0"] is None, "clean computer: no engines found (fake PATH)")
        with sync_playwright() as pw:
            br = pw.chromium.launch(args=RASTER)
            page = new_page(br)
            errors = []
            page.on("pageerror", lambda e: errors.append(errline(e)))
            page.goto(f"{BASE}/#uitoken123"); page.wait_for_selector(".wl-step")
            txt = page.inner_text("#main")
            check(st["engines"]["setup"]["stockfish"] in txt and page.locator("#wl-recheck").count() == 1, "clean: the welcome gives the install command and Check again")
            shot(page, "60-clean-welcome", full_page=True)
            page.fill("#wl-li", "someone_on_lichess")
            page.click("#wl-sync"); page.wait_for_timeout(800)
            s2 = api("GET", "/api/settings")
            check(s2["lichess_user"] == "someone_on_lichess" and not s2["chesscom_user"], "clean: a Lichess-only account is enough")
            page.click("#wl-skip"); page.wait_for_selector(".lib-nosf", timeout=5000)
            check(page.locator(".tip[data-tip='library']").count() == 1, "clean: a fresh install gets the Library's note")
            page.click(".tip[data-tip='library'] [data-tip-off]"); time.sleep(0.3)
            page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#tips-again:not([disabled])", timeout=5000)
            page.click("#tips-again"); time.sleep(0.3)
            check(api("GET", "/api/settings")["tips_seen"] == [], "clean: Settings > Show the tips again brings the notes back")
            check(st["version"] in page.inner_text("#app-version"), "clean: Settings shows the app's version (bug reports ask for it)")
            page.goto(f"{BASE}/#/library"); page.wait_for_selector(".tip[data-tip='library']", timeout=5000)
            check("No games yet" in page.inner_text("#main") and page.locator(".lib-nosf a[href='#/setup']").count() == 1, "clean: skipping the welcome, the empty Library says Stockfish is missing and links to Setup")
            page.goto(f"{BASE}/#uitoken123"); page.reload(); page.wait_for_selector(".setup-step", timeout=5000)
            check(page.locator(".setup-step .status-no").count() == 1 and page.locator("#done[disabled]").count() == 1 and page.is_visible("#setup-badge"),
                  "clean: the next start opens Setup; Done waits for Stockfish; the sidebar flags Setup")
            shot(page, "61-clean-setup", full_page=True)
            api("POST", "/api/import", {"text": open(os.path.join(ROOT, "engine", "tests", "sample_games.pgn")).read().split("\n\n\n")[0]})
            page.goto(f"{BASE}/#/library"); page.wait_for_selector("#lib-rows tr.click")
            check(page.locator(".lib-nosf a[href='#/setup']").count() == 1, "clean: the Library says games can't be analysed yet and links to Setup")
            shot(page, "62-clean-library")
            if page.locator("#lib-rows [data-act='White']").count():
                page.locator("#lib-rows [data-act='White']").first.click()
            page.wait_for_selector("#lib-rows [data-act='analyse']", timeout=5000)
            page.locator("#lib-rows [data-act='analyse']").first.click()
            page.wait_for_selector("#toast.err:not([hidden])", timeout=5000)
            check("not found" in page.inner_text("#toast") and st["engines"]["setup"]["stockfish"] in page.inner_text("#toast"), "clean: Analyse says how to install Stockfish instead of queueing")
            page.goto(f"{BASE}/#/play"); page.wait_for_selector("#pl-side h2", timeout=5000)
            check("Maia isn't installed" in page.inner_text("#pl-side"), "clean: Play says Maia isn't installed")
            for view in ("insights", "puzzles", "openings"):
                page.goto(f"{BASE}/#/{view}"); page.wait_for_timeout(900)
            check(not errors, "clean: no JavaScript errors" + (f": {errors[:3]}" if errors else ""))
            br.close()
    finally:
        proc.kill(); proc.wait()
        shutil.rmtree(DATA2, ignore_errors=True)

print()
if failures:
    print(f"{len(failures)} FAILED"); [print("  -", f) for f in failures]; sys.exit(1)
print("all UI checks passed; screenshots in", OUT)
