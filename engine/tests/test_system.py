import ast
import glob
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import api as API
import engines as ENG
import store
import system as SYS
from chess_analysis import parse_games
from harness import FAKE_LC0, HERE, TMP, check, library


def private_uses(root: str) -> list[str]:
    paths = {os.path.relpath(f, root)[:-3].replace(os.sep, "."): f
             for f in glob.glob(os.path.join(root, "*.py")) + glob.glob(os.path.join(root, "routes", "*.py"))}
    out = []
    for f in sorted(list(paths.values()) + glob.glob(os.path.join(root, "..", "tools", "*.py"))):
        with open(f, encoding="utf-8") as src:
            nodes = list(ast.walk(ast.parse(src.read())))
        bound = {a.asname or a.name for n in nodes if isinstance(n, ast.Import) for a in n.names if a.name in paths}
        bound |= {a.asname or a.name for n in nodes if isinstance(n, ast.ImportFrom) and n.module == "routes" for a in n.names}
        for n in nodes:
            if isinstance(n, ast.ImportFrom) and n.module in paths:
                found = [f"{n.module}.{a.name}" for a in n.names if a.name.startswith("_")]
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in bound:
                found = [f"{n.value.id}.{n.attr}"] if n.attr.startswith("_") and not n.attr.startswith("__") else []
            else:
                continue
            out += [f"{os.path.basename(f)}:{n.lineno} {x}" for x in found]
    return out


def imported_alone(root: str) -> list[str]:
    names = [os.path.relpath(f, root)[:-3].replace(os.sep, ".")
             for f in glob.glob(os.path.join(root, "*.py")) + glob.glob(os.path.join(root, "routes", "*.py"))]

    def alone(name: str):
        r = subprocess.run([sys.executable, "-c", f"import {name}"], cwd=root, capture_output=True, text=True, timeout=60)
        return None if r.returncode == 0 else f"{name}: {(r.stderr.strip().splitlines() or ['?'])[-1]}"
    with ThreadPoolExecutor(4) as pool:
        return [x for x in pool.map(alone, sorted(names)) if x]


