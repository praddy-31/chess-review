from __future__ import annotations

import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
import zlib
from typing import Optional

import store
import system

KEEP = 10
KEEP_BEFORE = 3
AUTO_DAYS = 7
PENDING = "restore-pending.sqlite"


def folder() -> str:
    d = os.path.join(store.data_dir(), "backups")
    os.makedirs(d, exist_ok=True)
    return d


def _name(kind: str) -> str:
    stem = time.strftime("chess-%Y-%m-%d-%H%M%S", time.localtime()) + ("-auto" if kind == "auto" else "")
    return _free(os.path.join(folder(), stem), ".sqlite.gz")


def _gzip_to(src, out: str) -> None:
    tmp = out + ".part"
    try:
        with gzip.open(tmp, "wb", compresslevel=6) as g:
            shutil.copyfileobj(src, g)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _free(stem: str, ext: str) -> str:
    path, i = stem + ext, 1
    while os.path.exists(path):
        i += 1
        path = f"{stem}-{i}{ext}"
    return path


def make(kind: str = "manual") -> dict:
    d = folder()
    fd, tmp = tempfile.mkstemp(suffix=".sqlite", dir=d)
    os.close(fd)
    try:
        src = sqlite3.connect(store.db_path(), timeout=30)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        out = _name(kind)
        with open(tmp, "rb") as f:
            _gzip_to(f, out)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    prune()
    store.set_meta("last_backup", repr(time.time()))
    return _entry(out)


def _entry(path: str) -> dict:
    st = os.stat(path)
    name = os.path.basename(path)
    return {"name": name, "bytes": st.st_size, "at": st.st_mtime, "kind": "auto" if "-auto" in name else "manual"}


def list_backups() -> list[dict]:
    d = folder()
    out = [_entry(os.path.join(d, n)) for n in os.listdir(d) if n.endswith(".sqlite.gz")]
    return sorted(out, key=lambda e: -e["at"])


def prune(keep: int = KEEP) -> int:
    gone = 0
    bs = list_backups()
    before = [e for e in bs if "-before-restore" in e["name"]]
    for e in [e for e in bs if e not in before][keep:] + before[KEEP_BEFORE:]:
        try:
            os.remove(os.path.join(folder(), e["name"]))
            gone += 1
        except OSError:
            pass
    return gone


def auto_if_due() -> Optional[dict]:
    bs = list_backups()
    if bs and time.time() - bs[0]["at"] < AUTO_DAYS * 86400:
        return None
    if store.count_games() == 0:
        return None
    return make("auto")


def auto_in_background() -> None:
    def run():
        try:
            auto_if_due()
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name="backup").start()


def _safe(name: str) -> str:
    if os.path.basename(name) != name or not name.endswith(".sqlite.gz"):
        raise ValueError("not a backup file")
    p = os.path.join(folder(), name)
    if not os.path.exists(p):
        raise FileNotFoundError(name)
    return p


def check(path: str) -> int:
    try:
        con = sqlite3.connect("file:" + urllib.parse.quote(path) + "?mode=ro", uri=True)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            n = con.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        finally:
            con.close()
    except sqlite3.DatabaseError:
        ok = False
    if not ok:
        raise ValueError("that backup is damaged")
    if not n:
        raise ValueError("that backup has no games")
    return n


def stage_restore(name: str) -> dict:
    p = _safe(name)
    dest = os.path.join(store.data_dir(), PENDING)
    tmp = dest + ".part"
    try:
        try:
            with gzip.open(p, "rb") as g, open(tmp, "wb") as f:
                shutil.copyfileobj(g, f)
        except (EOFError, zlib.error, gzip.BadGzipFile):
            raise ValueError("that backup is damaged")
        n = check(tmp)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {"staged": name, "games": n}


def cancel_restore() -> bool:
    p = os.path.join(store.data_dir(), PENDING)
    if os.path.exists(p):
        os.remove(p)
        return True
    return False


def pending() -> bool:
    return os.path.exists(os.path.join(store.data_dir(), PENDING))


def apply_pending() -> Optional[str]:
    p = os.path.join(store.data_dir(), PENDING)
    if not os.path.exists(p):
        return None
    try:
        check(p)
    except ValueError:
        bad = _free(os.path.join(store.data_dir(), time.strftime("restore-rejected-%Y-%m-%d-%H%M%S", time.localtime())), ".sqlite")
        os.replace(p, bad)
        print(f"restore refused: the staged backup is damaged; kept as {os.path.basename(bad)}", file=sys.stderr)
        return None
    db = store.db_path()
    if os.path.exists(db):
        keep = _free(os.path.join(folder(), time.strftime("chess-%Y-%m-%d-%H%M%S-before-restore", time.localtime())), ".sqlite.gz")
        with open(db, "rb") as f:
            _gzip_to(f, keep)
    for ext in ("-wal", "-shm"):
        try:
            os.remove(db + ext)
        except OSError:
            pass
    os.replace(p, db)
    return db


def reveal() -> bool:
    return system.reveal(folder())
