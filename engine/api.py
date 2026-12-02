from __future__ import annotations

import re

import sync

VERSION = "4.0.0"

ROUTES: list[tuple[str, re.Pattern, callable]] = []


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return deco


class ApiError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


ANALYSER = None


def need_stockfish() -> None:
    import engines
    import store
    import system
    if not engines.find("stockfish", store.get_settings().get("stockfish_path", "")):
        raise ApiError(400, system.install_hint("stockfish") + " Setup has the steps.")
SYNCER = sync.Syncer()
