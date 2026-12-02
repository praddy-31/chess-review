import datetime as _dtm
import os
import shutil
import tempfile

import chess

import chess_analysis
import dates
import repertoire
import store
import study
import theory
from chess_analysis import parse_games
from harness import MATE12, SCHOLAR, TMP, check, library, run


def test():
    library()
    print("2d. openings tree, repertoire (V5)")
    mates()
    theory_source()
    OPG = []
    for i, (line, res) in enumerate([("1. d4 d5 2. c4 e6 3. Nc3 Nf6", "1-0")] * 10 + [("1. d4 d5 2. c4 c6 3. Nc3 Nf6", "0-1")] * 8
                                     + [("1. d4 Nf6 2. c4 g6 3. Nc3 Bg7", "1-0")] * 3 + [("1. e4 e5 2. Nf3 Nc6", "1/2-1/2")] * 2):
        pg = (f'[Event "op{i}"]\n[Site "op{i}"]\n[White "TestPlayer"]\n[Black "Opp{i}"]\n[Result "{res}"]\n[Date "2026.09.{10 + i:02d}"]\n'
              f'[TimeControl "180+2"]\n\n{line} {{[%clk 0:02:59]}} {res}')
        OPG.append(store.add_game(parse_games(pg)[0], {"chesscom_user": "TestPlayer", "lichess_user": ""})[0])
    check(len(set(OPG)) == 23, "23 opening test games stored")
    check(repertoire.movetext('1. d4 {[%clk 0:02:59.9]} 1... d5 {[%clk 0:02:58]} 2. c4!? (2. Nf3 Nf6) dxc4 1-0') == ["d4", "d5", "c4", "dxc4"],
          "move text: clocks, glyphs and side lines are skipped")
    repertoire.INDEXER.run()
    with store.db() as _c:
        check(not repertoire.INDEXER.pending(_c), "opening index is up to date after a run (analysed games included)")
    t = repertoire.tree([], "White")
    d4 = next(m for m in t["moves"] if m["san"] == "d4")
    check(d4["n"] == 21 and d4["w"] == 13 and d4["l"] == 8 and d4["score"] == 62, f"tree: 1.d4 in 21 games, 13 won, 8 lost ({d4})")
    check(t["my_turn"] and t["moves"][0]["san"] == "d4", "tree: White to move, most played first")
    t2 = repertoire.tree(["d2d4", "d7d5", "c2c4"], "White")
    check({m["san"] for m in t2["moves"] if m["n"]} == {"e6", "c6"} and any(m.get("theory_only") for m in t2["moves"]) and t2["opening"] and "Queen" in t2["opening"], f"tree after 1.d4 d5 2.c4: their replies and the opening name ({t2['opening']})")
    check(repertoire.depth_cap(1300) == 8 and repertoire.depth_cap(2100) == 12, "repertoire depth cap from rating")
    sc = repertoire.scan("White")
    check(sc["games"] >= 23 and sc["worst"] and sc["best"] and sc["best"][0]["score"] >= sc["worst"][0]["score"], f"line scan ranks lines by your score ({sc})")
    b = study.build_from_games("White", 1300)
    check(b["added"] >= 2, f"repertoire built from your games ({b})")
    cov = repertoire.coverage("White")
    check(cov["lines"] >= 2 and cov["games"] >= 12, f"coverage counts games that met the repertoire ({cov['share']}%)")
    study.set_move("White", [], "e2e4")
    cov2 = repertoire.coverage("White")
    check(cov2["left"] and cov2["left"][0]["planned"] == "e4" and cov2["left"][0]["n"] >= 12, "where you left it: 1.d4 played instead of the starred 1.e4")
    study.set_move("White", [], "d2d4")
    try:
        study.set_move("White", ["d2d4"], "d7d5"); bad = False
    except ValueError:
        bad = True
    check(bad, "starring a move when it isn't your turn is refused")
    n_before = store.count_games()
    store.delete_games(OPG[:2])
    check(store.count_games() == n_before - 2 and set(OPG[:2]) <= store.deleted_ids(), "mass delete removes games and remembers them")
    check(repertoire.tree([], "White")["moves"][0]["n"] == 19, "deleted games leave the opening tree")
    st = store.storage()
    check(st["games"] == n_before - 2 and st["deleted"] >= 2 and st["bytes"] > 0, "storage numbers")
    check(store.forget_deleted() >= 2 and not store.deleted_ids(), "forget the deleted list")
    r = theory.search("caro kann advance")
    check(r and r[0]["name"] == "Caro-Kann Defense: Advance Variation" and r[0]["san"] == ["e4", "c6", "d4", "d5", "e5"] and r[0]["side"] == "Black",
          "theory search finds an opening by name, with its moves and side")
    check(theory.search("king’s indian") and theory.search("B12"), "theory search ignores curly quotes; finds by ECO")
    lr = theory.learn("Black", r[0]["moves"], 1300)
    check(lr["added"] >= 10 and lr["theory"] >= 3 and lr["engine"] >= 1, f"learning an opening adds theory and engine moves ({lr})")
    mo = theory.my_openings("Black")
    check(mo and mo[0]["opening"].endswith("Caro-Kann Defense: Advance Variation") and mo[0]["n"] == lr["added"], "the opening is listed with its moves")
    t3 = repertoire.tree(["e2e4", "c7c6", "d2d4", "d7d5", "e4e5"], "Black")
    check(any(m["san"] == "Bf5" and m.get("theory_only") for m in t3["moves"]) and t3["rep"], "tree shows theory moves you haven't played, with your star")
    rec = theory.recent("White", 3650)
    check(rec and rec[0]["family"] and rec[0]["moves"] is not None, f"recent openings from your games ({[(x['family'], x['recent']) for x in rec][:3]})")
    check(theory.forget_opening("Black", lr["opening"]) == lr["added"] and not theory.my_openings("Black"), "an opening can be removed again")
    print("2f. opening study, line by line")
    store.set_settings({"new_lines_per_day": 3})
    sl = study.sync_lines("White")
    q = study.queue("White")
    check(sl["lines"] >= 2 and q["queue"] and all(x["mode"] == "learn" for x in q["queue"]), f"lines from the repertoire, new ones to learn ({sl})")
    check(q["queue"][0]["freq"] == max(x["freq"] for x in q["queue"]) and q["queue"][-1]["freq"] < q["queue"][0]["freq"], "the lines you meet most in your games come first")
    first = next(x for x in q["queue"] if x["san"][:4] == ["d4", "d5", "c4", "e6"])
    k = first["key"]
    r1 = study.result("White", k, True)
    r2 = study.result("White", k, True)
    r3 = study.result("White", k, True)
    check((r1["state"], r1["step"]) == ("learning", 1) and (r2["state"], r2["step"]) == ("learning", 2) and (r3["state"], r3["interval"]) == ("review", 1),
          "learn, then two same-day steps, then review in 1 day")
    pr = study.result("White", k, False, practice=True)
    check(pr["practice"] and study.queue("White", practice=True)["queue"][0]["mode"] == "practice", "practice is logged without moving the schedule")
    m1 = study.result("White", k, False)
    check((m1["state"], m1["step"]) == ("learning", 1), "a missed review goes back to the same-day steps")
    with store.db() as _c:
        _c.execute("UPDATE rep_lines SET state = 'review', ladder = 1, due = 0, learned_on = ? WHERE color = 'White' AND key = ?",
                   ((_dtm.date.today() - _dtm.timedelta(days=8)).isoformat(), k))
    lr2 = study.result("White", k, True)
    check(lr2["learned"] and lr2["interval"] == 7, "learned = a clean review 7+ days after learning; next in 7 days")
    ladder(k)
    store.set_settings({"new_lines_per_day": 1})
    q1 = study.queue("White")
    check(not [x for x in q1["queue"] if x["mode"] == "learn"] and [x for x in study.queue("White", more=1)["queue"] if x["mode"] == "learn"],
          "new lines have a daily number; 'learn more' adds some")
    store.set_settings({"new_lines_per_day": 3})
    mv = first["moves"]
    study.set_move("White", mv + ["g8f6"], "c1g5")
    with store.db() as _c:
        grown = _c.execute("SELECT * FROM rep_lines WHERE color = 'White' AND key = ?", (",".join(mv + ["g8f6", "c1g5"]),)).fetchone()
        old_gone = _c.execute("SELECT COUNT(*) FROM rep_lines WHERE color = 'White' AND key = ?", (k,)).fetchone()[0] == 0
    check(grown is not None and old_gone and grown["state"] == "review" and grown["ladder"] == 2, "a line that grows keeps its progress")
    with store.db() as _c:
        _c.execute("UPDATE rep_lines SET due = ?, learned_on = ? WHERE color = 'White' AND key = ?", (study.in_days(7), dates.today(), grown["key"]))
    study.apply_games()
    dev_pgn = (f'[Event "dev"]\n[Site "dev1"]\n[White "TestPlayer"]\n[Black "Deviant"]\n[Result "0-1"]\n[Date "{_dtm.date.today().strftime("%Y.%m.%d")}"]\n'
               '[TimeControl "180+2"]\n\n1. d4 d5 2. c4 e6 3. Nf3 Nf6 0-1')
    dev_id = store.add_game(parse_games(dev_pgn)[0], {"chesscom_user": "TestPlayer", "lichess_user": ""})[0]
    repertoire.INDEXER.run()
    moved = study.apply_games()
    with store.db() as _c:
        g2 = _c.execute("SELECT ladder, due FROM rep_lines WHERE color = 'White' AND key = ?", (grown["key"],)).fetchone()
    check(moved >= 1 and g2["ladder"] == 1 and g2["due"] <= study.in_days(3), "a game that left the line moves it one step back (7 days -> 3)")
    dv = study.deviations(3650)
    check(any(d["who"] == "you" and d["played"] == "Nf3" and d["planned"] == "Nc3" for d in dv), "deviations: you left your line in a recent game")
    ov = study.overview()
    check(ov["openings"] and sum(c["lines"] for c in ov["openings"]) >= 2 and any(c["learning"] for c in ov["openings"]), "overview: one card per opening with progress")
    check(study.level_moves(3, 1300) == 8 and study.level_moves(1, 1300) == 4 and study.level_moves(5, 1300) > 12, "line length scale around the rating")
    lr5 = theory.learn("Black", theory.search("caro kann advance")[0]["moves"], 1300, level=1)
    check(lr5["cap"] == 4 and lr5["level"] == 1 and lr5["lines"]["lines"] >= 1, f"learning at a short length ({lr5['cap']} moves)")
    lr6 = theory.learn("Black", theory.search("caro kann advance")[0]["moves"], 1300, level=1)
    check(lr6["added"] == 0, "learning the same opening again adds nothing new")
    store.delete_games(OPG + [dev_id], remember=False)
    with store.db() as _con:
        _con.execute("DELETE FROM repertoire"); _con.execute("DELETE FROM drill_log")
        _con.execute("DELETE FROM rep_lines"); _con.execute("DELETE FROM study_log"); _con.execute("DELETE FROM study_openings")
    old_drills()
    limits()


