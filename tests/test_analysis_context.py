"""Session selection handoff uses synthetic observations and mocked persistence."""

from datetime import datetime, time, timedelta, timezone
import importlib.util
import unittest

from streamlit.testing.v1 import AppTest

from rail_vehicle import analysis_context as context
from rail_vehicle.replay_evidence import ReplayEvidenceScope
from rail_vehicle.review_labels import batch_label


def context_samples():
    origin = datetime(2026, 10, 26, tzinfo=timezone.utc)
    return [dict(timestamp=(origin + timedelta(seconds=offset)).isoformat(),
                 speed_kmh=40 + index, lateral_accel=.1 * index, vertical_accel=-.2 * index)
            for index, offset in enumerate((0., .25, .5, .5, .75, 1., 1.25, 1.5, 2.))]


def context_app():
    """A minimal real-page router; no app startup, real database or AI config reads."""
    from contextlib import ExitStack
    from unittest.mock import patch
    import streamlit as st
    from rail_vehicle import analysis_context
    from rail_vehicle.pages import run_analysis, sensors, vibration_analysis
    from rail_vehicle.ui import navigate
    from tests.test_analysis_context import context_samples

    for route in ("运行分析", "异常检测", "振动与平稳性分析", "分析报告"):
        st.button(route, key="fixture_to_" + route, on_click=navigate, args=(route,))
    vehicle = dict(id=7, vehicle_code="FICTIONAL-CONTEXT", vehicle_type="虚构测试车辆",
                   vehicle_length_m=20, mass_kg=40000, axle_count=4, bogie_count=2,
                   max_speed_kmh=120, notes="")
    batches = [dict(id=11, file_name="fictional-context.csv", sample_count=9,
                    imported_at="2026-10-26", source_kind="synthetic"),
               dict(id=12, file_name="fictional-alternate.csv", sample_count=9,
                    imported_at="2026-10-26", source_kind="synthetic")]

    def capture_pdf(report):
        st.session_state["fixture_report"] = report
        return b"%PDF-fixture"

    with ExitStack() as stack:
        for module in (run_analysis, vibration_analysis):
            stack.enter_context(patch.object(module, "list_vehicles", return_value=(
                [] if st.session_state.get("fixture_no_vehicles") else [vehicle])))
            stack.enter_context(patch.object(module, "list_vehicle_batches", return_value=(
                [] if st.session_state.get("fixture_no_batches") else batches)))
            stack.enter_context(patch.object(module, "list_batch_samples", return_value=context_samples()))
        stack.enter_context(patch.object(run_analysis, "get_vehicle", return_value=vehicle))
        stack.enter_context(patch.object(run_analysis, "record_batch_analysis"))
        stack.enter_context(patch.object(sensors, "batch_panel"))
        stack.enter_context(patch.object(sensors, "read_snapshot", return_value={}))
        stack.enter_context(patch.object(run_analysis, "generate_analysis_report_pdf", side_effect=capture_pdf))
        page = st.session_state.get("navigation_page", "运行分析")
        if page == analysis_context.VIBRATION:
            vibration_analysis.render()
        else:
            run_analysis._render_dynamics_analysis(view=page)


