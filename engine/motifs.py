from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Optional

import chess

VAL = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}


def _sq(s: int) -> str:
    return chess.square_name(s)


def _parse_line(board: chess.Board, sans: list[str], limit: int = 10) -> list[chess.Move]:
    b = board.copy()
    out = []
    for san in sans[:limit]:
        try:
            mv = b.parse_san(san)
        except ValueError:
            break
        out.append(mv)
        b.push(mv)
    return out


def _material_desc(won: Counter, lost: Counter) -> Optional[str]:
    net = {pt: won.get(pt, 0) - lost.get(pt, 0) for pt in VAL if pt != chess.KING}
    value = sum(VAL[pt] * n for pt, n in net.items())
    if value < 1:
        return None
    minors = net.get(chess.KNIGHT, 0) + net.get(chess.BISHOP, 0)
    pawns = net.get(chess.PAWN, 0)
    if net.get(chess.QUEEN, 0) == 1:
        gave = []
        if net.get(chess.ROOK, 0) < 0:
            gave.append("a rook" if net[chess.ROOK] == -1 else "two rooks")
        if minors < 0:
            gave.append("a piece" if minors == -1 else "two pieces")
        if gave:
            return "the queen for " + " and ".join(gave)
        return "the queen"
    if net.get(chess.ROOK, 0) == 1 and minors == -1 and net.get(chess.QUEEN, 0) == 0:
        return "the exchange" + (" and a pawn" if pawns == 1 else f" and {pawns} pawns" if pawns > 1 else "")
    if value >= 4.5 and net.get(chess.ROOK, 0) > 0:
        return "a rook"
    if value >= 2.5:
        for pt in (chess.BISHOP, chess.KNIGHT):
            if net.get(pt, 0) > 0:
                return "a " + NAME[pt]
        return "a piece's worth of material"
    return "a pawn" if value < 1.5 else "two pawns"


@dataclass
class _Walk:
    end: chess.Board
    won: Counter
    lost: Counter
    captured_from: set
    plies: int = 0
    promotes: bool = False
    mated: bool = False

    @property
    def gain(self) -> int:
        return sum(VAL[pt] * c for pt, c in self.won.items()) - sum(VAL[pt] * c for pt, c in self.lost.items())


def _walk_line(board: chess.Board, moves: list[chess.Move], horizon: int, just_lost: Optional[tuple[int, int]]) -> _Walk:
    us = board.turn
    w = _Walk(board.copy(), Counter(), Counter(), set())
    if just_lost:
        w.lost[just_lost[1]] += 1
    b = w.end
    for k, mv in enumerate(moves):
        mover = b.turn
        if b.is_capture(mv):
            victim = b.piece_at(mv.to_square) or (chess.Piece(chess.PAWN, not mover) if b.is_en_passant(mv) else None)
            if victim:
                (w.won if mover == us else w.lost)[victim.piece_type] += 1
                if mover == us:
                    w.captured_from.add(mv.to_square)
        if mv.promotion and mover == us and k < 6:
            w.promotes = True
        b.push(mv)
        w.plies = k + 1
        if b.is_checkmate():
            w.mated = b.turn != us
            break
        if w.plies >= horizon and not (k + 1 < len(moves) and b.is_capture(moves[k + 1])):
            break
    return w


def _claimed_gain(w: _Walk, ben_cp: Optional[int], ben_mate: Optional[int]) -> Optional[str]:
    desc = _material_desc(w.won, w.lost)
    if desc and ben_mate is None and ben_cp is not None and ben_cp < 60 * min(w.gain, 5):
        return None
    return desc


def _found(motif: str, phrase: str, short: str) -> dict:
    return {"motif": motif, "phrase": phrase, "short": short}


