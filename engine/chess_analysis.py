from __future__ import annotations

import dataclasses
import io
import json
import math
import os
import queue
import re
import subprocess
import threading
from typing import Optional

import chess
import chess.engine
import chess.pgn
import chess.polyglot

import dates
from divider import game_phases


@dataclasses.dataclass
class Thresholds:
    inaccuracy_pp: float = 5.0
    mistake_pp: float = 10.0
    blunder_pp: float = 20.0
    missed_opportunity_cp: int = 150
    missed_still_ok_cp: int = -50
    opening_ply: int = 20
    endgame_material: int = 14
    winning_cp: int = 100
    threat_cp: int = 150
    tactical_swing_cp: int = 300
    great_pp: float = 20.0
    great_max_win: float = 95.0
    brilliant_sac: int = 2
    brilliant_max_win: float = 90.0


MATERIAL_ENDGAME = {chess.QUEEN: 9, chess.ROOK: 5, chess.BISHOP: 3, chess.KNIGHT: 3}
MATERIAL_FULL = {chess.QUEEN: 9, chess.ROOK: 5, chess.BISHOP: 3, chess.KNIGHT: 3, chess.PAWN: 1}

MATE_VALUE = 100_000
MATE_CP = 1000


@dataclasses.dataclass
class PlyData:
    ply: int
    move_number: int
    color: str
    played_san: str
    played_uci: str
    best_san: str
    best_uci: str
    fen_before: str
    fen_after: str
    cp_before: Optional[int]
    mate_before: Optional[int]
    cp_after: Optional[int]
    mate_after: Optional[int]
    best_line_san: list[str]
    refutation_san: list[str]
    material_before: int
    in_book: bool
    delivered_mate: bool
    game_over_after: bool
    opp_threat: Optional[bool] = None
    my_threat: Optional[bool] = None
    opp_threat_san: Optional[str] = None
    clock_after: Optional[float] = None
    time_spent: Optional[float] = None
    maia_top_san: Optional[str] = None
    maia_prob_best: Optional[float] = None
    maia_prob_played: Optional[float] = None
    tactical_refutation: bool = False
    tactical_best_line: bool = False
    second_cp: Optional[int] = None
    second_mate: Optional[int] = None
    n_legal: Optional[int] = None
    book_move: Optional[bool] = None
    sac_points: Optional[int] = None
    recapture: bool = False


@dataclasses.dataclass
class MoveReview:
    ply: int
    move_number: int
    color: str
    label: str
    played_san: str
    best_san: str
    fen_before: str
    played_uci: str
    best_uci: str
    eval_before_cp: Optional[int]
    eval_after_cp: Optional[int]
    mate_before: Optional[int]
    mate_after: Optional[int]
    eval_before_white: str
    eval_after_white: str
    win_before: float
    win_after: float
    pp_loss: float
    cp_loss: int
    accuracy: float
    severity: str
    missed_opportunity: bool
    missed_reason: str
    standing: str
    phase: str
    move_type: str
    best_line_san: list[str]
    refutation_san: list[str]
    maia_top_san: Optional[str] = None
    maia_prob_best: Optional[float] = None
    maia_prob_played: Optional[float] = None
    phase_why: str = ""
    clock_after: Optional[float] = None
    time_spent: Optional[float] = None
    special_why: str = ""
    game_phase: str = ""


@dataclasses.dataclass
class GameReview:
    headers: dict
    player_color: str
    player_rating: Optional[int]
    raw: list[PlyData]
    moves: list[MoveReview]
    time_control: str
    time_control_raw: str
    maia_used: bool
    maia_error: Optional[str]
    book_used: bool
    engine_name: str
    depth: int
    has_clocks: bool = False
    opp_moves: list = dataclasses.field(default_factory=list)
    analysis_version: int = 1
    maia_band: Optional[int] = None


ANALYSIS_VERSION = 2


LICHESS_ID_RE = re.compile(r"lichess\.org/(?:embed/)?([A-Za-z0-9]{8})(?:[A-Za-z0-9]{4})?(?=[/?#]|$)")
LICHESS_RESERVED = {"analysis", "training", "practice", "tourname", "broadcas", "streamer"}
CHESSCOM_RE = re.compile(r"chess\.com/(?:game/(?:live|daily)|live/game|daily/game|analysis/game/(?:live|daily))/(\d+)")
USER_AGENT = "chess-review-local/1.0 (personal game review tool)"


