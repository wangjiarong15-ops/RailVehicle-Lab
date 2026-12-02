"""Event drill-down uses existing detection without changing analysis facts."""

from copy import deepcopy
from datetime import date, time
import json
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from rail_vehicle.anomaly import detect_anomalies
from rail_vehicle.anomaly_review import event_window
from rail_vehicle.pages.anomaly_review import event_chart


def samples():
    return [dict(timestamp=f"2026-10-26T00:00:{t:02d}Z", speed_kmh=50 + t,
                 lateral_accel=value, vertical_accel=-value)
            for t, value in ((0, .1), (1, 2.), (2, -3.), (8, .1), (9, 4.))]


def review_app():
    import streamlit as st
    from rail_vehicle.pages.anomaly_review import render_event_review
    render_event_review(st.session_state["samples"], st.session_state["anomalies"], st.session_state["selection"])


def analysis_app():
    import streamlit as st
    from unittest.mock import patch
    from rail_vehicle.pages import ai_center, run_analysis
    from rail_vehicle.ai.config import AIConfig
    from tests.test_anomaly_review import samples
    vehicle = dict(id=1, vehicle_code="FICTIONAL", vehicle_type="虚构演示车辆", vehicle_length_m=20,
                   mass_kg=40000, axle_count=4, bogie_count=2, max_speed_kmh=120, notes="")
    batches = [dict(id=1, file_name="fictional.csv", imported_at="2026-10-26", sample_count=5,
                    source_kind=st.session_state.get("fixture_source_kind", "unknown"))]
    with patch.object(run_analysis, "list_vehicles", return_value=[vehicle]), \
         patch.object(run_analysis, "get_vehicle", return_value=vehicle), \
         patch.object(run_analysis, "list_vehicle_batches", return_value=batches), \
         patch.object(run_analysis, "list_batch_samples", return_value=samples()), \
         patch.object(ai_center.AIConfig, "from_sources", return_value=AIConfig(enabled=False)):
        run_analysis._render_dynamics_analysis(view=st.session_state.get("navigation_page", "运行分析"))


