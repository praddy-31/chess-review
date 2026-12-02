import gzip
import os
import shutil
import sqlite3
import subprocess
import sys

import backup
import store
from chess_analysis import parse_games
from harness import HERE, check, library


def test():
    empty_library()
    library()
    print("2g. V7: backups")
    bk = backup.make()
    check(bk["bytes"] > 0 and backup.list_backups()[0]["name"] == bk["name"], "backup made and listed")
    st_ = backup.stage_restore(bk["name"])
    check(st_["games"] == store.count_games() and backup.pending(), "a backup checks out and is staged for the next start")
    check(backup.cancel_restore() and not backup.pending(), "a staged restore can be cancelled")
    try:
        backup.stage_restore("../chess.sqlite"); bad = False
    except ValueError:
        bad = True
    check(bad, "restore refuses anything that isn't a backup file")
    restore_checks()
    backup_files()


def empty_library():
    print("2g. an empty library")
    made = backup.auto_if_due()
    check(store.count_games() == 0 and made is None and backup.list_backups() == [], f"no automatic backup of an empty library ({made})")


def _gz(path, data):
    with gzip.open(path, "wb") as g:
        g.write(data)


def _try(fn):
    try:
        return fn()
    except ValueError:
        return "refused"
    except Exception as e:
        return repr(e)


def _starts():
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), "--token", "T", "--parent-pipe"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = proc.stdout.readline()
    proc.stdin.close()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    return line.startswith("LISTENING")


def restore_checks():
    print("2g. a bad backup can't replace the database")
    n = store.count_games()
    good = backup.make()["name"]
    whole = open(os.path.join(backup.folder(), good), "rb").read()
    raw = gzip.decompress(whole)
    plain = os.path.join(backup.folder(), "plain.sqlite")
    con = sqlite3.connect(plain)
    con.execute("CREATE TABLE other (x)")
    con.commit()
    con.close()
    bad = {"chess-2000-01-01-000001.sqlite.gz": whole[:len(whole) * 2 // 3],
           "chess-2000-01-01-000002.sqlite.gz": b"garbage, not gzip"}
    for name, data in bad.items():
        open(os.path.join(backup.folder(), name), "wb").write(data)
    _gz(os.path.join(backup.folder(), "chess-2000-01-01-000003.sqlite.gz"), b"garbage inside a good gzip")
    _gz(os.path.join(backup.folder(), "chess-2000-01-01-000004.sqlite.gz"), open(plain, "rb").read())
    os.remove(plain)
    empty = os.path.join(backup.folder(), "empty.sqlite")
    open(empty, "wb").write(raw)
    con = sqlite3.connect(empty)
    con.execute("DELETE FROM games")
    con.commit()
    con.close()
    _gz(os.path.join(backup.folder(), "chess-2000-01-01-000005.sqlite.gz"), open(empty, "rb").read())
    os.remove(empty)
    for i in range(1, 6):
        name = f"chess-2000-01-01-00000{i}.sqlite.gz"
        check(_try(lambda: backup.stage_restore(name)) == "refused" and not backup.pending(), f"bad backup {i} refused, nothing staged")
    st_ = backup.stage_restore(good)
    check(_try(lambda: backup.stage_restore("chess-2000-01-01-000001.sqlite.gz")) == "refused" and backup.pending()
          and backup.check(os.path.join(store.data_dir(), backup.PENDING)) == st_["games"], "a staged restore survives a failed second one")
    backup.cancel_restore()
    pend = os.path.join(store.data_dir(), backup.PENDING)
    for what, data in (("half-copied", raw[:len(raw) // 3]), ("garbage", b"garbage")):
        open(pend, "wb").write(data)
        ok = _starts()
        check(ok and _try(store.count_games) == n and not backup.pending(), f"a {what} staged restore: the app starts on the old data")
    rejected = [f for f in os.listdir(store.data_dir()) if f.startswith("restore-rejected-")]
    check(len(rejected) == 2, "the rejected files are kept aside")
    store.add_game(parse_games("1. e4 c5")[0], store.get_settings())
    backup.stage_restore(good)
    check(backup.apply_pending() and store.count_games() == n, "control: an intact backup restores")



def backup_files():
    print("2g. backup files")
    for f in os.listdir(backup.folder()):
        os.remove(os.path.join(backup.folder(), f))
    backup.stage_restore(backup.make()["name"])
    backup.apply_pending()
    before = [b["name"] for b in backup.list_backups() if "-before-restore" in b["name"]]
    os.utime(os.path.join(backup.folder(), before[0]), (946684800, 946684800))
    for _ in range(12):
        backup.make()
    names = [b["name"] for b in backup.list_backups()]
    check(len([n for n in names if "-before-restore" not in n]) == 10, "12 backups in a row (same second) leave 10")
    for i in range(12):
        open(os.path.join(backup.folder(), f"chess-2001-01-01-0000{i:02d}.sqlite.gz"), "wb").write(gzip.compress(b"x"))
    backup.prune()
    names = [b["name"] for b in backup.list_backups()]
    check(len(before) == 1 and before[0] in names, "the copy made before a restore isn't rotated away")
    real = shutil.copyfileobj

    def dies(src, dst):
        dst.write(src.read(1000))
        raise OSError("disk full")
    shutil.copyfileobj = dies
    try:
        backup.make()
        died = False
    except OSError:
        died = True
    finally:
        shutil.copyfileobj = real
    whole = []
    for f in os.listdir(backup.folder()):
        try:
            whole.append(f.endswith(".sqlite.gz") and bool(gzip.decompress(open(os.path.join(backup.folder(), f), "rb").read())))
        except (OSError, EOFError):
            whole.append(False)
    check(died and all(whole) and len(whole) == len(names), "a backup that fails mid-write leaves no file behind")
