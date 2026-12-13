"""CCIR 476, the 7-unit code of SITOR / AMTOR / NAVTEX (ITU-R M.476, M.625).

Every code has four B bits and three Y bits, which is how errors are found.
The values here have B = 1 and are sent least significant bit first; B is the
higher of the two radio frequencies.
"""

from __future__ import annotations

ALPHA = 0x0F  # idle; in mode B it fills the RX positions while phasing
BETA = 0x33  # idle (mode A)
REP = 0x66  # repeat request; in mode B the DX positions while phasing
LTRS = 0x5A
FIGS = 0x36
CONTROLS = (ALPHA, BETA, REP)

# code: (letters case, figures case). "" prints nothing (bell, "who are you").
_TABLE = {
    0x47: ("A", "-"),
    0x72: ("B", "?"),
    0x1D: ("C", ":"),
    0x53: ("D", ""),
    0x56: ("E", "3"),
    0x1B: ("F", "!"),
    0x35: ("G", "&"),
    0x69: ("H", "#"),
    0x4D: ("I", "8"),
    0x17: ("J", ""),
    0x1E: ("K", "("),
    0x65: ("L", ")"),
    0x39: ("M", "."),
    0x59: ("N", ","),
    0x71: ("O", "9"),
    0x2D: ("P", "0"),
    0x2E: ("Q", "1"),
    0x55: ("R", "4"),
    0x4B: ("S", "'"),
    0x74: ("T", "5"),
    0x4E: ("U", "7"),
    0x3C: ("V", "="),
    0x27: ("W", "2"),
    0x3A: ("X", "/"),
    0x2B: ("Y", "6"),
    0x63: ("Z", "+"),
    0x78: ("", ""),  # carriage return: the line feed makes the new line
    0x6C: ("\n", "\n"),
    0x5C: (" ", " "),
    0x6A: ("", ""),  # blank
}


class Ccir476Decoder:
    """Codes to text, keeping the letters/figures shift."""

    def __init__(self) -> None:
        self.figures = False

    def reset(self) -> None:
        self.figures = False

    def feed(self, code: int) -> str:
        if code in (LTRS, FIGS):
            self.figures = code == FIGS
            return ""
        return _TABLE.get(code, ("", ""))[self.figures]


def encode_text(text: str) -> list[int]:
    """`text` as codes, with the shifts it needs (unknown characters are
    skipped). The program doesn't transmit this mode: for tests."""
    codes: list[int] = []
    figures = False
    for char in text.upper():
        if char == "\n":
            codes += [0x78, 0x6C]
            continue
        for code, (letter, figure) in _TABLE.items():
            if char == " " and letter == " ":
                codes.append(code)
                break
            if char in (letter, figure):
                wanted = char == figure
                if wanted != figures:
                    codes.append(FIGS if wanted else LTRS)
                    figures = wanted
                codes.append(code)
                break
    return codes
