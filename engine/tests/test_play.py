import io
import os
import urllib.parse

import chess
import chess.pgn

import play as PLY
import store
from harness import FAKE_LC0, check, library, server


def test():
    library()
    print("3. HTTP API: Play")
    with server() as (api, proc, line, base):
        os.makedirs(os.path.join(store.data_dir(), "maia"), exist_ok=True)
        open(os.path.join(store.data_dir(), "maia", "maia-1500.pb.gz"), "w").close()
        api("POST", "/api/settings", {"lc0_path": FAKE_LC0, "maia_dir": os.path.join(store.data_dir(), "maia")})
        code, po = api("GET", "/api/play")
        check(code == 200 and po["available"] and po["bands"] == [1500] and po["band"] == 1500, f"Play: finds lc0 and the Maia 1500 net ({po})")
        check(PLY.parse_clock("10+5") == (600, 5) and PLY.parse_clock("none") is None and PLY.parse_clock("x+y") is None, "Play: clock specs")
        n_before = len(api("GET", "/api/games")[1]["games"])
        code, g1 = api("POST", "/api/play/start", {"band": 1500, "color": "Black", "clock": "none"})
        check(code == 200 and g1["color"] == "Black" and g1["maia"] and len(g1["moves"]) == 1, "Play as Black: Maia moves first")
        check(api("POST", f"/api/play/{g1['id']}/move", {"uci": "a1a8"})[0] == 400, "Play: an illegal move is refused")
        import random as _r
        b, last = chess.Board(g1["fen"]), None
        for _ in range(400):
            code, last = api("POST", f"/api/play/{g1['id']}/move", {"uci": _r.choice(list(b.legal_moves)).uci()})
            if code != 200 or last["over"]:
                break
            b = chess.Board(last["fen"])
        over = (last or {}).get("over") or {}
        check(code == 200 and over.get("game_id") and over["result"] in ("1-0", "0-1", "1/2-1/2"), f"Play: a game runs to its end ({over.get('termination')})")
        gg = store.get_game(over.get("game_id", "")) or {}
        check(gg.get("source") == "maia" and gg.get("player_color") == "Black" and gg.get("black") != "Maia 1500" and gg.get("white") == "Maia 1500",
              "Play: the game is in the Library as vs Maia, your side known")
        check(not gg.get("analysed") and len(api("GET", "/api/games")[1]["games"]) == n_before + 1, "Play: saved, not analysed")
        check(api("POST", f"/api/play/{g1['id']}/move", {"uci": "e2e4"})[0] == 404, "Play: a finished game takes no more moves")
        check(all(x["id"] != gg.get("id") for x in store.list_games(record_only=True)) and any(x["id"] == gg.get("id") for x in store.list_games()),
              "Maia games stay out of Insights' games, not out of the Library")
        store.set_settings({"insights_include_maia": True})
        check(any(x["id"] == gg.get("id") for x in store.list_games(record_only=True)), "...unless Settings counts them")
        store.set_settings({"insights_include_maia": False})
        code, g2 = api("POST", "/api/play/start", {"band": 1500, "color": "White", "clock": "1+0"})
        code, r2 = api("POST", f"/api/play/{g2['id']}/move", {"uci": "e2e4", "spent": 61})
        check(code == 200 and r2["over"] and r2["over"]["termination"] == "time" and r2["over"]["outcome"] == "loss", "Play: running out of time loses")
        pg2 = chess.pgn.read_game(io.StringIO(store.game_pgn(r2["over"]["game_id"])))
        check(pg2.headers["TimeControl"] == "60+0" and "on time" not in pg2.headers["Termination"] and "time" in pg2.headers["Termination"], "Play: the PGN says how it ended")
        code, g3 = api("POST", "/api/play/start", {"band": 1500, "color": "White", "clock": "3+2"})
        code, r3 = api("POST", f"/api/play/{g3['id']}/move", {"uci": "e2e4", "spent": 5})
        check(code == 200 and r3["clocks"]["White"] == 177.0 and r3["maia"], f"Play: your clock books the time you took plus the increment ({r3.get('clocks')})")
        code, pz = api("POST", f"/api/play/{g3['id']}/pause", {"spent": 12})
        check(code == 200 and pz["paused"] and pz["pending"] == 12 and pz["sans"][0] == "e4", "Play: Pause keeps the time you'd used on this move")
        sv = api("GET", "/api/play")[1]["saved"]
        check(sv and sv["id"] == g3["id"] and sv["moves"] == 2, "Play: the paused game is saved and offered on Play")
        gr = PLY.Game.restore(PLY._saved())
        check(len(gr.board.move_stack) == 2 and gr.pending == 12 and gr.paused and gr.left[chess.WHITE] == 177.0, "Play: a saved game rebuilds after a restart (moves, clocks, the paused move)")
        gr.close()
        code, ru = api("POST", f"/api/play/{g3['id']}/resume")
        check(code == 200 and not ru["paused"] and ru["pending"] == 12, "Play: Resume carries on")
        code, r4 = api("POST", f"/api/play/{g3['id']}/move", {"uci": [m.uci() for m in chess.Board(ru["fen"]).legal_moves][0], "spent": 15})
        check(code == 200 and r4["clocks"]["White"] == 164.0, f"Play: the move after a pause books the time before and after it ({r4.get('clocks')})")
        rz = api("POST", f"/api/play/{g3['id']}/resign")[1]
        code, om = api("GET", "/api/opponents/" + urllib.parse.quote("Maia 1500"))
        check(code == 404 and "Play lists them" in om.get("error", ""), "Play: an opponent page for Maia points to Play, not 'no games' (owner's bug)")
        check(api("GET", "/api/play")[1]["saved"] is None, "Play: a finished game is no longer offered")
        pclk = chess.pgn.read_game(io.StringIO(store.game_pgn(rz["over"]["game_id"])))
        check(pclk.headers["Termination"].endswith("resignation") and list(pclk.mainline())[0].clock() == 177.0, "Play: resigning saves the game with its clocks")
        g5 = PLY.start(1500, "White", "3+0")
        before = PLY._get(g5["id"]).state()
        real = PLY.Game.maia_move
        PLY.Game.maia_move = lambda self: (_ for _ in ()).throw(RuntimeError("Maia stopped"))
        try:
            PLY.move(g5["id"], "e2e4", 5)
            failed = False
        except RuntimeError:
            failed = True
        finally:
            PLY.Game.maia_move = real
        after = PLY._get(g5["id"]).state()
        check(failed and after == before, f"Play: when Maia fails, your move is taken back and your clock is as it was ({after['moves']}, {after['clocks']})")
        try:
            r5 = PLY.move(g5["id"], "e2e4", 5)
        except ValueError as e:
            r5 = {"you": {}, "error": str(e)}
        check(r5["you"].get("san") == "e4" and r5.get("maia") and r5["clocks"]["White"] == 175.0, f"Play: the same move then goes through ({r5.get('clocks') or r5.get('error')})")
        PLY.resign(g5["id"])
        rules()


