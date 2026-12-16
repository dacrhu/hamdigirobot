"""Unit tests for hamdigirobot.audio.devices.

PipeWire-backed listing/resolution is exercised via mocked
hamdigirobot.audio.pipewire_route calls, so this suite runs headless without a
live PipeWire session and without touching sounddevice/PortAudio.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hamdigirobot.audio.devices import (
    AudioDevice,
    find_input_device_by_name,
    find_output_device_by_name,
    list_input_devices,
    list_output_devices,
    resolve_input_device,
    resolve_output_device,
)
from hamdigirobot.audio.pipewire_route import PipeWireSink, PipeWireSource

_PORTAUDIO_DEVICES = [
    {"name": "HDA Intel PCH", "max_input_channels": 2, "max_output_channels": 0},
    {"name": "HDA Intel PCH", "max_input_channels": 0, "max_output_channels": 2},
    {"name": "default", "max_input_channels": 2, "max_output_channels": 2},
]

_SOURCES = [PipeWireSource(id=1, name="radio.monitor", description="Radio monitor")]
_SINKS = [PipeWireSink(id=2, name="radio_null", description="Radio")]


def _patch_query_devices():
    return patch(
        "hamdigirobot.audio.devices.sd.query_devices", return_value=_PORTAUDIO_DEVICES
    )


class TestListInputDevices:
    def test_merges_portaudio_and_pipewire_sources(self) -> None:
        with (
            _patch_query_devices(),
            patch("hamdigirobot.audio.devices.list_pipewire_sources", return_value=_SOURCES),
        ):
            devices = list_input_devices()
        assert AudioDevice(
            name="HDA Intel PCH", label="HDA Intel PCH", max_input_channels=2, max_output_channels=0, index=0
        ) in devices
        assert AudioDevice(
            name="Radio monitor", label="Radio monitor", max_input_channels=1, max_output_channels=0
        ) in devices
        # The output-only PortAudio entry never shows up as an input device.
        assert not any(d.name == "default" and d.max_input_channels == 0 for d in devices)

    def test_no_pipewire_sources_still_lists_portaudio_devices(self) -> None:
        with (
            _patch_query_devices(),
            patch("hamdigirobot.audio.devices.list_pipewire_sources", return_value=[]),
        ):
            devices = list_input_devices()
        assert [d.name for d in devices] == ["HDA Intel PCH", "default"]


class TestListOutputDevices:
    def test_merges_portaudio_and_pipewire_sinks(self) -> None:
        with (
            _patch_query_devices(),
            patch("hamdigirobot.audio.devices.list_pipewire_sinks", return_value=_SINKS),
        ):
            devices = list_output_devices()
        assert [d.name for d in devices] == ["HDA Intel PCH", "default", "Radio"]


class TestFindDeviceByName:
    def test_find_input_device_by_name_matches_portaudio_only(self) -> None:
        with _patch_query_devices():
            found = find_input_device_by_name("HDA Intel PCH")
            assert found is not None and found.max_input_channels == 2

            # A PipeWire-only name isn't a Tier A device.
            assert find_input_device_by_name("Radio monitor") is None

    def test_find_output_device_by_name_matches_portaudio_only(self) -> None:
        with _patch_query_devices():
            found = find_output_device_by_name("default")
            assert found is not None and found.max_output_channels == 2
            assert find_output_device_by_name("Radio") is None

    def test_none_and_empty_name_return_none_without_querying(self) -> None:
        with patch(
            "hamdigirobot.audio.devices.sd.query_devices",
            side_effect=AssertionError("must not query PortAudio for an unset name"),
        ):
            assert find_input_device_by_name(None) is None
            assert find_input_device_by_name("") is None
            assert find_output_device_by_name(None) is None
            assert find_output_device_by_name("") is None


class TestResolveInputDevice:
    def test_portaudio_match_wins_and_needs_no_routing(self) -> None:
        with (
            _patch_query_devices(),
            patch(
                "hamdigirobot.audio.devices.find_pipewire_source_by_name",
                side_effect=AssertionError("must not fall through to PipeWire on a Tier A hit"),
            ),
        ):
            device, source = resolve_input_device("HDA Intel PCH")
        assert device == 0
        assert source is None

    def test_falls_back_to_pipewire_source(self) -> None:
        with (
            _patch_query_devices(),
            patch(
                "hamdigirobot.audio.devices.find_pipewire_source_by_name",
                return_value=_SOURCES[0],
            ),
        ):
            device, source = resolve_input_device("Radio monitor")
        assert device is None
        assert source == _SOURCES[0]

    def test_unknown_name_resolves_to_default(self) -> None:
        with (
            _patch_query_devices(),
            patch("hamdigirobot.audio.devices.find_pipewire_source_by_name", return_value=None),
        ):
            assert resolve_input_device("Nonexistent") == (None, None)

    def test_none_name_resolves_to_default_without_querying_pipewire(self) -> None:
        with (
            _patch_query_devices(),
            patch(
                "hamdigirobot.audio.devices.find_pipewire_source_by_name",
                side_effect=AssertionError("must not query PipeWire for an unset name"),
            ),
        ):
            assert resolve_input_device(None) == (None, None)


class TestResolveOutputDevice:
    def test_portaudio_match_wins_and_needs_no_routing(self) -> None:
        with (
            _patch_query_devices(),
            patch(
                "hamdigirobot.audio.devices.find_pipewire_sink_by_name",
                side_effect=AssertionError("must not fall through to PipeWire on a Tier A hit"),
            ),
        ):
            device, sink = resolve_output_device("default")
        assert device == 2
        assert sink is None

    def test_falls_back_to_pipewire_sink(self) -> None:
        with (
            _patch_query_devices(),
            patch("hamdigirobot.audio.devices.find_pipewire_sink_by_name", return_value=_SINKS[0]),
        ):
            device, sink = resolve_output_device("Radio")
        assert device is None
        assert sink == _SINKS[0]


_WINDOWS_HOST_APIS = [{"name": "MME"}, {"name": "Windows DirectSound"}, {"name": "Windows WASAPI"}]
_FULL_NAME = "CABLE Output (VB-Audio Virtual Cable)"
_WINDOWS_DEVICES = [
    {"name": name, "hostapi": api, "max_input_channels": 2, "max_output_channels": 0}
    for name, api in [
        ("Mikrofon (Realtek(R) Audio)", 0),
        (_FULL_NAME[:31], 0),
        ("Mikrofon (Realtek(R) Audio)", 1),
        (_FULL_NAME, 1),
        ("Mikrofon (Realtek(R) Audio)", 2),
        (_FULL_NAME, 2),
    ]
]


class TestWindowsHostApis:
    """Every device shows up once per host API; only DirectSound is offered."""

    @pytest.fixture(autouse=True)
    def _windows(self):
        module = "hamdigirobot.audio.devices"
        with (
            patch(f"{module}.sd.query_devices", return_value=_WINDOWS_DEVICES),
            patch(f"{module}.sd.query_hostapis", return_value=_WINDOWS_HOST_APIS),
            patch(f"{module}.list_pipewire_sources", return_value=[]),
        ):
            yield

    def test_each_device_listed_once(self) -> None:
        assert [d.name for d in list_input_devices()] == ["Mikrofon (Realtek(R) Audio)", _FULL_NAME]

    def test_resolves_to_the_directsound_index(self) -> None:
        assert resolve_input_device("Mikrofon (Realtek(R) Audio)") == (2, None)

    def test_truncated_mme_name_from_old_config_still_resolves(self) -> None:
        assert resolve_input_device(_FULL_NAME[:31]) == (3, None)
