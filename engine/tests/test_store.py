import json
import os
import re
import sqlite3
import threading
import time

import importer
import store
from chess_analysis import Thresholds, analyze_game, parse_games
from harness import SAMPLE_PGN, SCHOLAR, SF, check, run, server
from payload import clock_limits, clock_report


def test():
    print("2. store")
    g1 = parse_games('[Event "x"]\n[Link "https://www.chess.com/game/live/42?move=0"]\n[White "Me"]\n[Black "Opp"]\n[Result "1-0"]\n\n' + SCHOLAR)[0]
    gid, new = store.add_game(g1, {"chesscom_user": "me", "lichess_user": ""})
    check(gid == "chesscom:42" and new, "chess.com Link header gives a stable id")
    _, again = store.add_game(g1, {"chesscom_user": "me", "lichess_user": ""})
    check(not again and store.count_games() == 1, "importing the same game twice is a no-op")
    g = store.get_game(gid)
    check(g["player_color"] == "White" and g["opponent"] == "Opp" and g["outcome"] == "win", "my side / opponent / outcome from username (case-insensitive)")
    g2 = parse_games("1. d4 d5 2. c4 e6")[0]
    gid2, _ = store.add_game(g2, store.get_settings())
    check(gid2.startswith("pgn:") and store.get_game(gid2)["player_color"] is None, "unknown side stays empty")
    s = store.set_settings({"rating": 1300, "puzzles_per_day": 15, "bogus": 1})
    check(s["rating"] == 1300 and s["puzzles_per_day"] == 15 and "bogus" not in s and s["puzzles_include_opponent"] is True, "settings: saved, defaults, unknown keys ignored")
    rv = analyze_game(g1, SF, "White", 1200, Thresholds(), depth=8, threads=1)
    store.save_review(gid, rv)
    check(store.get_game(gid)["analysed"] and store.load_review(gid, Thresholds()) is not None, "review saved and reloaded")
    th = dict(store.get_settings()["thresholds"]); th["inaccuracy_pp"] = 0.5; th["mistake_pp"] = 0.6; th["blunder_pp"] = 0.7
    store.set_settings({"thresholds": th})
    check(store.get_game(gid)["blunders"] >= 1, "changing thresholds recomputes the cached Library numbers")
    store.set_settings({"thresholds": json.loads(json.dumps(store.DEFAULT_SETTINGS["thresholds"]))})

    v2games = parse_games(SAMPLE_PGN)
    v2rv = analyze_game(v2games[2], SF, "White", 1200, Thresholds(), depth=6, threads=1)
    L = clock_limits(600)
    check(L["budget"] == 15 and L["quick"] == 5 and L["long"] == 45 and L["low"] == 60, "10+0: 15 s a move, snap under 5 s, long think over 45 s, low under 60 s")
    L = clock_limits(180, 2)
    check(abs(L["budget"] - 6.5) < 1e-9 and abs(L["quick"] - 6.5 / 3) < 1e-9 and L["low"] == 26, "3+2: the increment counts in the budget")
    check(clock_limits(600, 0, 30)["quick"] > clock_limits(600, 0, 40)["quick"], "shorter typical games give a bigger per-move budget")
    cr = clock_report(v2rv)
    check(cr and cr["tc"] == "10 minutes each, no increment" and cr["quick"] == 5 and cr["me"]["used"] > 0 and cr["opp"] and cr["notes"], "clock report for both sides of a 10+0 game")
    check(clock_report(run(SCHOLAR, "White")) is None, "no clock report without clocks")
    gv2, _ = store.add_game(v2games[2], store.get_settings())
    store.save_review(gv2, v2rv)
    check(gv2.startswith("chesscom:100000000001") and store.get_game(gv2)["analysed"], "a chess.com game keeps its chess.com id and analysis")
    store.set_settings({"chesscom_user": "TestPlayer"})
    one_way_to_write(rv)
    schema_once()
    settings_checked()
    delete_cleans_up()