def rules():
    gm = PLY.Game(1500, "Black", (60, 2))
    real = PLY.random.random
    gm.maia.policy = lambda board: {"e2e4": 0.96, "a2a3": 0.04}
    PLY.random.random = lambda: 0.999
    try:
        pick = gm._pick().uci()
    finally:
        PLY.random.random = real
    check(pick == "e2e4", f"Play: Maia never picks a move under 5% likely ({pick})")
    gm._book(gm.me, 61)
    check((gm.left[gm.me], gm.clocks) == (-1.0, [0.0]), f"Play: no increment once your time has run out ({gm.left[gm.me]}, {gm.clocks})")
    seen = []
    for i, u in enumerate("g1f3 g8f6 f3g1 f6g8".split() * 2, start=1):
        gm.board.push_uci(u)
        if i in (4, 8):
            seen.append(gm.ended())
    check(seen == [None, ("1/2-1/2", "repetition")], f"Play: a position seen a third time is a draw ({seen})")
    gm.close()
    got = []
    for fen in ("4k3/8/8/8/8/8/8/3QK3 w - - 0 1", "3qk3/8/8/8/8/8/8/4K3 w - - 0 1"):
        gm = PLY.Game(1500, "White", (60, 0))
        gm.board.set_fen(fen)
        gm.finish = lambda result, why: (result, why)
        PLY._SESSIONS["flag"] = gm
        got.append(PLY.flag("flag")["over"])
    check(got == [("1/2-1/2", "timeout vs insufficient material"), ("0-1", "time")],
          f"Play: your flag is a draw only when Maia could not have mated ({got})")