def old_drills():
    study.set_move("White", [], "e2e4")
    study.set_move("White", ["e2e4", "e7e5"], "g1f3")
    due = study.in_days(5)
    day = _dtm.date.fromtimestamp(due).isoformat()
    with store.db() as con:
        con.execute("DELETE FROM rep_lines")
        con.execute("UPDATE repertoire SET reps = 2, interval = 3, due = ?, last_result = 'solved'", (day,))
        con.execute("INSERT INTO drill_log SELECT color, epd, ?, 'solved', 0 FROM repertoire", (dates.today(),))
    study.sync_lines("White")
    with store.db() as con:
        got = [tuple(r) for r in con.execute("SELECT state, ladder, due, learned_on FROM rep_lines WHERE color = 'White'")]
    check(got == [("review", 1, study.day_start(day), dates.today())], f"old per-move drills: a drilled line starts in review, due when its moves were ({got})")
    with store.db() as con:
        con.execute("DELETE FROM repertoire"); con.execute("DELETE FROM drill_log")
        con.execute("DELETE FROM rep_lines"); con.execute("DELETE FROM study_openings")


def limits():
    caps = [repertoire.depth_cap(r) for r in (999, 1000, 1399, 1400, 1799, 1800)]
    check(caps == [6, 8, 8, 10, 10, 12], f"repertoire depth changes at 1000, 1400 and 1800 ({caps})")
    games = [("1. d4 d5 2. c4 e6", "1-0")] * 4 + [("1. d4 d5 2. c4 e6", "1/2-1/2")] * 4 + [("1. e4 c5 2. Nf3 d6", "0-1")] * 7 \
            + [("1. c4 e5 2. Nc3 Nf6", "1-0")] * 2
    for i, (line, res) in enumerate(games):
        pgn = (f'[Site "limit{i}"]\n[White "TestPlayer"]\n[Black "L{i}"]\n[Result "{res}"]\n[Date "2026.08.{i + 1:02d}"]\n'
               f'[TimeControl "1800+0"]\n\n{line} {res}')
        store.add_game(parse_games(pgn)[0], {"chesscom_user": "TestPlayer", "lichess_user": ""})
    repertoire.INDEXER.run()
    d4 = next(m for m in repertoire.tree([], "White", "classical")["moves"] if m["san"] == "d4")
    check((d4["n"], d4["w"], d4["d"], d4["score"]) == (8, 4, 4, 75), f"a draw scores half in the opening tree ({d4['score']})")
    sc = repertoire.scan("White", "classical")
    ns = sorted({c["n"] for c in sc["best"] + sc["worst"]})
    check((sc["games"], sc["min_games"], ns) == (17, 8, [8]), f"line scan: 8 games make a line, 7 don't ({sc['games']}, {ns})")
    b = study.build_from_games("White", 1300, "classical")
    first = [r for r in repertoire.rep_map("White").values()]
    check(b["floor"] == 3 and b["added"] == 2 and sorted(x[1] for x in first) == ["c4", "d4"],
          f"repertoire from games: a move needs 3 games to be followed ({b['floor']}, {b['added']}, {sorted(x[1] for x in first)})")


