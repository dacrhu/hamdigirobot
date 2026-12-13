#!/usr/bin/env python
"""Run the mode auto detector over real recordings and show what it would do.

A development aid, not part of the program. The recordings come from a locally
installed Artemis (signal identification) database. Nothing from it belongs in
this repository: neither samples nor saved results.

    .venv/bin/python tools/eval_mode_detect.py                     # all samples
    .venv/bin/python tools/eval_mode_detect.py --only rtty sitor   # some of them
    .venv/bin/python tools/eval_mode_detect.py --save /tmp/before.json
    .venv/bin/python tools/eval_mode_detect.py --compare /tmp/before.json

Needs ffmpeg on PATH. The numbers are rough: the marker is guessed from the
spectrum, and short recordings are repeated until the detector has decided.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import subprocess
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hamdigirobot.decoder.mode_detect import TRIAL_STAGES_SECONDS, ModeDetector  # noqa: E402

RATE = 48_000
FEED_SECONDS = TRIAL_STAGES_SECONDS[-1] + 2
ARTEMIS_DATA = (
    Path.home() / ".var/app/com.aresvalley.artemis/data/AresValley/Artemis/data"
)  # Flatpak install
# Signals of a mode we support, by their database name. Any other switch is
# suspect and needs a look (ASCII over FSK, say, is rightly taken for RTTY).
EXPECTED = {
    "Radio Teletype (RTTY)": "rtty",
    "Phase Shift Keying (PSK)": "psk31",
    "Olivia": "olivia",
    "Contestia": "contestia",
    "Coherent CW": "cw",
    "WEFAX": "wefax",
}
SWITCHES = {"cw", "rtty", "psk31", "bpsk63", "olivia", "contestia", "wefax"}


def find_db(given: str | None) -> Path:
    given = given or os.environ.get("ARTEMIS_DB")
    if given:
        path = Path(given)
        return path / "data.sqlite" if path.is_dir() else path
    found = sorted(ARTEMIS_DATA.glob("*/data.sqlite"), key=lambda p: p.stat().st_mtime)
    if not found:
        sys.exit("No Artemis database found: give --db or set ARTEMIS_DB.")
    return found[-1]


def samples(db: Path, only: list[str]) -> list[tuple[str, str]]:
    """(signal name, audio file) of the HF signals which fit an SSB passband."""
    query = """
        SELECT s.NAME, d.DOC_ID FROM signals s JOIN documents d USING (SIG_ID)
        WHERE lower(d.EXTENSION) LIKE '%ogg'
          AND (SELECT min(VALUE) FROM bandwidth b WHERE b.SIG_ID = s.SIG_ID) <= 3000
          AND (SELECT min(VALUE) FROM frequency f WHERE f.SIG_ID = s.SIG_ID) < 30000000
        ORDER BY s.NAME
    """
    connection = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    result = []
    for name, doc in connection.execute(query):
        if only and not any(part.lower() in name.lower() for part in only):
            continue
        for path in sorted((db.parent / "media").glob(f"{int(doc)}.*")):
            if path.suffix.lower() == ".ogg":
                result.append((name, str(path)))
    return result


def guess_marker(audio: np.ndarray) -> float:
    """The middle of the power in the passband, standing in for the operator."""
    power = np.abs(np.fft.rfft(audio)) ** 2
    freqs = np.fft.rfftfreq(len(audio), 1.0 / RATE)
    band = (freqs >= 200) & (freqs <= 3500)
    power = np.where(band, power, 0.0)
    power = np.clip(power - np.percentile(power[band], 60), 0.0, None)
    total = np.cumsum(power)
    return float(freqs[np.searchsorted(total, total[-1] / 2)])


def judge(sample: tuple[str, str]) -> tuple[str, str, str]:
    """(signal name, mode or what it was taken for, the detector's message)."""
    name, path = sample
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
        capture_output=True,
        check=False,
    ).stdout
    audio = np.frombuffer(raw, np.float32)
    if len(audio) < RATE // 2:
        return name, "unreadable", ""
    marker = guess_marker(audio)
    audio = np.resize(audio, int(FEED_SECONDS * RATE))  # repeats short ones
    detector = ModeDetector(RATE, marker)
    for start in range(0, len(audio), RATE // 10):
        result = detector.feed(audio[start : start + RATE // 10])
        if result is not None:
            return name, result.mode or result.other or "not recognised", result.message
    return name, "no verdict", ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", help="data.sqlite or its folder (default: $ARTEMIS_DB, else Flatpak)")
    parser.add_argument("--only", nargs="+", default=[], help="signals whose name contains any of these")
    parser.add_argument("--save", type=Path, help="write the verdicts to this file (outside the repo)")
    parser.add_argument("--compare", type=Path, help="show what changed since a saved run")
    parser.add_argument("--all", action="store_true", help="list the unrecognised ones too")
    args = parser.parse_args()

    found = samples(find_db(args.db), args.only)
    if not found:
        sys.exit("No matching samples.")
    with Pool() as pool:
        results = pool.map(judge, found, chunksize=1)

    for name, verdict, message in results:
        if args.all or args.only or verdict != "not recognised":
            if name in EXPECTED:
                mark = "ok " if verdict == EXPECTED[name] else "BAD"
            else:
                mark = " ? " if verdict in SWITCHES else "   "
            print(f"{mark} {name} -> {verdict}: {message}")

    print(f"\n{len(results)} samples:", dict(collections.Counter(v for _, v, _ in results).most_common()))
    suspect = sum(v in SWITCHES and EXPECTED.get(n) != v for n, v, _ in results)
    missed = sum(n in EXPECTED and EXPECTED[n] != v for n, v, _ in results)
    print(f"suspect switches: {suspect}, expected modes missed: {missed}")

    verdicts = {name: verdict for name, verdict, _ in results}
    if args.compare:
        before = json.loads(args.compare.read_text())
        print(f"\nChanged since {args.compare}:")
        for name, verdict in verdicts.items():
            if name in before and before[name] != verdict:
                print(f"    {name}: {before[name]} -> {verdict}")
    if args.save:
        args.save.write_text(json.dumps(verdicts, indent=1))


if __name__ == "__main__":
    main()
