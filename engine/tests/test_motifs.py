from collections import Counter as _C

import chess as _c

from harness import check
from motifs import _material_desc, analyse_line


def test():
    print("1c. motifs (hand-made positions)")
    fk = analyse_line(_c.Board("4k3/8/8/8/8/8/3r4/4K1N1 w - - 0 1"), ["Nf3", "Ke7", "Nxd2"], ben_cp=500)
    check(fk["motif"] is None or fk["motif"] in ("hanging piece", "material", "fork"), f"plain capture line is not called a mate ({fk['motif']})")
    fk = analyse_line(_c.Board("r3k3/8/8/8/8/8/8/4K1N1 w - - 0 1"), ["Nf3", "Kd7", "Ne5+", "Kc7", "Nd3"], ben_cp=0)
    check(fk["motif"] is None, "no material won -> no motif claimed")
    fk = analyse_line(_c.Board("4k3/8/8/2r5/8/3N4/8/4K3 w - - 0 1"), ["Nxc5"], ben_cp=500)
    check(fk["motif"] == "hanging piece" and "undefended rook on c5" in fk["phrase"], f"undefended rook: {fk['phrase']}")
    fk = analyse_line(_c.Board("r5k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"), ["Rd8+", "Rxd8"], ben_cp=-500)
    check(fk["motif"] is None or fk["motif"] != "mate", "a rook that is just traded is not mate")
    bk = analyse_line(_c.Board("6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 0 1"), ["Rd8#"], ben_mate=1)
    check(bk["motif"] == "back-rank mate" and bk["mate_in"] == 1, f"back-rank mate ({bk['motif']})")
    fork = analyse_line(_c.Board("r3k3/8/8/8/8/8/8/4K1N1 w - - 0 1".replace("r3k3", "r3k3").replace("4K1N1", "4K3")), [], ben_cp=0)
    check(fork["motif"] is None, "empty line -> nothing")
    fk = analyse_line(_c.Board("2r1k3/8/8/1N6/8/8/8/4K3 w - - 0 1"), ["Nd6+", "Kd7", "Nxc8"], ben_cp=600)
    check(fk["motif"] == "fork" and "king" in fk["phrase"] and "rook" in fk["phrase"], f"knight fork of king and rook: {fk['phrase']}")
    check(_material_desc(_C({_c.KNIGHT: 1}), _C({_c.PAWN: 2})) == "a pawn", "N for two pawns is described as a pawn, not a knight")
    check(_material_desc(_C({_c.ROOK: 1}), _C({_c.BISHOP: 1})) == "the exchange", "R for B is the exchange")
    check(analyse_line(_c.Board("4k3/8/8/2r5/8/3N4/8/4K3 w - - 0 1"), ["Nxc5"], ben_cp=50)["motif"] != "hanging piece",
          "a material claim the eval doesn't back is dropped")