def one_way_to_write(rv):
    print("2. one way to write")
    real, opened = store.connect, []

    def watched():
        opened.append(store._lock._is_owned())
        return real()
    store.connect = watched
    try:
        g = parse_games("1. c4 e5 2. g3")[0]
        gid, _ = store.add_game(g, store.get_settings())
        store.save_review(gid, rv)
        check(opened and all(opened), "add_game and save_review open the database only while holding the lock")
        del opened[:]
        importer.import_text("\n\n".join(f'[White "p{i}"]\n[Black "q"]\n\n1. e4 e5 2. Nf3 Nc6 3. a{i % 2 + 3} *' for i in range(5))
                             + '\n\n[White "x"]\n[Black "y"]\n\n1. h4 *')
        check(len(opened) <= 2, f"a paste of 6 games is added in one transaction ({len(opened)} connections)")
    finally:
        store.connect = real
    stop, errs, slow = time.time() + 3, [], []

    def timed(fn):
        while time.time() < stop:
            t = time.time()
            try:
                fn()
            except Exception as e:
                errs.append(repr(e))
            if time.time() - t > 3:
                slow.append(round(time.time() - t, 1))
    ts = [threading.Thread(target=timed, args=(f,)) for f in (lambda: store.add_game(g, store.DEFAULT_SETTINGS),
                                                                lambda: store.get_meta("x"), lambda: store.get_meta("x"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check(not errs and not slow, f"3 s of saves against two readers: no error, no call over 3 s ({errs[:2]} {slow[:3]})")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    calls = {}
    for root, dirs, files in os.walk(here):
        dirs[:] = [d for d in dirs if d not in (".venv", "tests", "__pycache__")]
        for f in files:
            if f.endswith(".py"):
                path = os.path.join(root, f)
                n = len(re.findall(r"sqlite3\.connect\(|\bconnect\(\)", open(path).read()))
                if n:
                    calls[os.path.relpath(path, here)] = n
    check(calls == CONNECT_CALLERS, f"only these open the database: {calls}")


def schema_once():
    print("2. schema set up once")
    store.count_games()
    other = sqlite3.connect(store.db_path())
    other.execute("BEGIN IMMEDIATE")
    t = time.time()
    try:
        store.get_meta("x")
        store.list_games()
        err = None
    except sqlite3.OperationalError as e:
        err = e
    other.rollback()
    other.close()
    check(err is None and time.time() - t < 0.5, f"a read while another connection holds the write lock succeeds at once ({err}, {time.time() - t:.2f} s)")
    old = os.path.join(store.data_dir(), "old")
    os.makedirs(old)
    con = sqlite3.connect(os.path.join(old, "chess.sqlite"))
    con.executescript("CREATE TABLE games (id TEXT PRIMARY KEY, source TEXT NOT NULL, url TEXT, imported_at REAL NOT NULL, played_at TEXT, white TEXT, black TEXT, "
                      "white_elo INTEGER, black_elo INTEGER, result TEXT, time_control TEXT, tc_category TEXT, eco TEXT, opening TEXT, player_color TEXT, n_plies INTEGER, pgn TEXT NOT NULL);"
                      "CREATE TABLE reviews (game_id TEXT PRIMARY KEY, analysed_at REAL NOT NULL, player_color TEXT NOT NULL, depth INTEGER, engine TEXT, maia_used INTEGER, "
                      "review_json TEXT NOT NULL, accuracy REAL, blunders INTEGER, mistakes INTEGER, inaccuracies INTEGER, missed INTEGER);"
                      "CREATE TABLE puzzles (id TEXT PRIMARY KEY, game_id TEXT NOT NULL, ply INTEGER NOT NULL, fen TEXT NOT NULL, color TEXT NOT NULL, prev_fen TEXT, last_uci TEXT, "
                      "source TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'tactic', solution TEXT NOT NULL, solution_san TEXT NOT NULL, motif TEXT, severity TEXT, played_san TEXT, "
                      "label TEXT, win_gap REAL, from_retry INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, due TEXT, interval REAL NOT NULL DEFAULT 0, ease REAL NOT NULL DEFAULT 2.5, "
                      "reps INTEGER NOT NULL DEFAULT 0, lapses INTEGER NOT NULL DEFAULT 0, last_result TEXT, last_at REAL);")
    con.close()
    here = store.data_dir()
    os.environ["CHESS_REVIEW_DATA"] = old
    try:
        store.count_games()
        with store.db() as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            cols = {t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")} for t in ("reviews", "puzzles", "games", "repertoire")}
            version = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    finally:
        os.environ["CHESS_REVIEW_DATA"] = here
    check({"opp_accuracy", "brilliant", "great", "version"} <= cols["reviews"] and "why" in cols["puzzles"] and "okey" in cols["games"]
          and {"opening", "source"} <= cols["repertoire"] and version, "an old database gets the late columns and the meta row")
    check({"convert_drills", "pattern_cases", "review_log", "rep_lines", "op_moves", "study_openings"} <= tables, "every module's tables are set up with the store's")


SCREEN_SENDS = [
    {"chesscom_user": "me", "lichess_user": ""}, {"rating": 400}, {"rating": 3000}, {"rating": 1200}, {"rating_auto": False}, {"rating_auto": True},
    {"rating_tc": "blitz"}, {"theme": "latte", "follow_palette": False}, {"follow_palette": True}, {"pieces": "alpha"}, {"board": "blue"},
    {"tips_seen": []}, {"tips_seen": ["library", "review"]}, {"sidebar_collapsed": True}, {"depth": 8}, {"depth": 30}, {"threads": 1}, {"threads": 16},
    {"hash_mb": 16}, {"hash_mb": 4096}, {"use_maia": False}, {"probe_threats": False}, {"puzzles_per_day": 1}, {"puzzles_per_day": 100},
    {"convert_per_day": 0}, {"convert_per_day": 30}, {"puzzles_include_opponent": False}, {"puzzle_judgement": False}, {"puzzle_clock": True},
    {"insights_include_maia": True}, {"new_lines_per_day": 0}, {"new_lines_per_day": 50}, {"learn_depth": 1}, {"learn_depth": 5},
    {"explorer_lookup": True}, {"explorer_token": "lip_abc"}, {"coach_ollama": True}, {"coach_model": "gemma3:4b"}, {"coach_model": ""},
    {"thresholds": {"inaccuracy_pp": 5, "mistake_pp": 10, "blunder_pp": 20, "missed_opportunity_cp": 150, "missed_still_ok_cp": -50, "opening_ply": 20,
                    "endgame_material": 14, "winning_cp": 100, "threat_cp": 150, "tactical_swing_cp": 300, "great_pp": 20, "great_max_win": 95,
                    "brilliant_sac": 2, "brilliant_max_win": 90}},
    {"thresholds": {**store.DEFAULT_SETTINGS["thresholds"], "inaccuracy_pp": 7.5, "missed_still_ok_cp": 0}},
    {"stockfish_path": "/opt/homebrew/bin/stockfish", "lc0_path": "", "maia_dir": "", "book_path": ""}, {"restore_deleted": True},
    {"plan_minutes": 0}, {"plan_minutes": 60}, {"plan_minutes": 360}, {"plan_minutes": 15}, {"plan_minutes": 3000},
    {"sync_window": "since"}, {"sync_since": "2024-01-01"}, {"sync_window": "all"}, {"sync_tcs": ["blitz", "rapid"]}, {"sync_tcs": []},
    {"sync_opp_min": None}, {"sync_opp_min": 1000}, {"sync_opp_max": 2000}, {"sync_opp_max": None}, {"live_strength": "high"},
    {"export_lines": False, "export_comments": True}, {"play_maia_band": 1500, "play_clock": "10+0"}, {"play_clock": "none"},
    {"ratings": {}, "rating_used": 1200, "bogus": 1},
]
BAD = [{"thresholds": {"blunder_pp": "20"}}, {"thresholds": [1]}, {"thresholds": {"blunder_pp": None}}, {"depth": "abc"}, {"rating": "abc"},
       {"tips_seen": 5}, {"tips_seen": [1]}, {"rating_auto": 1}, {"theme": 3}, {"depth": 50}, {"depth": 12.5}, {"puzzles_per_day": 0},
       {"plan_minutes": 5000}, {"sync_opp_min": "1000"}, {"depth": True}, {"chesscom_user": None}]


def settings_checked():
    print("2. settings checked at the edge")
    here = store.data_dir()
    os.environ["CHESS_REVIEW_DATA"] = os.path.join(here, "settings")
    try:
        with server() as (api, proc, line, base):
            before = api("GET", "/api/settings")[1]
            answers = [api("POST", "/api/settings", b)[0] for b in BAD]
            after = api("GET", "/api/settings")[1]
            check(answers == [400] * len(BAD) and after == before, f"each bad value is refused with 400 and nothing is stored ({answers})")
            ok = [(b, api("POST", "/api/settings", b)) for b in SCREEN_SENDS]
            check(all(r[0] == 200 for _, r in ok), f"every value the screens send is accepted ({[b for b, r in ok if r[0] != 200][:3]})")
            last = api("GET", "/api/settings")[1]
            check(last["thresholds"]["inaccuracy_pp"] == 7.5 and last["sync_opp_max"] is None and last["play_clock"] == "none", "and is stored")
        with store.db() as con:
            con.execute("DELETE FROM settings")
            con.executemany("INSERT INTO settings VALUES (?, ?)", [(k, json.dumps(v)) for b in [BAD[1]] + BAD[3:6] + BAD[7:9] for k, v in b.items()])
        s = store.get_settings()
        check(s["thresholds"] == store.DEFAULT_SETTINGS["thresholds"] and s["rating"] == 1200 and s["depth"] == 16 and s["tips_seen"] == []
              and s["rating_auto"] is True and isinstance(store.my_rating(), int), "stored values of the wrong type are ignored")
        with server() as (api, proc, line, base):
            st = api("GET", "/api/settings")[0]
            fix = api("POST", "/api/settings", {"thresholds": {**store.DEFAULT_SETTINGS["thresholds"], "blunder_pp": 25}, "rating": 1500})[0]
            got = api("GET", "/api/settings")[1]
        check(line[:1] == ["LISTENING"] and st == 200 and fix == 200 and got["thresholds"]["blunder_pp"] == 25 and got["rating"] == 1500,
              "a database holding bad values starts and is repaired from the screen")
    finally:
        os.environ["CHESS_REVIEW_DATA"] = here


KEEP_ON_DELETE = {"variations", "review_log"}


def delete_cleans_up():
    print("2. deleting a game removes what belongs to it")
    gid, _ = store.add_game(parse_games('[White "del"]\n[Black "me"]\n\n1. e4 e5 2. Qh5 Nc6 *')[0], store.get_settings())
    with store.db() as con:
        tables = [t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                  if "game_id" in {r[1] for r in con.execute(f"PRAGMA table_info({t})")}]
        for t in tables:
            cols = [r for r in con.execute(f"PRAGMA table_info({t})") if r[1] == "game_id" or (r[3] and r[4] is None and not r[5])]
            con.execute(f"INSERT OR IGNORE INTO {t} ({','.join(c[1] for c in cols)}) VALUES ({','.join('?' * len(cols))})",
                        [gid if c[1] == "game_id" else (0 if "INT" in c[2] or "REAL" in c[2] else f"{gid}:x") for c in cols])
    store.delete_games([gid])
    with store.db() as con:
        left = {t: con.execute(f"SELECT COUNT(*) FROM {t} WHERE game_id = ?", (gid,)).fetchone()[0] for t in tables}
    check(len(tables) >= 12 and all(n == 0 for t, n in left.items() if t not in KEEP_ON_DELETE)
          and all(left[t] == 1 for t in KEEP_ON_DELETE), f"every table with a game_id is emptied for that game, saved lines and history stay {left}")
    real = list(store.GAME_TABLES)
    store.GAME_TABLES.append(("convert_drils", "game_id"))
    try:
        store.delete_games(["pgn:none"])
        hidden = True
    except sqlite3.OperationalError:
        hidden = False
    finally:
        store.GAME_TABLES[:] = real
    check(not hidden, "a misspelt table is an error, not skipped")
    import convert
    with store.db() as con:
        con.execute("INSERT INTO convert_drills (id, game_id, ply, fen, color, created) VALUES ('gone:5', 'gone', 5, 'x', 'White', 0)")
        con.execute("INSERT INTO convert_scan VALUES ('gone', 's')")
    convert.scan()
    with store.db() as con:
        n = con.execute("SELECT COUNT(*) FROM convert_drills WHERE game_id = 'gone'").fetchone()[0] + con.execute("SELECT COUNT(*) FROM convert_scan WHERE game_id = 'gone'").fetchone()[0]
    check(n == 0, "drills already orphaned are removed at the next scan")


CONNECT_CALLERS = {"store.py": 4, "backup.py": 3}
