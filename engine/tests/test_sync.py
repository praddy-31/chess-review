import json
import time
import urllib.error
import urllib.parse

import store
import sync
from harness import check


def test():
    print("2b. account sync (simulated chess.com and Lichess)")
    def cc_pgn(i, white="TestPlayer", black="Opp"):
        return f'[Event "Live Chess"]\n[Site "Chess.com"]\n[White "{white}"]\n[Black "{black}"]\n[Result "1-0"]\n[TimeControl "180+2"]\n[Link "https://www.chess.com/game/live/{900+i}"]\n\n1. e4 e5 2. Nf3 Nc6 3. Bc4 Nf6 1-0'
    LI = [json.dumps({"id": f"li{i}xxxxx", "variant": "standard", "createdAt": 1000 + i,
                      "pgn": f'[Site "https://lichess.org/li{i}xxxxx"]\n[White "Opp"]\n[Black "testplayer"]\n[Result "0-1"]\n\n1. d4 d5 {i % 2 and "2. c4" or "2. Nf3"} 0-1'}) for i in range(3)]
    LI.append(json.dumps({"id": "var", "variant": "chess960", "createdAt": 2000, "pgn": '[Site "https://lichess.org/varxxxxx"]\n\n1. e4 *'}))
    calls = []
    def fake_json(url):
        calls.append(url)
        if url.endswith("/archives"):
            return {"archives": ["https://api.chess.com/pub/player/testplayer/games/2026/08", "https://api.chess.com/pub/player/testplayer/games/2026/09"]}
        if url.endswith("2026/08"):
            return {"games": [{"rules": "chess", "pgn": cc_pgn(1)}, {"rules": "chess960", "pgn": cc_pgn(2)}]}
        return {"games": [{"rules": "chess", "pgn": cc_pgn(3)}, {"rules": "chess", "pgn": cc_pgn(4)}]}
    def fake_lines(url):
        calls.append(url)
        since = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("since", ["0"])[0])
        return [l for l in LI if json.loads(l)["createdAt"] >= since]
    store.set_settings({"chesscom_user": "TestPlayer", "lichess_user": "TestPlayer"})
    sy = sync.Syncer(); sy.get_json = fake_json; sy.get_lines = fake_lines
    n0 = store.count_games()
    sy.start()
    for _ in range(100):
        if sy.snapshot()["state"] != "running": break
        time.sleep(0.05)
    st = sy.snapshot()
    check(st["state"] == "done" and st["added"] == 6 and store.count_games() == n0 + 6, f"first sync adds 3 chess.com + 3 Lichess games, skips variants ({st['added']}, {st['errors']})")
    check(all(g["player_color"] for g in store.list_games() if g["id"].startswith(("chesscom:90", "lichess:li"))), "my side known for synced games")
    check(not any(store.get_game(g["id"])["analysed"] for g in store.list_games() if g["id"].startswith("lichess:li")), "sync never analyses")
    calls.clear(); sy.start()
    for _ in range(100):
        if sy.snapshot()["state"] != "running": break
        time.sleep(0.05)
    st = sy.snapshot()
    check(st["added"] == 0 and not any(u.endswith("2026/08") for u in calls), "second sync re-reads only the latest month and newer Lichess games")
    check(st["last"]["state"] == "done", "last sync remembered")
    def boom(url):
        raise urllib.error.HTTPError(url, 404, "nf", {}, None)
    sy2 = sync.Syncer(); sy2.get_json = boom; sy2.get_lines = boom
    store.set_meta("sync_state", "{}")
    sy2.start()
    for _ in range(100):
        if sy2.snapshot()["state"] != "running": break
        time.sleep(0.05)
    check(any("no player" in e for e in sy2.snapshot()["errors"]), "unknown username gives a clear message")
    for gid in [g["id"] for g in store.list_games() if g["id"].startswith(("chesscom:90", "lichess:li"))]:
        store.delete_game(gid)
    store.forget_deleted()
    store.set_meta("sync_state", "{}")
    store.set_settings({"sync_window": "since", "sync_since": "2026-09-01", "sync_tcs": ["rapid"]})
    def run_sync():
        calls.clear(); sy.start()
        for _ in range(100):
            if sy.snapshot()["state"] != "running": break
            time.sleep(0.05)
        return sy.snapshot()
    st = run_sync()
    check(not any(u.endswith("2026/08") for u in calls), "months before the sync window are not fetched")
    check(st["added"] == 0 and st["filtered"] == 2, f"blitz games skipped when only rapid is synced ({st['added']}, {st.get('filtered')})")
    li_url = [u for u in calls if "lichess" in u][0]
    check("perfType=rapid" in li_url and "since=1788220800000" in li_url, "Lichess asked only for rapid games since the window start")
    store.set_settings({"sync_tcs": []})
    st = run_sync()
    check(st["added"] == 2 and any(u.endswith("2026/09") for u in calls), "changing the filters re-reads the months in range")
    f = sync.sync_filter({"sync_window": "6m", "sync_opp_min": 1200, "sync_opp_max": "1500"}, today=sync.dt.date(2026, 10, 4))
    check(f["since"] == "2026-04-04" and f["opp_max"] == 1500, "rolling window and rating range parsed")
    check(sync.keep(f, "2026-05-01", "blitz", 1300) and not sync.keep(f, "2026-03-01", "blitz", 1300)
          and not sync.keep(f, "2026-05-01", "blitz", 1100) and not sync.keep(f, "2026-05-01", "blitz", 1600), "filter keeps only games inside window and rating range")
    edge = [sync.keep(f, "2026-05-01", "blitz", elo) for elo in (1199, 1200, 1500, 1501)]
    check(edge == [False, True, True, False], f"opponent ratings at the limits are kept, one point outside is not ({edge})")
    edge = [sync.keep(f, day, "blitz", 1300) for day in ("2026-04-03", "2026-04-04 00:00")]
    check(edge == [False, True], f"a game on the window's first day is kept, the day before is not ({edge})")
    check(sync.sync_filter({})["active"] is False, "no filter by default: every game synced")
    store.set_settings({"sync_window": "all", "sync_since": "", "sync_tcs": []})
    for gid in [g["id"] for g in store.list_games() if g["id"].startswith(("chesscom:90", "lichess:li"))]:
        store.delete_game(gid)
    store.set_settings({"lichess_user": ""})
    failed_months()


