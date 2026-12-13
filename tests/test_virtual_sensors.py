from dataclasses import replace
import json

import numpy as np
import pytest

from rail_vehicle.virtual_sensors import LAYOUTS, Packet, Replay, Sensor, observability, read_recording, recording, score
from rail_vehicle.virtual_sensors import virtual_packets


def test_atomic_packets_and_event_overflow_are_traceable():
    from rail_vehicle.pages.virtual_sensors import _evidence, copilot_run
    from rail_vehicle.virtual_sensors import Filter

    sensor = Sensor("body_lateral")
    first = Packet(sensor.name, 0, 0, .001)
    f = Filter([sensor])
    with pytest.raises(ValueError):
        f.ingest(10, [first, Packet("vertical_force", 1, 1, 20000.)], end_tick=20)
    assert f.pending == {} and f.arrival == -1 and not f.rows
    replay = Replay([sensor], [first]*2031, 1, "declared_test")
    with pytest.raises(ValueError):
        replay.poll(-1)
    replay.poll(20)
    current = {"replay": replay}
    report, _ = _evidence(current)
    assert report["event_count"] == 2030 and report["events_truncated"]
    result = copilot_run(current, report, "检查异常")["result"]
    assert result["count"] == 2030 and len(result["events"]) == 2000 and result["truncated"]


def test_replay_rejects_invalid_header_and_nonfinite_conversions():
    header = recording([Sensor("body_lateral")], [], 1, "unknown").strip()
    for change in ({"truth": [1.]}, {"estimator": "other"}):
        with pytest.raises(ValueError, match="协议"):
            read_recording(json.dumps({**json.loads(header), **change}).encode())
    huge = {"name":"body_lateral", "sample_tick":0, "arrival_tick":0, "value":10**500}
    with pytest.raises(ValueError, match="协议"):
        read_recording((header + "\n" + json.dumps(huge)).encode())


def test_estimated_vectors_curves_and_gaps_share_one_clock():
    from rail_vehicle.nonlinear_vehicle import WheelRailCase, run_vehicle
    from rail_vehicle.pages.virtual_sensors import _estimate_payload
    from rail_vehicle.virtual_sensors import digest
    from rail_vehicle.wheelrail_playback import playback

    result = run_vehicle(WheelRailCase(duration_s=1.))
    original = digest(result)
    values = dict(vertical_force=10000., lateral_force=100., primary_travel=.003,
                  secondary_travel=-.005, body_lateral=.01, body_inclinometer=.001, wheel_lateral=.002)
    replay = Replay([Sensor(name) for name in values],
                    [Packet(k, 0, 0, v) for k, v in values.items()], 100, "simulated")
    replay.poll(10)
    with pytest.raises(ValueError, match="时钟"):
        _estimate_payload(result, result, replay, "case")
    replay.poll(150)
    payload, coverage = _estimate_payload(result, result, replay, "case")
    assert digest(result) == original
    assert all(0 < n < 101 for n in coverage.values())
    right = payload["alternative"]
    assert right["parameters"] == {"id":"case", "nominal_id":result["evidence_id"]}
    curves, scene = right["channels"], right["advanced"]
    estimates = replay.filter.rows[0]["estimates"]
    load = estimates["normal_force"]["value"]
    assert curves["contact_q_min_kn"][0] == curves["front_left_normal_kn"][0] == load/1000
    assert scene["tread_normal_n"][0][0][0] == load
    assert curves["wheel_unloading_percent"][0] == pytest.approx(100*(1-load/result["static_wheel_n"][0][0]))
    assert scene["mount_travel"][0][4] == curves["front_primary_m"][0] == estimates["primary_z"]["value"]
    assert scene["mount_travel"][0][0] == curves["travel_m"][0] == estimates["secondary_z"]["value"]
    assert scene["body_state_si"][0][0] == curves["body_y_m"][0] == estimates["body_y"]["value"]
    assert all(series[-1] is None for series in scene["estimated"].values())
    assert curves["front_left_normal_kn"][-1] == payload["channels"]["front_left_normal_kn"][-1]
    for key in ("dofs", "time_s", "dq", "mount_z_m"):
        with pytest.raises(ValueError):
            playback({**result, key:result[key][:-1]})
    with pytest.raises(ValueError, match="里程"):
        playback({**result, "station_m":result["station_m"][::-1]})
    with pytest.raises(ValueError, match="静态轮重"):
        playback({**result, "static_wheel_n":np.zeros((4, 2))})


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
