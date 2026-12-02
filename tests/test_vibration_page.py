"""Interactive exploratory vibration page checks, without AI calls or user data."""

from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import rail_vehicle.db as db
from rail_vehicle.demo_data import vibration_demo_samples
from rail_vehicle.pages import vehicles, vibration_analysis
from rail_vehicle.vibration import STATE_KEY, VibrationUnavailableError


def vibration_app():
    from rail_vehicle.pages.vibration_analysis import render
    render()


class VibrationDependencyPageTests(unittest.TestCase):
    def test_uninstalled_optional_dependency_disables_only_this_page(self):
        with patch.object(vibration_analysis, "signal_libraries", side_effect=VibrationUnavailableError()):
            app = AppTest.from_function(vibration_app).run()
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("依赖尚未安装" in item.value for item in app.warning))
        self.assertEqual(len(app.button), 0)


@unittest.skipUnless(importlib.util.find_spec("scipy"), "Install optional .[signal] dependencies")
class VibrationPageTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(vibration_analysis, "list_vehicles", return_value=[]))

    def demo(self):
        app = AppTest.from_function(vibration_app).run()
        app.radio(key="vibration_source").set_value("内置高频虚构信号").run()
        self.assertEqual(len(app.exception), 0)
        return app

    def test_demo_is_manual_and_shows_frequency_and_rolling_results(self):
        with patch.object(vibration_analysis, "analyze_vibration", wraps=vibration_analysis.analyze_vibration) as analyze:
            app = self.demo()
            analyze.assert_not_called()
            app.button(key="vibration_calculate").click().run()
            analyze.assert_called_once()
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(app.metric[0].value, "3000")
            self.assertEqual(app.metric[2].value, "100.00")
            self.assertEqual(app.metric[3].value, "可计算")
            self.assertAlmostEqual(float(app.metric[4].value), 1.5, delta=0.1)
            self.assertAlmostEqual(float(app.metric[5].value), 6, delta=0.1)
            self.assertEqual(len(app.get("plotly_chart")), 2)
            app.radio(key="vibration_spectrum").set_value("单边 FFT 幅值谱").run()
            self.assertFalse(app.exception)
            spectrum = json.loads(app.get("plotly_chart")[0].proto.spec)
            self.assertEqual(spectrum["layout"]["yaxis"]["title"]["text"], "峰值幅值（m/s²）")
            self.assertEqual(len(app.get("plotly_chart")), 2)
            analyze.assert_called_once()

    def test_second_batch_uses_its_own_sampling_gate(self):
        samples = vibration_demo_samples()
        with patch.object(vibration_analysis, "list_vehicles", return_value=[dict(id=1, vehicle_code="DEMO")]), \
             patch.object(vibration_analysis, "list_vehicle_batches", return_value=[
                 dict(id=1, file_name="fast.csv", sample_count=len(samples)),
                 dict(id=2, file_name="slow.csv", sample_count=len(samples[::100]))]), \
             patch.object(vibration_analysis, "list_batch_samples", side_effect=lambda v,b: samples if b == 1 else samples[::100]):
            app = AppTest.from_function(vibration_app).run()
            app.button(key="vibration_calculate").click().run()
            app.toggle(key="vibration_compare").set_value(True).run()
            self.assertFalse(app.exception)
            self.assertTrue(any("参照批次" in item.value and "64" in item.value for item in app.caption))
            self.assertEqual(app.metric[3].value, "可计算")

    def test_changed_band_and_time_range_remove_old_results(self):
        app = self.demo()
        app.button(key="vibration_calculate").click().run()
        app.number_input(key="vibration_band_high").set_value(15.0).run()
        self.assertNotIn(STATE_KEY, app.session_state)
        self.assertEqual(len(app.metric), 0)
        app.button(key="vibration_calculate").click().run()
        app.slider[0].set_value((0.0, 9.0)).run()
        self.assertNotIn(STATE_KEY, app.session_state)
        app.button(key="vibration_calculate").click().run()
        self.assertEqual(app.metric[3].value, "条件不足")
        self.assertEqual(len(app.get("plotly_chart")), 0)

    def test_historical_low_rate_keeps_metrics_and_explains_spectral_gate(self):
        samples = vibration_demo_samples()[::100]
        with patch.object(vibration_analysis, "list_vehicles", return_value=[dict(id=1, vehicle_code="DEMO-001")]), \
             patch.object(vibration_analysis, "list_vehicle_batches", return_value=[dict(id=1, file_name="fictional.csv", sample_count=30)]), \
             patch.object(vibration_analysis, "list_batch_samples", return_value=samples):
            app = AppTest.from_function(vibration_app).run()
            app.button(key="vibration_calculate").click().run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.metric[2].value, "1.00")
        self.assertEqual(app.metric[3].value, "条件不足")
        self.assertEqual(app.number_input(key="vibration_band_high").value, 0.4)
        self.assertTrue(any("至少需要 64" in item.value for item in app.warning))
        self.assertTrue(any("奈奎斯特频率 0.5 Hz" in item.value for item in app.caption))
        self.assertEqual(len(app.get("plotly_chart")), 0)
        self.assertGreater(len(app.dataframe), 0)

    def test_preflight_is_visible_before_compute_and_invalid_nyquist_keeps_time_domain(self):
        with patch.object(vibration_analysis, "analyze_vibration", wraps=vibration_analysis.analyze_vibration) as analyze:
            app = self.demo()
            analyze.assert_not_called()
            self.assertTrue(any("估算采样率 100 Hz" in item.value and "奈奎斯特频率 50 Hz" in item.value
                                and "窗口样本数 100 行" in item.value for item in app.caption))
            self.assertEqual(app.number_input(key="vibration_band_high").value, 20.0)
            app.number_input(key="vibration_band_high").set_value(15.0).run()
            app.run()
            self.assertEqual(app.number_input(key="vibration_band_high").value, 15.0)
            app.number_input(key="vibration_window").set_value(0.01).run()
            self.assertTrue(any("少于 5 行" in item.value for item in app.warning))
            app.number_input(key="vibration_band_high").set_value(50.0).run()
            self.assertTrue(any("严格小于奈奎斯特频率 50 Hz" in item.value for item in app.error))
            self.assertEqual(app.button(key="vibration_calculate").label, "仅计算时域指标")
            self.assertFalse(app.button(key="vibration_calculate").disabled)
            app.button(key="vibration_calculate").click().run()
            analyze.assert_called_once()
            self.assertFalse(app.exception)
            self.assertFalse(app.session_state[STATE_KEY]["result"]["spectral_available"])
            self.assertTrue(app.session_state[STATE_KEY]["result"]["channels"]["lateral_accel"]["raw_rms"] > 0)
            self.assertEqual(len(app.get("plotly_chart")), 0)

    def test_batch_switch_refreshes_frequency_defaults_for_its_own_sampling_rate(self):
        samples = vibration_demo_samples()
        batches = [dict(id=1, file_name="fast.csv", sample_count=len(samples)),
                   dict(id=2, file_name="slow.csv", sample_count=len(samples[::100]))]
        with patch.object(vibration_analysis, "list_vehicles", return_value=[dict(id=1, vehicle_code="DEMO")]), \
             patch.object(vibration_analysis, "list_vehicle_batches", return_value=batches), \
             patch.object(vibration_analysis, "list_batch_samples", side_effect=lambda _v,b: samples if b == 1 else samples[::100]):
            app = AppTest.from_function(vibration_app).run()
            app.number_input(key="vibration_band_high").set_value(15.0).run()
            app.selectbox(key="vibration_batch_1").set_value(2).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.number_input(key="vibration_band_high").value, 0.4)
            self.assertEqual(app.number_input(key="vibration_band_low").value, 0.2)
            self.assertTrue(any("窗口样本数 1 行" in item.value for item in app.caption))
            app.number_input(key="vibration_band_high").set_value(0.3).run()
            self.assertEqual(app.number_input(key="vibration_band_high").value, 0.3)
            app.selectbox(key="vibration_batch_1").set_value(1).run()
            self.assertEqual(app.number_input(key="vibration_band_high").value, 20.0)

    def test_single_timestamp_reports_unavailable_sampling_without_losing_time_statistics(self):
        samples = [dict(timestamp="2026-10-08T08:00:00Z", speed_kmh=60, lateral_accel=0.1, vertical_accel=0.2)]
        with patch.object(vibration_analysis, "list_vehicles", return_value=[dict(id=1, vehicle_code="DEMO")]), \
             patch.object(vibration_analysis, "list_vehicle_batches", return_value=[dict(id=1, file_name="single.csv", sample_count=1)]), \
             patch.object(vibration_analysis, "list_batch_samples", return_value=samples):
            app = AppTest.from_function(vibration_app).run()
            self.assertTrue(any("估算采样率不可用" in item.value for item in app.caption))
            app.button(key="vibration_calculate").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[2].value, "不可用")
            self.assertFalse(app.session_state[STATE_KEY]["result"]["spectral_available"])
            self.assertEqual(len(app.get("plotly_chart")), 0)

    def test_missing_data_and_unexpected_errors_remain_safe(self):
        app = AppTest.from_function(vibration_app).run()
        self.assertTrue(any("登记车辆" in item.value for item in app.info))
        app = self.demo()
        with patch.object(vibration_analysis, "analyze_vibration", side_effect=RuntimeError("PRIVATE_COMPUTE_DETAIL")):
            app.button(key="vibration_calculate").click().run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(len(app.metric), 0)
        self.assertNotIn("PRIVATE_COMPUTE_DETAIL", " ".join(item.value for item in app.error))
        self.assertNotIn(STATE_KEY, app.session_state)

    def test_navigation_opens_vibration_page_without_affecting_other_pages(self):
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        initialize = db.init_db
        self.stack.enter_context(patch.object(db, "init_db", lambda: initialize(Path(directory) / "nav.sqlite3")))
        self.stack.enter_context(patch.object(vehicles, "list_vehicles", return_value=[]))
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
        app.sidebar.button(key="nav_振动与平稳性分析").click().run()
        self.assertEqual(len(app.exception), 0)
        app.sidebar.button(key="nav_车辆参数").click().run()
        self.assertEqual(len(app.exception), 0)