def load_pgn_text(raw_input: str, chesscom_username: str = "") -> str:
    raw_input = raw_input.strip()
    m = LICHESS_ID_RE.search(raw_input)
    if m and m.group(1) not in LICHESS_RESERVED and "\n" not in raw_input:
        return _fetch_lichess_pgn(m.group(1))
    m = CHESSCOM_RE.search(raw_input)
    if m and "\n" not in raw_input:
        if not chesscom_username.strip():
            raise ValueError(
                "For a chess.com link, enter your chess.com username in the sidebar "
                "(the game is looked up in your public monthly archive), or paste the PGN "
                "(Share > Download / Copy PGN)."
            )
        return _fetch_chesscom_pgn(m.group(1), chesscom_username.strip())
    return raw_input


def _http_get(url: str, accept: str) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def _fetch_lichess_pgn(game_id: str) -> str:
    url = f"https://lichess.org/game/export/{game_id}?evals=false&clocks=true&opening=true"
    return _http_get(url, "application/x-chess-pgn").decode("utf-8")


def _fetch_chesscom_pgn(game_id: str, username: str) -> str:
    today = dates.today_date()
    year, month = today.year, today.month
    for _ in range(4):
        url = f"https://api.chess.com/pub/player/{username.lower()}/games/{year}/{month:02d}"
        try:
            data = json.loads(_http_get(url, "application/json").decode("utf-8"))
        except Exception as e:
            data = {"games": []}
            first_err = e
        for g in data.get("games", []):
            if g.get("url", "").rstrip("/").endswith(game_id) and g.get("pgn"):
                return g["pgn"]
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    raise ValueError(
        f"Game {game_id} not found in the last 4 months of chess.com archives for "
        f"'{username}'. Check the username, or paste the PGN directly."
    )


def parse_games(pgn_text: str) -> list[chess.pgn.Game]:
    games = []
    stream = io.StringIO(pgn_text)
    while True:
        game = chess.pgn.read_game(stream)
        if game is None:
            break
        if game.errors:
            raise ValueError(f"PGN parse problem: {game.errors[0]}")
        games.append(game)
    if not games:
        raise ValueError("Could not parse a game from that input - check the PGN/link.")
    return games


def time_control_parts(tc: str) -> tuple[Optional[int], int]:
    m = re.match(r"^(\d+)(?:\+(\d+))?$", (tc or "").strip())
    if not m:
        return None, 0
    return int(m.group(1)), int(m.group(2) or 0)


def _maia_band(weights_path: Optional[str]) -> Optional[int]:
    m = re.search(r"maia-(\d{4})", os.path.basename(weights_path or ""))
    return int(m.group(1)) if m else None


def time_control_category(tc: str) -> str:
    if not tc or tc in ("-", "?"):
        return "unknown"
    if re.match(r"^\d+/\d+$", tc.strip()):
        return "daily"
    m = re.match(r"^(\d+)(?:\+(\d+))?$", tc.strip())
    if not m:
        return "unknown"
    est = int(m.group(1)) + 40 * int(m.group(2) or 0)
    if est < 180:
        return "bullet"
    if est < 480:
        return "blitz"
    if est < 1500:
        return "rapid"
    return "classical"


def score_to_cp_and_mate(score: chess.engine.PovScore) -> tuple[Optional[int], Optional[int]]:
    if score.is_mate():
        return None, score.relative.mate()
    return score.relative.score(), None


def comparable(cp: Optional[int], mate: Optional[int]) -> int:
    if mate is not None:
        if mate == 0:
            return -MATE_VALUE
        sign = 1 if mate > 0 else -1
        return sign * (MATE_VALUE - abs(mate) * 100)
    return cp if cp is not None else 0


def mover_cp(cp: Optional[int], mate: Optional[int]) -> Optional[int]:
    if mate is not None:
        return MATE_CP if mate >= 0 else -MATE_CP
    return None if cp is None else max(-MATE_CP, min(MATE_CP, cp))


def win_percent(cp: Optional[int], mate: Optional[int]) -> float:
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    cp = mover_cp(cp or 0, None)
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp)) - 1.0)


def move_accuracy(pp_loss: float) -> float:
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * pp_loss) - 3.1669))


def fmt_eval_white(cp: Optional[int], mate: Optional[int], mover: str) -> str:
    sign = 1 if mover == "White" else -1
    if mate is not None:
        if mate == 0:
            return "#0"
        m = mate * sign
        return f"#{m}" if m > 0 else f"#-{abs(m)}"
    if cp is None:
        return "-"
    return f"{cp * sign / 100:+.2f}"


