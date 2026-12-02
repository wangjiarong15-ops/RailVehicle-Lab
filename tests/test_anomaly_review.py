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
    from rail_vehicle.ui import BOGIE
    from rail_vehicle.workspace_resume import finish_workspace
    from tests.test_anomaly_review import samples
    page = st.session_state.get("navigation_page", "运行分析")
    if st.session_state.get("fixture_review_workspace") and page == BOGIE:
        from rail_vehicle.pages.data_workflow import render_workbench_return
        render_workbench_return("test_review_return")
        return
    vehicle = dict(id=1, vehicle_code="FICTIONAL", vehicle_type="虚构演示车辆", vehicle_length_m=20,
                   mass_kg=40000, axle_count=4, bogie_count=2, max_speed_kmh=120, notes="")
    batches = [dict(id=1, file_name="fictional.csv", imported_at="2026-10-26", sample_count=5,
                    source_kind=st.session_state.get("fixture_source_kind", "unknown"))]
    rows = samples()
    if st.session_state.get("fixture_single_axis"):
        rows = [dict(row, vertical_accel=0.) for row in rows]
    with patch.object(run_analysis, "list_vehicles", return_value=[vehicle]), \
         patch.object(run_analysis, "get_vehicle", return_value=vehicle), \
         patch.object(run_analysis, "list_vehicle_batches", return_value=batches), \
         patch.object(run_analysis, "list_batch_samples", return_value=rows), \
         patch.object(ai_center.AIConfig, "from_sources", return_value=AIConfig(enabled=False)):
        run_analysis._render_dynamics_analysis(view=page,
                                               verified_limit=st.session_state.get("fixture_verified_limit"))
    if st.session_state.get("fixture_review_workspace"):
        finish_workspace(st.empty(), page, public=False)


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

    def test_checkpoint_renders_report_with_the_exact_restored_time_and_threshold(self):
        from datetime import datetime
        from rail_vehicle.workspace_resume import INPUT

        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "分析报告"
        start = datetime.fromisoformat("2026-10-26T00:00:00.500000+00:00")
        end = datetime.fromisoformat("2026-10-26T00:00:02+00:00")
        app.session_state[INPUT] = dict(demo=False, vehicle=1, batch=1, start=start, end=end, threshold=1.5, scope=None)
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.number_input(key="analysis_threshold").value, 1.5)
        self.assertEqual(app.number_input(key="analysis_threshold").proto.default, 1.5)
        selection = app.session_state["workbench_batch_handoff"]["evidence_selection"]
        self.assertEqual((selection["selected_start"], selection["selected_end"]), (start.isoformat(), end.isoformat()))
        self.assertTrue(any("分析样本数：** 2 行" in item.value for item in app.markdown))
        # A Streamlit rerun can interrupt the first render before the workspace finalizer runs.
        self.assertIn(INPUT, app.session_state)
        app.run()
        self.assertEqual(app.session_state["workbench_batch_handoff"]["evidence_selection"], selection)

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
        for label, description in zip(labels, ("同一观测行只计一次", "逐通道计数", "同一方向连续")):
            self.assertIn(description, next(metric.proto.help for metric in app.metric if metric.label == label))
            self.assertFalse(any(description in item.value for item in app.caption))
        self.assertFalse(any("无同时在横向与垂向超阈的行" in item.value for item in app.caption))

    def test_timezone_changes_only_presentation_and_no_dual_hit_caption(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "异常检测"
        app.session_state["fixture_single_axis"] = True
        app.run()
        self.assertFalse(app.exception)
        labels = ("超阈值观测（按行去重）", "通道超阈次数", "超阈区段")
        def facts():
            return {item.label: item.value for item in app.metric if item.label in labels}, [item.value for item in app.time_input]

        before = facts()
        self.assertEqual(tuple(before[0][label] for label in labels), ("3", "3", "2"))
        self.assertIn("无同时在横向与垂向超阈的行", [item.value for item in app.caption])
        self.assertIn("分析样本数：5 行", [item.value for item in app.caption])
        self.assertTrue(any("来源：手动导入" in item.value and "采集设备：未填" in item.value for item in app.caption))
        self.assertTrue(any("08:00:00 UTC+8 至 2026-10-26 08:00:09" in item.value for item in app.caption))
        self.assertFalse(any("当前范围：" in item.value for item in app.caption))
        app.radio(key="threshold_review_timezone").set_value("UTC").run()
        self.assertFalse(app.exception)
        self.assertEqual(facts(), before)
        self.assertIn("2026-10-26 00:00:00 UTC 至 2026-10-26 00:00:09.999999 UTC",
                      [item.value for item in app.caption])

    def test_standard_badge_is_applicable_only_to_the_verified_threshold(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "异常检测"
        app.session_state["fixture_verified_limit"] = (1., "测试核验限值")
        app.run()
        self.assertFalse(app.exception)
        warning = "当前阈值未经标准核验，结果仅供探索，不构成合规判定。"
        self.assertNotIn(warning, [item.value for item in app.warning])
        self.assertTrue(any("标准：测试核验限值" in str(node.proto) for node in app.main))
        app.number_input(key="analysis_threshold").set_value(1.1).run()
        self.assertIn(warning, [item.value for item in app.warning])
        self.assertTrue(any("演示值·未核验" in str(node.proto) for node in app.main))

    def test_review_advanced_settings_record_scope_and_sort_existing_row_actions(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "异常检测"
        app.session_state["fixture_review_workspace"] = True
        app.run()
        advanced = next(node for node in app.expander if node.label == "高级判定参数")
        self.assertFalse(advanced.proto.expanded)
        metadata = app.session_state["recent_analysis_records"][0]["metadata"]
        self.assertEqual(list(metadata["segment_rules"].values()), [0., 0, 0., 0.])
        self.assertEqual(metadata["channels"], ["lateral_accel", "vertical_accel"])
        app.selectbox(key="anomaly_review_channel").set_value("lateral_accel").run()
        app.selectbox(key="anomaly_review_signal_state").set_value("已滤波").run()
        app.text_input(key="anomaly_review_band").set_value("0.5–30").run()
        app.selectbox(key="anomaly_review_sort").set_value("绝对峰值从大到小").run()
        self.assertFalse(app.exception)
        metadata = app.session_state["recent_analysis_records"][0]["metadata"]
        self.assertEqual(metadata["signal_processing"], {"state": "已滤波", "band_hz": "0.5–30"})
        self.assertEqual(metadata["channels"], ["lateral_accel"])
        stats = {item.label: item.value for item in app.metric}
        self.assertEqual((stats["超阈值观测（按行去重）"], stats["通道超阈次数"], stats["超阈区段"]), ("3", "3", "2"))
        keys = [node.key for node in app.button if node.label == "定位到三维回放"]
        self.assertEqual(keys, ["anomaly_review_replay_1", "anomaly_review_replay_0"])
        app.button(key=keys[0]).click().run()
        target = app.session_state["bogie_evidence_target"]
        self.assertEqual((target["timestamp"], target["axis"], target["batch_id"]),
                         (samples()[-1]["timestamp"], "lateral", 1))
        self.assertEqual((target["anchor"].occurrence, target["anchor"].group_size), (0, 1))
        app.button(key="test_review_return").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="anomaly_review_event").value, 1)
        self.assertEqual(app.selectbox(key="anomaly_review_event").proto.default, 1)
        self.assertEqual(app.selectbox(key="anomaly_review_channel").value, "lateral_accel")
        self.assertEqual(app.text_input(key="anomaly_review_band").value, "0.5–30")
        self.assertEqual(app.selectbox(key="anomaly_review_sort").value, "绝对峰值从大到小")

    def test_minimum_samples_empty_state_keeps_observation_counts(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "异常检测"
        app.run()
        app.selectbox(key="anomaly_review_minimum_unit").set_value("采样点数").run()
        app.number_input(key="anomaly_review_min_samples").set_value(3).run()
        self.assertFalse(app.exception)
        stats = {item.label: item.value for item in app.metric}
        self.assertEqual((stats["超阈值观测（按行去重）"], stats["通道超阈次数"], stats["超阈区段"]), ("3", "6", "0"))
        self.assertIn("当前范围与判定参数下没有可列出的超阈区段。", [item.value for item in app.info])

    def test_event_widget_accepts_an_incoming_label_before_registering(self):
        app = AppTest.from_function(analysis_app)
        app.session_state["navigation_page"] = "异常检测"
        app.run()
        event = app.selectbox(key="anomaly_review_event")
        app.session_state["anomaly_review_event"] = event.options[1]
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="anomaly_review_event").value, 1)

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
