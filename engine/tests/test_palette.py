import json
import os
import shutil

import palette as PAL
import store
from harness import check


def test():
    print("2k. V11: Follow Palette")
    _retro = {"theme": "retro-82", "mode": "dark", "background": "#05182e", "dark_background": "#031222", "lighter_background": "#0a2540",
              "selection": "#134e5a", "muted": "#2a6b78", "foreground": "#f6dcac", "dark_foreground": "#3f8f8a", "light_foreground": "#a7c9c6",
              "bright_foreground": "#f6dcac", "accent": "#faa968", "red": "#f85525", "orange": "#faa968", "yellow": "#e97b3c", "green": "#028391",
              "cyan": "#8cbfb8", "blue": "#3f8f8a", "magenta": "#3f8f8a"}
    check(PAL.status()["installed"] is False and PAL.status()["vars"] is None, "Palette: not installed, nothing applied")
    check(PAL.parse(json.dumps(dict(_retro, red="red"))) is None and PAL.parse("not json") is None and PAL.parse("[]") is None,
          "Palette: a file with any colour that isn't plain #rrggbb is ignored")
    check(not set(PAL.parse(json.dumps(dict(_retro, theme='<img src=x onerror="y">')))["theme"]) & set('<>"/='), "Palette: the theme name is cleaned of markup")
    _v = PAL.css_vars(PAL.parse(json.dumps(_retro)))
    check(_v["--accent"] == "#3f8f8a" and _v["--page"] == "#05182e" and len(_v) == 15, "Palette: an orange accent is swapped (it would read as a Mistake label)")
    check(PAL.contrast(_v["--muted"], "#05182e") >= 3 and PAL.contrast(_v["--good"], "#05182e") >= 3, "Palette: muted text and green are nudged until readable")
    _lt = PAL.css_vars(PAL.parse(json.dumps(dict(_retro, mode="light", background="#fafafa", lighter_background="#e0e0e0", foreground="#222222", accent="#3366cc"))))
    check(_lt["--accent"] == "#3366cc" and PAL.lum(_lt["--surface"]) > PAL.lum("#e0e0e0"), "Palette: a cool accent stays; light themes get cards lighter than darker")
    os.makedirs(os.path.dirname(PAL.colours_file()), exist_ok=True)
    with open(PAL.colours_file(), "w") as _f:
        json.dump(_retro, _f)
    _ps = PAL.status()
    check(_ps["installed"] and _ps["active"] and _ps["valid"] and _ps["theme"] == "retro-82" and _ps["accent_swapped"] and _ps["modified"], "Palette: status for the setup check")
    with open(PAL.colours_file(), "w") as _f:
        _f.write(" " * (PAL.MAX_BYTES + 1))
    check(not PAL.status()["file"], "Palette: an oversized file is ignored")
    shutil.rmtree(os.environ["CHESS_REVIEW_PALETTE_DIR"])
    check(store.get_settings()["follow_palette"] is False, "Follow Palette is off by default")
