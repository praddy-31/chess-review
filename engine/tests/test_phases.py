import chess

import payload as PAY
import phases as PHA
from harness import check, run
from payload import review_payload


def test():
    print("2j. V10: phases (Lichess's divider)")
    START = chess.STARTING_FEN
    NO_Q_N = "r1b1kb1r/pppppppp/8/8/8/8/PPPPPPPP/R1B1KB1R w KQkq - 0 1"
    R_B_N = "4k3/pp3r2/2n5/8/8/5B2/PP3R2/4K3 w - - 0 1"
    check(PHA.divide([START, START]) == (None, None), "divider: the starting position is all opening")
    check(PHA.divide([START, NO_Q_N, R_B_N]) == (1, 2), "divider: middlegame at 10 pieces, endgame at 6 or fewer")
    check(PHA.divide([START, R_B_N]) == (None, 1), "divider: straight into an endgame drops the middlegame")
    check(PHA.divide([START, "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/R2QK2R w KQkq - 0 1"])[0] == 1, "divider: a thinned back rank starts the middlegame")
    check([PHA.phase_at(i, 1, 2) for i in range(3)] == ["Opening", "Middlegame", "Endgame"], "phase of each ply")
    rvE = run('[SetUp "1"]\n[FEN "%s"]\n\n1. Rf1 Rf8 2. Kd2 Kd8 *' % R_B_N, "White")
    check(all(m.game_phase == "Endgame" for m in rvE.moves + rvE.opp_moves), "an endgame position: every move is in the endgame")
    check(all(m.move_type == "Endgame" for m in rvE.moves), "endgame moves have the Endgame type")
    check(PAY._side_summary(rvE, False)["by_phase"]["Endgame"]["moves"] == 2, "the Review's phase accuracy uses the divider")
    check(review_payload(rvE)["plies"][0]["game_phase"] == "Endgame", "the Review payload names each move's phase")
    rvO = run("1. e4 e5 2. Nf3 Nc6", "White")
    check(all(m.game_phase == "Opening" and m.move_type == "Opening" for m in rvO.moves), "opening moves: Opening phase and type")
