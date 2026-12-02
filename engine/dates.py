from __future__ import annotations

import datetime as _dt
from typing import Optional


def today_date() -> _dt.date:
    return _dt.date.today()


def today() -> str:
    return today_date().isoformat()


def week_bounds(offset: int = 0, today: Optional[_dt.date] = None) -> tuple[_dt.date, _dt.date]:
    t = today or today_date()
    mon = t - _dt.timedelta(days=t.weekday()) + _dt.timedelta(weeks=offset)
    return mon, mon + _dt.timedelta(days=6)