def test():
    broken = imported_alone(HERE)
    check(not broken, f"every engine module imports on its own ({broken})")
    private = private_uses(HERE)
    check(not private, f"no module reaches another's private (_) names ({private})")
    library()
    print("2k. V11: other systems (system.py)")
    saved = (SYS.MAC, SYS.WINDOWS, SYS.LINUX, SYS.NAME)
    for flags, name in (((True, False, False), "mac"), ((False, True, False), "windows"), ((False, False, True), "linux")):
        SYS.MAC, SYS.WINDOWS, SYS.LINUX = flags; SYS.NAME = name
        su = SYS.setup("/home/x/data")
        check(su["os"] == name and su["shell"] and su["stockfish"] and su["maia"] and su["book"] and (su["lc0"] or su["lc0_note"]),
              f"Setup has a command for every part on {name}")
        check(SYS.data_dir().endswith(("Chess Review", "chess-review")), f"a data folder on {name}")
    SYS.MAC, SYS.WINDOWS, SYS.LINUX, SYS.NAME = saved
    SYS.WINDOWS = True
    hint = SYS.install_hint("stockfish")
    SYS.WINDOWS = saved[1]
    check("winget install" in hint, "the not-found message gives this system's command")
    os.makedirs(os.path.join(store.data_dir(), "engines", "lc0-v0.31"), exist_ok=True)
    fake = os.path.join(store.data_dir(), "engines", "lc0-v0.31", "lc0")
    shutil.copy(FAKE_LC0, fake); os.chmod(fake, 0o755)
    _path = os.environ["PATH"]; os.environ["PATH"] = os.path.dirname(sys.executable)
    _dirs = SYS.engine_dirs; SYS.engine_dirs = lambda: []
    check(ENG.find("lc0") == fake, "an engine unzipped into the data folder's engines/ is found")
    try:
        API.need_stockfish(); refused = ""
    except API.ApiError as e:
        refused = str(e)
    check(SYS.install_hint("stockfish") in refused, "a clean computer: Analyse is refused with the install command")
    os.environ["PATH"] = _path; SYS.engine_dirs = _dirs
    os.environ["CHESS_REVIEW_ENGINE_DIRS"] = os.pathsep.join(["/x/a", "", "/x/b"])
    check(SYS.engine_dirs() == ["/x/a", "/x/b"], "CHESS_REVIEW_ENGINE_DIRS overrides where engines are looked for")
    os.environ["CHESS_REVIEW_ENGINE_DIRS"] = ""
    check(SYS.engine_dirs() == [], "an empty CHESS_REVIEW_ENGINE_DIRS means a clean computer")
    del os.environ["CHESS_REVIEW_ENGINE_DIRS"]
    shutil.rmtree(os.path.join(store.data_dir(), "engines"))
    check(isinstance(SYS.low_priority("sf"), list), "engines start at low priority where nice exists")
    _tconf = json.load(open(os.path.join(os.path.dirname(HERE), "tauri", "src-tauri", "tauri.conf.json")))
    check(API.VERSION == _tconf["version"], f"the engine's version matches the app's ({API.VERSION} / {_tconf['version']})")
    check("1400" in SYS.setup("/d", [1400])["maia"] and "1100" not in SYS.setup("/d", [1400])["maia"], "Setup fetches only the Maia nets that are missing")
    check(set(ENG.status(store.get_settings())["maia_missing"]) <= set(SYS.MAIA_BANDS), "status lists the missing Maia nets")
    _rg = []
    for _i, (_tc, _elo, _d) in enumerate([("60+0", 1010, "2026.10.01"), ("60+0", 1050, "2026.10.03"), ("1800+0", 1600, "2026.10.02")]):
        _g = parse_games(f'[Event "r{_i}"]\n[Site "rt{_i}"]\n[Date "{_d}"]\n[White "TestPlayer"]\n[Black "Opp"]\n[WhiteElo "{_elo}"]\n[BlackElo "1000"]\n[TimeControl "{_tc}"]\n[Result "1-0"]\n\n1. e4 e5 1-0')[0]
        _rg.append(store.add_game(_g, {"chesscom_user": "TestPlayer", "lichess_user": ""})[0])
    _rs = store.my_ratings()
    check(_rs["bullet"]["elo"] == 1050 and _rs["bullet"]["at"] == "2026-10-03" and _rs["classical"]["elo"] == 1600, f"rating: your latest game of each time control ({_rs.get('bullet')})")
    _s = dict(store.get_settings(), rating_auto=True, rating_tc="classical", rating=1234)
    check(store.my_rating("bullet", _s) == 1050 and store.my_rating(None, _s) == 1600 and store.my_rating("daily", _s) == 1600, "rating: per time control, else your main one")
    check(store.my_rating("bullet", dict(_s, rating_auto=False)) == 1234, "rating: typed by hand when automatic is off")
    store.delete_games(_rg, remember=False)
    _md = os.path.join(TMP, "maia-bands"); os.makedirs(_md, exist_ok=True)
    for _b in SYS.MAIA_BANDS:
        open(os.path.join(_md, f"maia-{_b}.pb.gz"), "w").close()
    _ms = dict(store.get_settings(), lc0_path=FAKE_LC0, maia_dir=_md, use_maia=True, rating_auto=False, rating=1400)
    check(ENG.pick_maia(_ms, 1171)[1].endswith("maia-1200.pb.gz") and ENG.pick_maia(_ms)[1].endswith("maia-1400.pb.gz"),
          "Maia: a blitz game at 1171 is compared with Maia 1200, not your typed 1400")
    check(store.get_settings()["tips_seen"] == [], "a fresh install has seen no first-visit notes")
    store.set_settings({"tips_seen": ["library"]}); check(store.get_settings()["tips_seen"] == ["library"], "a dismissed note is remembered")
    store.set_settings({"tips_seen": []})
