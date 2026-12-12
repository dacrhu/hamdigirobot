"""The Olivia / Contestia block code (Pawel Jalocha's MFSK modes), in the
on-air format fldigi and MixW use.

Both send `bits_per_symbol` characters per block. Every character is turned
into one of 2L Walsh functions of length L (Olivia: L = 64, 7-bit ASCII;
Contestia: L = 32, a 6-bit upper-case set), scrambled with a fixed code and
spread diagonally over the bits of the block's L symbols. The receiver's
inverse (a fast Hadamard transform per character) is what gives these modes
their weak-signal performance.

Qt-free, pure numpy. Independent implementation of the published format.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

TONE_CHOICES = (4, 8, 16, 32, 64)
BANDWIDTH_CHOICES = (125, 250, 500, 1000, 2000)


@dataclass(frozen=True)
class CodeSpec:
    block_len: int  # L: symbols per block
    scrambling_code: int
    shift: int  # scrambler offset between neighbouring characters


OLIVIA_CODE = CodeSpec(64, 0xE257E6D0291574EC, 13)
CONTESTIA_CODE = CodeSpec(32, 0xEDB88320, 5)


def code_spec(contestia: bool) -> CodeSpec:
    return CONTESTIA_CODE if contestia else OLIVIA_CODE


def _inverse_walsh(data: np.ndarray) -> np.ndarray:
    """The encoder's transform (Jalocha's butterfly order, which fixes the
    Walsh function numbering), along axis 0."""
    data = data.copy()
    step = len(data) // 2
    while step:
        for start in range(0, len(data), 2 * step):
            a = data[start : start + step].copy()
            b = data[start + step : start + 2 * step].copy()
            data[start : start + step] = a - b
            data[start + step : start + 2 * step] = a + b
        step //= 2
    return data


def _forward_walsh(data: np.ndarray) -> np.ndarray:
    """The decoder's transform; undoes _inverse_walsh (times the length)."""
    data = data.copy()
    step = 1
    while step < len(data):
        for start in range(0, len(data), 2 * step):
            a = data[start : start + step].copy()
            b = data[start + step : start + 2 * step].copy()
            data[start : start + step] = b + a
            data[start + step : start + 2 * step] = b - a
        step *= 2
    return data


def decoding_matrix(spec: CodeSpec) -> np.ndarray:
    """M such that soft_values @ M is the decoder transform of each row."""
    return _forward_walsh(np.eye(spec.block_len)).T


def scramble_signs(spec: CodeSpec, bits_per_symbol: int) -> np.ndarray:
    """(bits_per_symbol, L) array of +-1: the scrambler of each character."""
    length = spec.block_len
    return np.array(
        [
            [-1.0 if (spec.scrambling_code >> ((t + f * spec.shift) % length)) & 1 else 1.0 for t in range(length)]
            for f in range(bits_per_symbol)
        ]
    )


def interleave_index(spec: CodeSpec, bits_per_symbol: int) -> np.ndarray:
    """(bits_per_symbol, L): which bit of symbol t carries character f."""
    f = np.arange(bits_per_symbol)[:, None]
    t = np.arange(spec.block_len)[None, :]
    return (f + t) % bits_per_symbol


# -- character sets -----------------------------------------------------------


def char_to_code(ch: str, contestia: bool) -> int | None:
    """None when the mode cannot send `ch`."""
    if contestia:
        if ch == " ":
            return 59
        if ch == "\r":
            return 60
        up = ch.upper()
        if len(up) == 1 and 33 <= ord(up) <= 90:
            return ord(up) - 32
        return None
    code = ord(ch)
    if code in (8, 10, 13) or 32 <= code <= 126:
        return code
    return None


def code_to_char(code: int, contestia: bool) -> str:
    """"" for idle and other non-printing codes; CR stays CR."""
    if contestia:
        if code == 59:
            return " "
        if code == 60:
            return "\r"
        return chr(code + 32) if 1 <= code <= 58 else ""
    if code in (10, 13) or 32 <= code <= 126:
        return chr(code)
    return ""


def encode_text(text: str, contestia: bool) -> list[tuple[int, int]]:
    """-> [(code, text_index)]. "\\n" is sent as CR (LF has no Contestia code
    and receivers treat CR as the line end). Unsendable characters are
    skipped."""
    out: list[tuple[int, int]] = []
    for index, ch in enumerate(text):
        code = char_to_code("\r" if ch == "\n" else ch, contestia)
        if code is not None:
            out.append((code, index))
    return out


def encode_block(codes: list[int], spec: CodeSpec, bits_per_symbol: int) -> np.ndarray:
    """`bits_per_symbol` character codes (padded with 0 = idle) -> the L
    symbol values of one block."""
    length = spec.block_len
    padded = (list(codes) + [0] * bits_per_symbol)[:bits_per_symbol]
    data = np.zeros((length, bits_per_symbol))
    for f, code in enumerate(padded):
        code %= 2 * length
        data[code % length, f] = 1.0 if code < length else -1.0
    walsh = _inverse_walsh(data).T * scramble_signs(spec, bits_per_symbol)  # (f, t)
    bits = (walsh < 0).astype(np.int64) << interleave_index(spec, bits_per_symbol)
    return bits.sum(axis=0)