class AnalysisContextTests(unittest.TestCase):
    def bounds(self):
        return (datetime(2026, 10, 26, 8, 0, 0, 250000, tzinfo=timezone(timedelta(hours=8))),
                datetime(2026, 10, 26, 0, 0, 1, 250000))

    def test_publish_normalizes_utc_and_keeps_precise_bounds_and_row_identity(self):
        start, end = self.bounds()
        scope = ReplayEvidenceScope(2, 3, 9, start, start)
        state = {}
        saved = context.publish(state, source="history", vehicle_id=7, batch_id=11,
                                start=start, end=end, row_scope=scope)
        self.assertEqual(saved.start, datetime(2026, 10, 26, 0, 0, 0, 250000, tzinfo=timezone.utc))
        self.assertEqual(saved.end.tzinfo, timezone.utc)
        self.assertEqual(saved.end.microsecond, 250000)
        self.assertIs(saved.row_scope, scope)
        self.assertIs(state[context.STATE_KEY], saved)
        self.assertEqual(saved.identity, (7, 11))

    def test_exact_range_survives_coarse_widget_restore_until_user_changes_controls(self):
        state = {}
        saved = context.publish(state, source="history", vehicle_id=7, batch_id=11,
                                start=self.bounds()[0], end=self.bounds()[1])
        context.restore_run_widgets(state, saved)
        values = list(state[context.EXACT_RANGE_KEY][1])
        self.assertTrue(all(key not in state for key in context.time_keys(7, 11)))
        self.assertEqual(values[1].microsecond, 0)
        self.assertEqual(context.exact_range(state, (7, 11), values), (saved.start, saved.end))
        changed = [*values[:3], time(0, 0, 2)]
        self.assertIsNone(context.exact_range(state, (7, 11), changed))
        self.assertNotIn(context.EXACT_RANGE_KEY, state)

    def test_explicit_navigation_wins_and_pending_context_is_consumed_only_by_its_page(self):
        state = {}
        saved = context.publish(state, source="history", vehicle_id=7, batch_id=11,
                                start=self.bounds()[0], end=self.bounds()[1])
        context.queue_navigation(state, context.VIBRATION)
        self.assertIsNone(context.consume(state, "分析报告"))
        self.assertIs(context.pending(state, context.VIBRATION), saved)
        context.queue_navigation(state, "分析报告", explicit=True)
        self.assertNotIn(context.PENDING_KEY, state)
        context.queue_navigation(state, "分析报告")
        self.assertIs(context.consume(state, "分析报告"), saved)
        self.assertIsNone(context.consume(state, "分析报告"))

    def test_fictional_sources_do_not_leak_into_unrelated_vibration_signal(self):
        state = {}
        saved = context.publish(state, source="running_demo", vehicle_id=-1, batch_id=-2,
                                start=self.bounds()[0], end=self.bounds()[1])
        context.queue_navigation(state, "分析报告")
        self.assertIs(context.consume(state, "分析报告"), saved)
        context.queue_navigation(state, context.VIBRATION)
        self.assertNotIn(context.PENDING_KEY, state)
        context.publish(state, source="demo", vehicle_id=-1, batch_id=-2,
                        start=saved.start, end=saved.end)
        context.queue_navigation(state, "运行分析")
        self.assertNotIn(context.PENDING_KEY, state)

    def test_batch_label_has_identical_identity_and_row_unit_for_both_count_contracts(self):
        self.assertEqual(batch_label(dict(id=11, file_name="fictional.csv", sample_count=9)),
                         "#11 · fictional.csv · 9 行")
        self.assertEqual(batch_label(dict(id=11, file_name="fictional.csv", row_count=9)),
                         "#11 · fictional.csv · 9 行")
        self.assertIn("行数未记录", batch_label(dict(id=11)))


