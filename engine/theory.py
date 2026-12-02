# Opening theory: the bundled Lichess opening list, CC0.
from __future__ import annotations

import json
import time
from typing import Optional

import chess
import chess.engine

import dates
import repertoire
import store
import study
from chess_analysis import openings, epd

MAX_STARS = 80
MAX_ENGINE = 40
ENGINE_DEPTH = 14


def search(q: str, limit: int = 40) -> list[dict]:
    import re
    norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[-_:,./()]+", " ", re.sub(r"['’‘`´]", "", s.lower()))).strip()
    words = norm(q).split()
    t = repertoire.theory_tree()
    seen = set()
    out = []
    for pos, v in openings().items():
        if not v or pos not in t["parent"]:
            continue
        eco, name = v
        if (eco, name) in seen:
            continue
        hay = norm(f"{eco} {name}")
        if words and not all(w in hay for w in words):
            continue
        seen.add((eco, name))
        path = repertoire.path_to(pos)
        out.append({"eco": eco, "name": name, "epd": pos, "moves": path, "plies": len(path), "size": t["size"].get(pos, 1)})
    out.sort(key=lambda r: (r["name"].count(":") + r["name"].count(","), r["plies"], -r["size"]))
    for r in out[:limit]:
        b = chess.Board()
        sans = []
        for u in r["moves"]:
            mv = chess.Move.from_uci(u)
            sans.append(b.san(mv)); b.push(mv)
        r["san"] = sans
        r["fen"] = b.fen()
        r["side"] = "Black" if any(w in r["name"] for w in ("Defense", "Defence", "Countergambit", "Counter-Gambit")) else "White"
    return out[:limit]


def _engine():
    import engines
    path = engines.find("stockfish", store.get_settings().get("stockfish_path", ""))
    if not path:
        return None
    eng = chess.engine.SimpleEngine.popen_uci(path)
    try:
        eng.configure({"Threads": 1, "Hash": 64})
    except Exception:
        pass
    return eng


def _path_stars(color: str, moves: list[str]) -> list[tuple]:
    out = []
    b = chess.Board()
    for i, u in enumerate(moves):
        if (b.turn == chess.WHITE) == (color == "White"):
            out.append((b.fen(), moves[:i], u, b.san(chess.Move.from_uci(u)), "theory"))
        b.push(chess.Move.from_uci(u))
    return out


class _Helper:
    def __init__(self, eng, level: int):
        self.eng = eng
        self.used = 0
        self.max_extend = MAX_ENGINE * (2 if level >= 4 else 1)
        self.tail = 4 if level == 5 else None

    def main_line(self, bd: chess.Board, keep: list[dict]) -> dict:
        if self.eng is None or len(keep) < 2 or self.used >= MAX_ENGINE:
            return keep[0]
        infos = self.eng.analyse(bd, chess.engine.Limit(depth=12), multipv=min(5, len(keep)),
                                 root_moves=[chess.Move.from_uci(c["uci"]) for c in keep])
        self.used += 1
        sc = {}
        for inf in infos if isinstance(infos, list) else [infos]:
            if inf.get("pv"):
                sc[inf["pv"][0].uci()] = inf["score"].relative.score(mate_score=10000)
        if not sc:
            return keep[0]
        top = max(sc.values())
        ok = [c for c in keep if c["uci"] in sc and sc[c["uci"]] >= top - 50]
        return max(ok, key=lambda c: c["size"]) if ok else keep[0]

    def extend(self, bd: chess.Board, engine_moves: int) -> Optional[chess.Move]:
        if self.eng is None or self.used >= self.max_extend or (self.tail is not None and engine_moves >= self.tail):
            return None
        info = self.eng.analyse(bd, chess.engine.Limit(depth=ENGINE_DEPTH))
        self.used += 1
        return (info.get("pv") or [None])[0]


def _grow(helper: _Helper, board: chess.Board, moves: list[str], stars: list[tuple], color: str, family: str,
          cap: int, max_stars: int) -> None:
    stack = [(board.copy(stack=False), list(moves), len(stars), 0)]
    seen = set()

    def follow(bd, mvs, uci, mine, eng_n):
        nb = bd.copy(stack=False); nb.push(chess.Move.from_uci(uci))
        stack.append((nb, mvs + [uci], mine, eng_n))
    while stack and len(stars) < max_stars:
        bd, mvs, mine, eng_n = stack.pop()
        e = epd(bd.fen())
        if e in seen or bd.is_game_over():
            continue
        seen.add(e)
        th = repertoire.theory_children(bd.fen())
        if (bd.turn == chess.WHITE) == (color == "White"):
            if mine >= cap:
                continue
            if th:
                keep = [c for c in th if not c["name"] or family in c["name"]] or th
                pick, src = helper.main_line(bd, keep), "theory"
            else:
                mv = helper.extend(bd, eng_n)
                if mv is None:
                    continue
                pick, src = {"uci": mv.uci(), "san": bd.san(mv)}, "engine"
            stars.append((bd.fen(), mvs, pick["uci"], pick["san"], src))
            follow(bd, mvs, pick["uci"], mine + 1, eng_n + (src == "engine"))
        else:
            replies = [c["uci"] for c in th]
            if not replies and mine < cap:
                mv = helper.extend(bd, eng_n)
                if mv is not None:
                    replies = [mv.uci()]
            for u in reversed(replies):
                follow(bd, mvs, u, mine, eng_n)


def _save(color: str, name: str, moves: list[str], level: int, cap: int, stars: list[tuple]) -> dict:
    added = replaced = trimmed = 0
    with store.db() as con:
        study.ensure_schema(con)
        for r in con.execute("SELECT epd, path FROM repertoire WHERE color = ? AND opening = ?", (color, name)).fetchall():
            if len(json.loads(r["path"])) // 2 >= cap:
                con.execute("DELETE FROM repertoire WHERE color = ? AND epd = ?", (color, r["epd"]))
                trimmed += 1
        con.execute("INSERT OR REPLACE INTO study_openings (color, opening, moves, level, added) VALUES (?,?,?,?,COALESCE("
                    "(SELECT added FROM study_openings WHERE color = ? AND opening = ?), ?))",
                    (color, name, json.dumps(moves), level, color, name, time.time()))
        for fen, mvs, uci, san, src in stars:
            e = epd(fen)
            old = con.execute("SELECT uci, opening FROM repertoire WHERE color = ? AND epd = ?", (color, e)).fetchone()
            if old and old["uci"] == uci:
                if not old["opening"]:
                    con.execute("UPDATE repertoire SET opening = ? WHERE color = ? AND epd = ?", (name, color, e))
                continue
            if old:
                replaced += 1
            n = con.execute("SELECT COUNT(*) FROM op_moves m JOIN games g ON g.okey = m.g WHERE m.z = ? AND m.uci = ? AND g.player_color = ?",
                            (repertoire.zkey(chess.Board(fen)), uci, color)).fetchone()[0]
            con.execute("INSERT OR REPLACE INTO repertoire (color, epd, uci, san, fen, path, games, created, opening, source) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)", (color, e, uci, san, fen, json.dumps(mvs), n, time.time(), name, src))
            added += 1
    return {"added": added, "replaced": replaced, "trimmed": trimmed}


def learn(color: str, moves: list[str], rating: Optional[int], use_engine: bool = True, level: Optional[int] = None) -> dict:
    if color not in ("White", "Black"):
        raise ValueError("color must be White or Black")
    b, path = repertoire.walk_line(moves)
    name = next((p["opening"] for p in reversed(path) if p["opening"]), "Starting position")
    family = name.split(" ", 1)[1].split(":")[0] if " " in name else name
    level = int(level or store.get_settings().get("learn_depth", 3) or 3)
    level = min(5, max(1, level))
    cap = study.level_moves(level, rating)
    stars = _path_stars(color, moves)
    eng = _engine() if use_engine else None
    try:
        _grow(_Helper(eng, level), b, moves, stars, color, family, cap, MAX_STARS * (2 if level >= 4 else 1))
    finally:
        if eng is not None:
            try:
                eng.quit()
            except Exception:
                pass
    changed = _save(color, name, moves, level, cap, stars)
    lines = study.sync_lines(color)
    return {"opening": name, **changed, "theory": sum(1 for s in stars if s[4] == "theory"),
            "engine": sum(1 for s in stars if s[4] == "engine"), "cap": cap, "level": level, "lines": lines}


def by_name(name: str) -> Optional[dict]:
    nm = name.split(" ", 1)[1] if len(name) > 4 and name[0] in "ABCDE" and name[1:3].isdigit() and name[3] == " " else name
    t = repertoire.theory_tree()
    best = None
    for pos, v in openings().items():
        if v and v[1] == nm and pos in t["parent"]:
            p = repertoire.path_to(pos)
            if best is None or len(p) < len(best["moves"]):
                best = {"eco": v[0], "name": v[1], "epd": pos, "moves": p}
    if best:
        b = chess.Board()
        best["san"] = []
        for u in best["moves"]:
            mv = chess.Move.from_uci(u); best["san"].append(b.san(mv)); b.push(mv)
        best["fen"] = b.fen()
        best["side"] = "Black" if any(w in nm for w in ("Defense", "Defence", "Countergambit")) else "White"
    return best


def recent(color: str, days: int = 90, limit: int = 8) -> list[dict]:
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    with store.db() as con:
        rows = con.execute("SELECT opening, played_at FROM games WHERE player_color = ? AND opening IS NOT NULL AND opening != ''",
                           (color,)).fetchall()
    fam: dict = {}
    for r in rows:
        f = r["opening"].split(":")[0].split(",")[0].strip()
        d = fam.setdefault(f, {"family": f, "recent": 0, "before": 0, "last": ""})
        if (r["played_at"] or "") >= since:
            d["recent"] += 1
        else:
            d["before"] += 1
        d["last"] = max(d["last"], r["played_at"] or "")
    out = [d for d in fam.values() if d["recent"]]
    out.sort(key=lambda d: (-d["recent"], d["last"]), reverse=False)
    out = sorted(out, key=lambda d: -d["recent"])[:limit]
    for d in out:
        e = by_name(d["family"])
        if e:
            d.update({k: e[k] for k in ("eco", "moves", "san", "fen", "side")})
    return [d for d in out if "moves" in d]


def my_openings(color: str = "") -> list[dict]:
    day = dates.today()
    with store.db() as con:
        repertoire.ensure_schema(con)
        rows = con.execute(
            "SELECT color, opening, COUNT(*) n, SUM(reps >= 3) learned, SUM(due IS NOT NULL AND due <= ?) due, SUM(due IS NULL) new, "
            "MIN(created) since FROM repertoire WHERE opening IS NOT NULL" + (" AND color = ?" if color else "") +
            " GROUP BY color, opening ORDER BY MIN(created) DESC", (day, color) if color else (day,)).fetchall()
    return [dict(r) for r in rows]


def forget_opening(color: str, name: str) -> int:
    with store.db() as con:
        study.ensure_schema(con)
        n = con.execute("DELETE FROM repertoire WHERE color = ? AND opening = ?", (color, name)).rowcount
        con.execute("DELETE FROM study_openings WHERE color = ? AND opening = ?", (color, name))
    study.sync_lines(color)
    return n
