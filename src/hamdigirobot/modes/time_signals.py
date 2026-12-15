"""The stations of the "Time signal" mode. Qt-free.

`code` says what a station sends: "efr" are the long wave transmitters of
European radio ripple control (decoder.efr_decoder), the others the time codes
of decoder.time_decoder.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Station:
    key: str  # value stored in config.AppConfig.timesig_station
    name: str
    place: str
    khz: float  # the carrier (EFR: the middle of the two tones)
    code: str

    def dial_khz(self, audio_center_hz: float) -> float:
        """The USB dial frequency which puts the station on that audio tone."""
        return self.khz - audio_center_hz / 1000.0


STATION_TOLERANCE_HZ = 300.0

STATIONS = [
    Station("hga22", "HGA22", "Lakihegy, Hungary", 135.6, "efr"),
    Station("dcf49", "DCF49", "Mainflingen, Germany", 129.1, "efr"),
    Station("dcf39", "DCF39", "Burg, Germany", 139.0, "efr"),
    Station("dcf77", "DCF77", "Mainflingen, Germany", 77.5, "dcf77"),
    Station("als162", "ALS162", "Allouis, France", 162.0, "als162"),
    Station("msf", "MSF", "Anthorn, United Kingdom", 60.0, "msf"),
    Station("wwvb", "WWVB", "Fort Collins, USA", 60.0, "wwvb"),
    Station("jjy40", "JJY", "Mount Otakadoya, Japan", 40.0, "jjy"),
    Station("jjy60", "JJY", "Mount Hagane, Japan", 60.0, "jjy"),
    Station("bpc", "BPC", "Shangqiu, China", 68.5, "bpc"),
]


def station_at(dial_hz: float, audio_center_hz: float, code: str | None = None) -> Station | None:
    """The station received at that audio tone with the rig on `dial_hz`, on
    either sideband. Several share 60 kHz: `code` tells them apart."""
    for station in STATIONS:
        hz = station.khz * 1000.0
        if code not in (None, station.code):
            continue
        if min(abs(dial_hz + sign * audio_center_hz - hz) for sign in (1, -1)) <= STATION_TOLERANCE_HZ:
            return station
    return None


def station_by_key(key: str) -> Station:
    """Unknown keys fall back to the first one."""
    return next((s for s in STATIONS if s.key == key), STATIONS[0])
