import hashlib
import io
import os
import socket
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import chess
import chess.pgn

import store
from chess_analysis import parse_games
from harness import HERE, SAMPLE_PGN as sample, TMP, check, library, server


def web_from_checkout():
    other = tempfile.mkdtemp(dir=TMP)
    os.mkdir(os.path.join(other, "web"))
    with open(os.path.join(other, "web", "index.html"), "w") as f:
        f.write("<html>another folder's page</html>")
    with open(os.path.join(HERE, "..", "web", "index.html"), "rb") as f:
        ours = f.read()
    back = os.getcwd()
    os.chdir(other)
    try:
        with server() as (_, _, _, base), urllib.request.urlopen(base + "/") as r:
            got = r.read()
    finally:
        os.chdir(back)
    check(got == ours, f"started from another folder, the server serves the checkout's page ({len(got)} bytes, ours {len(ours)})")


def test():
    library()
    print("3. HTTP API")
    web_from_checkout()
    with server() as (api, proc, line, base):
        check(line[0] == "LISTENING" and line[2] == "T", "prints LISTENING <port> <token>")
        check(api("GET", "/api/status", token="wrong")[0] == 403, "wrong token refused")
        with urllib.request.urlopen(base + "/") as r:
            check(r.status == 200 and b"<html" in r.read().lower(), "UI served without token")
        code, st = api("GET", "/api/status")
        check(code == 200 and st["engines"]["stockfish"], "status finds Stockfish")
        code, r = api("POST", "/api/import", {"text": sample})
        check(code == 200 and len(r["added"]) == 2 and len(r["existing"]) == 1, f"paste of 3 games: 2 new, 1 already there ({r})")
        code, r = api("POST", "/api/import", {"text": "not a game at all"})
        check(code == 200 and r["errors"] and not r["added"], "garbage paste gives an error, adds nothing")
        games = api("GET", "/api/games")[1]["games"]
        check(len(games) == 5 and all(g["player_color"] for g in games if "TestPlayer" in (g["white"], g["black"])), "Library lists games; my side known from username")
        target = next(g for g in games if not g["analysed"] and g["player_color"])
        api("POST", "/api/settings", {"depth": 8, "threads": 1})
        code, j = api("POST", f"/api/games/{urllib.parse.quote(target['id'])}/analyse", {})
        check(code == 200 and j["state"] in ("queued", "running"), "analysis queued")
        t0 = time.time()
        while time.time() - t0 < 180:
            jobs = {x["id"]: x for x in api("GET", "/api/jobs")[1]["jobs"]}
            if jobs[target["id"]]["state"] not in ("queued", "running"):
                break
            time.sleep(0.5)
        check(jobs[target["id"]]["state"] == "done", f"analysis finished ({jobs[target['id']]['state']}, {jobs[target['id']].get('error')}, {time.time()-t0:.0f}s)")
        code, g = api("GET", f"/api/games/{urllib.parse.quote(target['id'])}")
        rp = g.get("review") or {}
        check(code == 200 and rp.get("plies") and rp["summary"]["accuracy"] > 0, "review payload with plies and accuracy")
        mine = [p for p in rp.get("plies", []) if p["mine"]]
        check(mine and all("best_line" in p for p in mine), "every one of my moves has its lines")
        code, ex = api("GET", f"/api/games/{urllib.parse.quote(target['id'])}/export")
        check(code == 200 and "```chess" in ex["markdown"], "Markdown export")
        tq = urllib.parse.quote(target["id"])
        api("POST", f"/api/games/{tq}/notes", {"ply": 0, "text": "Game note here"})
        api("POST", f"/api/games/{tq}/notes", {"ply": 3, "text": "Move note here"})
        api("POST", f"/api/games/{tq}/tags", {"tags": ["pgntest"]})
        code, px = api("GET", f"/api/games/{tq}/pgn")
        pg = chess.pgn.read_game(io.StringIO(px.get("pgn", ""))) if code == 200 else None
        orig = chess.pgn.read_game(io.StringIO(store.game_pgn(target["id"])))
        check(pg is not None and not pg.errors and [m.uci() for m in pg.mainline_moves()] == [m.uci() for m in orig.mainline_moves()],
              "PGN export reads back with the same moves")
        labelled = sum(1 for p in rp["plies"] if p.get("severity") in ("Brilliant", "Great", "Inaccuracy", "Mistake", "Blunder"))
        nags = sum(len(n.nags) for n in pg.mainline()) if pg else -1
        check(nags == labelled, f"PGN export: one NAG per labelled move ({nags} vs {labelled})")
        evals = [n.eval() for n in pg.mainline()] if pg else []
        check(evals and sum(e is not None for e in evals) >= len(evals) - 1, "PGN export: [%eval] on every move (but a final mate)")
        flagged_alt = [p for p in rp["plies"] if p.get("flagged") and p["played_uci"] != p.get("best_uci")]
        vars_ = sum(len(n.variations) - 1 for n in [pg] + list(pg.mainline())[:-1]) if pg else 0
        check(vars_ == len(flagged_alt), f"PGN export: the better line as a variation at each flagged move ({vars_} vs {len(flagged_alt)})")
        third = list(pg.mainline())[2] if pg else None
        check(pg and "Game note here" in pg.comment and third and "Move note here" in third.comment and pg.headers.get("Tags") == "pgntest",
              "PGN export: notes and tags travel along")
        code, px0 = api("GET", f"/api/games/{tq}/pgn?lines=0&comments=0")
        check(code == 200 and "(" not in px0["pgn"].split("\n\n", 1)[1] and "Game note here" in px0["pgn"], "PGN export: lines and comments can be switched off; notes stay")
        plain = next(g for g in games if not g["analysed"] and g["id"] != target["id"])
        code, pm = api("POST", "/api/export/pgn", {"ids": [target["id"], plain["id"], "nope"]})
        check(code == 200 and pm["count"] == 2 and pm["analysed"] == 1 and len(parse_games(pm["pgn"])) == 2, f"PGN export of ticked games: 2 games, 1 analysed ({pm.get('count')}, {pm.get('analysed')})")
        check(api("POST", "/api/export/pgn", {"ids": []})[0] == 400, "PGN export with nothing ticked is refused")
        unknown = next(g for g in games if not g["player_color"])
        code, r = api("POST", f"/api/games/{urllib.parse.quote(unknown['id'])}/analyse", {})
        time.sleep(1.5)
        jobs = {x["id"]: x for x in api("GET", "/api/jobs")[1]["jobs"]}
        check(jobs[unknown["id"]]["state"] == "error" and "side" in jobs[unknown["id"]]["error"], "unknown side -> clear error asking which side")
        games = api("GET", "/api/games")["games"] if False else api("GET", "/api/games")[1]["games"]
        rp2 = api("GET", f"/api/games/{urllib.parse.quote(target['id'])}")[1]["review"]
        opp = [p for p in rp2["plies"] if not p["mine"]]
        check(opp and all("severity" in p for p in opp) and rp2["opp_summary"]["accuracy"] > 0, "opponent's moves carry labels and an accuracy")
        two = [g["id"] for g in games if g["player_color"] and not g["analysed"]][:1]
        code, r = api("POST", "/api/analyse-many", {"ids": two + ["nope"]})
        check(code == 200 and r["queued"] == len(two) and r["skipped"] == 1, "analyse-many queues only the selected games")
        api("POST", f"/api/games/{urllib.parse.quote(two[0])}/cancel") if two else None
        code, ph = api("GET", "/api/phases?tc=all&days=3650")
        my_err = sum(1 for p in rp2["plies"] if p["mine"] and p.get("severity") in ("Mistake", "Blunder"))
        check(code == 200 and len(ph["series"]) == 12 and len(ph["heat"]["land"]) == 64 and ph["games"] >= 1, "phases over HTTP: 12 months and a 64-square heatmap")
        check(ph["heat"]["errors"] >= my_err and set(ph["current"]) == {"Opening", "Middlegame", "Endgame"}, f"phases: every mistake and blunder on the heatmap ({ph['heat']['errors']} >= {my_err})")
        code, ins = api("GET", "/api/insights")
        check(code == 200 and ins["n_games"] >= 2 and len(ins["by_type"]) == 4, "insights")
        check(len(ins["by_tc"]) >= 1 and all("score" in r for r in ins["by_tc"]), "insights: one row per time control")
        tc0 = ins["by_tc"][0]["tc"]
        code, ins1 = api("GET", f"/api/insights?tc={tc0}")
        check(code == 200 and ins1["n_games"] == ins["by_tc"][0]["games"], f"insights narrowed to {tc0}")
        code, _ = api("DELETE", f"/api/games/{urllib.parse.quote(unknown['id'])}")
        check(code == 200 and len(api("GET", "/api/games")[1]["games"]) == 4, "delete")
        check(api("POST", "/api/open", {"url": "file:///etc/passwd"})[0] == 400, "open refuses non-https")
        code, pos = api("POST", "/api/position", {"fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"})
        check(code == 200 and len(pos["moves"]) == 20, "legal moves for a position (20 at the start)")
        code, gr = api("POST", "/api/grade", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "uci": "d1d8", "game_id": "x", "ply": 1})
        check(code == 200 and gr["solved"] and gr["label"] == "Best", f"grading the mating move: solved ({gr.get('label')})")
        code, gr = api("POST", "/api/grade", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "uci": "d1a1"})
        check(code == 200 and not gr["solved"] and gr["best_san"] == "Rd8#", f"grading a miss: not solved, best is Rd8# ({gr.get('label')})")
        check(api("POST", "/api/grade", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "uci": "e2e4"})[0] == 400, "illegal move refused")
        code, g = api("GET", f"/api/games/{urllib.parse.quote(target['id'])}")
        rp = g["review"]
        check(rp.get("story") and rp.get("key_moments") is not None, "review has a game story and key moments")
        check(all(q.get("explain") and q["explain"]["sentence"] for q in rp["plies"] if q.get("flagged")), "every flagged move has a verdict line")
        code, pz = api("GET", "/api/puzzles")
        check(code == 200 and "queue" in pz and pz["per_day"] == 10, f"puzzle queue over HTTP ({pz.get('total')} puzzles)")
        if pz.get("queue"):
            pid = urllib.parse.quote(pz["queue"][0]["id"], safe="")
            code, r = api("POST", f"/api/puzzles/{pid}/result", {"result": "failed", "hints": 2})
            check(code == 200 and r["result"] == "failed", "puzzle result recorded")
        check(api("POST", "/api/puzzles/nope/result", {"result": "solved"})[0] == 404, "unknown puzzle: 404")
        code, lv = api("POST", "/api/live/start", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "multipv": 3})
        check(code == 200 and lv["running"], "live analysis starts")
        for _ in range(40):
            time.sleep(0.25)
            lv = api("GET", "/api/live?fen=" + urllib.parse.quote("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"))[1]
            if lv.get("lines") and lv["depth"] >= 6:
                break
        check(lv.get("lines") and lv["lines"][0]["mate"] == 1 and lv["lines"][0]["san"][0] == "1.Rd8#", f"live lines: mate in 1 first ({(lv.get('lines') or [{}])[0].get('san')})")
        check(len(lv["lines"]) >= 2, "MultiPV: more than one line")
        code, lv2 = api("POST", "/api/live/start", {"fen": chess.STARTING_FEN})
        time.sleep(1.0)
        lv2 = api("GET", "/api/live?fen=" + urllib.parse.quote(chess.STARTING_FEN))[1]
        check(lv2["fen"] == chess.STARTING_FEN and len(lv2["lines"]) == 3 and lv2["lines"][0]["san"][0].startswith("1."), "a new position replaces the old one")
        check(api("GET", "/api/live?fen=" + urllib.parse.quote("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"))[1].get("stale"), "polling an old position says it's stale")
        api("POST", "/api/live/stop")
        time.sleep(0.3)
        check(not api("GET", "/api/live")[1]["running"], "live analysis stops")
        check(api("POST", "/api/live/start", {"fen": "bad"})[0] == 400, "bad FEN refused")
        code, mt = api("POST", "/api/live/start", {"fen": "3R2k1/5ppp/8/8/8/8/5PPP/6K1 b - - 1 1"})
        check(code == 200 and mt.get("game_over") == "1-0", "checkmated position: no lines, result given")
        code, th = api("POST", "/api/threat", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 b - - 0 1"})
        check(code == 200 and th["uci"] == "d1d8" and th["real"] and th["mate"] == 1, f"threat: Black to move, White threatens Rd8# ({th.get('san')})")
        code, th = api("POST", "/api/threat", {"fen": chess.STARTING_FEN})
        check(code == 200 and not th.get("real"), "no real threat in the starting position")
        code, gr = api("POST", "/api/grade", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "uci": "g2g3", "record": False})
        check(code == 200 and gr.get("reply_uci"), "a graded move comes with the engine's answer as a move")
        code, lv = api("POST", "/api/live/start", {"fen": chess.STARTING_FEN, "strength": "low"})
        check(code == 200 and lv.get("target_depth") == 14, "low engine strength: depth 14")
        api("POST", "/api/live/stop")
        code, op = api("POST", "/api/line", {"fen": chess.STARTING_FEN, "moves": ["e2e4", "c7c5"]})
        check(op["steps"][-1]["opening"] and "Sicilian" in op["steps"][-1]["opening"], f"positions carry their opening name ({op['steps'][-1]['opening']})")
        code, pos = api("POST", "/api/position", {"fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"})
        check(all(m.get("fen") for m in pos["moves"]) and not pos["game_over"], "legal moves carry the position after them")
        code, pr = api("GET", "/api/profile?days=3650")
        check(code == 200 and pr["skills"] and "tilt" in pr, "profile over HTTP")
        code, ar = api("POST", "/api/analyse-recent", {"n": 1})
        check(code == 200 and ar["queued"] <= 1, f"analyse my recent games queues at most n ({ar})")
        for j in api("GET", "/api/jobs")[1]["jobs"]:
            if j["state"] in ("queued", "running"):
                api("POST", f"/api/games/{urllib.parse.quote(j['id'])}/cancel")
        code, ts = api("GET", "/api/theory/search?q=" + urllib.parse.quote("caro kann"))
        check(code == 200 and ts["results"], "theory search over HTTP")
        code, ln = api("POST", "/api/line", {"fen": chess.STARTING_FEN, "moves": ["e2e4", "e7e5", "zzz", "g1f3"]})
        check(code == 200 and [x["san"] for x in ln["steps"]] == ["e4", "e5"], "a line of moves played out (stops at a bad one)")
        code, v = api("POST", "/api/variations", {"name": "test", "fen": chess.STARTING_FEN, "moves": ["e2e4", "e7e5", "g1f3"]})
        check(code == 200 and api("GET", "/api/variations")[1]["variations"][0]["san"] == ["e4", "e5", "Nf3"], "variation saved and listed")
        check(api("POST", "/api/variations", {"name": "x", "fen": chess.STARTING_FEN, "moves": ["e2e5"]})[0] == 400, "illegal variation refused")
        check(api("DELETE", f"/api/variations/{v['id']}")[0] == 200 and not api("GET", "/api/variations")[1]["variations"], "variation deleted")
        code, gm = api("POST", "/api/grade", {"fen": "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1", "uci": "a1a7", "record": False, "fastest": True})
        check(code == 200 and not gm["solved"] and not gm["mate_after"], "puzzle grading: a move that drops the mate is a miss")
        code, gm = api("POST", "/api/grade", {"fen": "6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1", "uci": "a1a8", "record": False, "fastest": True})
        check(code == 200 and gm["solved"], "puzzle grading: the mate is solved")
        code, th = api("POST", "/api/threat", {"fen": "2q2rk1/p4rp1/3R4/2PB1p1p/2P3nP/PPQ3P1/1B6/4R1K1 w - - 0 33"})
        check(code == 200 and th.get("gain_cp") is None, f"threat: no pawn value against a mate score (was ~990 pawns; {th.get('gain_cp')})")
        code, pl = api("GET", "/api/plan")
        check(code == 200 and "enabled" in pl, "study plan over HTTP")
        code, op = api("GET", "/api/opponents")
        check(code == 200 and isinstance(op["opponents"], list), "opponents over HTTP")
        check(api("GET", "/api/opponents/" + urllib.parse.quote("nobody at all"))[0] == 404, "unknown opponent is a 404")
        code, cv = api("GET", "/api/convert")
        check(code == 200 and "queue" in cv and "maia" in cv, "convert queue over HTTP")
        code, pr = api("GET", "/api/practical?fen=" + urllib.parse.quote(chess.STARTING_FEN))
        check(code == 200 and "available" in pr, "practical move over HTTP")
        proc.stdin.close()
        proc.wait(5)
        check(proc.returncode is not None, "exits when the parent's pipe closes")
    edge()


