import dataclasses
import datetime as _dt
import shutil
import time

import chess
import chess.engine

import convert
import opponents as OPP
import plan as PLN
import practical as PRA
import store
from chess_analysis import Thresholds, analyze_game, parse_games
from harness import MATE12, SF, check, library


def where_drills_start():
    base = analyze_game(parse_games(MATE12)[0], SF, "Black", 1200, Thresholds(), depth=1, threads=1)
    got = {}
    for name, me, cps in (("move 7 is too early", "Black", {7: 900, 8: 300}), ("+2.99 is not enough", "Black", {8: 299, 9: 300}),
                          ("a game you won", "White", {8: 900})):
        pgn = f'[Site "drill {name}"]\n[White "a"]\n[Black "b"]\n[Result "1-0"]\n\n{MATE12}'
        gid, _ = store.add_game(parse_games(pgn)[0], store.get_settings())
        store.set_player_color(gid, me)
        raw = [dataclasses.replace(p, cp_before=cps.get(p.move_number, 0), mate_before=None) for p in base.raw]
        store.save_review(gid, dataclasses.replace(base, player_color=me, raw=raw))
        convert.scan()
        with store.db() as con:
            r = con.execute("SELECT ply FROM convert_drills WHERE game_id = ?", (gid,)).fetchone()
        got[name] = (r["ply"] + 1) // 2 if r else None
        store.delete_games([gid])
    check(got == {"move 7 is too early": 8, "+2.99 is not enough": 9, "a game you won": None}, f"where convert drills start ({got})")


def drill_rules():
    with store.db() as con:
        con.execute("INSERT INTO convert_drills (id, game_id, ply, fen, color, created) VALUES ('t:2', 't', 41, "
                    "'4k3/8/8/8/8/8/8/3QK3 w - - 0 1', 'White', 0)")
    s = convert.Session({"fen": "4k3/8/8/8/8/8/8/3QK3 w - - 0 1", "color": "White", "opp_elo": 1500})
    got = []
    for win in (59.9, 60.0, 95.0):
        s.win = win
        got.append(s.status())
    s.moves = [{"by": "you"}] * 6
    got.append(s.status())
    s.close()
    check(got == ["slipped", None, None, "won"], f"convert: slipped under 60%; won at 95% only after 6 of your moves ({got})")
    due = [convert.finish("t:2", "won")["due"] for _ in range(2)]
    day = lambda n: (_dt.date.today() + _dt.timedelta(days=n)).isoformat()
    check(due == [day(3), day(7)], f"convert: converted once, back in 3 days; twice, in 7 ({due})")
    with store.db() as con:
        con.execute("DELETE FROM convert_drills WHERE id = 't:2'")
        con.execute("DELETE FROM convert_log WHERE drill_id = 't:2'")


def failed_reply():
    s = convert.Session({"fen": "4k3/8/8/8/8/8/8/3QK3 w - - 0 1", "color": "White", "opp_elo": 1500})
    def fail(*a):
        raise chess.engine.EngineError("engine fell over")
    for label, part, calls in (("judging your move", "_win", 1), ("the reply", "_defend", 1), ("judging the reply", "_win", 2)):
        real, seen = getattr(s, part), []
        def flaky(*a, real=real, seen=seen, calls=calls):
            seen.append(1)
            return fail() if len(seen) == calls else real(*a)
        setattr(s, part, flaky)
        before, said = (s.board.fen(), len(s.board.move_stack), s.win, list(s.moves)), None
        try:
            s.play("d1d2")
        except chess.engine.EngineError as e:
            said = str(e)
        setattr(s, part, real)
        got = (s.board.fen(), len(s.board.move_stack), s.win, list(s.moves))
        check(said == "engine fell over" and got == before, f"convert: an engine failing at {label} takes your move back ({got[0]}, {len(got[3])} moves kept)")
        s.board = chess.Board(s.drill["fen"]); s.win, s.moves = before[2], []
    out = s.play("d1d2")
    check(out["you"]["uci"] == "d1d2" and out["mine"] == 1, "convert: the move taken back can be played again")
    s.close()