def ladder(k):
    def at(step, days_ago):
        with store.db() as con:
            con.execute("UPDATE rep_lines SET state = 'review', ladder = ?, learned = 0, due = 0, learned_on = ? WHERE color = 'White' AND key = ?",
                        (step, (_dtm.date.today() - _dtm.timedelta(days=days_ago)).isoformat(), k))
    at(0, 0)
    got = [study.result("White", k, True) for _ in range(7)]
    days = [g["interval"] for g in got]
    check(days == [3, 7, 16, 35, 80, 180, 180], f"clean reviews climb 3, 7, 16, 35, 80, 180 days and stay at the top ({days})")
    check(got[-1]["due"] == study.in_days(180), "the top step is due in 180 days")
    learned = []
    for ago in (6, 7):
        at(1, ago)
        learned.append(study.result("White", k, True)["learned"])
    check(learned == [False, True], f"learned only from the 7th day after learning ({learned})")
    at(2, 8)


def mates():
    for pgn, ply, name in ((SCHOLAR, 7, "move 4"), (MATE12, 23, "move 12")):
        for me in ("White", "Black"):
            ev = repertoire._evals(store.review_to_json(run(pgn, me)))
            check(ev.get(ply) == 1000, f"opening eval: White mates on {name}, reviewed as {me}: +10 for White ({ev.get(ply)})")
    ev = repertoire._evals(store.review_to_json(run("1. f3 e5 2. g4 Qh4# 0-1", "White")))
    check(ev.get(4) == -1000, f"opening eval: Black mates on move 2: -10 for White ({ev.get(4)})")