def _mate(w: _Walk) -> Optional[dict]:
    if not w.mated:
        return None
    b = w.end
    mate_in = (w.plies + 1) // 2
    final = b.peek()
    king_sq = b.king(b.turn)
    mater = b.piece_at(final.to_square)
    back = chess.BB_RANK_1 if b.turn == chess.WHITE else chess.BB_RANK_8
    back_rank = (mater and mater.piece_type in (chess.ROOK, chess.QUEEN) and king_sq is not None
                 and chess.BB_SQUARES[king_sq] & back and chess.BB_SQUARES[final.to_square] & back)
    kind = "back-rank mate" if back_rank else "mate"
    return {**_found(kind, f"mates in {mate_in}" if mate_in > 1 else "is mate",
                     f"{kind} in {mate_in}" if mate_in > 1 else kind), "mate_in": mate_in}


def _promotion(w: _Walk, gain_desc: Optional[str]) -> Optional[dict]:
    if not w.promotes:
        return None
    return _found("promotion", "pushes through to promote" + (f" and wins {gain_desc}" if gain_desc else ""), "promotes")


def _fork(board: chess.Board, first: chess.Move, after: chess.Board, w: _Walk, gain_desc: Optional[str]) -> Optional[dict]:
    moved = after.piece_at(first.to_square)
    if not (moved and gain_desc):
        return None
    targets = []
    for sq in after.attacks(first.to_square):
        p = after.piece_at(sq)
        if p and p.color != board.turn and (p.piece_type == chess.KING or VAL[p.piece_type] >= 3
                                            or (VAL[p.piece_type] > VAL[moved.piece_type] and VAL[p.piece_type] > 0)):
            targets.append((sq, p))
    won_target = any(sq in w.captured_from for sq, p in targets if p.piece_type != chess.KING)
    if len(targets) < 2 or not won_target:
        return None
    targets.sort(key=lambda t: t[1].piece_type != chess.KING)
    names = [("the king" if p.piece_type == chess.KING else f"the {NAME[p.piece_type]} on {_sq(sq)}") for sq, p in targets[:2]]
    return _found("fork", f"forks {names[0]} and {names[1]} and wins {gain_desc}", f"{NAME[moved.piece_type]} fork")


def _discovered_check(board: chess.Board, first: chess.Move, after: chess.Board, gain_desc: Optional[str]) -> Optional[dict]:
    if not board.gives_check(first):
        return None
    checkers = after.checkers()
    if not checkers or first.to_square in checkers:
        return None
    return _found("discovered check", "is a discovered check" + (f" that wins {gain_desc}" if gain_desc else ""), "discovered check")


def _loose_piece(board: chess.Board, first: chess.Move, gain_desc: Optional[str],
                 just_lost: Optional[tuple[int, int]]) -> Optional[dict]:
    recapture = just_lost is not None and first.to_square == just_lost[0]
    if not (board.is_capture(first) and gain_desc and not recapture):
        return None
    victim = board.piece_at(first.to_square)
    attacker = board.piece_at(first.from_square)
    if not (victim and attacker):
        return None
    name, square = NAME[victim.piece_type], _sq(first.to_square)
    if not board.attackers(not board.turn, first.to_square):
        return _found("hanging piece", f"takes the undefended {name} on {square}",
                      f"hangs a {name}" if victim.piece_type != chess.QUEEN else "hangs the queen")
    if VAL[victim.piece_type] > VAL[attacker.piece_type]:
        return _found("hanging piece", f"wins {gain_desc}: the {name} on {square} was only defended once", f"loses {gain_desc}")
    return None


def _pin(board: chess.Board, first: chess.Move, after: chess.Board, gain_desc: Optional[str]) -> Optional[dict]:
    if not (after.piece_at(first.to_square) and gain_desc):
        return None
    them = not board.turn
    for sq, p in after.piece_map().items():
        if p.color == them and p.piece_type not in (chess.KING, chess.PAWN) and after.is_pinned(them, sq):
            if first.to_square in after.pin(them, sq):
                return _found("pin", f"pins the {NAME[p.piece_type]} on {_sq(sq)} to the king and wins {gain_desc}", "pin")
    return None