def test():
    library()
    print("2h. V8: convert drills, study plan, opponents, practical move")
    convert.scan()
    check(convert.scan() == 0, "convert scan: a second pass adds nothing (games scanned once)")
    with store.db() as con:
        convert.ensure(con)
        con.execute("INSERT OR REPLACE INTO convert_drills (id, game_id, ply, fen, color, start_cp, opp_elo, outcome, opponent, played_at, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    ("t:1", "t", 41, "4k3/8/8/8/8/8/8/3QK3 w - - 0 1", "White", 900, 1500, "draw", "Opp", "2026-01-01", time.time()))
    cq = convert.queue(more=True)
    check(any(d["id"] == "t:1" for d in cq["queue"]), "convert queue lists the drill")
    st0 = convert.start("t:1")
    check(st0["win"] >= 75 and st0["defender"], f"convert start: winning position ({st0['win']}%; drills start at +3, about 75%), defender {st0['defender']}")
    _eng = chess.engine.SimpleEngine.popen_uci(shutil.which("stockfish"))
    out, n = None, 0
    while n < 40:
        b = chess.Board(out["fen"] if out else st0["fen"])
        mv = _eng.play(b, chess.engine.Limit(depth=12)).move
        out = convert.move("t:1", mv.uci()); n += 1
        if out["status"]:
            break
    _eng.quit()
    check(out["status"] == "won" and out["summary"]["won"] and out["summary"]["due"], f"convert: queen vs king converted in {n} moves ({out['status']})")
    check(convert.queue()["done_today"] >= 1, "convert: done today counted")
    st1 = convert.start("t:1")
    check(convert.resign("t:1")["status"] == "gave up", "convert: giving up is recorded")
    with store.db() as con:
        rr = con.execute("SELECT reps, lapses, due FROM convert_drills WHERE id='t:1'").fetchone()
    check(rr["reps"] == 0 and rr["lapses"] == 1, "convert: a give-up resets the drill and counts a lapse")
    with store.db() as con:
        con.execute("DELETE FROM convert_drills WHERE id='t:1'"); con.execute("DELETE FROM convert_log WHERE drill_id='t:1'")
    where_drills_start()
    drill_rules()
    failed_reply()
    store.set_settings({"plan_minutes": None})
    check(PLN.build() == {"enabled": False, "asked": False}, "plan: not asked yet")
    store.set_settings({"plan_minutes": 0})
    check(PLN.build() == {"enabled": False, "asked": True}, "plan: 0 switches it off")
    store.set_settings({"plan_minutes": 120})
    pb = PLN.build()
    check(pb["enabled"] and len(pb["parts"]) == 4 and abs(sum(x["minutes"] for x in pb["parts"]) - 120) <= 2, f"plan: 2 hours split four ways ({[x['minutes'] for x in pb['parts']]})")
    _g0 = store.list_games()[0]["id"]
    before = next(x for x in pb["parts"] if x["key"] == "review")["done"]
    PLN.log_review(_g0); PLN.log_review(_g0)
    check(next(x for x in PLN.build()["parts"] if x["key"] == "review")["done"] == before + 1, "plan: a reviewed game counts once a day")
    store.set_settings({"plan_minutes": None})
    ol = OPP.list_opponents()
    check(isinstance(ol, list) and all(o["games"] >= 2 for o in ol), f"opponents: repeat opponents only ({len(ol)})")
    if ol:
        pr = OPP.profile(ol[0]["name"])
        check(pr["total"]["games"] == ol[0]["games"] and pr["games"], "opponents: profile matches the list")
    try:
        OPP.profile("nobody-at-all"); miss = False
    except KeyError:
        miss = True
    check(miss, "opponents: unknown name refused")
    if PRA.available():
        pp = PRA.practical("r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3")
        check(pp and pp["san"] and pp["gap"] <= 5, f"practical move: {pp and pp['san']} ({pp and pp['p']}%)")
    else:
        print("   (practical move: skipped, Maia not installed)")
