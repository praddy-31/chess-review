import datetime as _dt
import os
import random
import time

_offset = os.environ.get("CR_CLOCK_OFFSET")
if _offset:
    _real = {n: getattr(time, n) for n in ("time", "localtime", "gmtime", "strftime")}

    def _now():
        return _real["time"]() - float(_offset)

    time.time = _now
    time.localtime = lambda secs=None: _real["localtime"](_now() if secs is None else secs)
    time.gmtime = lambda secs=None: _real["gmtime"](_now() if secs is None else secs)
    time.strftime = lambda fmt, t=None: _real["strftime"](fmt, time.localtime() if t is None else t)

    def _like(base):
        class Meta(type):
            def __instancecheck__(cls, x):
                return isinstance(x, base)
        return Meta

    class date(_dt.date, metaclass=_like(_dt.date)):
        @classmethod
        def today(cls):
            return cls.fromtimestamp(_now())

    class datetime(_dt.datetime, metaclass=_like(_dt.datetime)):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(_now(), tz)

        @classmethod
        def today(cls):
            return cls.now()

    _dt.date, _dt.datetime = date, datetime
    random.seed(1)