def _material(board: chess.Board, values: dict, color: Optional[bool] = None) -> int:
    total = 0
    for pt, v in values.items():
        if color is None:
            total += v * (len(board.pieces(pt, chess.WHITE)) + len(board.pieces(pt, chess.BLACK)))
        else:
            total += v * len(board.pieces(pt, color))
    return total


def line_is_tactical(board: chess.Board, pv: list[chess.Move], pov: bool,
                      min_material: int = 1, max_plies: int = 8) -> bool:
    b = board.copy()
    def balance():
        return _material(b, MATERIAL_FULL, pov) - _material(b, MATERIAL_FULL, not pov)
    start = balance()
    last = None
    for mv in pv[:max_plies]:
        if mv not in b.legal_moves:
            break
        last = (mv, b.is_capture(mv))
        b.push(mv)
        if b.is_checkmate():
            return True
    end = balance()
    if last and last[1]:
        mv = last[0]
        piece = b.piece_at(mv.to_square)
        if piece and b.is_attacked_by(b.turn, mv.to_square):
            v = MATERIAL_FULL.get(piece.piece_type, 0)
            end += -v if piece.color == pov else v
    return abs(end - start) >= min_material


def san_line(board: chess.Board, pv: list[chess.Move], max_plies: int = 8) -> list[str]:
    b = board.copy()
    out = []
    for mv in pv[:max_plies]:
        if mv not in b.legal_moves:
            break
        out.append(b.san(mv))
        b.push(mv)
    return out


class MaiaError(RuntimeError):
    pass