@unittest.skipUnless(importlib.util.find_spec("scipy"), "Install optional .[signal] dependencies")
class AnalysisContextPageTests(unittest.TestCase):
    def app(self):
        app = AppTest.from_function(context_app)
        app.session_state["dynamics_vehicle_id"] = 7
        app.session_state["dynamics_batch_id"] = 12
        app.run()
        self.assertFalse(app.exception)
        return app

    def goto(self, app, page):
        app.button(key="fixture_to_" + page).click().run()
        self.assertFalse(app.exception)
        return app.session_state[context.STATE_KEY]

    def test_run_review_vibration_and_report_share_selection_and_batch_labels(self):
        app = self.app()
        app.time_input(key="analysis_start_time_7_12").set_value(time(0, 0, 1)).run()
        expected = app.session_state[context.STATE_KEY]
        self.assertEqual(expected.identity, (7, 12))
        self.assertIn("#12 · fictional-alternate.csv · 9 行",
                      app.selectbox(key="dynamics_batch_id").options)
        self.assertEqual(self.goto(app, "异常检测"), expected)
        self.assertEqual(self.goto(app, context.VIBRATION), expected)
        self.assertEqual(app.selectbox(key="vibration_vehicle").value, 7)
        self.assertEqual(app.selectbox(key="vibration_batch_7").value, 12)
        self.assertIn("#12 · fictional-alternate.csv · 9 行",
                      app.selectbox(key="vibration_batch_7").options)
        self.assertEqual(self.goto(app, "分析报告"), expected)
        self.assertEqual(app.selectbox(key="dynamics_batch_id").value, 12)
        self.assertTrue(any("4 行观测" in item.value for item in app.markdown))
        app.button(key="generate_analysis_report").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["fixture_report"]["sample_count"], 4)

    def test_slider_subsecond_scope_remains_exact_after_returning_to_run_and_report(self):
        app = self.app()
        self.goto(app, context.VIBRATION)
        app.slider[0].set_value((.25, .75)).run()
        exact = app.session_state[context.STATE_KEY]
        self.assertEqual(exact.start.microsecond, 250000)
        self.assertEqual(exact.end.microsecond, 750000)
        self.assertEqual(self.goto(app, "运行分析"), exact)
        self.assertTrue(any("分析样本数：** 4 行" in item.value for item in app.markdown))
        self.assertEqual(self.goto(app, "分析报告"), exact)
        self.assertTrue(any("保留原始时间精度" in item.value and ".250000" in item.value
                            and ".750000" in item.value for item in app.caption))
        app.button(key="generate_analysis_report").click().run()
        self.assertFalse(app.exception)
        report = app.session_state["fixture_report"]
        self.assertEqual(report["sample_count"], 4)
        self.assertEqual(report["filter_range"]["start"], "2026-10-26 00:00:00.250000 UTC")
        self.assertEqual(report["filter_range"]["end"], "2026-10-26 00:00:00.750000 UTC")
        self.assertEqual([row["timestamp"] for row in report["samples"]],
                         [row["timestamp"] for row in context_samples()[1:5]])
        from tests.test_sampling_quality_report import story_text
        rendered_pdf = story_text(report)
        self.assertIn("00:00:00.250000 UTC", rendered_pdf)
        self.assertIn("00:00:00.750000 UTC", rendered_pdf)

    def test_duplicate_timestamp_row_scope_is_not_expanded_across_pages(self):
        app = self.app()
        instant = datetime(2026, 10, 26, 0, 0, 0, 500000, tzinfo=timezone.utc)
        scope = ReplayEvidenceScope(3, 3, 9, instant, instant)
        app.session_state["analysis_replay_scope"] = ((7, 12), scope)
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state[context.STATE_KEY].row_scope, scope)
        self.goto(app, context.VIBRATION)
        app.button(key="vibration_calculate").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value, "1")
        self.assertEqual(app.session_state[context.STATE_KEY].row_scope, scope)
        self.goto(app, "分析报告")
        app.button(key="generate_analysis_report").click().run()
        self.assertFalse(app.exception)
        report = app.session_state["fixture_report"]
        self.assertEqual(report["sample_count"], 1)
        self.assertEqual(report["replay_rows"], (4, 4))

    def test_empty_shared_window_disables_vibration_computation_without_fabricated_rows(self):
        app = self.app()
        origin = datetime(2026, 10, 26, tzinfo=timezone.utc)
        context.publish(app.session_state, source="history", vehicle_id=7, batch_id=12,
                        start=origin + timedelta(seconds=.3), end=origin + timedelta(seconds=.4))
        self.goto(app, context.VIBRATION)
        self.assertTrue(app.button(key="vibration_calculate").disabled)
        self.assertTrue(any("范围内没有运行数据" in item.value for item in app.info))
        self.assertEqual(len(app.metric), 0)

    def test_empty_vehicle_list_discards_previous_run_context_before_navigation(self):
        app = self.app()
        self.assertIn(context.STATE_KEY, app.session_state)
        app.session_state["fixture_no_vehicles"] = True
        app.run()
        self.assertFalse(app.exception)
        self.assertNotIn(context.STATE_KEY, app.session_state)
        self.assertTrue(any("先录入车辆" in item.value for item in app.info))
        app.button(key="fixture_to_" + context.VIBRATION).click().run()
        self.assertFalse(app.exception)
        self.assertNotIn(context.STATE_KEY, app.session_state)
        self.assertNotIn(context.PENDING_KEY, app.session_state)
        self.assertEqual(len(app.slider), 0)

    def test_empty_vibration_batches_discard_old_context_before_return_to_report(self):
        app = self.app()
        self.goto(app, context.VIBRATION)
        self.assertIn(context.STATE_KEY, app.session_state)
        app.session_state["fixture_no_batches"] = True
        app.run()
        self.assertFalse(app.exception)
        self.assertNotIn(context.STATE_KEY, app.session_state)
        self.assertTrue(any("尚无运行批次" in item.value for item in app.info))
        app.button(key="fixture_to_分析报告").click().run()
        self.assertFalse(app.exception)
        self.assertNotIn(context.STATE_KEY, app.session_state)
        self.assertNotIn(context.PENDING_KEY, app.session_state)
        self.assertFalse(any(button.key == "generate_analysis_report" for button in app.button))