def _material(w: _Walk, gain_desc: Optional[str]) -> Optional[dict]:
    if gain_desc and w.gain >= 1:
        return _found("material", f"wins {gain_desc}", f"loses {gain_desc}")
    return None


def analyse_line(board: chess.Board, sans: list[str], horizon: int = 8, ben_cp: Optional[int] = None, ben_mate: Optional[int] = None,
                 just_lost: Optional[tuple[int, int]] = None) -> dict:
    moves = _parse_line(board, sans, limit=12)
    out = {"motif": None, "phrase": None, "short": None, "gain": 0, "mate_in": None, "first": None}
    if not moves:
        return out
    first = moves[0]
    after = board.copy()
    after.push(first)
    w = _walk_line(board, moves, horizon, just_lost)
    gain_desc = _claimed_gain(w, ben_cp, ben_mate)
    out.update(first=board.san(first), gain=w.gain)
    found = (_mate(w)
             or _promotion(w, gain_desc)
             or _fork(board, first, after, w, gain_desc)
             or _discovered_check(board, first, after, gain_desc)
             or _loose_piece(board, first, gain_desc, just_lost)
             or _pin(board, first, after, gain_desc)
             or _material(w, gain_desc))
    out.update(found or {})
    return out


def _pawns(cp: Optional[int], mate: Optional[int]) -> str:
    if mate is not None:
        return f"mate in {abs(mate)}" if mate > 0 else f"getting mated in {abs(mate)}"
    v = (cp or 0) / 100
    return f"{v:+.1f}"


def _fmt(v: float, mate: Optional[int] = None) -> str:
    if mate is not None:
        return f"mate in {mate}" if mate > 0 else f"mated in {-mate}"
    return "0.0" if abs(v) < 0.05 else f"{v:+.1f}"


def explain(ply: dict, prev: Optional[dict], names: dict) -> Optional[dict]:
    sev = ply.get("severity")
    flagged = ply.get("flagged")
    if not flagged:
        return None
    mover = ply["color"]
    other = "Black" if mover == "White" else "White"
    you = names[mover] == "you"
    subj = "you" if you else names[mover]
    poss = "your" if you else f"{names[mover]}'s"
    board_before = chess.Board(ply["fen_before"])
    board_after = chess.Board(ply["fen_after"])
    best_sans = [s["san"] for s in ply.get("best_line") or []]
    ref_sans = [s["san"] for s in ply.get("refutation") or []]
    cpb, mtb = ply.get("cp_before_mover"), ply.get("mate_before_mover")
    cpa, mta = ply.get("cp_after_mover"), ply.get("mate_after_mover")
    best = analyse_line(board_before, best_sans, ben_cp=cpb, ben_mate=mtb if (mtb or 0) > 0 else None) if ply["played_uci"] != ply["best_uci"] else None
    played = chess.Move.from_uci(ply["played_uci"])
    taken = board_before.piece_at(played.to_square) if board_before.is_capture(played) else None
    just_lost = (played.to_square, taken.piece_type) if taken else None
    ref = analyse_line(board_after, ref_sans, ben_cp=(-cpa if cpa is not None else None), ben_mate=(-mta if mta is not None and mta < 0 else None),
                       just_lost=just_lost)
    best_label = (ply["best_line"][0]["label"] if ply.get("best_line") else ply["best_san"])
    reply = ply["refutation"][0]["label"] if ply.get("refutation") else None
    for_whom = "you" if you else names[mover]
    err = sev in ("Inaccuracy", "Mistake", "Blunder")

    if ref["motif"] in ("mate", "back-rank mate") and reply:
        verdict = f"Walks into {ref['short']} ({reply})"
    elif ref["motif"] in ("hanging piece", "material") and reply and err:
        verdict = f"{ref['short'][0].upper()}{ref['short'][1:]} ({reply})"
    elif ref["motif"] and reply and err:
        verdict = f"Allows {reply}, {_tactic(ref)}"
    elif best is not None and best["motif"] in ("mate", "back-rank mate"):
        verdict = f"Missed {best['short']}: {best_label}"
    elif best is not None and ply.get("missed") and (mtb or 0) > 0:
        verdict = f"Missed mate in {mtb}: {best_label}"
    elif best is not None and best["motif"] in ("hanging piece", "material"):
        verdict = f"Missed {best_label}, winning {_won(best)}"
    elif best is not None and best["motif"]:
        verdict = f"Missed {best_label}, {_tactic(best)}"
    elif err:
        verdict = f"{best_label} was better ({_fmt((cpb or 0) / 100, mtb)} instead of {_fmt((cpa or 0) / 100, mta)} for {for_whom})"
    else:
        verdict = f"Still fine ({_pawns(cpa, mta)}), but {best_label} was stronger"

    tags = []
    if prev and prev.get("flagged") and prev.get("severity") in ("Mistake", "Blunder") and prev["color"] == other:
        tags.append(f"after {'your' if names[other] == 'you' else 'their'} {prev['severity'].lower()}")
    for m in (best, ref):
        if m and m["motif"] and m["motif"] != "material":
            if m["motif"] not in tags:
                tags.append(m["motif"])
    if ply.get("missed") and (mtb or 0) > 0:
        tags.append("missed mate")
    elif ply.get("missed"):
        tags.append("missed chance")
    return {"sentence": verdict, "verdict": verdict, "motif_best": best and best["motif"], "motif_ref": ref["motif"],
            "short_best": best and best["short"], "short_ref": ref["short"], "tags": tags}


