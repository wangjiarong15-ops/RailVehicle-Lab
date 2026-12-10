"""Apply the historical condition engine to complete common-clock acquisition windows."""

from dataclasses import asdict, replace
from functools import lru_cache

import numpy as np

from rail_vehicle.condition_monitor import analyze_condition
from rail_vehicle.measurement_stream import STEP_US, Acquisition


WINDOW_S = 0.5
SAMPLE_HZ = 1_000_000 / STEP_US
WINDOW_TICKS = round(WINDOW_S * SAMPLE_HZ)
SOURCE_KIND = {"simulated": "synthetic", "declared_field": "measurement", "declared_test": "test", "unknown": "unknown"}
CHANNEL = "acceleration"


def acceleration_device(record):
    return next((device for device in record.devices.values() if device.channel == CHANNEL), None)


def completed_windows(record):
    last_tick = max((tick for tick, sample in record.samples.items() if CHANNEL in sample), default=-1)
    return (last_tick + 1) // WINDOW_TICKS


@lru_cache(maxsize=1)
def simulated_reference():
    """Separate seeded nominal run. Kept in memory as a private immutable-by-convention reference."""
    from rail_vehicle.state_monitoring import simulated_stream

    origin_shift = 120 * 1_000_000
    original, packets, _ = simulated_stream("nominal", count=1000, seed=917)
    reference = Acquisition(tuple(original.devices.values()), original.origin + origin_shift, "simulated")
    for _, packet in packets:
        reference.push(replace(packet, timestamp_us=packet.timestamp_us + origin_shift))
    return reference


def condition_input(record, windows):
    """Capture a stable, traceable SI acceleration series on the registered tick grid."""
    device = acceleration_device(record)
    if device is None or device.timing != "common_trigger" or device.calibration == "unknown":
        raise ValueError("状态筛查需要已登记共同触发和标定状态的垂向加速度通道。")
    if windows < 1 or windows > completed_windows(record):
        raise ValueError("当前采集尚无完整的垂向加速度窗口。")
    size = windows * WINDOW_TICKS
    offsets = [record.sample_packet_offsets.get(tick, {}).get(CHANNEL) for tick in range(size)]
    # Keep the received order, including packets that the admission layer rejected.
    # The checkpoint is the full current prefix and may also include an unscored tail.
    manifest = {"title": "设备采集快照", "source_kind": SOURCE_KIND[record.source], "nominal_hz": SAMPLE_HZ,
                "condition": record.source, "time_base": "已登记的 50 Hz 共同触发相对时间",
                "time_column": "time_s",
                "channels": {CHANNEL: {"axis": "vertical", "position": "登记设备 " + device.device, "unit": "m/s^2"}},
                "acquisition": {"schema": "rail.acquisition.v1", "origin_us": record.origin, "device": asdict(device),
                                "packet_count": len(record.packets)}}
    data = {"manifest": manifest, "sha256": record.evidence_id.removeprefix("stream."),
            "time_s": np.arange(size) * STEP_US / 1e6, "source_lines": np.arange(size),
            "channels": {CHANNEL: np.asarray([record.samples.get(tick, {}).get(CHANNEL, np.nan) for tick in range(size)])}}
    return data, offsets


def assess_capture(reference, target):
    """Screen the stable target prefix and retain its exact original packet locations."""
    if reference.source != target.source or reference.origin == target.origin:
        raise ValueError("参考须来自同一来源类型的独立触发记录。")
    if acceleration_device(reference) != acceleration_device(target):
        raise ValueError("参考与目标的设备、共同触发定义或标定参数不一致。")
    ref_input, _ = condition_input(reference, completed_windows(reference))
    data, offsets = condition_input(target, completed_windows(target))
    result = analyze_condition(ref_input, data, [CHANNEL], WINDOW_S)
    result["source"] = target.source
    result["coordinate"] = "zero_based_common_trigger_tick"
    result["reference_recording"] = "stream." + ref_input["sha256"]
    result["target_recording"] = "stream." + data["sha256"]
    result["reference_declaration"] = reference.declaration()
    result["target_declaration"] = target.declaration()
    result["target_packet_count"] = len(target.packets)
    result["target_admission_counters"] = dict(target.counters)
    for row in result["windows"]:
        row["packet_offsets"] = [offset for offset in offsets[row["start"]:row["stop"]] if offset is not None]
    return result