def theory_source():
    d = tempfile.mkdtemp(dir=TMP)
    src = os.path.join(d, "openings.tsv")

    def write(move, newline="\n"):
        b = chess.Board(); b.push_uci(move)
        with open(src, "w", encoding="utf-8", newline=newline) as f:
            f.write(f"# test list\n{chess_analysis.epd(b.fen())}\tA00\tTest\n")
        os.utime(src, (1_000_000, 1_000_000))

    def first_moves():
        repertoire._theory = chess_analysis._OPENINGS = None
        return [m[1] for m in repertoire.theory_tree()["kids"][repertoire.START_EPD]]

    real = repertoire.openings_path, chess_analysis.openings_path
    repertoire.openings_path = chess_analysis.openings_path = lambda: src
    try:
        write("e2e4")
        first_moves()
        shutil.copy(os.path.join(store.data_dir(), "theory-cache.json"), os.path.join(d, "theory.json"))
        write("d2d4")
        got = first_moves()
        check(got == ["d4"], f"theory: a changed opening list of the same length rebuilds the tree ({got})")
        shutil.copy(os.path.join(store.data_dir(), "theory-cache.json"), os.path.join(d, "theory.json"))
        os.remove(os.path.join(store.data_dir(), "theory-cache.json"))
        write("d2d4", "\r\n")
        first_moves()
        check(not os.path.exists(os.path.join(store.data_dir(), "theory-cache.json")),
              "theory: the shipped tree still serves a Windows checkout (CRLF line ends)")
    finally:
        repertoire.openings_path, chess_analysis.openings_path = real
        repertoire._theory = chess_analysis._OPENINGS = None
