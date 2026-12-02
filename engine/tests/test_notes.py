from datetime import timedelta

import dates
import patterns
import plan
import store
import study
import weekly
from harness import check, library


def test():
    library()
    print("2g. V7: recurring mistakes, notes and tags, weekly note")
    pt = patterns.build()
    check(pt["analysed"] >= 1 and isinstance(pt["patterns"], list), f"recurring mistakes computed ({pt['analysed']} games, {len(pt['patterns'])} patterns)")
    check(patterns.build()["analysed"] == pt["analysed"], "recurring mistakes: second call from the per-game cache")
    _g = store.list_games()[0]["id"]
    store.set_tags(_g, ["Revisit", "time scramble", "revisit"])
    store.set_note(_g, 0, "remember the knight")
    store.set_note(_g, 12, "why not castle")
    nt = store.get_notes(_g)
    check(nt["tags"] == ["revisit", "time scramble"] and nt["notes"][12] == "why not castle", "tags (deduplicated, lower case) and notes stored")
    check(_g in store.search_notes(["knight"]) and any(g["tags"] == ["revisit", "time scramble"] for g in store.list_games() if g["id"] == _g), "notes are searchable; tags come with the game list")
    store.set_note(_g, 12, "")
    check(12 not in store.get_notes(_g)["notes"], "an empty note removes it")
    wk = weekly.note(0)
    check(wk["markdown"].startswith("# Chess week") and "games" in wk, "weekly note in Markdown")
    mon, sun = dates.week_bounds(0)
    check(mon.weekday() == 0 and (sun - mon).days == 6, "weekly note: Monday to Sunday")
    with store.db() as con:
        study.ensure_schema(con)
        for day in (sun, sun + timedelta(days=1)):
            con.execute("INSERT INTO study_log VALUES ('White', 'k', ?, 'learn', 'clean', 0)", (day.isoformat(),))
    a, b = mon.isoformat(), sun.isoformat()
    got = (weekly._study(a, b), plan._done(a, b)["openings"])
    check("1 new line," in got[0] and got[1] == 1, f"the week's counts include Sunday and stop there ({got})")
    with store.db() as con:
        con.execute("DELETE FROM study_log WHERE key = 'k'")
    store.set_tags(_g, []); store.set_note(_g, 0, "")