class MaiaEngine:
    _P_RE = re.compile(r"^info string\s+([a-h][1-8][a-h][1-8][qrbn]?)\b.*?\(P:\s*([\d.]+)%\)")

    def __init__(self, lc0_path: str, weights_path: str, timeout: float = 60.0):
        if not os.path.exists(weights_path):
            raise MaiaError(f"Maia weights file not found: {weights_path}")
        try:
            self.proc = subprocess.Popen(
                [lc0_path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1,
            )
        except OSError as e:
            raise MaiaError(f"Could not start lc0 at '{lc0_path}': {e}") from e
        self.timeout = timeout
        self._q: queue.Queue[Optional[str]] = queue.Queue()
        self._log: list[str] = []
        threading.Thread(target=self._reader, daemon=True).start()
        self._send("uci")
        self._wait_for("uciok")
        self._send(f"setoption name WeightsFile value {weights_path}")
        self._send("setoption name VerboseMoveStats value true")
        self._send("isready")
        self._wait_for("readyok")

    def _reader(self):
        try:
            for line in self.proc.stdout:
                self._q.put(line.rstrip("\n"))
        finally:
            self._q.put(None)

    def _send(self, cmd: str):
        if self.proc.poll() is not None:
            raise MaiaError("lc0 exited: " + " | ".join(self._log[-5:]))
        self.proc.stdin.write(cmd + "\n")
        self.proc.stdin.flush()

    def _wait_for(self, token: str) -> list[str]:
        lines = []
        while True:
            try:
                line = self._q.get(timeout=self.timeout)
            except queue.Empty:
                raise MaiaError(f"lc0 did not answer within {self.timeout:.0f}s (waiting for '{token}')")
            if line is None:
                raise MaiaError("lc0 exited unexpectedly: " + " | ".join(self._log[-5:]))
            self._log.append(line)
            self._log = self._log[-50:]
            lines.append(line)
            if line.startswith(token):
                return lines

    def policy(self, board: chess.Board) -> dict[str, float]:
        self._send(f"position fen {board.fen()}")
        self._send("go nodes 1")
        lines = self._wait_for("bestmove")
        pol = {}
        for line in lines:
            m = self._P_RE.match(line)
            if m:
                pol[m.group(1)] = float(m.group(2)) / 100.0
        if not pol:
            raise MaiaError("lc0 returned no per-move policy - is VerboseMoveStats supported by this lc0 build?")
        return pol

    def quit(self):
        try:
            if self.proc.poll() is None:
                self._send("quit")
                self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def _analyse(engine: chess.engine.SimpleEngine, board: chess.Board, limit: chess.engine.Limit) -> chess.engine.InfoDict:
    info = engine.analyse(board, limit)
    return info[0] if isinstance(info, list) else info


def _analyse2(engine: chess.engine.SimpleEngine, board: chess.Board, limit: chess.engine.Limit) -> tuple[dict, Optional[dict]]:
    infos = engine.analyse(board, limit, multipv=2)
    if not isinstance(infos, list):
        infos = [infos]
    infos = [i for i in infos if "score" in i]
    return infos[0], (infos[1] if len(infos) > 1 else None)


def _sacrifice(board_before: chess.Board, move: chess.Move, reply_pv: list[chess.Move], horizon: int = 4) -> int:
    pov = board_before.turn
    def bal(b):
        return _material(b, MATERIAL_FULL, pov) - _material(b, MATERIAL_FULL, not pov)
    b = board_before.copy()
    start = bal(b)
    b.push(move)
    n = 0
    for mv in reply_pv:
        if mv not in b.legal_moves:
            break
        cap = b.is_capture(mv)
        b.push(mv)
        n += 1
        if n >= horizon and not cap:
            break
        if n >= horizon + 1:
            break
    end = bal(b)
    return max(0, start - end) if end < start else 0


def analyze_game(
    game: chess.pgn.Game,
    engine_path: str,
    player_color: str,
    player_rating: Optional[int] = None,
    thresholds: Optional[Thresholds] = None,
    depth: int = 16,
    threads: int = 2,
    hash_mb: int = 256,
    maia_engine_path: Optional[str] = None,
    maia_weights_path: Optional[str] = None,
    book_path: Optional[str] = None,
    probe_threats: bool = True,
    progress_cb=None,
) -> GameReview:
    thresholds = thresholds or Thresholds()
    board = game.board()
    mainline = list(game.mainline_moves())
    clocks = [node.clock() for node in game.mainline()]
    base_secs, increment = time_control_parts(game.headers.get("TimeControl", ""))
    limit = chess.engine.Limit(depth=depth)
    probe_limit = chess.engine.Limit(depth=max(8, depth - 6))
    player_is_white = player_color == "White"

    eng = _Engines(engine_path, threads, hash_mb, maia_engine_path, maia_weights_path, book_path)
    raw: list[PlyData] = []
    still_in_book = eng.book is not None
    try:
        pre_info, pre_second = _analyse2(eng.stockfish, board, limit)

        for i, move in enumerate(mainline):
            mover_white = board.turn == chess.WHITE
            fen_before = board.fen()
            board_before = board.copy()
            san = board.san(move)
            move_number = board.fullmove_number

            pv = pre_info.get("pv") or []
            best_move = pv[0] if pv and pv[0] in board.legal_moves else move
            cp_before, mate_before = score_to_cp_and_mate(pre_info["score"])

            book_move, in_book, still_in_book = _book_facts(eng.book, board, move, still_in_book)

            board.push(move)
            delivered_mate = board.is_checkmate()
            game_over = board.is_game_over(claim_draw=True)
            cp_after, mate_after, post_info, post_second = _after_move(
                eng.stockfish, board, limit, delivered_mate, game_over)
            refutation = post_info.get("pv") or []

            ply = PlyData(
                ply=i + 1, move_number=move_number, color="White" if mover_white else "Black",
                played_san=san, played_uci=move.uci(),
                best_san=board_before.san(best_move), best_uci=best_move.uci(),
                fen_before=fen_before, fen_after=board.fen(),
                cp_before=cp_before, mate_before=mate_before,
                cp_after=cp_after, mate_after=mate_after,
                best_line_san=san_line(board_before, pv),
                refutation_san=san_line(board, refutation),
                material_before=_material(board_before, MATERIAL_ENDGAME),
                in_book=in_book, delivered_mate=delivered_mate, game_over_after=game_over,
                tactical_refutation=line_is_tactical(board, refutation, pov=mover_white) if refutation else False,
                tactical_best_line=line_is_tactical(board_before, pv, pov=mover_white) if pv else False,
                n_legal=board_before.legal_moves.count(), book_move=book_move,
                sac_points=_sacrifice(board_before, move, refutation),
                recapture=bool(i > 0 and board_before.move_stack and board_before.is_capture(move)
                               and _was_capture_on(board_before, move.to_square)),
            )
            if pre_second is not None:
                ply.second_cp, ply.second_mate = score_to_cp_and_mate(pre_second["score"])

            if probe_threats and not delivered_mate:
                best_val = comparable(cp_before, mate_before)
                ply.opp_threat, ply.my_threat, ply.opp_threat_san = _threat_probes(
                    eng.stockfish, board_before, best_move, pv, best_val, probe_limit, thresholds.threat_cp
                )

            if eng.maia is not None and mover_white == player_is_white:
                error = _add_maia_facts(ply, eng.maia, board_before, best_move, move)
                if error is not None:
                    eng.drop_maia(error)

            ply.clock_after, ply.time_spent = _clock_facts(clocks, i, base_secs, increment)
            raw.append(ply)
            pre_info, pre_second = post_info, post_second
            if progress_cb:
                progress_cb(i + 1, len(mainline))
    finally:
        eng.close()

    headers = dict(game.headers)
    tc_raw = headers.get("TimeControl", "")
    maia_used = any(p.maia_prob_best is not None for p in raw)
    review = GameReview(
        headers=headers, player_color=player_color, player_rating=player_rating,
        raw=raw, moves=[], time_control=time_control_category(tc_raw), time_control_raw=tc_raw,
        has_clocks=any(p.clock_after is not None for p in raw),
        maia_used=maia_used, maia_error=eng.maia_error,
        book_used=book_path is not None and os.path.exists(book_path),
        engine_name=eng.name, depth=depth, analysis_version=ANALYSIS_VERSION,
        maia_band=_maia_band(maia_weights_path) if maia_used else None,
    )
    classify_review(review, thresholds)
    return review


class _Engines:
    def __init__(self, engine_path: str, threads: int, hash_mb: int,
                 maia_engine_path: Optional[str], maia_weights_path: Optional[str],
                 book_path: Optional[str]):
        self.stockfish = chess.engine.SimpleEngine.popen_uci(engine_path)
        self.name = self.stockfish.id.get("name", "engine")
        try:
            self.stockfish.configure({"Threads": max(1, threads), "Hash": hash_mb})
        except Exception:
            pass

        self.maia: Optional[MaiaEngine] = None
        self.maia_error: Optional[str] = None
        if maia_engine_path:
            try:
                self.maia = MaiaEngine(maia_engine_path, maia_weights_path or "")
            except MaiaError as e:
                self.maia_error = str(e)

        self.book = None
        if book_path and os.path.exists(book_path):
            try:
                self.book = chess.polyglot.open_reader(book_path)
            except Exception:
                self.book = None

    def drop_maia(self, error: str) -> None:
        self.maia_error = error
        self.maia.quit()
        self.maia = None

    def close(self) -> None:
        try:
            self.stockfish.quit()
        except Exception:
            pass
        if self.maia is not None:
            self.maia.quit()
        if self.book is not None:
            self.book.close()


def _book_facts(book, board: chess.Board, move: chess.Move, still_in_book: bool) -> tuple[Optional[bool], bool, bool]:
    book_move = None
    if book is not None:
        try:
            book_move = any(e.move == move for e in book.find_all(board))
        except Exception:
            book_move = False
    in_book = False
    if still_in_book:
        try:
            book.find(board)
            in_book = True
        except (IndexError, KeyError):
            still_in_book = False
    return book_move, in_book, still_in_book


def _after_move(engine: chess.engine.SimpleEngine, board: chess.Board, limit: chess.engine.Limit,
                delivered_mate: bool, game_over: bool) -> tuple[Optional[int], Optional[int], dict, Optional[dict]]:
    if delivered_mate:
        return None, 0, {"score": chess.engine.PovScore(chess.engine.Mate(0), board.turn), "pv": []}, None
    if game_over:
        return 0, None, {"score": chess.engine.PovScore(chess.engine.Cp(0), board.turn), "pv": []}, None
    post_info, post_second = _analyse2(engine, board, limit)
    a_cp, a_mate = score_to_cp_and_mate(post_info["score"])
    cp_after = -a_cp if a_cp is not None else None
    mate_after = -a_mate if a_mate is not None else None
    return cp_after, mate_after, post_info, post_second


def _add_maia_facts(ply: PlyData, maia: MaiaEngine, board_before: chess.Board,
                    best_move: chess.Move, move: chess.Move) -> Optional[str]:
    try:
        pol = maia.policy(board_before)
        top = max(pol.items(), key=lambda kv: kv[1])[0]
        ply.maia_top_san = board_before.san(chess.Move.from_uci(top))
        ply.maia_prob_best = pol.get(best_move.uci(), 0.0)
        ply.maia_prob_played = pol.get(move.uci(), 0.0)
    except MaiaError as e:
        return str(e)
    except Exception as e:
        return f"Maia error: {e}"
    return None


def _clock_facts(clocks: list, i: int, base_secs: Optional[int], increment: int) -> tuple[Optional[float], Optional[float]]:
    clock_after = clocks[i] if i < len(clocks) else None
    if clock_after is None:
        return None, None
    prev = clocks[i - 2] if i >= 2 else (float(base_secs) if base_secs else None)
    if prev is None:
        return clock_after, None
    return clock_after, max(0.0, prev - clock_after + increment)


def _was_capture_on(board_before: chess.Board, square: int) -> bool:
    last = board_before.pop()
    try:
        return last.to_square == square and board_before.is_capture(last)
    finally:
        board_before.push(last)


def _threat_probes(
    engine: chess.engine.SimpleEngine,
    board_before: chess.Board,
    best_move: chess.Move,
    best_pv: list[chess.Move],
    best_val: int,
    limit: chess.engine.Limit,
    threat_cp: int,
) -> tuple[bool, bool, Optional[str]]:
    def free_move_gains(b: chess.Board, baseline_val: Optional[int], min_material: int) -> tuple[bool, Optional[str]]:
        b = chess.Board(b.fen())
        try:
            info = _analyse(engine, b, limit)
        except Exception:
            return False, None
        cp, mate = score_to_cp_and_mate(info["score"])
        pv = info.get("pv") or []
        first = b.san(pv[0]) if pv and pv[0] in b.legal_moves else None
        if pv and line_is_tactical(b, pv, pov=b.turn, min_material=min_material):
            return True, first
        if baseline_val is not None and mate is None and abs(baseline_val) < 5000:
            return comparable(cp, None) - baseline_val >= threat_cp, first
        return False, first

    if board_before.is_check():
        opp_threat, opp_san = True, "check"
    else:
        b = board_before.copy()
        b.push(chess.Move.null())
        opp_threat, opp_san = free_move_gains(b, -best_val, min_material=1)
    b = board_before.copy()
    b.push(best_move)
    if b.is_check() or b.is_checkmate():
        my_threat = True
    else:
        my_threat = bool(best_pv) and line_is_tactical(board_before, best_pv, pov=board_before.turn, min_material=2)
    return opp_threat, my_threat, (opp_san if opp_threat else None)


def classify_ply(p: PlyData, t: Thresholds, book_used: bool, game_phase: str = "") -> MoveReview:
    played_best = p.played_uci == p.best_uci
    best_val = comparable(p.cp_before, p.mate_before)
    played_val = comparable(p.cp_after, p.mate_after)
    win_before = win_percent(p.cp_before, p.mate_before)
    win_after = win_percent(p.cp_after, p.mate_after)
    if p.delivered_mate:
        win_after, played_val = 100.0, MATE_VALUE
    pp_loss = max(0.0, win_before - win_after)
    cp_loss = max(0, min(best_val - played_val, 2000))
    if played_best:
        pp_loss, cp_loss = 0.0, 0

    severity = _severity(pp_loss, played_best, p.delivered_mate, t)
    severity, special = _special_label(p, t, severity, win_before, win_after)
    missed, reason = _missed_opportunity(p, t)
    standing = _standing(best_val, t)
    phase, phase_why = _threat_phase(p, standing)
    move_type = _move_type(p, t, book_used, game_phase, severity, missed, cp_loss)

    return MoveReview(
        ply=p.ply, move_number=p.move_number, color=p.color,
        label=f"{p.move_number}{'.' if p.color == 'White' else '...'}",
        played_san=p.played_san, best_san=p.best_san, fen_before=p.fen_before,
        played_uci=p.played_uci, best_uci=p.best_uci,
        eval_before_cp=p.cp_before, eval_after_cp=p.cp_after,
        mate_before=p.mate_before, mate_after=p.mate_after,
        eval_before_white=fmt_eval_white(p.cp_before, p.mate_before, p.color),
        eval_after_white=("1-0" if p.color == "White" else "0-1") if p.delivered_mate else fmt_eval_white(p.cp_after, p.mate_after, p.color),
        win_before=win_before, win_after=win_after, pp_loss=pp_loss, cp_loss=cp_loss,
        accuracy=move_accuracy(pp_loss),
        severity=severity, missed_opportunity=missed, missed_reason=reason,
        standing=standing, phase=phase, move_type=move_type,
        best_line_san=p.best_line_san, refutation_san=p.refutation_san,
        maia_top_san=p.maia_top_san, maia_prob_best=p.maia_prob_best, maia_prob_played=p.maia_prob_played,
        phase_why=phase_why, clock_after=p.clock_after, time_spent=p.time_spent,
        special_why=special, game_phase=game_phase,
    )


def _severity(pp_loss: float, played_best: bool, delivered_mate: bool, t: Thresholds) -> str:
    if delivered_mate or played_best or pp_loss < 1.0:
        return "Best"
    if pp_loss < t.inaccuracy_pp:
        return "Good"
    if pp_loss < t.mistake_pp:
        return "Inaccuracy"
    if pp_loss < t.blunder_pp:
        return "Mistake"
    return "Blunder"


def _special_label(p: PlyData, t: Thresholds, severity: str,
                   win_before: float, win_after: float) -> tuple[str, str]:
    if (severity in ("Best", "Good") and p.ply <= 2 * t.opening_ply and not p.delivered_mate
            and (p.book_move or _named_opening(p.fen_after))):
        return "Book", ""
    if severity != "Best" or p.played_uci != p.best_uci or p.delivered_mate:
        return severity, ""
    from sacrifice import sacrifice
    sac, avoidable = sacrifice(p.fen_before, p.played_uci) if not p.recapture else (0, 0)
    if (sac >= t.brilliant_sac and avoidable >= t.brilliant_sac
            and win_before < t.brilliant_max_win and win_after >= 45.0):
        return "Brilliant", (f"a sound sacrifice: after the captures you are {sac} point{'s' if sac != 1 else ''} "
                             "of material down, and other moves would have kept it")
    if ((p.n_legal or 0) > 2 and (p.second_cp is not None or p.second_mate is not None)
            and "x" not in p.played_san
            and not chess.Board(p.fen_before).is_check()
            and win_before < t.great_max_win):
        cost = win_before - win_percent(p.second_cp, p.second_mate)
        if cost >= t.great_pp:
            return "Great", f"the only good move: the next best would have cost {cost:.0f} points of win chance"
    return severity, ""


def _missed_opportunity(p: PlyData, t: Thresholds) -> tuple[bool, str]:
    had_mate = p.mate_before is not None and p.mate_before > 0
    kept_mate = p.delivered_mate or (p.mate_after is not None and p.mate_after > 0)
    if had_mate and not kept_mate:
        return True, f"forced mate in {p.mate_before} was available"
    if not had_mate and p.mate_after is None and p.cp_after is not None and p.cp_before is not None:
        gap = mover_cp(p.cp_before, None) - mover_cp(p.cp_after, None)
        if gap >= t.missed_opportunity_cp and p.cp_after >= t.missed_still_ok_cp:
            return True, f"{p.best_san} was {gap / 100:.1f} pawns better ({p.cp_before / 100:+.2f} vs {p.cp_after / 100:+.2f} for you)"
    return False, ""


def _standing(best_val: int, t: Thresholds) -> str:
    if best_val >= t.winning_cp:
        return "Winning"
    if best_val <= -t.winning_cp:
        return "Losing"
    return "Balanced"


def _threat_phase(p: PlyData, standing: str) -> tuple[str, str]:
    if p.opp_threat_san:
        opp_why = "you were in check" if p.opp_threat_san == "check" else f"opponent threatened {p.opp_threat_san}"
    else:
        opp_why = "opponent had a threat"
    my_why = f"your best move {p.best_san} carries a threat"
    if p.delivered_mate:
        return "Attack", "checkmate"
    if p.opp_threat is None and p.my_threat is None:
        return "Neutral", "threat probes not run"
    if p.opp_threat and not p.my_threat:
        return "Defense", opp_why
    if p.my_threat and not p.opp_threat:
        return "Attack", my_why
    if p.opp_threat and p.my_threat:
        return ("Defense" if standing == "Losing" else "Attack"), f"both sides had threats: {opp_why}; {my_why}"
    return "Neutral", "no concrete threat either way"


def _move_type(p: PlyData, t: Thresholds, book_used: bool, game_phase: str,
               severity: str, missed: bool, cp_loss: int) -> str:
    if p.delivered_mate:
        return "Tactical"
    if game_phase == "Endgame" or (not game_phase and p.material_before <= t.endgame_material):
        return "Endgame"
    if game_phase == "Opening" or (not game_phase and ((book_used and p.in_book and p.ply <= 2 * t.opening_ply)
                                                       or (not book_used and p.ply <= t.opening_ply))):
        return "Opening"
    big_swing = cp_loss >= t.tactical_swing_cp
    if severity in ("Inaccuracy", "Mistake", "Blunder"):
        return "Tactical" if (p.tactical_refutation or big_swing) else "Positional"
    if missed:
        return "Tactical" if (p.tactical_best_line or big_swing) else "Positional"
    return "Tactical" if p.tactical_best_line else "Positional"


def classify_review(review: GameReview, thresholds: Thresholds) -> GameReview:
    review.moves, review.opp_moves = [], []
    prev = None
    phases = game_phases([p.fen_before for p in review.raw])
    for p, ph in zip(review.raw, phases):
        m = classify_ply(p, thresholds, review.book_used, ph)
        if prev is not None:
            _turns_the_game(p, m, prev)
        (review.moves if p.color == review.player_color else review.opp_moves).append(m)
        prev = m
    return review


def _turns_the_game(p: PlyData, m: MoveReview, prev: MoveReview) -> None:
    if m.severity != "Best" or p.played_uci != p.best_uci or p.delivered_mate:
        return
    if prev.severity not in ("Mistake", "Blunder") or (p.n_legal or 0) <= 2 or p.recapture:
        return
    if p.second_cp is None and p.second_mate is None:
        return
    before = 100.0 - prev.win_before
    after = m.win_after
    crosses = (before < 35 and after >= 45) or (before < 65 and after >= 80)
    if not crosses:
        return
    second = win_percent(p.second_cp, p.second_mate)
    if second - before >= 0.5 * (after - before):
        return
    m.severity = "Great"
    swing = "from losing to equal" if before < 35 and after < 80 else (
        "from losing to winning" if before < 35 else "from equal to winning")
    m.special_why = (f"turns the game {swing} after their {prev.severity.lower()}: "
                     f"{before:.0f}% → {after:.0f}% win chance, and the next best move "
                     f"would only reach {second:.0f}%")


_OPENINGS: Optional[dict] = None


def openings_path() -> str:
    import sys
    for base in (getattr(sys, "_MEIPASS", ""), os.path.dirname(os.path.abspath(__file__))):
        p = os.path.join(base, "data", "openings.tsv")
        if base and os.path.exists(p):
            return p
    return ""


# Lichess opening list, CC0.
def openings() -> dict:
    global _OPENINGS
    if _OPENINGS is None:
        _OPENINGS = {}
        path = openings_path()
        if path:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("#"):
                        continue
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) == 3:
                        _OPENINGS[parts[0]] = (parts[1], parts[2]) if parts[2] else None
    return _OPENINGS


