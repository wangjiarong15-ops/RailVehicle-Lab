"""Explainable threshold-based detection of running-data anomalies."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from operator import itemgetter
from typing import Any

from rail_vehicle.event_anchor import EventAnchor, group_fingerprint
from rail_vehicle.timestamp_utils import parse_iso_timestamp


ACCELERATION_FIELDS = (
    ("lateral_accel", "横向加速度统计异常"),
    ("vertical_accel", "垂向加速度统计异常"),
)
ACCELERATION_CHANNELS = tuple(field for field, _ in ACCELERATION_FIELDS)
EVENT_DURATION_NOTE = (
    "区段时长按首末异常样本的时间差计算；两者之间存在采样空档时，"
    "不代表空档内持续观测到异常。"
)
EVENT_MERGE_NOTE = ("每个方向独立判定 |a| 严格大于阈值。按 UTC 时刻排序后，"
                    "同方向相邻超阈值采样合为一区段，符号变化和采样空档不分段，"
                    "该方向出现未超阈值记录才分段。")


@dataclass(frozen=True)
class SegmentRules:
    """Optional segment rules. Point qualification is always strictly above threshold."""

    min_duration_seconds: float = 0.0
    min_samples: int = 0
    merge_gap_seconds: float = 0.0
    hysteresis: float = 0.0

    def __post_init__(self):
        limits = (self.min_duration_seconds, self.merge_gap_seconds, self.hysteresis)
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or value < 0 for value in limits):
            raise ValueError("时长、合并间隔和回差必须是有限的非负数。")
        if type(self.min_samples) is not int or self.min_samples < 0:
            raise ValueError("最小采样点数必须是非负整数。")


def _parse_timestamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("样本时间戳必须是 ISO 8601 日期时间字符串。")
    try:
        parsed = parse_iso_timestamp(value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError) as exc:
        raise ValueError("样本时间戳超出可支持的 UTC 时间范围或格式无效。") from exc


def detect_anomalies(
    samples: list[dict[str, Any]], acceleration_threshold: float, *,
    rules: SegmentRules = SegmentRules(), channels: tuple[str, ...] = ACCELERATION_CHANNELS,
) -> dict[str, Any]:
    """Find threshold-exceeding points and merge adjacent same-axis points.

    A point is abnormal when ``abs(acceleration) > acceleration_threshold``.
    By default, consecutive means adjacent rows in chronological sample order
    for the same channel. A normal sample splits a segment, and a one-point
    event has zero duration. Optional rules extend or merge same-channel runs
    before applying minimum duration and strict-hit count requirements.
    """
    return _detect(samples, acceleration_threshold, with_anchors=False, rules=rules, channels=channels)[0]


def detect_anomalies_with_anchors(samples, acceleration_threshold, *, include_rows=False,
                                  rules=SegmentRules(), channels=ACCELERATION_CHANNELS):
    """Return the same event results plus separate local replay anchors in event order."""
    return _detect(samples, acceleration_threshold, with_anchors=True, include_rows=include_rows,
                   rules=rules, channels=channels)


def _held_end(values, last_hit, stop, exit_threshold):
    """Keep the final active row, excluding the observation that triggers exit."""
    if exit_threshold is not None:
        for index in range(last_hit + 1, stop):
            if abs(values[index]) <= exit_threshold:
                return index - 1
        return stop - 1
    return last_hit


def _segment_runs(indices, values, instants, threshold, rules):
    hits = iter(indices)
    first = next(hits, None)
    if first is None:
        return
    exit_threshold = threshold - rules.hysteresis if rules.hysteresis else None
    run = [first]
    for index in hits:
        end = _held_end(values, run[-1], index, exit_threshold)
        if index != end + 1 and not (rules.merge_gap_seconds and
                (instants[index] - instants[end]).total_seconds() < rules.merge_gap_seconds):
            yield run, end
            run = []
        run.append(index)
    yield run, _held_end(values, run[-1], len(values), exit_threshold)


def _detect(samples, acceleration_threshold, *, with_anchors, rules, channels, include_rows=False):
    try:
        threshold = float(acceleration_threshold)
    except (TypeError, ValueError) as exc:
        raise ValueError("异常阈值必须是有限的非负数。") from exc
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("异常阈值必须是有限的非负数。")
    if rules.hysteresis > threshold:
        raise ValueError("回差不可大于进入阈值。")
    if not channels or any(field not in ACCELERATION_CHANNELS for field in channels):
        raise ValueError("请选择已有的加速度通道。")
    if not samples:
        return {"threshold": threshold, "points": [], "events": []}, []

    try:
        timed = sorted(((_parse_timestamp(row["timestamp"]), row) for row in samples), key=itemgetter(0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("运行数据中存在无效的时间戳。") from exc
    instants, ordered = zip(*timed)

    point_records: list[dict[str, Any]] = []
    indexed_events = []
    for field, anomaly_type in ACCELERATION_FIELDS:
        if field not in channels:
            continue
        values: list[float] = []
        for index, sample in enumerate(ordered, start=1):
            try:
                value = float(sample[field])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"第 {index} 个样本的 {field} 不是有效数字。"
                ) from exc
            if not math.isfinite(value):
                raise ValueError(f"第 {index} 个样本的 {field} 不是有限数值。")
            values.append(value)

        indices = [
            index for index, value in enumerate(values) if abs(value) > threshold
        ]
        for index in indices:
            point_records.append(
                {
                    "timestamp": ordered[index]["timestamp"],
                    "field": field,
                    "type": anomaly_type,
                    "value": values[index],
                    "absolute_value": abs(values[index]),
                    **({"sample_index": index} if include_rows else {}),
                }
            )

        for run, last_index in _segment_runs(indices, values, instants, threshold, rules):
            instant = instants[run[0]]
            duration = (instants[last_index] - instant).total_seconds()
            if duration < rules.min_duration_seconds or len(run) < rules.min_samples:
                continue
            peak_index = max(run, key=lambda index: abs(values[index]))
            start_time = ordered[run[0]]["timestamp"]
            end_time = ordered[last_index]["timestamp"]
            event = {
                "type": anomaly_type,
                "field": field,
                "start_timestamp": start_time,
                "end_timestamp": end_time,
                "duration_seconds": duration,
                "sample_count": len(run),
                "maximum_absolute_value": abs(values[peak_index]),
                "maximum_signed_value": values[peak_index],
                "maximum_timestamp": ordered[peak_index]["timestamp"],
                **({"first_index": run[0], "last_index": last_index, "peak_index": peak_index}
                   if include_rows else {}),
            }
            indexed_events.append((instant, run[0], event))

    indexed_events.sort(key=lambda item: (item[0], item[2]["field"]))
    point_records.sort(
        key=lambda point: (_parse_timestamp(point["timestamp"]), point["field"])
    )
    result = {"threshold": threshold, "points": point_records, "events": [event for _, _, event in indexed_events]}
    if not with_anchors:
        return result, []

    groups = {}
    anchors = []
    for instant, index, _ in indexed_events:
        if instant not in groups:
            first, last = index, index + 1
            while first and instants[first - 1] == instant:
                first -= 1
            while last < len(ordered) and instants[last] == instant:
                last += 1
            groups[instant] = (first, last - first, group_fingerprint(ordered[i] for i in range(first, last)))
        first, size, fingerprint = groups[instant]
        anchors.append(EventAnchor(index - first, size, fingerprint))
    return result, anchors