def failed_months():
    base = "https://api.chess.com/pub/player/gapper/games/2024/"
    calls, down, after = [], set(), {}

    def fake_json(url):
        if url.endswith("/archives"):
            return {"archives": [base + f"{n:02}" for n in (1, 2, 3, 4)]}
        n = int(url[-2:])
        calls.append(n)
        if n in down:
            raise urllib.error.HTTPError(url, 503, "busy", {}, None)
        after.pop(n, lambda: None)()
        return {"games": [{"rules": "chess", "pgn": f'[Site "https://www.chess.com/game/live/{7000+n}"]\n[White "gapper"]\n[Black "o{n}"]\n\n1. e4 e5 1-0'}]}
    sy = sync.Syncer()
    sy.get_json = fake_json

    def go():
        calls.clear()
        sy.start()
        for _ in range(100):
            if sy.snapshot()["state"] != "running":
                break
            time.sleep(0.05)
        return sy.snapshot()

    def last_month():
        return json.loads(store.get_meta("sync_state"))["chesscom"].get("last_month")
    store.set_settings({"chesscom_user": "gapper"})
    store.set_meta("sync_state", "{}")
    down.update({2, 3})
    st = go()
    check(st["added"] == 2 and calls == [1, 2, 3, 4] and len(st["errors"]) == 2 and last_month() == "2024/01",
          f"two failed months: the others are read, the sync position stays before the first failure ({calls}, {last_month()})")
    down.discard(2)
    st = go()
    check(st["added"] == 1 and calls == [1, 2, 3, 4] and last_month() == "2024/02", f"one month back: it is added, the next failure holds the position ({st['added']}, {calls}, {last_month()})")
    down.clear()
    st = go()
    check(st["added"] == 1 and calls == [2, 3, 4] and last_month() == "2024/04" and not st["errors"], f"site healthy again: no month is lost ({st['added']}, {calls})")
    go()
    check(calls == [4], f"a healthy sync reads only the latest month ({calls})")
    store.delete_game("chesscom:7002")
    store.forget_deleted()
    old = json.loads(store.get_meta("sync_state"))
    old["chesscom"] = {"user": "gapper", "last_month": "2024/04"}
    store.set_meta("sync_state", json.dumps(old))
    st = go()
    check(st["added"] == 1 and calls == [1, 2, 3, 4], f"a month lost by an earlier version comes back ({st['added']}, {calls})")
    go()
    check(calls == [4], f"...and every month is read only that once ({calls})")
    store.set_meta("sync_state", "{}")
    down.add(2)
    after[3] = sy.cancel
    st = go()
    check(st["state"] == "cancelled" and calls == [1, 2, 3] and last_month() == "2024/01", f"cancelled after a failure: the position still stops before it ({calls}, {last_month()})")
    down.clear()
    go()
    check(calls == [1, 2, 3, 4], f"...so the next sync reads it ({calls})")
    store.set_meta("sync_state", "{}")
    down.add(3)
    go()
    down.clear()
    store.set_settings({"sync_window": "since", "sync_since": "2024-02-01"})
    go()
    check(calls == [2, 3, 4] and last_month() == "2024/04", f"filters changed after a failure: the months in range are read again ({calls})")
    store.set_settings({"sync_window": "all", "sync_since": "", "chesscom_user": ""})