class AnomalyReviewTests(unittest.TestCase):
    def test_remounted_time_controls_keep_utc_scope_and_empty_scope_can_reset(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["analysis_start_date_1_1"] = date(2026, 10, 26)
        app.session_state["analysis_end_date_1_1"] = date(2026, 10, 26)
        app.session_state["analysis_start_time_1_1"] = time(0, 0, 8)
        app.session_state["analysis_end_time_1_1"] = time(0, 0, 9)
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.time_input(key="analysis_end_time_1_1").proto.default, "00:00:09")
        self.assertTrue(any("分析样本数：** 2 行" in item.value for item in app.markdown))
        app.date_input(key="analysis_end_date_1_1").set_value(date(2026, 10, 25)).run()
        app.button(key="analysis_reset_invalid_time").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("分析样本数：** 5 行" in item.value for item in app.markdown))

    def test_report_uses_batch_declaration_and_independent_counts(self):
        from rail_vehicle.pages import run_analysis

        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "分析报告"
        app.session_state["fixture_source_kind"] = "test"
        with patch.object(run_analysis, "generate_analysis_report_pdf", return_value=b"%PDF-test") as generate:
            app.run()
            self.assertFalse(app.exception)
            self.assertTrue(any("测试数据（用户声明）" in note.value for note in app.caption))
            self.assertTrue(any("超阈值观测 3 行" in note.value and "通道超阈 6 次" in note.value
                                for note in app.caption))
            app.button(key="generate_analysis_report").click().run()
        payload = generate.call_args.args[0]
        self.assertEqual(payload["provenance"]["source"], "测试数据（用户声明）")
        self.assertEqual(payload["provenance"]["independent_measurement"], "pending")
        self.assertEqual(len(payload["anomaly_events"]), 4)

    def test_threshold_review_metrics_precede_collapsed_rules_and_explain_counting(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "异常检测"
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any(item.value == "阈值超限复核" for item in app.subheader))
        labels = ("超阈值观测（按行去重）", "通道超阈次数", "超阈区段")
        metrics = {item.label: item.value for item in app.metric}
        self.assertEqual(tuple(metrics[label] for label in labels), ("3", "6", "4"))
        nodes = list(app.main)
        rules_index = next(index for index, node in enumerate(nodes)
                           if node.type == "expander" and node.label == "复核规则与统计口径")
        for label in labels:
            index = next(index for index, node in enumerate(nodes)
                         if node.type == "metric" and node.label == label)
            self.assertLess(index, rules_index)
        rules = next(section for section in app.expander if section.label == "复核规则与统计口径")
        self.assertFalse(rules.proto.expanded)
        self.assertGreaterEqual(len(rules.caption), 3)
        captions = " ".join(item.value for item in app.caption)
        for description in ("同一观测行只计一次", "逐通道计数", "同一方向连续"):
            self.assertIn(description, captions)

    def test_closed_window_keeps_only_supplied_filtered_data(self):
        rows = samples()
        detected = detect_anomalies(rows, 1)
        window = event_window(rows, detected, 0, 1)
        self.assertEqual([row["relative_seconds"] for row in window["rows"]], [-1, 0, 1])
        self.assertEqual(window["duration"], 1)
        restricted = event_window(rows[1:], detected, 0, 1)
        self.assertEqual(len(restricted["rows"]), 2)

    def test_utc_offsets_zero_window_and_duplicates(self):
        rows = samples()
        rows[1]["timestamp"] = "2026-10-26T08:00:01+08:00"
        rows.insert(2, dict(rows[1]))
        detected = detect_anomalies(rows, 1)
        window = event_window(rows, detected, 0, 0)
        self.assertEqual([row["relative_seconds"] for row in window["rows"]], [0, 0, 1])
        self.assertEqual(len(window["points"]), 3)

    def test_single_point_and_sampling_gap_are_not_interpolated(self):
        rows = samples()
        detected = detect_anomalies(rows, 1)
        last = next(i for i, event in enumerate(detected["events"]) if event["start_timestamp"] == rows[-1]["timestamp"])
        window = event_window(rows, detected, last, 1)
        self.assertEqual(window["duration"], 0)
        self.assertEqual([row["relative_seconds"] for row in window["rows"]], [-1, 0])

    def test_inputs_are_unchanged_and_other_axis_not_highlighted(self):
        rows = samples()
        detected = detect_anomalies(rows, 1)
        before = deepcopy((rows, detected))
        window = event_window(rows, detected, 0, 60)
        self.assertTrue(all(point["field"] == "lateral_accel" for point in window["points"]))
        self.assertEqual((rows, detected), before)

    def test_invalid_window_and_selection_rejected(self):
        for index, seconds in ((True, 1), (-1, 1), (100, 1), (0, True), (0, -1), (0, 61), (0, float("nan"))):
            with self.subTest(index=index, seconds=seconds), self.assertRaises(ValueError):
                event_window(samples(), detect_anomalies(samples(), 1), index, seconds)

    def test_dense_window_and_markers_bounded_without_dropping_source_rows(self):
        rows = [dict(samples()[1]) for _ in range(3000)]
        window = event_window(rows, detect_anomalies(rows, 1), 0, 0)
        self.assertEqual(len(window["rows"]), 3000)
        self.assertEqual(len(window["points"]), 3000)
        self.assertEqual(len(window["visible"]), 2000)
        self.assertEqual(len(window["visible_points"]), 2000)

    def test_chart_has_existing_points_threshold_and_event_boundaries(self):
        detected = detect_anomalies(samples(), 1)
        chart = event_chart(event_window(samples(), detected, 0, 5), 1)
        self.assertEqual(len(chart.data), 3)
        self.assertTrue(all(trace.mode == "markers" for trace in chart.data))
        self.assertEqual(list(chart.data[-1].y), [2, -3])
        self.assertEqual([shape.y0 for shape in chart.layout.shapes if shape.type == "line" and shape.y0 == shape.y1], [-1, 1])

    def app(self):
        app = AppTest.from_function(review_app)
        app.session_state["samples"] = samples()
        app.session_state["anomalies"] = detect_anomalies(samples(), 1)
        app.session_state["selection"] = dict(vehicle=1, batch=2)
        return app.run()

    def test_page_selects_event_window_and_resets_selection_on_new_input(self):
        app = self.app()
        self.assertFalse(app.exception)
        app.selectbox(key="anomaly_review_event").select(3).run()
        self.assertIn("垂向", str(app.table[0].value))
        app.slider(key="anomaly_review_seconds").set_value(0).run()
        self.assertFalse(app.exception)
        app.session_state["selection"] = dict(vehicle=1, batch=3)
        app.run()
        self.assertEqual(app.selectbox(key="anomaly_review_event").value, 0)
        self.assertEqual(len(app.get("plotly_chart")), 1)

    def test_observation_edit_updates_chart_without_losing_same_event(self):
        app = self.app()
        app.selectbox(key="anomaly_review_event").select(1).run()
        rows = samples()
        rows[0]["speed_kmh"] = 91.25
        app.session_state["samples"] = rows
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="anomaly_review_event").value, 1)
        figure = json.loads(app.get("plotly_chart")[0].proto.spec)
        self.assertIn(91.25, figure["data"][0]["y"])

        rows[1]["vertical_accel"] = 0.0
        app.session_state["anomalies"] = detect_anomalies(rows, 1)
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="anomaly_review_event").value, 0)

    def test_no_events_clears_previous_selection_without_chart(self):
        app = self.app()
        app.session_state["anomalies"] = dict(events=[], points=[], threshold=10)
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.get("plotly_chart")), 0)
        self.assertNotIn("anomaly_review_event", app.session_state)

    def test_single_batch_metrics_ai_context_and_pdf_remain_stable_during_review(self):
        from rail_vehicle.pages import run_analysis
        with patch.object(run_analysis, "_render_ai_interpretation") as ai:
            app = AppTest.from_function(analysis_app).run()
            self.assertFalse(app.exception)
            context = deepcopy(ai.call_args.kwargs["payload"])
            metrics = [(metric.label, metric.value) for metric in app.metric]
            [chart] = app.get("plotly_chart")
            self.assertEqual({trace["yaxis"] for trace in json.loads(chart.proto.spec)["data"]}, {"y", "y2", "y3"})
            app.button(key="batch_continue_分析报告").click().run()
            app.button(key="generate_analysis_report").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            pdf = app.session_state["analysis_report_pdf"]
            self.assertTrue(pdf.startswith(b"%PDF"))
            app.button(key="batch_continue_异常检测").click().run()
            event_metrics = [(metric.label, metric.value) for metric in app.metric]
            app.selectbox(key="anomaly_review_event").select(3).run()
            app.slider(key="anomaly_review_seconds").set_value(0).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["analysis_report_pdf"], pdf)
            self.assertEqual(ai.call_args.kwargs["payload"], context)
            self.assertEqual([(metric.label, metric.value) for metric in app.metric], event_metrics)
            self.assertEqual(len(app.get("plotly_chart")), 1)
            app.button(key="batch_continue_运行分析").click().run()
            self.assertEqual([(metric.label, metric.value) for metric in app.metric], metrics)
            [chart] = app.get("plotly_chart")
            self.assertEqual({trace["yaxis"] for trace in json.loads(chart.proto.spec)["data"]}, {"y", "y2", "y3"})
            app.button(key="batch_continue_分析报告").click().run()
            self.assertEqual(app.session_state["analysis_report_pdf"], pdf)
            self.assertTrue(app.get("download_button"))
