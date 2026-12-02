import dataclasses
import os
import signal
import subprocess

import chess

import store
from chess_analysis import (CHESSCOM_RE, LICHESS_ID_RE, PlyData, Thresholds, _turns_the_game, classify_ply,
                            classify_review, comparable, mover_cp, parse_games, time_control_category, win_percent)
from harness import FAKE_LC0, SCHOLAR, TMP, check, run
from sacrifice import offered, sacrifice


def _children():
    out = subprocess.run(["pgrep", "-P", str(os.getpid())], capture_output=True, text=True).stdout
    return {int(x) for x in out.split()}


def test():
    print("1. analysis core")
    check(abs(win_percent(0, None) - 50) < 1e-9 and win_percent(None, 3) == 100, "win% mapping")
    wm = [win_percent(None, m) for m in (3, -3, 0)]
    check(wm == [100.0, 0.0, 0.0], f"win% with a mate on the board: giving it 100, being mated 0 ({wm})")
    ea = [mover_cp(cp, m) for cp, m in ((None, 3), (None, -3), (None, 0), (250, None), (-4000, None), (None, None))]
    check(ea == [1000, -1000, 1000, 250, -1000, None], f"eval after a move: mate for, mate against, mate given, cp capped, none ({ea})")
    cb = [comparable(cp, m) for cp, m in ((None, 2), (None, -2), (None, 0), (30, None), (None, None))]
    check(cb[0] > 30 > cb[1] and cb[2] < cb[1] and cb[3:] == [30, 0], f"eval before a move: mate for, against, already mated, cp, none ({cb})")
    rv = run(SCHOLAR, "White")
    check(rv.moves[-1].severity == "Best" and rv.moves[-1].phase == "Attack", "delivering mate is Best / Attack")
    rv = run(SCHOLAR, "Black")
    check(rv.moves[-1].severity == "Blunder", "allowing mate in 1 is a Blunder")
    rv = run("1. f3 e5 2. g4 Qh4# 0-1", "White")
    check(rv.moves[-1].eval_after_white == "#-1", "Fool's mate eval")
    rv = run("1. e3 a5 2. Qh5 Ra6 3. Qxa5 h5 4. h4 Rah6 5. Qxc7 f6 6. Qxd7+ Kf7 7. Qxb7 Qd3 8. Qxb8 Qh7 9. Qxc8 Kg6 10. Qe6 1/2-1/2", "White")
    check(rv.moves[-1].severity == "Blunder" and rv.moves[-1].missed_opportunity, "stalemating from +15: Blunder + missed")
    check(len(parse_games("1. e4 e5 2. Nf3 Nc6")) == 1, "bare move list")
    m = LICHESS_ID_RE.search("https://lichess.org/abcd1234wxyz/black")
    check(m and m.group(1) == "abcd1234", "lichess link id")
    check(CHESSCOM_RE.search("https://www.chess.com/game/live/144885079870").group(1) == "144885079870", "chess.com link id")
    os.environ["FAKE_LC0_MODE"] = "die"
    mrv = run("1. e4 e5 2. Nf3 Nc6", "White", maia_engine_path=FAKE_LC0, maia_weights_path=FAKE_LC0)
    check(not mrv.maia_used and mrv.maia_error, "Maia: a dead lc0 still gives a review, with the error noted")
    os.environ["FAKE_LC0_MODE"] = "ok"
    mrv = run("1. e4 e5 2. Nf3 Nc6", "White", maia_engine_path=FAKE_LC0, maia_weights_path=FAKE_LC0)
    check(mrv.maia_used and all(m.maia_prob_best is not None for m in mrv.moves), "Maia: per-move probabilities from lc0")
    _w1200 = os.path.join(TMP, "maia-1200.pb.gz"); open(_w1200, "w").close()
    mrv = run("1. e4 e5 2. Nf3 Nc6", "White", maia_engine_path=FAKE_LC0, maia_weights_path=_w1200)
    check(mrv.maia_band == 1200 and store.review_from_json(store.review_to_json(mrv), Thresholds()).maia_band == 1200, "Maia: the review records which net it used (1200), and keeps it when saved")
    def kill_lc0(done, total):
        if done == 2:
            for pid in _children():
                if "fake_lc0" in subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout:
                    os.kill(pid, signal.SIGKILL)
    mrv = run("1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5", "White", maia_engine_path=FAKE_LC0, maia_weights_path=FAKE_LC0, progress_cb=kill_lc0)
    check(mrv.maia_used and mrv.maia_error and mrv.moves[0].maia_prob_best is not None
          and all(m.maia_prob_best is None for m in mrv.moves[1:]),
          f"Maia: lc0 dying mid-game leaves its earlier moves, notes the error, and the review finishes ({mrv.maia_error})")
    before = _children()
    def boom(done, total):
        if done == 3:
            raise RuntimeError("stop here")
    try:
        run("1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5", "White", maia_engine_path=FAKE_LC0, maia_weights_path=FAKE_LC0, progress_cb=boom)
        raised = False
    except RuntimeError:
        raised = True
    left = _children() - before
    check(raised and not left, f"an analysis that raises stops its engines (left running: {sorted(left)})")
    strict = classify_review(rv, Thresholds(inaccuracy_pp=1.0))
    check(len(strict.moves) == len(rv.moves), "re-classification without the engine")

    print("1b. both sides, Book / Great / Brilliant")
    rv = run("1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6", "White")
    check(len(rv.moves) + len(rv.opp_moves) == len(rv.raw) and rv.opp_moves[0].color == "Black", "both sides' moves are classified")
    check(all(m.severity == "Book" for m in rv.moves[:4]) and all(m.severity == "Book" for m in rv.opp_moves[:4]), "Ruy Lopez main line is Book for both sides")
    check(all(p.second_cp is not None or p.second_mate is not None for p in rv.raw if p.n_legal and p.n_legal > 1), "second-best move evaluated (MultiPV 2)")
    check(rv.analysis_version == 2, "analysis version recorded")
    GG = "rnbq1rk1/ppp2ppp/3b1n2/3p4/3P4/3B1N2/PPP2PPP/RNBQ1RK1 w - - 0 7"
    check(offered(chess.Board(GG), chess.Move.from_uci("d3h7")) == 2, "Bxh7+ offers a bishop for a pawn: 2 points")
    check(offered(chess.Board(GG), chess.Move.from_uci("c2c3")) == 0, "a quiet move offers nothing")
    KF = "r1bqr1k1/ppp2ppp/3b4/8/4n3/2N2N2/PPPP1PPP/R1BQ1RK1 w - - 0 1"
    check(offered(chess.Board(KF), chess.Move.from_uci("c3e4")) == 0, "a fair trade (Nxe4 Rxe4) is not a sacrifice")
    check(sacrifice(GG, "d3h7") == (2, 2), "grading v4: Bxh7+ is 2 points down after the captures, and avoidable")
    check(sacrifice("r1bqk2r/2p2pb1/p1nppn1p/1pN3p1/4P3/1P1P1NP1/PBP2PBP/R2Q1RK1 w kq - 0 12", "e4e5")[0] < 2,
          "a counter-threat that wins the material back is no sacrifice")
    check(sacrifice("4r1k1/p1Q2p2/1pb3p1/2ppq3/8/3P1PKB/PPPNr3/R6R w - - 14 33", "c7e5")[1] < 2,
          "escaping check with a piece lost anyway is no sacrifice")
    check(sacrifice("r1q2rk1/pp3pp1/2Nb3p/8/2P3n1/1P1P2P1/PB3KBP/R2QR3 w - - 1 19", "f2g1")[1] < 2,
          "a king move out of check that leaves a lost knight is no sacrifice")
    check(time_control_category("1/86400") == "daily" and time_control_category("180+2") == "blitz", "daily games recognised")
    base = PlyData(ply=13, move_number=7, color="White", played_san="c3", played_uci="c2c3", best_san="c3", best_uci="c2c3",
                   fen_before=GG, fen_after="rnbq1rk1/ppp2ppp/3b1n2/3p4/3P4/2PB1N2/PP3PPP/RNBQ1RK1 b - - 0 7",
                   cp_before=150, mate_before=None, cp_after=150, mate_after=None, best_line_san=[], refutation_san=[],
                   material_before=40, in_book=False, delivered_mate=False, game_over_after=False,
                   n_legal=30, second_cp=100, sac_points=0)
    bxh7 = dataclasses.replace(base, played_san="Bxh7+", played_uci="d3h7", best_san="Bxh7+", best_uci="d3h7",
                               fen_after="rnbq1rk1/ppp2ppB/3b1n2/3p4/3P4/5N2/PPP2PPP/RNBQ1RK1 b - - 0 7")
    T = Thresholds()
    check((T.inaccuracy_pp, T.mistake_pp, T.blunder_pp) == (5.0, 10.0, 20.0), "error bands are chess.com's 5 / 10 / 20")
    check(classify_ply(base, T, False).severity == "Best", "best move, quiet alternatives: Best")
    quiet = dataclasses.replace(base, played_uci="a2a3", played_san="a3", cp_before=0, second_cp=0)
    near = [classify_ply(dataclasses.replace(quiet, cp_after=cp), T, False) for cp in (-10, -12)]
    check([m.severity for m in near] == ["Best", "Good"] and 0.9 < near[0].pp_loss < 1 < near[1].pp_loss < 1.2,
          f"another move is Best only under 1 point of win chance lost ({[(m.severity, round(m.pp_loss, 2)) for m in near]})")
    gm = classify_ply(dataclasses.replace(base, second_cp=-250), T, False)
    check(gm.severity == "Great" and "only good move" in gm.special_why, "second-best loses 20+ points: Great, with the reason")
    check(classify_ply(dataclasses.replace(base, second_cp=-250, cp_before=900, cp_after=900), T, False).severity == "Best", "already won: not Great")
    check(classify_ply(dataclasses.replace(bxh7, second_cp=-250, sac_points=0, fen_before=GG), T, False).severity != "Great", "a capture is never an only-move Great")
    bm = classify_ply(bxh7, T, False)
    check(bm.severity == "Brilliant" and "2 points" in bm.special_why, "sound sacrifice of the engine's move: Brilliant")
    check(classify_ply(dataclasses.replace(bxh7, recapture=True), T, False).severity != "Brilliant", "a recapture is never Brilliant")
    check(classify_ply(dataclasses.replace(bxh7, cp_after=-300, cp_before=-300), T, False).severity != "Brilliant", "a sacrifice that leaves you losing is not Brilliant")
    check(classify_ply(dataclasses.replace(bxh7, cp_before=900, cp_after=900), T, False).severity != "Brilliant", "already winning: not Brilliant")
    check(classify_ply(dataclasses.replace(base, sac_points=None, second_cp=None), T, False).severity == "Best", "old reviews (no MultiPV data) stay Best")
    opp_pl = dataclasses.replace(base, ply=12, color="Black", played_uci="a7a6", best_uci="b8c6", played_san="a6", best_san="Nc6",
                                 cp_before=200, cp_after=-150)
    opp = classify_ply(opp_pl, T, False)
    check(opp.severity in ("Mistake", "Blunder"), f"setup: the opponent's move is an error ({opp.severity})")
    tg_pl = dataclasses.replace(base, cp_before=150, cp_after=150, second_cp=-40)
    tg = classify_ply(tg_pl, T, False); _turns_the_game(tg_pl, tg, opp)
    check(tg.severity == "Great" and tg.special_why.startswith("turns the game"), f"punishing the mistake, losing -> equal: Great ({tg.special_why})")
    easy_pl = dataclasses.replace(tg_pl, second_cp=140)
    easy = classify_ply(easy_pl, T, False); _turns_the_game(easy_pl, easy, opp)
    check(easy.severity == "Best", "when other moves cash in too, it is just Best")
