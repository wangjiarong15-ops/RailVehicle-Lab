"""Shared presentation labels for imported batches and threshold events."""

from collections.abc import Mapping
from typing import Any


def threshold_event_label(event: Mapping[str, Any]) -> str:
    """Name a threshold event without changing its stored analysis contract."""
    axis = {"lateral_accel": "横向", "vertical_accel": "垂向"}.get(event.get("field"), "")
    return f"{axis}超阈区段"


def batch_label(batch: Mapping[str, Any]) -> str:
    """Use the same compact batch identity and row unit throughout the UI."""
    count = batch.get("sample_count")
    if count is None:
        count = batch.get("row_count")
    quantity = f"{count} 行" if count is not None else "行数未记录"
    return f"#{batch['id']} · {batch.get('file_name') or '未命名批次'} · {quantity}"
