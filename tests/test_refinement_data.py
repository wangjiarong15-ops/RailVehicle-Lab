"""Reproducible frequency-grid, provenance and sample-clock regressions."""

from datetime import datetime, timedelta, timezone
import math

import pytest
from streamlit.testing.v1 import AppTest

from rail_vehicle.anomaly import detect_anomalies_with_anchors
from rail_vehicle.demo_data import vibration_demo_samples
from rail_vehicle.pages import vibration_analysis
from rail_vehicle.run_data import validate_run_csv
from rail_vehicle.vibration import analyze_vibration


def _tone():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [dict(timestamp=(start + timedelta(milliseconds=10*i)).isoformat(), speed_kmh=72,
                 lateral_accel=math.sin(2*math.pi*4.1*i/100), vertical_accel=0.)
            for i in range(2000)]


def test_closed_band_peak_matches_hann_energy_at_exact_upper_boundary():
    rows = _tone()
    result = analyze_vibration(rows, band_low=.5, band_high=4.1)
    channel = result["channels"]["lateral_accel"]
    assert channel["fft_hz"][-1] == channel["dominant_frequency_hz"] == 4.1
    assert channel["fft_amplitude"][-1] == pytest.approx(1.)
    # Periodic Hann at a bin-centred unit tone: 1/3 power in the centre
    # and 1/12 in each neighbouring bin. Only the lower sideband is in range.
    assert channel["band_rms"] == pytest.approx(math.sqrt(5/12))
    excluded = analyze_vibration(rows, band_low=.5, band_high=4.1-1e-10)["channels"]["lateral_accel"]
    assert excluded["fft_hz"][-1] == 4.05
    assert excluded["band_rms"] == pytest.approx(math.sqrt(1/12))


def test_missing_welch_bin_preserves_time_domain_and_withholds_frequency_evidence():
    result = analyze_vibration(_tone(), band_low=3.3, band_high=3.31)
    assert not result["spectral_available"]
    assert "Welch" in result["issues"][0]
    channel = result["channels"]["lateral_accel"]
    assert channel["raw_rms"] == pytest.approx(1/math.sqrt(2))
    assert channel["dominant_frequency_hz"] is None and channel["band_rms"] is None
    assert not channel["psd"]


def _render():
    from rail_vehicle.pages.vibration_analysis import render
    render()


def test_historical_synthetic_narrow_band_has_no_false_zero_fft(monkeypatch):
    rows = vibration_demo_samples()
    monkeypatch.setattr(vibration_analysis, "list_vehicles", lambda: [dict(id=1,vehicle_code="TEST")])
    monkeypatch.setattr(vibration_analysis, "list_vehicle_batches",
                        lambda _: [dict(id=1,file_name="sample.csv",source_kind="synthetic",sample_count=len(rows))])
    monkeypatch.setattr(vibration_analysis, "list_batch_samples", lambda *_: rows)
    page = AppTest.from_function(_render,default_timeout=10).run()
    page.number_input(key="vibration_band_low").set_value(3.905)
    page.number_input(key="vibration_band_high").set_value(3.907)
    page.button(key="vibration_calculate").click().run()
    assert not page.exception
    assert page.session_state["recent_analysis_records"][0]["来源"] == "虚构演示"
    assert any("没有整段 FFT 频点" in item.value for item in page.info)
    assert all(item.value != "无非零振动" for item in page.metric)
    assert all(item.key != "vibration_spectrum" for item in page.radio)
    assert len(page.get("plotly_chart")) == 2


def test_offset_duplicate_and_csv_lineage_gate_spectrum_without_changing_event_rule():
    csv = ("timestamp,vehicle_id,speed_kmh,lateral_accel,vertical_accel\n"
           "2026-01-01T08:00:00+08:00,A,60,1.2,0\n\n"
           "2026-01-01T00:00:00Z,A,60,-1.3,0\n"
           "2026-01-01T00:00:01Z,A,60,1.0,0\n")
    validation = validate_run_csv(csv,[{"id":1,"vehicle_code":"A"}])
    assert validation.is_valid and validation.sampling_by_vehicle["A"]["duplicate_timestamp_rows"] == 1
    rows = validation.rows
    result = analyze_vibration(rows)
    assert not result["spectral_available"] and result["sample_count"] == 3
    detection, anchors = detect_anomalies_with_anchors(rows,1.,include_rows=True)
    assert len(anchors) == len(detection["events"]) == 1
    event = detection["events"][0]
    assert event["sample_count"] == 2 and event["duration_seconds"] == 0
    assert event["maximum_signed_value"] == -1.3 and rows[event["peak_index"]]["csv_line"] == 4
