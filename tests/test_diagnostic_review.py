"""Regression checks for synthetic diagnosis and measured-signal review."""

import json
import unittest

import numpy as np

from rail_vehicle.condition_monitor import analyze_condition
from rail_vehicle.fault_diagnostics import _mixed_check, diagnose
from rail_vehicle.measurement_lab import (
    analyze_measurement, load_measurement, measurement_evidence, measurement_pdf, plot_indices,
)
from rail_vehicle.nonlinear_vehicle import DOFS


class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.case = {"speed_m_s": 20., "vehicle": {"bogie_half_spacing_m": 8.5}}
        self.delta = np.zeros((300, 8))
        self.delta[20, 2] = self.delta[105, 3] = 1.
        self.basis = {"suspension": np.eye(8)[1], "track": np.eye(8)[2]}
        self.level = self.basis["track"] + self.basis["suspension"]

    def check_mix(self):
        return _mixed_check(self.delta, self.level, self.basis, self.case, 100., .30)

    def test_delayed_impact_and_two_distinct_components(self):
        check = self.check_mix()
        self.assertTrue(check["passed"])
        self.assertEqual(check["lag_samples"], 85)
        self.assertAlmostEqual(check["expected_delay_s"], .85)
        json.dumps(check, allow_nan=False)

    def test_same_energy_wrong_timing(self):
        self.delta[:, 3] = np.roll(self.delta[:, 3], 8)
        self.assertFalse(self.check_mix()["passed"])

    def test_single_component_is_not_compound(self):
        self.level = self.basis["track"]
        self.assertFalse(self.check_mix()["passed"])

    def test_degenerate_templates_or_missing_geometry(self):
        self.basis["track"] = self.basis["suspension"]
        self.assertFalse(self.check_mix()["passed"])
        self.case = {}
        self.assertFalse(self.check_mix()["passed"])

    def test_missing_templates_and_invalid_observations(self):
        base = dict(time_s=np.arange(200) / 100., ddq=np.zeros((200, len(DOFS))),
                    mount_z_m=np.zeros((200, 12)), case=self.case, evidence_id="base")
        target = dict(base, ddq=base["ddq"].copy(), evidence_id="target")
        target["ddq"][10, DOFS.index("body_z")] = 1.
        report = diagnose(base, target, {"suspension": target})
        self.assertEqual(report["decision"], "uncertain")
        self.assertIn("track", report["review"]["missing_templates"])
        self.assertIsNone(report["review"]["margin"])
        json.dumps(report, allow_nan=False)
        with self.assertRaises(ValueError):
            diagnose(base, target, {}, acceleration_noise=-.2)
        target["ddq"][42, DOFS.index("body_z")] = np.nan
        with self.assertRaises(ValueError):
            diagnose(base, target, {})


class MeasurementTests(unittest.TestCase):
    @staticmethod
    def data(values, *, blank=False):
        lines = ["time_s,z"] + [f"{i / 100.},{v}" for i, v in enumerate(values)]
        if blank:
            lines.insert(2, "")
        manifest = dict(title="试验", source="https://example.invalid/record", source_kind="synthetic",
                        license="测试", time_column="time_s", time_base="相对时间", condition="合成",
                        channels={"z": {"unit": "m/s²", "axis": "z", "position": "车体"}})
        return load_measurement("\n".join(lines).encode(), manifest)

    def test_plot_retains_signed_spikes_last_sample_and_gap(self):
        y = np.zeros(10001)
        y[37], y[38], y[8081] = 32., -44., np.nan
        for budget in (650, 3000):
            idx = plot_indices(y, budget)
            self.assertTrue({0, 37, 38, 8080, 8081, 8082, 10000}.issubset(idx))
            self.assertTrue(np.all(np.diff(idx) > 0))

    def test_peak_maps_to_source_even_after_empty_csv_line_and_slice(self):
        data = self.data([0, 1, "", 2, -8, 3], blank=True)
        out = analyze_measurement(data, "z", 1, 6)
        self.assertEqual(out["peak"], -8.)
        self.assertEqual(measurement_evidence(out)["peak_line"], 7)
        self.assertAlmostEqual(out["peak_time_s"], .04)
        self.assertFalse(out["eligible"])
        self.assertTrue(measurement_pdf(out).startswith(b"%PDF"))

    def test_all_missing_does_not_invent_peak(self):
        out = analyze_measurement(self.data([""] * 4), "z", 0, 4)
        self.assertIsNone(out["peak_line"])
        self.assertIsNone(out["peak_time_s"])
        self.assertIsNone(out["peak"])
        self.assertTrue(measurement_pdf(out).startswith(b"%PDF"))

    def test_psd_fft_and_report_with_reduction(self):
        t = np.arange(10000) / 100.
        out = analyze_measurement(self.data(2 * np.sin(2*np.pi*8*t)), "z", 0, len(t))
        self.assertAlmostEqual(out["rms"], np.sqrt(2))
        self.assertAlmostEqual(out["dominant_hz"], 8., delta=.03)
        self.assertAlmostEqual(max(out["fft"]), 2.)
        self.assertTrue(measurement_pdf(out).startswith(b"%PDF"))

    def test_reference_units_affect_evidence_even_with_same_csv(self):
        t = np.arange(2400)
        x = (1 + t // 100 * .01) * np.sin(.2 * t)
        ref, target = self.data(x), self.data(x * 1.5)
        first = analyze_condition(ref, target, ["z"])
        ref2 = self.data(x)
        ref2["manifest"]["channels"]["z"]["unit"] = "g"
        ref2["channels"]["z"] *= 9.80665
        second = analyze_condition(ref2, target, ["z"])
        self.assertNotEqual(first["windows"][0]["evidence_id"], second["windows"][0]["evidence_id"])


if __name__ == "__main__":
    unittest.main()
