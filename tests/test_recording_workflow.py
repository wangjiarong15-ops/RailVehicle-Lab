from copy import deepcopy
from hashlib import sha256

import numpy as np
import pytest

from rail_vehicle.condition_monitor import analyze_condition
from rail_vehicle.measurement_lab import analyze_measurement, load_measurement, plot_indices
from rail_vehicle.recording_review import bind_review, verify_recording
from rail_vehicle.recordings import activate, demo_pair, register_csv, remember, set_pair, suggest_columns
from rail_vehicle.ui import CONDITION, MEASUREMENTS


def test_mobile_units_origin_and_alignment():
    blob = b"\xef\xbb\xbftime_ms,ax,quality\r\n50,-1,1\r\n60,0,0\r\n70,,1\r\n"
    fields, clock, axes = suggest_columns(blob)
    assert axes == ["ax"] and clock == "time_ms" and fields[-1] == "quality"
    metadata = {"ax": dict(position="未知", axis="未知", unit="g")}
    row = register_csv(blob, "手机", clock, "ms", metadata)
    assert row["sha256"] == sha256(blob).hexdigest()
    assert row["manifest"]["source_kind"] == "unknown"
    np.testing.assert_equal(row["source_lines"], [2, 3, 4])
    np.testing.assert_allclose(row["time_s"], [0, .01, .02])
    np.testing.assert_allclose(row["channels"]["ax"], [-9.80665, 0, np.nan])
    with pytest.raises(ValueError, match="HTTPS"):
        load_measurement(blob, row["manifest"])
    for bad in ("-1", "nan", "inf", "20 km/h"):
        with pytest.raises(ValueError, match="速度"):
            register_csv(blob, "a", clock, "s", metadata, speed=bad)
    with pytest.raises(ValueError, match="列名"):
        suggest_columns(b"time,t,t\n")
    with pytest.raises(ValueError, match="时间单位"):
        register_csv(blob, "a", clock, "ns", metadata)


def test_extrema_and_discontinuities_are_visible():
    signal = np.zeros(10001)
    signal[37:40] = [20, -50, np.nan]
    points = plot_indices(signal)
    assert {0, 37, 38, 39, 40, 10000} <= set(points)
    assert points == sorted(set(points)) and len(points) < 3005


def test_review_recomputes_with_current_metadata_only():
    a, b = demo_pair()
    state = {"x_project": 7}
    remember(state, a, b)
    result = analyze_measurement(b, "ay", 17, 2700, band=(1., 15.))
    state["measurement_result"] = (result, [])
    args = {}
    bind_review(state, MEASUREMENTS, args)
    state.update(args)
    assert verify_recording(state)["frequency_hz"] == pytest.approx(4, abs=.05)
    state["x_project"] = 6
    with pytest.raises(ValueError, match="工程项目"):
        verify_recording(state)
    state["x_project"] = 7
    state["cp_measurement_evidence"]["peak_m_s2"] += .5
    with pytest.raises(ValueError, match="计算结果"):
        verify_recording(state)
    changed = deepcopy(b)
    changed["manifest"]["channels"]["ay"]["axis"] = "未知"
    remember(state, changed)
    assert len(state["session_recordings"]) == 3
    assert "measurement_result" not in state and "cp_measurement_evidence" not in state
    activate(state, a)
    assert state["measurement_record"] is a


def test_independent_windows_and_stale_screening():
    a, b = demo_pair()
    state = {}
    a["manifest"].update(speed_kmh=50, route="A")
    b["manifest"].update(speed_kmh=60, route="B")
    remember(state, a, b)
    res = analyze_condition(a, b, ["ay"])
    assert res["comparability"] == ["速度不一致", "线路不一致"]
    assert res["windows"][18]["group"] == "both"
    w = res["windows"][18]
    state.update(condition_review={"window": w, **{k: res[k] for k in ("quality", "settings", "summary")}},
                 condition_result=res)
    args = {}
    bind_review(state, CONDITION, args)
    state.update(args)
    report = verify_recording(state)
    assert report["rows"] == [1802, 1901]
    assert report["rms"]["ay"] == pytest.approx(np.std(b["channels"]["ay"][1800:1900]))
    w["rms"][0] = 0
    with pytest.raises(ValueError, match="重新筛查"):
        verify_recording(state)
    set_pair(state, [b, a])
    assert "condition_result" not in state and "cp_condition_review" not in state
    with pytest.raises(ValueError, match="不同"):
        set_pair(state, [a, a])


def test_rejected_pair_does_not_replace_current_record():
    a, b = demo_pair()
    state = {}
    remember(state, a)
    with pytest.raises(ValueError, match="不同"):
        remember(state, b, b)
    assert state["measurement_record"] is a
    assert list(state["session_recordings"].values()) == [a]
    assert "condition_pair" not in state
