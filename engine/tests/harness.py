import atexit
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="chess-review-test-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)


def use_data(path):
    os.environ["CHESS_REVIEW_DATA"] = path
    os.environ["CHESS_REVIEW_PALETTE_DIR"] = os.path.join(path, "palette")


use_data(TMP)

import engines  # noqa: E402
import patterns  # noqa: E402
import store    # noqa: E402
from chess_analysis import Thresholds, analyze_game, load_pgn_text, parse_games  # noqa: E402

SF = os.environ.get("STOCKFISH") or engines.find("stockfish")
SCHOLAR = "1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0"
MATE12 = ("1. e4 e5 2. a3 a6 3. b3 b6 4. h3 h6 5. a4 a5 6. Nc3 Nc6 7. Nb1 Nb8 8. Rh2 Rh7 9. Rh1 Rh8 "
          "10. Bc4 Nc6 11. Qh5 Nf6 12. Qxf7# 1-0")
with open(os.path.join(HERE, "tests", "sample_games.pgn")) as _f:
    SAMPLE_PGN = _f.read()

FAKE_LC0 = os.path.join(TMP, "fake_lc0")
with open(FAKE_LC0, "w") as _f:
    _f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.join(HERE, "tests", "fake_lc0.py")}" "$@"\n')
os.chmod(FAKE_LC0, 0o755)
os.environ["FAKE_LC0_MODE"] = "ok"

failures = []
called = set()


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


def run(pgn, color, **kw):
    g = parse_games(load_pgn_text(pgn))[0]
    return analyze_game(g, SF, color, 1200, Thresholds(), depth=10, threads=1, **kw)


def library():
    seed, target = os.path.join(TMP, "seed-library"), os.environ["CHESS_REVIEW_DATA"]
    if not os.path.isdir(seed):
        use_data(seed)
        me = parse_games('[Event "x"]\n[Link "https://www.chess.com/game/live/42?move=0"]\n[White "Me"]\n[Black "Opp"]\n[Result "1-0"]\n\n' + SCHOLAR)[0]
        gid, _ = store.add_game(me, {"chesscom_user": "me", "lichess_user": ""})
        store.add_game(parse_games("1. d4 d5 2. c4 e6")[0], store.get_settings())
        store.set_settings({"rating": 1300})
        store.save_review(gid, analyze_game(me, SF, "White", 1200, Thresholds(), depth=8, threads=1))
        sample = parse_games(SAMPLE_PGN)[2]
        review = analyze_game(sample, SF, "White", 1200, Thresholds(), depth=6, threads=1)
        sid, _ = store.add_game(sample, store.get_settings())
        store.save_review(sid, review)
        store.set_settings({"chesscom_user": "TestPlayer"})
        patterns.build()
        use_data(target)
    shutil.copytree(seed, target, dirs_exist_ok=True)


def client(base):
    def api(method, path, body=None, token="T"):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"X-Token": token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, out = r.status, json.loads(r.read())
            called.add((method, path.split("?")[0]))
            return status, out
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    return api


@contextlib.contextmanager
def server():
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), "--token", "T", "--parent-pipe"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=dict(os.environ))
    try:
        line = proc.stdout.readline().split()
        base = f"http://127.0.0.1:{int(line[1])}"
        yield client(base), proc, line, base
    finally:
        if proc.poll() is None:
            proc.stdin.close()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
