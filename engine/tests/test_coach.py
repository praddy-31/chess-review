import chess

import coach
import features as FT
from harness import check, library


def test():
    library()
    print("2g. V7: coach facts")
    cf = coach.facts("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "g1h1")
    check(cf["best"] == "Rd8#" and cf["verdict"] != "the best move" and cf["gap"] > 0 and any("Rd8#" in f for f in cf["facts"]), f"coach: a candidate against the best move ({cf['verdict']})")
    cf2 = coach.facts("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "d1d8")
    check(cf2["verdict"] == "the best move", "coach: the best move is called the best move")
    _br = FT.features(chess.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"), chess.WHITE)
    check(_br["their_king"]["back_rank"] and not _br["king"]["back_rank"], "features: back-rank weakness only where the other side has a rook or queen")
    _lp = FT.features(chess.Board("4k3/8/8/3n4/8/8/8/3RK3 w - - 0 1"), chess.WHITE)
    check(any(x["square"] == "d5" and not x["defended"] for x in _lp["their_loose"]), "features: an undefended attacked piece is loose")
    _pp = FT.features(chess.Board("4k3/8/8/2P5/8/8/1p6/4K3 w - - 0 1"), chess.WHITE)
    check(_pp["pawns"]["passed"] == ["c5"] and _pp["their_pawns"]["passed"] == ["b2"], "features: passed pawns for both sides")
    _pl = FT.plan(chess.Board("r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQK2R w KQkq - 1 5"),
                  [chess.Move.from_uci(u) for u in ["e1g1", "a7a6", "c2c3", "c5a7", "f1e1"]], chess.WHITE)
    check(any("castle kingside" in x for x in _pl) and any("rook" in x for x in _pl), f"plan: castling and piece moves from an engine line ({_pl})")
    cf3 = coach.facts("r1bqk2r/pppp1ppp/2n2n2/2b1p3/2B1P3/3P1N2/PPP2PPP/RNBQK2R w KQkq - 1 5", "c1g5")
    keys = [x["key"] for x in cf3["sections"]]
    check(keys[:5] == ["verdict", "position", "threats", "changes", "plan"] and cf3["facts"] and any("[The position]" in f for f in cf3["facts"]),
          f"coach: verdict, position, threats, what changes and the plan ({keys})")
    check(any("Italian" in l for l in cf3["sections"][1]["lines"]), "coach: the opening name in the position section")
    cf4 = coach.facts("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1", "g1h1")
    check(any("threatens Rd8#" in l for l in next(x for x in cf4["sections"] if x["key"] == "threats")["lines"]), "coach: what your move threatens")
    check(coach.chat(cf4["facts"], [], "why?")["text"] is None, "coach: follow-ups need a model; without one it says so")
