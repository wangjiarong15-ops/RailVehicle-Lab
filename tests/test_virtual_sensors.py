from dataclasses import replace
import json

import numpy as np
import pytest

from rail_vehicle.virtual_sensors import LAYOUTS, Packet, Replay, Sensor, observability, read_recording, recording, score
from rail_vehicle.virtual_sensors import virtual_packets


def test_inertial_only_leaves_absolute_pose_unobservable():
    sensors = [Sensor(name, 50) for name in LAYOUTS["inertial"]]
    report = observability(sensors)
    assert report["body_y"]["rank"] == 1
    assert report["body_roll"]["rank"] == 1
    assert not report["body_y"]["position_observable"]
    assert not report["body_roll"]["position_observable"]
    replay = Replay(sensors, [Packet("body_accel_y", 0, 0, .3)], 30, "simulated")
    replay.poll(60)
    assert all(row["estimates"]["body_y"]["value"] is None for row in replay.filter.rows)
    assert observability([Sensor(name) for name in LAYOUTS["lean"]])["normal_force"]["position_observable"]


def test_lateness_classifies_identically_in_live_and_batch():
    sensor = Sensor("body_lateral", 50)
    packets = [Packet(sensor.name, 0, 0, .01), Packet(sensor.name, 1, 30, 100.0),
               Packet(sensor.name, 20, 21, .02), Packet(sensor.name, 20, 22, 3.0)]
    replay = Replay([sensor], packets, 60, "simulated", 12)
    for _ in range(8):
        replay.poll(10)
    batch = Replay([sensor], packets, 60, "simulated", 12)
    batch.poll(100)
    assert replay.filter.rows == batch.filter.rows
    assert sorted(replay.filter.events, key=lambda event: event["tick"]) == sorted(
        batch.filter.events, key=lambda event: event["tick"])
    assert {row["kind"] for row in batch.filter.events} >= {"late", "duplicate"}
    assert 100.0 not in [row["observations"].get(sensor.name) for row in batch.filter.rows]


def test_sensor_failure_marks_stale_and_exports_only_observations():
    sensor = Sensor("vertical_force", 50, .05, delay_ticks=4, failure_tick=15)
    truth = {sensor.name: np.full(51, 50_000.)}
    packets = virtual_packets(truth, [sensor], 82)
    blob = recording([sensor], packets, 50, "simulated").encode()
    replay = Replay(*read_recording(blob))
    replay.poll(100)
    assert score(replay.filter.rows, truth)["normal_force"]["rmse"] < 50.
    assert replay.filter.rows[-1]["estimates"]["normal_force"] == {"status": "stale", "value": None, "sigma": None}
    assert "stale" in {event["kind"] for event in replay.filter.events}
    lines = blob.splitlines()
    packet = json.loads(lines[1])
    with pytest.raises(ValueError, match="协议"):
        read_recording(b"\n".join((lines[0], json.dumps({**packet, "truth": 50000}).encode())))


def test_rate_and_noise_matching_are_reproducible_across_layouts():
    truth = {"body_lateral": np.zeros(61), "secondary_travel": np.zeros(61)}
    a, b = (Sensor(name, 50) for name in truth)
    packets = virtual_packets(truth, [a, b], 41)
    reduced = virtual_packets(truth, [a], 41)
    assert [row for row in packets if row.name == a.name] == reduced
    slow = virtual_packets(truth, [replace(a, sample_hz=25)], 41)
    assert len(slow) == 16
    assert slow == [row for row in reduced if row.sample_tick % 4 == 0]


def test_recovered_observation_reanchors_causal_estimate():
    sensor = Sensor("primary_travel")
    packets = [Packet(sensor.name, 0, 0, .002), Packet(sensor.name, 26, 31, .0025)]
    replay = Replay([sensor], packets, 30, "declared_test")
    replay.poll(36)
    assert replay.filter.rows[-1]["tick"] == 23
    assert replay.filter.rows[-1]["estimates"]["primary_z"]["status"] == "stale"
    replay.poll(10)
    assert replay.filter.rows[26]["estimates"]["primary_z"]["status"] == "updated"
    assert [item["kind"] for item in replay.filter.events] == ["stale", "restored"]
