from __future__ import annotations

from functools import lru_cache

import chess

VAL = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}


def _least_attacker(board: chess.Board, side: bool, sq: int):
    best = None
    for a in board.attackers(side, sq):
        p = board.piece_at(a)
        if best is None or VAL[p.piece_type] < VAL[board.piece_at(best).piece_type]:
            best = a
    return best


def _swap(board: chess.Board, sq: int, side: bool) -> int:
    a = _least_attacker(board, side, sq)
    if a is None:
        return 0
    target = board.piece_at(sq)
    attacker = board.piece_at(a)
    if attacker.piece_type == chess.KING and board.attackers(not side, sq):
        return 0
    b = board.copy(stack=False)
    b.remove_piece_at(a)
    b.set_piece_at(sq, attacker)
    return max(0, VAL[target.piece_type] - _swap(b, sq, not side))


def see_capture(board: chess.Board, move: chess.Move) -> int:
    target = board.piece_at(move.to_square)
    if target is None:
        return 0
    attacker = board.piece_at(move.from_square)
    b = board.copy(stack=False)
    b.remove_piece_at(move.from_square)
    b.set_piece_at(move.to_square, attacker)
    return VAL[target.piece_type] - _swap(b, move.to_square, not board.turn)


def offered(board_before: chess.Board, move: chess.Move) -> int:
    us = board_before.turn
    captured = board_before.piece_at(move.to_square) if board_before.is_capture(move) else None
    if captured is None and board_before.is_en_passant(move):
        captured = chess.Piece(chess.PAWN, not us)
    after = board_before.copy(stack=False)
    after.push(move)
    if after.is_game_over():
        return 0
    best = 0
    for sq, piece in after.piece_map().items():
        if piece.color != us or piece.piece_type == chess.KING:
            continue
        gains = []
        for mv in after.legal_moves:
            if mv.to_square == sq and after.is_capture(mv):
                gains.append(see_capture(after, mv))
        if not gains:
            continue
        g = max(gains)
        if sq == move.to_square and captured is not None:
            g -= VAL[captured.piece_type]
        best = max(best, g)
    return best


QV = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
MATED = 1000


def _material(b: chess.Board, side: bool) -> int:
    return sum(QV[p.piece_type] if p.color == side else -QV[p.piece_type] for p in b.piece_map().values())


def _qs(b: chess.Board, side: bool, alpha: int, beta: int, depth: int) -> int:
    if b.is_checkmate():
        return -MATED if b.turn == side else MATED
    stand = _material(b, side)
    if depth == 0:
        return stand
    maxing = b.turn == side
    in_check = b.is_check()
    if not in_check:
        if maxing:
            if stand >= beta:
                return stand
            alpha = max(alpha, stand)
        else:
            if stand <= alpha:
                return stand
            beta = min(beta, stand)
    moves = [m for m in b.legal_moves if in_check or b.is_capture(m) or m.promotion]
    if not moves:
        return stand
    moves.sort(key=lambda m: -(QV[b.piece_at(m.to_square).piece_type] if b.piece_at(m.to_square) else 0))
    best = stand if not in_check else (-10 ** 6 if maxing else 10 ** 6)
    for m in moves:
        b.push(m)
        v = _qs(b, side, alpha, beta, depth - 1)
        b.pop()
        if maxing:
            best, alpha = max(best, v), max(alpha, v)
        else:
            best, beta = min(best, v), min(beta, v)
        if alpha >= beta:
            break
    return best


def material_loss(board: chess.Board, move: chess.Move, depth: int = 6) -> int:
    side = board.turn
    before = _material(board, side)
    b = board.copy(stack=False)
    b.push(move)
    if b.is_checkmate():
        return -MATED
    return before - _qs(b, side, -10 ** 6, 10 ** 6, depth)


@lru_cache(maxsize=4096)
def sacrifice(fen: str, uci: str) -> tuple[int, int]:
    board = chess.Board(fen)
    move = chess.Move.from_uci(uci)
    loss = material_loss(board, move)
    if loss < 2:
        return loss, 0
    alts = [material_loss(board, m) for m in board.legal_moves if m != move]
    if not alts:
        return loss, 0
    return loss, max(0, loss - min(alts))