def edge():
    print("3b. the server's edge")
    info = os.path.join(store.data_dir(), "server.json")
    with open(info, "w") as f:
        f.write("{}")
    os.chmod(info, 0o644)
    with server() as (api, proc, line, base):
        port = int(line[1])
        if os.name == "posix":
            mode = stat.S_IMODE(os.stat(info).st_mode)
            check(mode == 0o600, f"server.json, which holds the token, is yours alone ({oct(mode)})")

        def raw(method, path, headers, body=b""):
            head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
            with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
                c.sendall(head.encode("latin-1") + body)
                try:
                    first = c.makefile("rb").readline().split()
                except OSError:
                    return None
            return int(first[1]) if len(first) > 1 else None

        def db_hash():
            with open(os.path.join(store.data_dir(), "chess.sqlite"), "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        host = f"127.0.0.1:{port}"
        ok = {"Host": host, "X-Token": "T"}
        check(raw("GET", "/", {"Host": host}) == 200 and raw("GET", "/", {"Host": f"localhost:{port}"}) == 200
              and raw("GET", "/api/status", ok) == 200, "the app's own address is served, as 127.0.0.1 and as localhost")
        api("GET", "/api/games")
        time.sleep(1)
        before = db_hash()
        evil = f"evil.example:{port}"
        got = [raw("GET", "/", {"Host": evil}), raw("GET", "/api/status", {**ok, "Host": evil}), raw("GET", "/", {}),
               raw("POST", "/api/settings", {**ok, "Host": evil, "Content-Length": 16}, b'{"theme":"nord"}')]
        check(got == [403] * 4, f"a request for any other Host is refused (DNS rebinding) ({got})")
        got = [raw("POST", "/api/settings", {"Host": host, "Origin": "https://evil.example", "Content-Type": "application/json", "Content-Length": 2}, b"{}"),
               raw("POST", "/api/settings", {"Host": host, "Content-Type": "text/plain", "Content-Length": 8}, b"not json"),
               raw("POST", "/api/settings", {"Host": host, "Content-Type": "application/json", "Content-Length": 2}, b"[]")]
        check(got == [403] * 3, f"another page's writes are refused without the token ({got})")
        got = raw("GET", "/api/status", {**ok, "X-Token": "T\u00e9"})
        check(got == 403, f"a token with an accent is refused, not a dropped connection ({got})")
        got = [raw("POST", "/api/settings", {**ok, "Content-Length": v}) for v in ("abc", "-5", "1.5", "9" * 5000)]
        check(got == [400] * 4, f"a Content-Length that is no length: 400 ({got})")
        got = raw("POST", "/api/import", {**ok, "Content-Length": 10 ** 10})
        check(got == 413, f"a huge request is refused before it is read: 413 ({got})")
        check(db_hash() == before, "none of those changed the database")
        code, r = api("POST", "/api/import", {"text": sample + "\n" * 5_000_000})
        check(code == 200 and len(r["added"]) + len(r["existing"]) == 3, f"a 5 MB paste still works ({code})")
