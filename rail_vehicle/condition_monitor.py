"""Windowed condition screening for independently recorded acceleration runs."""

from dataclasses import replace
from hashlib import sha256
import json
from time import perf_counter

import numpy as np

from rail_vehicle.ml_anomaly import MODEL_SEED, TREE_COUNT, estimator_class
from rail_vehicle.vibration import MAX_INTERVAL_DEVIATION


METHOD = "rail.condition.rms.v1"
MIN_REFERENCE_WINDOWS = 20
MAX_WINDOWS = 2000
ROBUST_LIMIT = 3.5
CONTAMINATION = 0.05
HYPOTHESES = {
    "summary": "相对于所选参考行程的窗口振动特征偏离，需要复核。",
    "alternatives": "线路激励、速度或载荷变化，以及安装或信号质量问题均可能引起类似变化。",
    "limits": "缺少故障标签、同工况对照、精确安装坐标及线路激励记录，无法归因到车辆部件。",
    "review": "先核对测点方向、安装状态、速度和线路位置，再比较重复运行和独立传感器记录。",
}


def _identity(dataset):
    meta = dataset["manifest"]
    return {key: meta.get(key) for key in ("speed_kmh", "route", "time_unit", "title", "source", "license", "source_kind", "source_dataset",
                                            "original_sha256", "condition", "time_base")} | {"sha256": dataset["sha256"]}


def _windows(dataset, channels, seconds):
    time = dataset["time_s"]
    samples = np.column_stack([dataset["channels"][name] for name in channels])
    delta = np.diff(time)
    positive = delta[delta > 0]
    if not positive.size:
        raise ValueError("时间列缺少有效的递增采样间隔。")
    interval = float(np.median(positive))
    hz = 1 / interval
    size = round(seconds * hz)
    nominal = dataset["manifest"].get("nominal_hz")
    if not 8 <= size <= len(time):
        raise ValueError("所选窗口至少需要 8 条记录，且必须能覆盖一个完整窗口。")
    if len(time) // size > MAX_WINDOWS:
        raise ValueError("每批至多分析 2,000 个窗口，请提高窗口长度或截取保留行号的记录。")
    if nominal is not None and abs(hz / nominal - 1) > MAX_INTERVAL_DEVIATION:
        raise ValueError("估算采样率与清单标称值偏差超过 1%。")
    outside = (delta <= 0) | (np.abs(delta / interval - 1) > MAX_INTERVAL_DEVIATION)
    windows, rows = [], dataset["source_lines"]
    for start in range(0, len(time) - size + 1, size):
        stop = start + size
        segment = samples[start:stop]
        missing = int(np.count_nonzero(~np.isfinite(segment)))
        # Include the gap into a window as well as any discontinuity within it.
        irregular = int(np.count_nonzero(outside[max(0, start - 1):stop - 1]))
        record = {"start": start, "stop": stop, "rows": [int(rows[start]), int(rows[stop - 1])],
                  "time_s": [float(time[start]), float(time[stop - 1])], "missing": missing,
                  "irregular": irregular}
        if not (missing or irregular):
            centered = segment - segment.mean(axis=0)
            record["rms"] = np.sqrt(np.mean(centered**2, axis=0)).tolist()
        windows.append(record)
    quality = {"hz": hz, "window_samples": size, "tail_rows": len(time) % size,
               "valid": sum("rms" in row for row in windows), "excluded": sum("rms" not in row for row in windows),
               "duplicate_times": len(time) - np.unique(time).size, "reversals": int(np.count_nonzero(delta < 0)),
               "missing_by_channel": dict(zip(channels, np.count_nonzero(~np.isfinite(samples), axis=0).tolist(),
                                              strict=True))}
    return windows, quality


