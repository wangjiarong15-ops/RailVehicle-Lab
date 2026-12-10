"""Use synthetic cases for reproducible algorithm checks without shipping the real dataset."""

import numpy as np
import pytest

from rail_vehicle.condition_monitor import analyze_condition, evaluate_labels, simulation_cases


def record(name, *, target=False):
    stamps = np.arange(3000) / 100
    base = 0.5 + 0.02 * (np.arange(3000) // 100 % 7)
    if target:
        base[1000:1100] *= 8
    values = base * np.sin(2 * np.pi * 10 * stamps)
    return {"time_s": stamps, "source_lines": np.arange(2, 3002), "sha256": name,
            "channels": {"y": values},
            "manifest": {"title": name, "source_kind": "synthetic", "nominal_hz": 100,
                         "channels": {"y": {"unit": "m/s^2", "position": "test", "axis": "lateral"}}}}


def test_robust_rule_detects_injected_response_and_preserves_rows():
    result = analyze_condition(record("reference"), record("target", target=True), ["y"])
    found = result["windows"][10]
    assert found["rows"] == [1002, 1101]
    assert found["time_s"] == [10.0, 10.99]
    assert found["group"] == "robust_only"
    assert found["forest_score"] <= result["forest_limit"]
    assert found["rms"] == pytest.approx([8 * 0.56 / np.sqrt(2)])
    assert sum(result["summary"].values()) == 30
    changed = record("target", target=True)
    changed["channels"]["y"][-100:] *= 70
    repeat = analyze_condition(record("reference"), changed, ["y"])
    assert repeat["median_rms"] == result["median_rms"]
    assert repeat["forest_limit"] == result["forest_limit"]
    assert repeat["windows"][10] == found


def test_metrics_apply_only_to_explicit_independent_labels():
    result = analyze_condition(record("reference"), record("target", target=True), ["y"])
    labels = {"target_sha256": "target", "source": "synthetic fixture",
              "windows": [{"rows": [1002, 1101], "anomalous": True},
                          {"rows": [1102, 1201], "anomalous": False}]}
    scores = evaluate_labels(result, labels)
    assert scores["n"] == 2
    assert scores["methods"]["robust"]["f1"] == 1.0
    assert scores["methods"]["forest"]["recall"] == 0.0
    assert scores["methods"]["forest"]["precision"] is None
    with pytest.raises(ValueError, match="SHA-256"):
        evaluate_labels(result, {**labels, "target_sha256": "reference"})


def test_missing_and_irregular_windows_are_not_scored():
    suspect = record("target", target=True)
    suspect["channels"]["y"][999] = np.nan
    suspect["time_s"][1299] = suspect["time_s"][1298]
    result = analyze_condition(record("reference"), suspect, ["y"])
    assert result["quality"]["excluded"] == 3
    assert result["quality"]["duplicate_times"] == 1
    assert result["quality"]["missing_by_channel"] == {"y": 1}
    assert "group" not in result["windows"][9]
    assert "group" not in result["windows"][12]
    assert "group" not in result["windows"][13]


def test_reject_copy_and_mismatched_mounts():
    with pytest.raises(ValueError, match="相同的时间"):
        analyze_condition(record("ref"), record("renamed"), ["y"])
    target = record("target", target=True)
    target["manifest"]["channels"]["y"]["position"] = "another mount"
    with pytest.raises(ValueError, match="测点不一致"):
        analyze_condition(record("ref"), target, ["y"])
    target["manifest"].update(source_kind="measurement")
    with pytest.raises(ValueError, match="来源类型"):
        analyze_condition(record("ref"), target, ["y"])


def test_rejected_simulation_preserves_parameters_and_other_results(monkeypatch):
    def solve(case):
        if case.speed_m_s == 16:
            raise ValueError("model range exceeded")
        return {"evidence_id": f"test.{case.secondary_lateral_k_scale}.{case.speed_m_s}", "case": {},
                "ddq": [[0.1], [0.3]], "dofs": ["body_y"], "time_s": [0.0, 0.01]}

    monkeypatch.setattr("rail_vehicle.nonlinear_vehicle.run_vehicle", solve)
    cases = simulation_cases()
    assert cases["nominal"]["rms_m_s2"] == pytest.approx(0.1)
    rejected = cases["different_speed"]
    assert rejected["status"] == "rejected"
    assert rejected["case"]["case"]["speed_m_s"] == 16
    assert "evidence_id" not in rejected
    assert cases["secondary_stiffness_70pct"]["status"] == "computed"
