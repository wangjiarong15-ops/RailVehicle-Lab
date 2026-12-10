from dataclasses import replace

import pytest

from rail_vehicle.acquisition_condition import assess_capture, completed_windows, simulated_reference
from rail_vehicle.acquisition_store import append_packets, load_recording, open_recording
from rail_vehicle.db import init_db
from rail_vehicle.measurement_stream import Replay, read_recording
from rail_vehicle.state_monitoring import simulated_stream


def test_paused_live_capture_and_restored_archive_have_same_window_evidence(tmp_path):
    target, packets, _ = simulated_stream("damping")
    replay = Replay(target, packets)
    replay.connected = True
    replay.poll(138)
    replay.connected = False
    first = assess_capture(simulated_reference(), target)
    assert completed_windows(target) == 5
    assert first["quality"]["valid"] == 3
    assert replay.poll(12) == 138
    replay.connected = True
    replay.poll(500)
    live = assess_capture(simulated_reference(), target)
    assert live["source"] == "simulated"
    assert completed_windows(target) == 12
    assert live["quality"]["valid"] == 10
    assert live["quality"]["excluded"] == 2
    assert live["windows"][1]["missing"] == 1
    assert live["windows"][1]["rows"] == [25, 49]
    for window in live["windows"]:
        packet_ticks = [target.packets[offset].seq for offset in window["packet_offsets"]]
        assert packet_ticks == [tick for tick in range(window["start"], window["stop"])
                                if "acceleration" in target.samples.get(tick, {})]
    archive = tmp_path / "acquisition.sqlite"
    init_db(archive)
    identifier = open_recording("合成试验", target, archive)
    append_packets(identifier, 0, target, archive)
    for copy in (read_recording(target.recording()), load_recording(identifier, archive)):
        restored = assess_capture(simulated_reference(), copy)
        assert restored["windows"] == live["windows"]
        assert restored["target_recording"] == live["target_recording"]
        assert restored["summary"] == live["summary"]


def test_same_trigger_and_incompatible_source_cannot_establish_baseline():
    target, _, _ = simulated_stream()
    with pytest.raises(ValueError, match="独立触发"):
        assess_capture(target, target)
    target.source = "declared_field"
    with pytest.raises(ValueError, match="同一来源类型"):
        assess_capture(simulated_reference(), target)
    target.source = "simulated"
    target.devices["imu-z"] = replace(target.devices["imu-z"], gain=1.1)
    with pytest.raises(ValueError, match="标定参数"):
        assess_capture(simulated_reference(), target)
