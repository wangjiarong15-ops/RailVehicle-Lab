"""Session-only catalogue of accelerometer runs. Data arrays are shared, never serialized to widget keys."""
import csv
from hashlib import sha256
from io import StringIO
import json
import re

from rail_vehicle.measurement_lab import MAX_BYTES, _parse_measurement
from rail_vehicle.vibration import signal_libraries


def suggest_columns(blob):
    if not blob or len(blob) > MAX_BYTES:
        raise ValueError("请选择不超过 16 MiB 的 CSV。")
    try:
        fields = next(csv.reader(StringIO(blob.decode("utf-8-sig")), strict=True))
    except (csv.Error, UnicodeError, StopIteration):
        raise ValueError("需要有效的 UTF-8 CSV。") from None
    if not 2 <= len(fields) <= 256 or len(set(fields)) != len(fields) or any(not f.strip() for f in fields):
        raise ValueError("需要 2–256 列且列名非空、不重复。")
    clock = next((f for f in fields if re.fullmatch(
        r"(t|time|timestamp|elapsed|时间|时间戳)([ _(\[]*(s|ms|秒|毫秒)[)\]]?)?", f.strip(), re.I)), fields[0])
    axes = [f for f in fields if f != clock and re.search(
        r"^(a[ _]?[xyz]\b|acc|linear acc|accelerometer|(?:lateral|vertical)_accel)|加速度", f.strip(), re.I)]
    return fields, clock, axes[:16]


def register_csv(blob, title, time_column, time_unit, channels, *, kind="unknown",
                 condition="", speed="", route="", rate=None):
    manifest = dict(title=title, source="本地 CSV", license="未核验 · 仅本地分析", source_kind=kind,
                    time_base=f"文件时钟（{time_unit}）· 相对首行", time_unit=time_unit,
                    time_column=time_column, channels=channels, condition=condition.strip() or "未填",
                    nominal_hz=rate, sha256=sha256(blob).hexdigest())
    if speed != "":
        try:
            value = float(speed)
        except (ValueError, TypeError):
            raise ValueError("速度应填非负数，单位 km/h。") from None
        if not 0 <= value < float("inf"):
            raise ValueError("速度应为有限非负数。")
        manifest["speed_kmh"] = value
    if route.strip():
        manifest["route"] = route.strip()
    return _parse_measurement(blob, manifest, local=True)


def demo_pair():
    """Two synthetic 32 s runs, same clock specification but different phases and noise."""
    np, _ = signal_libraries()
    for index in range(2):
        t = np.arange(3200) / 100
        y = .09*np.sin(2*np.pi*4*t + index) + np.random.default_rng(31+index).normal(0, .012, len(t))
        if index:
            y[(t >= 18) & (t < 20)] *= 3
        blob = ("time_s,ay\n" + "".join(f"{x:.2f},{v:.9f}\n" for x, v in zip(t, y))).encode()
        yield register_csv(blob, ("合成 · 参考记录", "合成 · 局部振动增强")[index], "time_s", "s",
                           {"ay": dict(unit="m/s²", position="虚拟测点 A", axis="横向")},
                           kind="synthetic", condition="4 Hz 正弦叠加噪声", rate=100)


def identity(record):
    declaration = json.dumps(record["manifest"], ensure_ascii=False, sort_keys=True, allow_nan=False)
    return sha256((record["sha256"] + declaration).encode()).hexdigest()


def set_pair(state, pair):
    pair = tuple(pair)
    if len(pair) != 2 or pair[0]["sha256"] == pair[1]["sha256"]:
        raise ValueError("请选择不同的参考记录和待监测记录。")
    if tuple(map(identity, state.get("condition_pair", ()))) != tuple(map(identity, pair)):
        for key in ("condition_result", "condition_review", "cp_condition_review", "cp_condition_inspection"):
            state.pop(key, None)
    state["condition_pair"] = pair


def activate(state, record):
    if "measurement_record" not in state or identity(state["measurement_record"]) != identity(record):
        for key in ("measurement_result", "measurement_model", "cp_measurement_evidence"):
            state.pop(key, None)
    state["measurement_record"] = record


def remember(state, *records):
    catalogue = dict(state.get("session_recordings", {}))
    for record in records:
        catalogue[identity(record)] = record
    if len(catalogue) > 6:
        raise ValueError("本会话已有多份记录，上限为 6 份。请另开标签页进行新的实验。")
    if len(records) == 2:
        set_pair(state, records)
    state["session_recordings"] = catalogue
    activate(state, records[-1])
    if len(records) == 2:
        state.update(monitor_reference=identity(records[0]), monitor_target=identity(records[1]))
