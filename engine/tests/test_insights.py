from datetime import datetime as _D, timedelta as _TD, timezone as _TZ
from types import SimpleNamespace as NS

import skillprofile as SP
import store
from chess_analysis import Thresholds, analyze_game, parse_games
from harness import MATE12, SCHOLAR, SF, check, library, run, server


def test():
    library()
    print("2e. insights: skill profile, tilt, focus (V6)")
    _t0 = _D(2026, 9, 1, 12, 0, tzinfo=_TZ.utc)
    _g = lambda i, s, mins: {"t": _t0 + _TD(minutes=mins), "s": s, "outcome": {1: "win", 0: "loss", 0.5: "draw"}[s], "opp_elo": 1200,
                              "lost_on_time": False, "tc": "blitz"}
    seq = [_g(0, 0, 0), _g(1, 0, 10), _g(2, 0, 20), _g(3, 1, 300), _g(4, 0, 310), _g(5, 1, 320)]
    tl = SP.tilt(seq)
    check(tl["after_2loss"]["n"] == 1 and tl["after_2loss"]["score"] == 0 and tl["after_loss"]["n"] == 3, f"tilt counts the game after two straight losses ({tl})")
    se = SP.sessions(seq)
    check(se["rows"][0]["n"] == 2 and se["rows"][2]["n"] == 2, "sessions split on 20-minute gaps")
    check(SP.performance([_g(i, 1 if i < 3 else 0, i * 60) for i in range(6)]) == 1200, "performance rating: 3 wins, 3 losses vs 1200 = 1200")
    pf = SP.build("", 3650)
    check(all(k in pf for k in ("periods", "rating", "tilt", "sessions", "skills", "endgames", "suggestions", "focus")), "profile has every section")
    check(set(pf["skills"]) == {"Opening", "Tactics", "Converting", "Defending", "Endgame", "Time"} and all("n" in v for v in pf["skills"].values()),
          "six skills, each with the number of games behind it")
    fs = SP.set_focus("tilt")
    check(fs["active"] and fs["active"]["key"] == "tilt" and "baseline" in fs["active"], "a weekly focus stores its baseline")
    fs = SP.set_focus("sessions")
    check(fs["active"]["key"] == "sessions" and fs["history"] and fs["history"][-1]["key"] == "tilt", "a new focus moves the old one to history")
    check(SP.clear_focus()["active"] is None, "focus cleared")
    try:
        SP.set_focus("nonsense"); bad = False
    except ValueError:
        bad = True
    check(bad, "unknown focus refused")
    edges()
    current()
    mates()


def edges():
    t0 = _D(2026, 9, 1, 12, 0, tzinfo=_TZ.utc)
    games = lambda *mins: [{"t": t0 + _TD(minutes=m), "s": 0} for m in mins]
    n = [SP.tilt(games(0, 10, third))["after_2loss"]["n"] for third in (25, 26)]
    check(n == [1, 0], f"tilt: the next game counts when started within 15 minutes, not 16 ({n})")
    rows = SP.sessions(games(*range(0, 35, 5)))["rows"]
    check([(r["game"], r["n"]) for r in rows] == [(1, 1), (2, 1), (3, 1), (4, 1), (5, 3)], f"sessions: the 5th game and later share a row ({[r['n'] for r in rows]})")

    def won(best):
        m = NS(move_number=5, ply=9, win_after=best, move_type="Quiet", game_phase="Opening", severity="Good", accuracy=90)
        review = NS(moves=[m], opp_moves=[], raw=[], player_color="White")
        return SP.skills([{"review": review, "game": {"outcome": "win"}}], [])["skills"]["Converting"]["n"]
    n = [won(79.9), won(80.0)]
    check(n == [0, 1], f"Converting counts a game from 80% win chance ({n})")


def mates():
    op = lambda pgn, me, res: SP.skills([{"review": run(pgn, me), "game": {"outcome": res}}], [])["skills"]["Opening"]
    o = op(MATE12, "White", "win")
    check((o["score"], o["n"]) == (100, 1), f"Opening skill: mating on your 12th move counts as a good opening ({o})")
    o = op(SCHOLAR, "White", "win")
    check(o["n"] == 0, f"Opening skill: a game won on move 4 has no 12th move to judge ({o})")
    o = op(MATE12, "Black", "loss")
    check(o["n"] == 0, f"Opening skill: mated before your 12th move: nothing to judge ({o})")


def current():
    print("2e2. insights agree with the Library after a change")

    def pgn(n, white, black, clock=""):
        return parse_games(f'[Event "cur{n}"]\n[Site "cur{n}"]\n[White "{white}"]\n[Black "{black}"]\n[Result "1-0"]\n[Date "2026.09.{n:02d}"]\n'
                           f'[TimeControl "600"]\n\n1. e4 {clock}e5 2. Nf3 1-0')[0]
    for g in store.list_games():
        store.delete_game(g["id"])
    me = {"chesscom_user": "me", "lichess_user": ""}
    gid = store.add_game(pgn(1, "stranger", "me"), me)[0]
    later = store.add_game(pgn(2, "newname", "other"), me)[0]
    bot = store.add_game(pgn(3, "me", "Maia 1500"), me)[0]
    with store.db() as con:
        con.execute("UPDATE games SET source = 'maia' WHERE id = ?", (bot,))
    review = analyze_game(pgn(1, "stranger", "me"), SF, "Black", 1200, Thresholds(), depth=6, threads=1)
    store.set_settings({"chesscom_user": "me", "insights_include_maia": False})
    with server() as (api, _, _, _):
        def seen():
            p = api("GET", "/api/profile?days=3650")[1]
            c = p["periods"]["current"]
            return c["games"], c["score"], c["analysed"], p["analysed"]["all"]
        check(seen() == (1, 0, 0, 0), f"one game of mine, lost as Black ({seen()})")
        api("POST", f"/api/games/{gid}/side", {"color": "White"})
        check(api("GET", f"/api/games/{gid}")[1]["outcome"] == "win" and seen() == (1, 100, 0, 0), f"after switching sides Insights says win too ({seen()})")
        store.save_review(gid, review)
        check(seen()[2:] == (1, 1), f"after an analysis ({seen()})")
        with store.db() as con:
            con.execute("DELETE FROM reviews WHERE game_id = ?", (gid,))
        check(seen()[2:] == (0, 0), f"after a review is deleted ({seen()})")
        api("POST", "/api/settings", {"chesscom_user": "newname"})
        check(seen()[0] == 2, f"after a changed username gives a game its side ({seen()})")
        api("POST", "/api/settings", {"insights_include_maia": True})
        check(seen()[0] == 3, f"Maia games counted when the setting is turned on ({seen()})")
        api("POST", "/api/settings", {"insights_include_maia": False})
        check(seen()[0] == 2, f"...and left out when it is off ({seen()})")
    check([g["mine"] for g in SP._all_games() if g["id"] == later] == [[]], "no clock in this game yet")
    store.delete_games([later], remember=False)
    store.add_game(pgn(2, "newname", "other", "{[%clk 0:09:00]} "), {**me, "chesscom_user": "newname"})
    check([g["mine"] for g in SP._all_games() if g["id"] == later] == [[540.0]], "the same game imported again with clocks: the new clocks are read")
