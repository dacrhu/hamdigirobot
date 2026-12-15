"""The formats of the time signal stations which send one symbol a second.
Qt- and numpy-free: decoder.time_decoder gets the symbols off the air.

A second is described by ten flags, one per 100 ms: is the carrier keyed there
(reduced or off; for ALS162: phase modulated)? Each format turns them into one
character and reads the time from the characters received so far. All of them
return the time of the second mark which follows the latest symbol.

Formats as publicly documented; see the tests for what each one consists of.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

_CET = timezone(timedelta(hours=1), "CET")
_CEST = timezone(timedelta(hours=2), "CEST")
_UTC = timezone.utc
_BST = timezone(timedelta(hours=1), "BST")
_JST = timezone(timedelta(hours=9), "JST")
_CHINA = timezone(timedelta(hours=8), "CST")

_MARKERS = (0, 9, 19, 29, 39, 49, 59)  # WWVB and JJY


def _number(bits, weights) -> int:
    return sum(weight for bit, weight in zip(bits, weights) if bit == "1")


def _ones(bits) -> int:
    return sum(bit == "1" for bit in bits)


def _date(*args, tzinfo) -> datetime | None:
    try:
        return datetime(*args, tzinfo=tzinfo)
    except ValueError:
        return None


# -- DCF77 and ALS162 -----------------------------------------------------


def symbol_dcf77(slots) -> str:
    """"-": the unkeyed second which ends a minute."""
    if not slots[0]:
        return "-"
    return "1" if slots[1] else "0"


def parse_dcf77(symbols: str) -> datetime | None:
    b = symbols[-60:-1]
    if len(symbols) < 60 or symbols[-1] != "-" or set(b) - {"0", "1"} or b[20] != "1" or b[17] == b[18]:
        return None
    if any(_ones(b[first : last + 1]) % 2 for first, last in ((21, 28), (29, 35), (36, 58))):
        return None
    return _date(
        2000 + _number(b[50:58], (1, 2, 4, 8, 10, 20, 40, 80)),
        _number(b[45:50], (1, 2, 4, 8, 10)),
        _number(b[36:42], (1, 2, 4, 8, 10, 20)),
        _number(b[29:35], (1, 2, 4, 8, 10, 20)),
        _number(b[21:28], (1, 2, 4, 8, 10, 20, 40)),
        tzinfo=_CEST if b[17] == "1" else _CET,
    )


# -- MSF ------------------------------------------------------------------


def symbol_msf(slots) -> str:
    """"M": the half second which starts a minute; else bit A + 2 * bit B."""
    if not slots[0]:
        return "?"
    if slots[3] and slots[4]:
        return "M"
    return str(int(slots[1]) + 2 * int(slots[2]))


def parse_msf(symbols: str) -> datetime | None:
    f = symbols[-60:]
    if len(f) < 60 or f[0] != "M" or set(f[1:]) - set("0123"):
        return None
    a = "0" + "".join(str(int(c) & 1) for c in f[1:])
    b = "0" + "".join(str(int(c) >> 1) for c in f[1:])
    if a[52:60] != "01111110":
        return None
    checked = ((17, 24, 54), (25, 35, 55), (36, 38, 56), (39, 51, 57))
    if any((_ones(a[first : last + 1]) + _ones(b[parity])) % 2 != 1 for first, last, parity in checked):
        return None
    return _date(
        2000 + _number(a[17:25], (80, 40, 20, 10, 8, 4, 2, 1)),
        _number(a[25:30], (10, 8, 4, 2, 1)),
        _number(a[30:36], (20, 10, 8, 4, 2, 1)),
        _number(a[39:45], (20, 10, 8, 4, 2, 1)),
        _number(a[45:52], (40, 20, 10, 8, 4, 2, 1)),
        tzinfo=_BST if b[58] == "1" else _UTC,
    )


# -- WWVB and JJY ---------------------------------------------------------


def symbol_wwvb(slots) -> str:
    if not slots[0]:
        return "?"
    if slots[6]:
        return "M"
    return "1" if slots[3] else "0"


def symbol_jjy(slots) -> str:
    """The other way round: full power first, reduced to the end."""
    if slots[1]:
        return "?"
    if slots[3]:
        return "M"
    return "1" if slots[6] else "0"


def _marked_frame(symbols: str, zeros) -> str | None:
    f = symbols[-60:]
    if len(f) < 60 or any((c == "M") != (i in _MARKERS) for i, c in enumerate(f)) or "?" in f or "-" in f:
        return None
    return None if any(f[i] != "0" for i in zeros) else f


def _minute_of_year(f: str, year: int, tzinfo) -> datetime | None:
    """The time (of the frame's start, plus the minute it took) from the fields
    WWVB and JJY share."""
    minute = _number(f[1:4] + f[5:9], (40, 20, 10, 8, 4, 2, 1))
    hour = _number(f[12:14] + f[15:19], (20, 10, 8, 4, 2, 1))
    day = _number(f[22:24] + f[25:29] + f[30:34], (200, 100, 80, 40, 20, 10, 8, 4, 2, 1))
    if minute > 59 or hour > 23 or not 1 <= day <= 366:
        return None
    start = datetime(2000 + year, 1, 1, hour, minute, tzinfo=tzinfo)
    return start + timedelta(days=day - 1, minutes=1)


def parse_wwvb(symbols: str) -> datetime | None:
    f = _marked_frame(symbols, (4, 10, 11, 14, 20, 21, 24, 34, 35, 44, 54))
    if f is None:
        return None
    return _minute_of_year(f, _number(f[45:49] + f[50:54], (80, 40, 20, 10, 8, 4, 2, 1)), _UTC)


def parse_jjy(symbols: str) -> datetime | None:
    # (At minutes 15 and 45 a call sign replaces part of the frame: skipped.)
    f = _marked_frame(symbols, (4, 10, 11, 14, 20, 21, 24, 34, 35, 55, 56))
    if f is None or _ones(f[12:19] + f[36]) % 2 or _ones(f[1:9] + f[37]) % 2:
        return None
    return _minute_of_year(f, _number(f[41:49], (80, 40, 20, 10, 8, 4, 2, 1)), _JST)


# -- BPC ------------------------------------------------------------------


def symbol_bpc(slots) -> str:
    """Two bits by the length of the keying; "-": the second which starts a
    20 s frame."""
    if not slots[0]:
        return "-"
    length = 1
    while length < 4 and slots[length]:
        length += 1
    return str(length - 1)


def parse_bpc(symbols: str) -> datetime | None:
    """A frame is complete when the unkeyed second of the next one is in."""
    f = symbols[-21:-1]
    if len(symbols) < 21 or symbols[-1] != "-" or f[0] != "-" or set(f[1:]) - set("0123"):
        return None
    v = [0, *(int(c) for c in f[1:])]

    def field(first: int, last: int) -> int:
        value = 0
        for i in range(first, last + 1):
            value = 4 * value + v[i]
        return value

    def parity(first: int, last: int) -> int:
        return sum(bin(x).count("1") for x in v[first : last + 1]) % 2

    hour, minute = field(3, 4), field(5, 7)
    if v[1] > 2 or hour > 11 or minute > 59 or parity(1, 9) != v[10] & 1 or parity(11, 18) != v[19] & 1:
        return None
    start = _date(
        2000 + field(16, 18),
        field(14, 15),
        field(11, 13),
        hour + (12 if v[10] & 2 else 0),
        minute,
        20 * v[1],
        tzinfo=_CHINA,
    )
    return None if start is None else start + timedelta(seconds=20)
