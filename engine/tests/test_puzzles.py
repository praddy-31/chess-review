from types import SimpleNamespace as _NS

import chess

import dates
import puzzles
import store
from chess_analysis import Thresholds, analyze_game, parse_games
from harness import SF, check, library


def _row(pid):
    with store.db() as con:
        return con.execute("SELECT * FROM puzzles WHERE id = ?", (pid,)).fetchone()


def test():
    library()
    print("2c. puzzles (V4)")
    TRAP = ('[Event "t"]\n[White "TestPlayer"]\n[Black "Trapper"]\n[Result "0-1"]\n\n'
            "1. e4 e5 2. Nf3 Nc6 3. Bc4 Nd4 4. Nxe5 Qg5 5. Nxf7 Qxg2 6. Rf1 Qxe4+ 7. Be2 Nf3# 0-1")
    gt = parse_games(TRAP)[0]
    gtid, _ = store.add_game(gt, {"chesscom_user": "TestPlayer", "lichess_user": ""})
    store.save_review(gtid, analyze_game(gt, SF, "White", 1200, Thresholds(), depth=12, threads=1))
    added = puzzles.scan()
    pq = puzzles.queue()
    mine_p = [p for p in pq["queue"] if p["source"] == "mine"]
    check(added >= 1 and mine_p, f"puzzles built from my errors in an analysed game ({added})")
    check(all(p["color"] == "White" for p in mine_p) and all(len(p["solution"]) % 2 == 1 for p in pq["queue"]),
          "my puzzles are played as my side; every solution ends on the solver's move")
    check(puzzles.scan() == 0, "scanning again adds nothing")
    check(all(p["why"] and p["why"]["line"] and p["why"]["best"] for p in pq["queue"]), "every puzzle carries its line and a why line")
    check(all(p["why"]["played"] and p["why"]["played"]["text"] for p in mine_p if p["kind"] == "tactic"), f"my tactic puzzles say what my game move allowed ({[(p['label'], p['played_san'], p['why']['played']) for p in mine_p if p['kind'] == 'tactic'][:2]})")
    store.set_settings({"puzzles_per_day": 1})
    check(len(puzzles.queue()["queue"]) == 1 and len(puzzles.queue(more=True)["queue"]) == pq["new_count"], "the daily queue respects puzzles per day (and 'keep going')")
    p0 = pq["queue"][0]
    r = puzzles.record(p0["id"], "solved", 0)
    check(r["interval"] == 1 and r["due"] > dates.today(), "solved: comes back tomorrow at first")
    check(puzzles.queue()["done_today"] == 1 and not puzzles.queue()["queue"], "done for today after 1 of 1")
    r = puzzles.record(p0["id"], "solved", 0)
    check(r["interval"] == 3, "solved again: 3 days")
    e0 = _row(p0["id"])["ease"]
    r = puzzles.record(p0["id"], "failed", 0)
    check(r["interval"] == 1, "failed: back to tomorrow")
    e1 = _row(p0["id"])["ease"]
    check(abs(e0 - 2.7) < 1e-9 and abs(e1 - 2.5) < 1e-9, f"two clean solves raise the ease to 2.7, a miss takes off 0.2 ({e0}, {e1})")
    got = []
    for result in ("solved", "failed"):
        r = puzzles.record(p0["id"], result, 2)
        w = _row(p0["id"])
        got.append((r["interval"], round(w["ease"], 2), w["reps"], w["lapses"]))
    check(got == [(1, 2.35, 1, 1), (1, 2.15, 0, 2)], f"with hints: a solve is seen again soon; a miss after hints is still a miss ({got})")
    store.set_settings({"puzzles_per_day": 10, "puzzles_include_opponent": False})
    check(all(p["source"] == "mine" or p["from_retry"] for p in puzzles.queue(more=True)["queue"]), "opponent puzzles can be switched off")
    store.set_settings({"puzzles_include_opponent": True})
    sol = puzzles._solution("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", ["Rd8#"], 1)
    check(sol == (["d1d8"], ["Rd8#"]), "a mate in 1 is a one-move puzzle")
    sol = puzzles._solution(chess.STARTING_FEN, ["e4", "e5", "Nf3", "Nc6"], None)
    check(len(sol[0]) == 1, "a quiet follow-up is not part of the solution")
    vid = puzzles.save_variation("my idea", chess.STARTING_FEN, ["e2e4", "e7e5"])
    check(puzzles.variations()[0]["san"] == ["e4", "e5"], "variations saved with their moves")
    puzzles.delete_variation(vid)
    store.delete_game(gtid)
    check(not [p for p in puzzles.queue(more=True)["queue"] if p["game_id"] == gtid], "deleting a game removes its puzzles")

    _pq = puzzles.queue(more=True)["queue"]
    if _pq:
        _pid = _pq[0]["id"]
        _r = puzzles.record(_pid, "slow", 0, judged=True)
        check(_r["result"] == "solved" and _r["interval"] <= 3, "puzzles: over the clock counts as solved but comes back sooner")
        check(puzzles.queue()["judgement"]["right"] >= 1, "puzzles: 'one move or several?' guesses are counted")
        check(all("budget" in x for x in _pq), "puzzles: each carries its clock budget")

    print("2i. puzzles: a forced mate is one answer (win chance saturates at mate)")
    _mfen = "2q2rk1/p4rp1/3R4/2PB1p1p/2P3nP/PPQ3P1/1B6/4R1K1 w - - 0 33"
    _b = chess.Board(_mfen); _b.push_san("Rg6")
    _pl = _NS(best_line_san=["Qxg7#"], best_uci="c3g7", second_cp=602, second_mate=None, played_uci="d6g6", played_san="Rg6",
              cp_before=None, mate_before=1, fen_before=_mfen, color="White", ply=65, move_number=33, fen_after=_b.fen(),
              refutation_san=["Qxc5+"], cp_after=830, mate_after=None)
    _c = puzzles._candidate(_pl, _NS(severity="Mistake"), "mine", "t")
    check(_c and _c["kind"] == "tactic" and _c["solution_san"] == ["Qxg7#"], f"mate in 1 vs +6 is a one-answer puzzle ({_c and _c['kind']})")
    _pl2 = _NS(**{**vars(_pl), "second_cp": None, "second_mate": 1})
    check(puzzles._candidate(_pl2, _NS(severity="Mistake"), "mine", "t")["kind"] == "better", "two moves that mate at once: several answers")
    _pl3 = _NS(**{**vars(_pl), "second_cp": None, "second_mate": 3})
    check(puzzles._candidate(_pl3, _NS(severity="Mistake"), "mine", "t")["kind"] == "tactic", "a slower mate doesn't make it several answers")