def epd(fen: str) -> str:
    return " ".join(fen.split(" ")[:4])


def _named_opening(fen: str) -> bool:
    return epd(fen) in openings()


def opening_name(review: GameReview) -> Optional[tuple[str, str]]:
    best = None
    for p in review.raw[:40]:
        hit = openings().get(epd(p.fen_after))
        if hit:
            best = hit
    return best


def summarize(review: GameReview, opponent: bool = False) -> dict:
    from collections import Counter
    from statistics import median

    ms = review.opp_moves if opponent else review.moves
    sev = Counter(m.severity for m in ms)
    missed = [m for m in ms if m.missed_opportunity]
    maia_scored = [m for m in ms if m.maia_prob_best is not None]
    return {
        "total_moves": len(ms),
        "severity_counts": dict(sev),
        "standing_counts": dict(Counter(m.standing for m in ms)),
        "phase_counts": dict(Counter(m.phase for m in ms)),
        "type_counts": dict(Counter(m.move_type for m in ms)),
        "missed_opportunities": len(missed),
        "accuracy": (sum(m.accuracy for m in ms) / len(ms)) if ms else 0.0,
        "median_cp_loss": median(m.cp_loss for m in ms) if ms else 0,
        "avg_pp_loss": (sum(m.pp_loss for m in ms) / len(ms)) if ms else 0.0,
        "maia_top_match_rate": (
            sum(1 for m in maia_scored if m.maia_top_san == m.played_san) / len(maia_scored)
            if maia_scored else None
        ),
        "maia_avg_prob_played": (
            sum(m.maia_prob_played for m in maia_scored) / len(maia_scored) if maia_scored else None
        ),
        "errors_by_standing": dict(Counter(m.standing for m in ms if m.severity in ("Mistake", "Blunder"))),
        "errors_by_phase": dict(Counter(m.phase for m in ms if m.severity in ("Mistake", "Blunder"))),
        "errors_by_type": dict(Counter(m.move_type for m in ms if m.severity in ("Mistake", "Blunder"))),
        "time_control": review.time_control,
    }
