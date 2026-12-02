"""Bounded review widget preferences for tab-local checkpoint recovery."""

import math

from rail_vehicle.anomaly import ACCELERATION_CHANNELS


REVIEW_TIMEZONES = ("本地时间（UTC+8）", "UTC")
REVIEW_SORTS = {"时间从早到晚": None, "绝对峰值从大到小": "maximum_absolute_value",
                "持续时长从长到短": "duration_seconds"}
REVIEW_CHOICES = {
    "threshold_review_timezone": REVIEW_TIMEZONES,
    "anomaly_review_minimum_unit": ("秒", "采样点数"),
    "anomaly_review_channel": ("both", *ACCELERATION_CHANNELS),
    "anomaly_review_signal_state": ("原始信号", "已滤波"),
    "anomaly_review_sort": tuple(REVIEW_SORTS),
}
_NUMBER_KEYS = ("anomaly_review_min_duration", "anomaly_review_merge_gap", "anomaly_review_hysteresis")
_INTEGER_LIMITS = {"anomaly_review_min_samples": 2**53 - 1, "anomaly_review_seconds": 60,
                   "anomaly_review_table_page": 2**53 - 1}
_BAND = "anomaly_review_band"
REVIEW_WIDGET_KEYS = {*REVIEW_CHOICES, *_NUMBER_KEYS, *_INTEGER_LIMITS, _BAND}


def review_checkpoint(values, threshold):
    """Keep only active, non-default preferences from a known set of controls."""
    clean = {}
    for key, choices in REVIEW_CHOICES.items():
        value = values.get(key, choices[0])
        if value not in choices:
            raise ValueError("Invalid review choice")
        if value != choices[0]:
            clean[key] = value
    by_samples = clean.get("anomaly_review_minimum_unit") == "采样点数"
    for key in _NUMBER_KEYS:
        if by_samples and key == "anomaly_review_min_duration":
            continue
        value = values.get(key, 0)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid review number")
        if key == "anomaly_review_hysteresis" and value > threshold:
            raise ValueError("Invalid review hysteresis")
        if value:
            clean[key] = float(value)
    for key, ceiling in _INTEGER_LIMITS.items():
        if not by_samples and key == "anomaly_review_min_samples":
            continue
        default = 5 if key == "anomaly_review_seconds" else 0
        value = values.get(key, default)
        if type(value) is not int or not 0 <= value <= ceiling:
            raise ValueError("Invalid review sample count or window")
        if value != default:
            clean[key] = value
    if clean.get("anomaly_review_signal_state") == "已滤波":
        band = values.get(_BAND, "")
        if not isinstance(band, str) or len(band) > 60 or (band and not band.isprintable()):
            raise ValueError("Invalid review frequency band")
        if band.strip():
            clean[_BAND] = band.strip()
    return clean
