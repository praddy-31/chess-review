import contextlib
import datetime as _dt
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import chess

import api as API
import backup
import coach
import convert
import engines
import palette
import server
import store
import sync
import system
from chess_analysis import parse_games
from harness import FAKE_LC0, TMP, called, check, client, library

def every_route_called():
    print("every route is called by a check")
    hit = set()
    for method, path in called:
        hit.add(next(((m, rx.pattern) for m, rx, _ in API.ROUTES if m == method and rx.match(path)), None))
    missed = sorted(f"{m} {rx.pattern[1:-1]}" for m, rx, _ in API.ROUTES
                    if (m, rx.pattern) not in hit)
    check(len(API.ROUTES) > 80 and not missed, f"all {len(API.ROUTES)} routes called ({'missed: ' + ', '.join(missed) if missed else 'none missed'})")


@contextlib.contextmanager
def serving(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


@contextlib.contextmanager
def patched(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


class Ollama(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"models": [{"name": "fake:1b"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self._send({"message": {"content": "Develop first."}})


def game(n, moves="1. d4 d5 2. c4 e6 3. Nc3 Nf6", white="TestPlayer", black="Rival", result="1-0", date=None):
    date = date or f"2026.09.{n % 28 + 1:02d}"
    pgn = (f'[Event "r{n}"]\n[Site "r{n}"]\n[White "{white}"]\n[Black "{black}"]\n[Result "{result}"]\n[Date "{date}"]\n'
           f'[TimeControl "180+2"]\n\n{moves} {result}')
    return store.add_game(parse_games(pgn)[0], store.get_settings())[0]


def test():
    library()
    print("4. routes over HTTP")
    store.set_settings({"chesscom_user": "TestPlayer", "lichess_user": "", "threads": 1})
    API.ANALYSER = engines.Analyser()
    server.Handler.token = "T"
    try:
        with serving(server.Handler) as base:
            api = client(base)

            def ok(method, path, body=None):
                code, out = api(method, path, body)
                if code != 200:
                    check(False, f"{method} {path}: HTTP {code} {out}")
                return out
            app(api, ok)
            library_routes(api, ok)
            sync_routes(api, ok)
            openings(api, ok)
            coach_routes(api, ok)
            backups(api, ok)
            insight_routes(api, ok)
            training(api, ok)
    finally:
        API.ANALYSER = None


def app(api, ok):
    p0 = ok("GET", "/api/palette")
    os.makedirs(os.path.dirname(palette.colours_file()), exist_ok=True)
    with open(palette.colours_file(), "w") as f:
        json.dump({**{k: "#102030" for k in palette.KEYS}, "theme": "Test theme"}, f)
    ok("POST", "/api/settings", {"follow_palette": True})
    p1 = ok("GET", "/api/palette")
    check((p0["following"], p0["file"]) == (False, False) and (p1["following"], p1["valid"], p1["theme"]) == (True, True, "Test theme"),
          f"palette: the setting and the theme file show up ({p1.get('theme')})")
    ok("POST", "/api/settings", {"follow_palette": False})
    s0 = ok("GET", "/api/status")["setup_done"]
    ok("POST", "/api/setup-done")
    check(s0 is False and ok("GET", "/api/status")["setup_done"] is True, "setup done is remembered")
    w0 = ok("GET", "/api/welcome")
    ok("POST", "/api/welcome/done")
    w1 = ok("GET", "/api/welcome")
    check((w0["done"], w1["done"], w1["users"], w1["games"]) == (False, True, True, store.count_games()),
          f"welcome: not done at first, then done ({w1['done']}, {w1['games']} games)")
    folder = os.path.join(TMP, "downloads")
    with patched(system, "downloads_dir", lambda: folder):
        paths = [ok("POST", "/api/save-download", {"name": "a/b.md", "text": t})["path"] for t in ("one", "two")]
    check([os.path.relpath(p, folder) for p in paths] == ["a_b.md", "a_b (1).md"] and [open(p).read() for p in paths] == ["one", "two"],
          f"save to Downloads: a safe name, and a second file doesn't overwrite the first ({paths})")
    opened = []
    with patched(system, "open_url", opened.append):
        ok("POST", "/api/open", {"url": "https://lichess.org/abc"})
    check(opened == ["https://lichess.org/abc"], f"open: the link goes to the browser ({opened})")


def library_routes(api, ok):
    ids = [game(n, black=f"Gone{n}") for n in range(3)]
    n0 = store.count_games()
    out = ok("POST", "/api/games/delete-many", {"ids": ids[:2]})
    left = {g["id"] for g in ok("GET", "/api/games")["games"]}
    check(out["deleted"] == 2 and len(left) == n0 - 2 and ids[2] in left and not set(ids[:2]) & left, "delete several games at once: only those")
    st = ok("GET", "/api/storage")
    check((st["games"], st["analysed"], st["deleted"]) == (n0 - 2, 2, 2) and st["bytes"] > 0, f"storage: games, analysed, deleted ({st})")
    gid = ids[2]
    ok("POST", f"/api/games/{gid}/notes", {"ply": 1, "text": "Watch the c-pawn"})
    ok("POST", f"/api/games/{gid}/tags", {"tags": ["Gambit"]})
    nt = ok("GET", f"/api/games/{gid}/notes")
    check(nt == {"notes": {"1": "Watch the c-pawn"}, "tags": ["gambit"]}, f"a game's notes and tags ({nt})")
    check(ok("GET", "/api/tags")["tags"] == [{"tag": "gambit", "n": 1}], "all tags, with their counts")
    found = [ok("GET", "/api/notes/search?q=" + q)["ids"] for q in ("c-pawn+watch", "bishop")]
    check(found == [[gid], []], f"search in notes: every word must be there ({found})")
    ok("POST", "/api/retry-gave-up", {"game_id": gid, "ply": 1, "fen": chess.STARTING_FEN})
    with store.db() as con:
        rows = [tuple(r) for r in con.execute("SELECT game_id, ply, solved, gave_up FROM retries WHERE game_id = ?", (gid,))]
    check(rows == [(gid, 1, 0, 1)], f"a retry given up is recorded ({rows})")


def sync_routes(api, ok):
    def pgn(i, date, elo):
        return (f'[Site "https://www.chess.com/game/live/{5000+i}"]\n[White "TestPlayer"]\n[Black "s{i}"]\n[Result "1-0"]\n'
                f'[UTCDate "{date}"]\n[BlackElo "{elo}"]\n[TimeControl "600"]\n\n1. e4 e5 1-0')
    gate = threading.Event()
    gate.set()

    def fake(url):
        if url.endswith("/archives"):
            gate.wait(10)
            return {"archives": ["https://api.chess.com/pub/player/testplayer/games/2026/09"]}
        return {"games": [{"rules": "chess", "pgn": pgn(i, d, e)} for i, d, e in ((1, "2026.09.01", 900), (2, "2026.09.20", 1300), (3, "2026.09.21", 1900))]}
    sy = sync.Syncer()
    sy.get_json = fake

    def wait():
        for _ in range(200):
            st = ok("GET", "/api/sync")
            if st["state"] != "running":
                break
            time.sleep(0.05)
        return st
    n0 = store.count_games()
    with patched(API, "SYNCER", sy):
        started = ok("POST", "/api/sync")["state"]
        st = wait()
        check((started, st["state"], st["added"], store.count_games() - n0) == ("running", "done", 3, 3), f"sync over HTTP adds the games found ({st['added']}, {st['errors']})")
        gate.clear()
        ok("POST", "/api/sync")
        ok("POST", "/api/sync/cancel")
        gate.set()
        check(wait()["state"] == "cancelled", "sync can be cancelled")
    check(ok("GET", "/api/sync/outside") == {"active": False, "since": "", "games": 0, "analysed": 0}, "no filter: nothing outside it")
    check(api("POST", "/api/sync/trim", {})[0] == 400, "trim without a filter is refused")
    ok("POST", "/api/settings", {"sync_window": "since", "sync_since": "2026-09-10", "sync_opp_max": 1500})
    out = ok("GET", "/api/sync/outside")
    check((out["active"], out["since"], out["games"], out["analysed"]) == (True, "2026-09-10", 2, 0), f"outside the filter: the early game and the strong opponent ({out})")
    gone = ok("POST", "/api/sync/trim", {})["deleted"]
    mine = sorted(g["id"] for g in store.list_games() if g["id"].startswith("chesscom:500"))
    check(gone == 2 and mine == ["chesscom:5002"] and not store.deleted_ids() & {"chesscom:5001", "chesscom:5003"},
          f"trim removes them and a later Sync may bring them back ({mine})")
    ok("POST", "/api/settings", {"sync_window": "all", "sync_since": "", "sync_opp_max": None})


def openings(api, ok):
    today = _dt.date.today().strftime("%Y.%m.%d")
    for move in "a3 h3 g3 e3 f3 b3 Bf4 Bg5 cxd5 Qb3".split():
        game(0, f"1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. {move}", date=today)
    tree = ok("GET", "/api/openings/tree?color=White")
    for _ in range(200):
        if tree["index"]["state"] != "running":
            break
        time.sleep(0.05)
        tree = ok("GET", "/api/openings/tree?color=White")
    tree = ok("GET", "/api/openings/tree?color=White")
    d4 = next(m for m in tree["moves"] if m["san"] == "d4")
    check((d4["n"], d4["w"], d4["score"]) == (11, 11, 100), f"opening tree: 1.d4 in 11 games, all won ({d4})")
    sc = ok("GET", "/api/openings/scan?color=White")
    check(sc["min_games"] == 8 and sc["best"] and sc["best"][0]["n"] == 11, f"line scan finds the line played 11 times ({sc['best'][:1]})")
    built = ok("POST", "/api/repertoire/build", {"color": "White"})
    check(built["added"] == 3 and built["cap"] == 8, f"repertoire from your games: your three moves ({built['added']})")
    ok("POST", "/api/repertoire", {"color": "White", "moves": [], "uci": "e2e4"})
    check(ok("GET", "/api/openings/tree?color=White")["rep"] == {"uci": "e2e4", "san": "e4"}, "a starred move shows in the tree")
    cov = ok("GET", "/api/repertoire/coverage?color=White")
    check(cov["lines"] == 3 and cov["left"][0]["planned"] == "e4", f"coverage: you left it at move 1 ({cov['lines']} lines)")
    ok("POST", "/api/repertoire", {"color": "White", "moves": [], "uci": "d2d4"})
    rec = ok("GET", "/api/theory/recent?color=White&days=30")
    check(rec["days"] == 30 and any(x["recent"] >= 10 and "Queen" in x["family"] for x in rec["recent"]), f"recent openings ({[(x['family'], x['recent']) for x in rec['recent']]})")
    caro = ["e2e4", "c7c6", "d2d4", "d7d5", "e4e5"]
    lr = ok("POST", "/api/repertoire/learn", {"color": "Black", "moves": caro, "engine": False, "level": 3})
    mine = ok("GET", "/api/repertoire/openings?color=Black")["openings"]
    check(lr["added"] > 0 and [(o["opening"], o["n"]) for o in mine] == [(lr["opening"], lr["added"])], f"learn an opening, then see it listed ({lr['added']} moves)")
    low = ok("POST", "/api/study/level", {"color": "Black", "opening": lr["opening"], "level": 1})
    check((low["level"], low["cap"]) == (1, 4), f"a shorter length for an opening ({low['level']}, {low['cap']})")
    ov = ok("GET", "/api/study")
    card = next(c for c in ov["openings"] if c["color"] == "White")
    check(len(ov["levels"]) == 5 and card["lines"] >= 1 and card["new"] == card["lines"], f"study overview: cards and the five lengths ({card['opening']})")
    lines = ok("GET", "/api/study/lines?color=White&opening=" + urllib.parse.quote(card["opening"]))["lines"]
    check(len(lines) == card["lines"] and lines[0]["san"][0] == "d4", f"the lines on a card ({len(lines)})")
    q = ok("GET", "/api/study/queue?color=White")
    check(q["queue"] and q["queue"][0]["mode"] == "learn", "study queue: a new line to learn")
    key = q["queue"][0]["key"]
    r = ok("POST", "/api/study/result", {"color": "White", "key": key, "clean": True})
    check((r["state"], r["step"]) == ("learning", 1) and api("POST", "/api/study/result", {"color": "White", "key": "zz", "clean": True})[0] == 404,
          f"a study result moves the line on; an unknown line is a 404 ({r['state']})")
    with store.db() as con:
        con.execute("UPDATE rep_lines SET state = 'review', due = ? WHERE color = 'White' AND key = ?", (time.time() + 9e6, key))
    due = ok("POST", "/api/study/due", {"color": "White", "key": key})["lines"]
    with store.db() as con:
        at = con.execute("SELECT due FROM rep_lines WHERE color = 'White' AND key = ?", (key,)).fetchone()[0]
    check(due == 1 and at <= time.time(), "a line can be made due now")
    game(30, "1. d4 d5 2. Nf3 Nf6", date=today)
    ok("POST", "/api/repertoire/build", {"color": "White"})
    dv = ok("GET", "/api/study/deviations?days=30")["deviations"]
    check([(d["played"], d["planned"]) for d in dv if d["who"] == "you"] == [("Nf3", "c4")], f"deviations: where you left your line ({dv[:2]})")
    ins = ok("GET", "/api/study/insights")["openings"]
    check(any(x["color"] == "White" and x["attempts_7d"] == 0 and x["lines"] >= 1 for x in ins), f"study insights: openings you have started ({ins})")
    fen = chess.STARTING_FEN
    off = ok("GET", "/api/study/explorer?fen=" + urllib.parse.quote(fen))["explorer"]
    ok("POST", "/api/settings", {"explorer_lookup": True, "explorer_token": "x"})
    with store.db() as con:
        con.execute("INSERT OR REPLACE INTO explorer_cache (fen, data, at) VALUES (?, ?, ?)", (fen, json.dumps({"games": 7}), time.time()))
    on = ok("GET", "/api/study/explorer?fen=" + urllib.parse.quote(fen))["explorer"]
    check(off is None and on == {"games": 7}, f"explorer: nothing while off; a kept answer is reused ({off}, {on})")
    ok("POST", "/api/settings", {"explorer_lookup": False, "explorer_token": ""})
    gone = ok("POST", "/api/repertoire/forget", {"color": "Black", "name": lr["opening"]})["removed"]
    check(gone > 0 and ok("GET", "/api/repertoire/openings?color=Black")["openings"] == [], f"an opening can be removed ({gone} moves)")


def coach_routes(api, ok):
    fen = "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"
    with serving(Ollama) as url, patched(coach, "OLLAMA", url):
        st = ok("GET", "/api/coach/status")
        check((st["running"], st["models"], st["enabled"], st["model"]) == (True, ["fake:1b"], False, ""), f"coach status: Ollama's models, off by default ({st})")
        a = ok("POST", "/api/coach/ask", {"fen": fen, "uci": "d1d8"})
        c = ok("POST", "/api/coach/chat", {"facts": a["facts"], "question": "Why?"})
        check(a["candidate"] == "Rd8#" and a["verdict"] == "the best move" and a["text"] is None and c["text"] is None and "Ollama" in c["note"],
              f"coach switched off: facts only ({a['candidate']}, {a['verdict']})")
        ok("POST", "/api/settings", {"coach_ollama": True, "coach_model": "fake:1b"})
        a = ok("POST", "/api/coach/ask", {"fen": fen, "uci": "d1d8"})
        c = ok("POST", "/api/coach/chat", {"facts": a["facts"], "question": "Why?"})
        check((a["text"], a["model"], c["text"], c["model"]) == ("Develop first.", "fake:1b") * 2, f"coach switched on: the model's words ({a['text']}, {c['text']})")
        check(api("POST", "/api/coach/chat", {"question": " "})[0] == 400, "coach: an empty question is refused")
        ok("POST", "/api/settings", {"coach_ollama": False, "coach_model": ""})


def backups(api, ok):
    b0 = ok("GET", "/api/backups")
    name = ok("POST", "/api/backups")["name"]
    b1 = ok("GET", "/api/backups")
    check(name in [b["name"] for b in b1["backups"]] and len(b1["backups"]) == len(b0["backups"]) + 1 and not b1["pending"], f"back up now ({name})")
    staged = ok("POST", "/api/backups/restore", {"name": name})
    check(staged["games"] == store.count_games() and ok("GET", "/api/backups")["pending"], "restore is staged for the next start")
    gone = ok("POST", "/api/backups/cancel")["cancelled"]
    check(gone is True and not ok("GET", "/api/backups")["pending"], "a staged restore can be cancelled")
    check(api("POST", "/api/backups/restore", {"name": "chess-1999-01-01-000000.sqlite.gz"})[0] == 404, "restoring a backup that isn't there: 404")
    shown = []
    with patched(system, "reveal", lambda folder: shown.append(folder) or True):
        r = ok("POST", "/api/backups/reveal")
    check(r == {"ok": True} and shown == [backup.folder()], f"show the backups folder ({shown})")


def insight_routes(api, ok):
    f = ok("POST", "/api/focus", {"key": "sessions", "tc": "blitz"})["active"]
    check(f["key"] == "sessions" and f["tc"] == "blitz" and api("POST", "/api/focus", {"key": "nonsense"})[0] == 400, "a weekly focus is set; an unknown one refused")
    check(ok("POST", "/api/focus/clear")["active"] is None, "the focus is cleared")
    p = ok("GET", "/api/patterns")
    check(p["analysed"] == 2, f"patterns are built from the two analysed games ({p['analysed']})")
    w = ok("GET", "/api/weekly?offset=0")
    mon = _dt.date.today() - _dt.timedelta(days=_dt.date.today().weekday())
    n = sum(1 for g in store.list_games(record_only=True) if g.get("me") and mon.isoformat() <= (g.get("played_at") or "")[:10])
    check(n >= 11 and w["games"] == n and f"**Games:** {n} " in w["markdown"] and "Openings played" in w["markdown"], f"weekly note: this week's {n} games")
    old = ok("GET", "/api/weekly?offset=-520")
    check(old["games"] == 0 and "No games this week." in old["markdown"], "weekly note: an empty week says so")
    names = {o["name"]: o["games"] for o in ok("GET", "/api/opponents")["opponents"]}
    pr = ok("GET", "/api/opponents/Rival")
    check(names.get("Rival") == pr["total"]["games"] == 11 and pr["their_black"][0]["move"] == "d5", f"an opponent's page ({names.get('Rival')} games)")


def training(api, ok):
    with store.db() as con:
        convert.ensure(con)
        con.execute("INSERT INTO convert_drills (id, game_id, ply, fen, color, start_cp, opp_elo, created) VALUES ('r:1', 'r', 41, "
                    "'4k3/8/8/8/8/8/8/3QK3 w - - 0 1', 'White', 900, 1500, ?)", (time.time(),))
    st = ok("POST", "/api/convert/r:1/start")
    mv = ok("POST", "/api/convert/r:1/move", {"uci": "d1d2"})
    check(st["color"] == "White" and mv["you"]["san"] == "Qd2" and mv["reply"]["by"] == "them" and mv["mine"] == 1, f"convert drill: your move and the reply ({mv['you']['san']})")
    end = ok("POST", "/api/convert/r:1/resign")
    tomorrow = (_dt.date.today() + _dt.timedelta(days=1)).isoformat()
    check((end["status"], end["won"], end["due"]) == ("gave up", False, tomorrow),
          f"convert drill given up: back tomorrow ({end['due']})")
    nets = os.path.join(store.data_dir(), "maia")
    os.makedirs(nets, exist_ok=True)
    open(os.path.join(nets, "maia-1500.pb.gz"), "w").close()
    ok("POST", "/api/settings", {"lc0_path": FAKE_LC0, "maia_dir": nets})
    g = ok("POST", "/api/play/start", {"band": 1500, "color": "White", "clock": "1+0"})
    over = ok("POST", f"/api/play/{g['id']}/flag")["over"]
    check((over["result"], over["termination"], over["outcome"]) == ("0-1", "time", "loss"), f"your flag falls: the game is lost on time ({over})")