def _won(m: dict) -> str:
    ph = m["phrase"] or ""
    if "undefended " in ph:
        return "the " + ph.split("undefended ")[-1].split(" on ")[0]
    return ph.split("wins ")[-1].split(":")[0] if "wins " in ph else "material"


def _tactic(m: dict) -> str:
    ph = m["phrase"] or ""
    gain = ph.split("wins ")[-1] if "wins " in ph else ""
    if m["motif"] == "promotion":
        return "which promotes" + (f" and wins {gain}" if gain else "")
    return f"a {m['short']}" + (f" that wins {gain}" if gain else "")


def key_moments(plies: list[dict], names: dict, k: int = 3) -> list[dict]:
    cands = []
    for p in plies:
        if not p.get("flagged"):
            continue
        weight = p.get("pp", 0) + (25 if p.get("missed") and (p.get("mate_before_mover") or 0) > 0 else 0)
        cands.append((weight, p))
    top = sorted(cands, key=lambda c: -c[0])[:k]
    out = []
    for _, p in sorted(top, key=lambda c: c[1]["ply"]):
        who = names[p["color"]]
        ex = p.get("explain") or {}
        if ex.get("motif_ref") in ("mate", "back-rank mate"):
            text = f"{'You walk' if who == 'you' else 'Walks'} into {ex['short_ref']}"
        elif ex.get("short_ref") and ex.get("motif_ref") in ("hanging piece", "material", "fork", "pin", "discovered check", "promotion"):
            s = ex["short_ref"]
            if s.startswith("hangs") or s.startswith("loses"):
                text = f"{'You' if who == 'you' else who} {s.replace('hangs', 'hang' if who == 'you' else 'hangs').replace('loses', 'lose' if who == 'you' else 'loses')}"
            else:
                text = f"Allows a {s}"
        elif p.get("missed"):
            text = f"{'You miss' if who == 'you' else who + ' misses'} {p['best_line'][0]['label'] if p.get('best_line') else p['best_san']}"
        else:
            text = f"{'Your' if who == 'you' else who + chr(39) + 's'} win chance drops {p['pp']:.0f} points"
        out.append({"ply": p["ply"], "label": p["label"] + p["san"], "severity": p["severity"], "missed": p.get("missed", False),
                    "mine": p["mine"], "text": text})
    return out
