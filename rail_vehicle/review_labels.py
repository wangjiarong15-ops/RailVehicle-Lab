"""Shared presentation labels for imported batches and threshold events."""

from collections.abc import Mapping
import json
from typing import Any

from rail_vehicle.timestamp_utils import format_review_timestamp


ACCELERATION_DIRECTIONS = {"lateral_accel": "横向", "vertical_accel": "垂向"}


def threshold_event_label(event: Mapping[str, Any]) -> str:
    """Name a threshold event without changing its stored analysis contract."""
    axis = ACCELERATION_DIRECTIONS.get(event.get("field"), "")
    return f"{axis}超阈区段"


def batch_label(batch: Mapping[str, Any]) -> str:
    """Use the same compact batch identity and row unit throughout the UI."""
    count = batch.get("sample_count")
    if count is None:
        count = batch.get("row_count")
    quantity = f"{count} 行" if count is not None else "行数未记录"
    return f"#{batch['id']} · {batch.get('file_name') or '未命名批次'} · {quantity}"


def declared_channel_sensors(batch: Mapping[str, Any]) -> dict[str, str]:
    try:
        sensors = json.loads(batch.get("engineering_json") or "{}")["manifest"]["sensors"]
        return {field: sensor["sensor_id"].strip() for field, sensor in sensors.items()
                if isinstance(sensor, dict) and isinstance(sensor.get("sensor_id"), str) and sensor["sensor_id"].strip()}
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}


def threshold_batch_provenance(batch: Mapping[str, Any], *, fictional: bool, local_time: bool) -> str:
    """Display the import channel and the acquisition identifiers actually declared."""
    source = "内置虚构演示" if fictional else "手动导入" if batch.get("file_name") else "未填"
    imported = batch.get("imported_at")
    import_time = format_review_timestamp(imported, local=local_time) if imported and not fictional else "未填"
    devices = dict.fromkeys(declared_channel_sensors(batch).values())
    return f"来源：{source}　导入时间：{import_time}　采集设备：{' / '.join(devices) or '未填'}"
