"""Tests for explainable threshold-based acceleration anomaly detection."""

import unittest

from rail_vehicle.anomaly import SegmentRules, detect_anomalies, detect_anomalies_with_anchors


def sample(second, lateral, vertical):
    return {
        "timestamp": f"2026-10-08 09:30:{second:02d}",
        "speed_kmh": 60,
        "lateral_accel": lateral,
        "vertical_accel": vertical,
    }


class AnomalyDetectionTests(unittest.TestCase):
    def setUp(self):
        self.samples = [
            sample(5, 2.2, 0),
            sample(3, 3, -1.5),
            sample(1, 1.5, 0),
            sample(4, 0, -3),
            sample(2, -2, 0.4),
        ]

    def test_classifies_axis_specific_points_with_strict_threshold(self):
        result = detect_anomalies(self.samples, acceleration_threshold=1.5)
        lateral_points = [
            point for point in result["points"] if point["field"] == "lateral_accel"
        ]
        vertical_points = [
            point for point in result["points"] if point["field"] == "vertical_accel"
        ]
        self.assertEqual([point["timestamp"][-2:] for point in lateral_points], ["02", "03", "05"])
        self.assertEqual([point["timestamp"][-2:] for point in vertical_points], ["04"])
        self.assertTrue(all(point["type"] == "横向加速度统计异常" for point in lateral_points))
        self.assertEqual(vertical_points[0]["type"], "垂向加速度统计异常")

    def test_consecutive_points_merge_and_normal_points_split_segments(self):
        result = detect_anomalies(self.samples, acceleration_threshold=1.5)
        lateral_events = [
            event for event in result["events"] if event["field"] == "lateral_accel"
        ]
        self.assertEqual(len(lateral_events), 2)
        merged = lateral_events[0]
        self.assertEqual(merged["start_timestamp"][-2:], "02")
        self.assertEqual(merged["end_timestamp"][-2:], "03")
        self.assertEqual(merged["duration_seconds"], 1)
        self.assertEqual(merged["sample_count"], 2)
        self.assertEqual(merged["maximum_absolute_value"], 3)
        self.assertEqual(merged["maximum_signed_value"], 3)
        self.assertEqual(merged["maximum_timestamp"][-2:], "03")

        single = lateral_events[1]
        self.assertEqual(single["start_timestamp"], single["end_timestamp"])
        self.assertEqual(single["duration_seconds"], 0)
        self.assertEqual(single["sample_count"], 1)

    def test_different_acceleration_types_are_reported_as_separate_events(self):
        result = detect_anomalies(self.samples, acceleration_threshold=1.5)
        self.assertEqual(
            {event["type"] for event in result["events"]},
            {"横向加速度统计异常", "垂向加速度统计异常"},
        )
        self.assertEqual(len(result["events"]), 3)

    def test_consecutive_anomalies_across_offsets_merge_in_absolute_time_order(self):
        samples = [
            {
                "timestamp": "2026-10-08T10:00:01+02:00",
                "lateral_accel": 2.5,
                "vertical_accel": 0,
            },
            {
                "timestamp": "2026-10-08T08:00:00+00:00",
                "lateral_accel": 2.0,
                "vertical_accel": 0,
            },
        ]

        events = detect_anomalies(samples, acceleration_threshold=1.5)["events"]

        lateral_event = next(event for event in events if event["field"] == "lateral_accel")
        self.assertEqual(lateral_event["start_timestamp"], "2026-10-08T08:00:00+00:00")
        self.assertEqual(lateral_event["end_timestamp"], "2026-10-08T10:00:01+02:00")
        self.assertEqual(lateral_event["duration_seconds"], 1)
        self.assertEqual(lateral_event["sample_count"], 2)

    def test_no_exceedance_returns_empty_point_and_event_lists(self):
        result = detect_anomalies([sample(1, 1, -1)], acceleration_threshold=1)
        self.assertEqual(result["points"], [])
        self.assertEqual(result["events"], [])

    def test_merge_gap_is_strict_and_preserves_original_hit_and_anchor(self):
        samples = [sample(0, -2, 2), sample(1, 0, 0), sample(2, 3, 0)]
        at_limit = detect_anomalies(samples, 1, rules=SegmentRules(merge_gap_seconds=2))
        self.assertEqual(len(at_limit["events"]), 3)
        merged, anchors = detect_anomalies_with_anchors(
            samples, 1, include_rows=True, rules=SegmentRules(merge_gap_seconds=2.1),
        )
        self.assertEqual(len(merged["points"]), 3)
        self.assertEqual(len(merged["events"]), 2)
        first = merged["events"][0]
        self.assertEqual((first["field"], first["first_index"], first["last_index"], first["peak_index"]),
                         ("lateral_accel", 0, 2, 2))
        self.assertEqual((first["sample_count"], first["duration_seconds"]), (2, 2.0))
        self.assertEqual(anchors[0], detect_anomalies_with_anchors(samples, 1)[1][0])

    def test_minimum_duration_and_minimum_hits_ignore_short_segments(self):
        samples = [sample(0, 2, 0), sample(1, 0, 0), sample(2, 2, 0), sample(3, 2, 0)]
        for rules in (SegmentRules(min_duration_seconds=1), SegmentRules(min_samples=2)):
            with self.subTest(rules=rules):
                result = detect_anomalies(samples, 1, rules=rules)
                self.assertEqual(len(result["points"]), 3)
                self.assertEqual(len(result["events"]), 1)
                self.assertEqual(result["events"][0]["start_timestamp"], samples[2]["timestamp"])

    def test_hysteresis_holds_until_exit_limit_and_preserves_strict_points(self):
        samples = [sample(0, 2, 0), sample(1, -0.9, 0), sample(2, -3, 0),
                   sample(3, 1, 0), sample(4, -0.75, 0), sample(5, 4, 0), sample(6, 0.8, 0)]
        result = detect_anomalies(samples, 1, rules=SegmentRules(hysteresis=0.25))
        self.assertEqual(len(result["points"]), 3)
        first, second = result["events"]
        self.assertEqual((first["start_timestamp"], first["end_timestamp"]),
                         (samples[0]["timestamp"], samples[3]["timestamp"]))
        self.assertEqual((first["sample_count"], first["maximum_signed_value"]), (2, -3))
        self.assertEqual(second["end_timestamp"], samples[6]["timestamp"])
        with self.assertRaisesRegex(ValueError, "回差"):
            detect_anomalies(samples, 1, rules=SegmentRules(hysteresis=1.1))

    def test_invalid_threshold_timestamp_or_acceleration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "阈值"):
            detect_anomalies(self.samples, float("nan"))
        with self.assertRaisesRegex(ValueError, "时间戳"):
            detect_anomalies([{"timestamp": "bad", "lateral_accel": 2, "vertical_accel": 0}], 1)
        with self.assertRaisesRegex(ValueError, "有限数值"):
            detect_anomalies([sample(1, float("inf"), 0)], 1)

        edge_timestamp = {
            "timestamp": "0001-01-01T00:00:00+14:00",
            "lateral_accel": 2,
            "vertical_accel": 0,
        }
        with self.assertRaisesRegex(ValueError, "无效的时间戳"):
            detect_anomalies([edge_timestamp], 1)


if __name__ == "__main__":
    unittest.main()