def analyze_condition(reference, target, channels, seconds=1.0):
    """Fit only on a separate reference run; return exact target row intervals and scores."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0.5 <= seconds <= 8:
        raise ValueError("窗口须在 0.5–8 秒内。")
    if not channels or len(set(channels)) != len(channels):
        raise ValueError("请选择不重复的加速度通道。")
    ref, tgt = _identity(reference), _identity(target)
    same_origin = (ref["original_sha256"] and ref["original_sha256"] == tgt["original_sha256"]
                   and ref["source_dataset"] and ref["source_dataset"] == tgt["source_dataset"])
    if ref["sha256"] == tgt["sha256"] or same_origin:
        raise ValueError("参考与待监测必须分别来自独立行程或批次。")
    if ref["source_kind"] != tgt["source_kind"]:
        raise ValueError("参考与待监测来源类型必须一致，请分开验证仿真和测量数据。")
    if any(name not in reference["channels"] or name not in target["channels"] for name in channels):
        raise ValueError("通道须在两个批次都有记录。")
    for name in channels:
        left, right = (item["manifest"]["channels"][name] for item in (reference, target))
        if any(left[key].strip().casefold() != right[key].strip().casefold() for key in ("axis", "position")):
            raise ValueError("参考和目标的已登记方向或测点不一致。")
    if np.array_equal(reference["time_s"], target["time_s"]) and all(
        np.array_equal(reference["channels"][name], target["channels"][name], equal_nan=True) for name in channels
    ):
        raise ValueError("参考与目标包含相同的时间和测量记录。")
    start_time = perf_counter()
    ref_windows, ref_quality = _windows(reference, channels, seconds)
    windows, quality = _windows(target, channels, seconds)
    if abs(quality["hz"] / ref_quality["hz"] - 1) > MAX_INTERVAL_DEVIATION:
        raise ValueError("两批次估算采样率偏差超过 1%。")
    training = np.asarray([row["rms"] for row in ref_windows if "rms" in row])
    valid_windows = [row for row in windows if "rms" in row]
    if len(training) < MIN_REFERENCE_WINDOWS or not valid_windows:
        raise ValueError("至少需要 20 个有效参考窗口和 1 个有效待监测窗口。请检查采样质量或缩短窗口。")
    values = np.asarray([row["rms"] for row in valid_windows])
    median = np.median(training, axis=0)
    scale = 1.4826 * np.median(np.abs(training - median), axis=0)
    usable = scale > 1e-12
    if not np.any(usable):
        raise ValueError("参考批次振动特征没有可用的离散程度。")
    z = np.full_like(values, np.nan)
    z[:, usable] = (values[:, usable] - median[usable]) / scale[usable]
    robust_score = np.nanmax(z, axis=1)
    forest = estimator_class()(n_estimators=TREE_COUNT, max_samples=min(256, len(training)),
                               contamination=CONTAMINATION, random_state=MODEL_SEED, n_jobs=1)
    forest.fit(training)
    fit_seconds = perf_counter() - start_time
    predict_start = perf_counter()
    forest_score = -forest.score_samples(values)
    forest_limit = -float(forest.offset_)
    summary = {"both": 0, "robust_only": 0, "forest_only": 0, "neither": 0}
    settings = {"method": METHOD, "reference": ref, "target": tgt, "channels": list(channels),
                "channel_metadata": {name: target["manifest"]["channels"][name] for name in channels},
                "requested_window_s": seconds, "robust_limit": ROBUST_LIMIT, "forest_contamination": CONTAMINATION,
                "forest_seed": MODEL_SEED, "forest_trees": TREE_COUNT}
    comparison = []
    for key, label in (("speed_kmh", "速度"), ("route", "线路"), ("condition", "工况")):
        if any(record[key] in (None, "", "未知", "未填") for record in (ref, tgt)):
            comparison.append(label + "未核实")
        elif ref[key] != tgt[key]:
            comparison.append(label + "不一致")
    if any(settings["channel_metadata"][name][field].strip() in ("未知", "未填") for name in channels
           for field in ("position", "axis")):
        comparison.append("安装或方向未核实")
    settings["reference_channels"] = {name: reference["manifest"]["channels"][name] for name in channels}
    identity = sha256(json.dumps(settings, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    for row, scores, robust, ml in zip(valid_windows, z, robust_score, forest_score, strict=True):
        flags = (bool(robust > ROBUST_LIMIT), bool(ml > forest_limit))
        group = {(True, True): "both", (True, False): "robust_only", (False, True): "forest_only",
                 (False, False): "neither"}[flags]
        summary[group] += 1
        row.update(group=group, robust_score=float(robust), forest_score=float(ml),
                   robust_channels=[name for name, score in zip(channels, scores, strict=True) if score > ROBUST_LIMIT],
                   evidence_id=f"condition.{identity}.{row['rows'][0]}")
    correlations = {}
    for i, first in enumerate(channels):
        for j in range(i + 1, len(channels)):
            a, b = values[:, i], values[:, j]
            if len(a) > 2 and np.std(a) > 1e-12 and np.std(b) > 1e-12:
                correlations[f"{first} / {channels[j]}"] = float(np.corrcoef(a, b)[0, 1])
    return dict(settings=settings, comparability=comparison, quality=quality, reference_quality=ref_quality, windows=windows, summary=summary,
                median_rms=median.tolist(), mad_scale=scale.tolist(), forest_limit=forest_limit,
                correlations=correlations, prepare_fit_s=fit_seconds,
                score_s=perf_counter() - predict_start, hypotheses=HYPOTHESES)


def evaluate_labels(result, label_file):
    """Score explicitly reviewed target windows without treating unlabelled data as normal."""
    if not isinstance(label_file, dict) or label_file.get("target_sha256") != result["settings"]["target"]["sha256"]:
        raise ValueError("复核标签必须使用当前待监测 CSV 的 SHA-256。")
    source, labels = label_file.get("source"), label_file.get("windows")
    if not isinstance(source, str) or not 1 <= len(source.strip()) <= 300 or not isinstance(labels, list) or not labels:
        raise ValueError("请提供独立复核来源和至少一条目标窗口标签。")
    exact = {tuple(window["rows"]): window["group"] for window in result["windows"] if "group" in window}
    pairs = {}
    for item in labels:
        if (not isinstance(item, dict) or not isinstance(item.get("rows"), list) or len(item["rows"]) != 2
                or any(type(value) is not int for value in item["rows"]) or type(item.get("anomalous")) is not bool):
            raise ValueError("每条标签需要两项原始行号及布尔值 anomalous。")
        rows = tuple(item["rows"])
        if rows not in exact or rows in pairs:
            raise ValueError("标签行号须精确对应不重复的有效目标窗口。")
        pairs[rows] = item["anomalous"]
    comparisons = {}
    for method in ("robust", "forest"):
        tp = fp = tn = fn = 0
        for rows, actual in pairs.items():
            predicted = exact[rows] in ("both", f"{method}_only")
            tp += int(predicted and actual)
            fp += int(predicted and not actual)
            tn += int(not predicted and not actual)
            fn += int(not predicted and actual)
        comparisons[method] = dict(tp=tp, fp=fp, tn=tn, fn=fn, accuracy=(tp + tn) / len(pairs),
                                   precision=tp / (tp + fp) if tp + fp else None,
                                   recall=tp / (tp + fn) if tp + fn else None,
                                   f1=2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None)
    return {"source": source, "n": len(pairs), "methods": comparisons}


def simulation_cases(speed=20.0):
    """One-factor teaching experiments; parameters and source stay traceable."""
    from rail_vehicle.nonlinear_vehicle import WheelRailCase, case_config, run_vehicle

    if not 6.25 <= speed <= 55.0:
        raise ValueError("本组对照要求基准速度在 6.25–55 m/s 内。")
    base = WheelRailCase(speed_m_s=speed)
    variants = {
        "nominal": base,
        "secondary_stiffness_70pct": replace(base, secondary_lateral_k_scale=0.7),
        "secondary_damping_70pct": replace(base, secondary_lateral_c_scale=0.7),
        "track_lateral_150pct": replace(base, route=replace(base.route, align_m=base.route.align_m * 1.5)),
        "contact_friction_70pct": replace(base, contact=replace(base.contact, friction=base.contact.friction * 0.7)),
        "different_speed": replace(base, speed_m_s=0.8 * speed),
    }
    results = {}
    for name, case in variants.items():
        try:
            solved = run_vehicle(case)
        except ValueError as error:
            results[name] = {"status": "rejected", "reason": str(error), "case": case_config(case)}
            continue
        response = np.asarray(solved["ddq"])[:, solved["dofs"].index("body_y")]
        results[name] = {"status": "computed", "evidence_id": solved["evidence_id"], "case": solved["case"],
                         "rms_m_s2": float(np.std(response)), "time_s": list(solved["time_s"]),
                         "lateral_m_s2": response.tolist(), "solution": solved}
    return results
