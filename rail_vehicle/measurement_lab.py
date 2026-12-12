"""Traceable analysis of recorded acceleration without assumptions about vehicle speed or pose."""

import csv
from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
import re
from urllib.parse import urlsplit

from rail_vehicle.vibration import MAX_INTERVAL_DEVIATION, MAX_SAMPLES, MIN_SPECTRAL_SAMPLES, signal_libraries


MAX_BYTES = 16 * 1024 * 1024
UNITS = {"m/s^2": 1.0, "m/s²": 1.0, "g": 9.80665}
SOURCE_LABELS = {
    "measurement": "实测（清单登记）",
    "test": "测试数据",
    "synthetic": "合成数据",
    "unknown": "来源未确认",
}


def load_measurement(blob, manifest):
    """Keep row order and missing readings. Time is elapsed seconds on one recorded clock."""
    np, _ = signal_libraries()
    if not blob or len(blob) > MAX_BYTES:
        raise ValueError("CSV 大小须介于 1 字节和 16 MiB。")
    if not isinstance(manifest, dict):
        raise ValueError("来源清单应为 JSON 对象。")
    fields = ("title", "source", "license", "condition", "time_column", "time_base")
    if any(not isinstance(manifest.get(key), str) or not 1 <= len(manifest[key].strip()) <= 300 for key in fields):
        raise ValueError("请填写标题、来源、许可、工况、时间列和时间基准。")
    source_kind = manifest.get("source_kind", "unknown")
    if not isinstance(source_kind, str) or source_kind not in SOURCE_LABELS:
        raise ValueError("来源类型须为 measurement、test、synthetic 或 unknown。")
    source = urlsplit(manifest["source"])
    if source.scheme != "https" or not source.hostname or source.username or source.password:
        raise ValueError("公开来源须为 HTTPS 链接。")
    rate = manifest.get("nominal_hz")
    if rate is not None and (type(rate) not in (int, float) or not 0 < rate <= 1_000_000):
        raise ValueError("声明采样率须为正数，未发布时可留空。")
    channels = manifest.get("channels")
    if not isinstance(channels, dict) or not 1 <= len(channels) <= 16:
        raise ValueError("请登记 1 至 16 个加速度通道。")
    for name, metadata in channels.items():
        if (not isinstance(name, str) or not name.strip() or len(name) > 80 or name == manifest["time_column"]
                or not isinstance(metadata, dict) or not isinstance(metadata.get("unit"), str)
                or metadata["unit"] not in UNITS or any(not isinstance(metadata.get(key), str)
                or not 0 < len(metadata[key].strip()) <= 100 for key in ("position", "axis"))):
            raise ValueError("通道须登记列名、加速度单位、安装位置和测量方向。未知位置可明示。")
    claimed = manifest.get("sha256")
    digest = sha256(blob).hexdigest()
    if claimed is not None and (not isinstance(claimed, str) or not re.fullmatch(r"[a-f0-9]{64}", claimed)
                                or claimed != digest):
        raise ValueError("CSV 的 SHA-256 与来源清单不一致。")
    original_hash = manifest.get("original_sha256")
    if original_hash is not None and (not isinstance(original_hash, str)
                                      or not re.fullmatch(r"[a-f0-9]{64}", original_hash)):
        raise ValueError("原始发布文件 SHA-256 格式无效。")
    try:
        reader = csv.reader(StringIO(blob.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader)
        columns = [manifest["time_column"], *channels]
        if len(set(header)) != len(header) or not set(columns) <= set(header):
            raise ValueError("CSV 缺少登记列，或表头重复。")
        indices = [header.index(column) for column in columns]
        records, source_lines = [], []
        for row in reader:
            if not row:
                continue
            if len(records) >= MAX_SAMPLES or len(row) != len(header):
                raise ValueError(f"CSV 列数不一致或超过 {MAX_SAMPLES:,} 行，请先截取有来源记录的窗口。")
            values = [row[index].strip() for index in indices]
            try:
                record = [float(values[0]), *(float(raw) if raw else math.nan for raw in values[1:])]
            except ValueError:
                raise ValueError(f"CSV 第 {reader.line_num} 行存在非数字。") from None
            if not abs(record[0]) <= 1e12 or any(raw and (not math.isfinite(val) or abs(val) > 1e6)
                                                for raw, val in zip(values[1:], record[1:])):
                raise ValueError(f"CSV 第 {reader.line_num} 行的时间或加速度数值无效。")
            records.append(record)
            source_lines.append(reader.line_num)
    except (UnicodeError, csv.Error, StopIteration):
        raise ValueError("需要有效的 UTF-8 CSV。") from None
    if len(records) < 2:
        raise ValueError("至少需要两条记录。")
    values = np.asarray(records)
    return {"manifest": manifest, "sha256": digest, "source_lines": np.asarray(source_lines),
            "time_s": values[:, 0] - values[0, 0],
            "channels": {name: values[:, index] * UNITS[metadata["unit"]]
                         for index, (name, metadata) in enumerate(channels.items(), 1)}}


def plot_indices(values, budget):
    """Retain endpoints and both extrema per bin. Never bridge missing samples."""
    np, _ = signal_libraries()
    y = np.asarray(values, dtype=float)
    if len(y) <= budget:
        return np.arange(len(y))
    valid = np.isfinite(y)
    # Keep both sides of every break even if this exceeds the display budget.
    edges = np.flatnonzero(valid[1:] != valid[:-1])
    width = math.ceil(len(y) / max(1, (budget - 2) // 2))
    size = math.ceil(len(y) / width)
    offsets = np.arange(size) * width

    def extrema(fill, reduce):
        blocks = np.pad(np.where(valid, y, fill), (0, size * width - len(y)),
                        constant_values=fill).reshape(size, width)
        return offsets + reduce(blocks, axis=1)

    return np.unique(np.r_[0, len(y) - 1, edges, edges + 1,
                           extrema(np.inf, np.argmin), extrema(-np.inf, np.argmax)])


def analyze_measurement(dataset, channel, start, stop, *, band=None):
    """Compute one channel on a contiguous source-row window; stop is exclusive."""
    np, welch = signal_libraries()
    from scipy.signal import butter, sosfiltfilt, stft

    time = dataset["time_s"][start:stop]
    original = dataset["channels"][channel][start:stop]
    if not 0 <= start < stop <= len(dataset["time_s"]) or len(time) < 2:
        raise ValueError("分析窗口至少包含两条连续记录。")
    intervals = np.diff(time)
    positive = intervals[intervals > 0]
    interval = float(np.median(positive)) if len(positive) else None
    hz = 1 / interval if interval else None
    spread = float(np.max(np.abs(intervals / interval - 1))) if interval else None
    missing = int(np.count_nonzero(~np.isfinite(original)))
    duplicates = len(time) - len(np.unique(time))
    reversals = int(np.count_nonzero(intervals < 0))
    nominal = dataset["manifest"].get("nominal_hz")
    eligible = (not missing and not duplicates and not reversals and hz is not None
                and (nominal is None or abs(hz / nominal - 1) <= MAX_INTERVAL_DEVIATION)
                and spread <= MAX_INTERVAL_DEVIATION and len(time) >= MIN_SPECTRAL_SAMPLES)
    values = original
    if band is not None:
        if not eligible or not 0 < band[0] < band[1] < hz / 2:
            raise ValueError("滤波要求合格的等间隔窗口，且频带严格处于 0 与奈奎斯特频率之间。")
        sos = butter(4, band, fs=hz, btype="bandpass", output="sos")
        values = sosfiltfilt(sos, original)
    valid_indices = np.flatnonzero(np.isfinite(values))
    finite = values[valid_indices]
    peak_index = int(valid_indices[np.argmax(np.abs(finite))]) if len(finite) else None
    centered = finite - np.mean(finite) if len(finite) else finite
    variance = float(np.mean(centered**2)) if len(finite) else 0
    median = float(np.median(finite)) if len(finite) else 0
    mad = float(np.median(np.abs(finite - median))) if len(finite) else 0
    settings = {"file": dataset["sha256"], "manifest": dataset["manifest"], "channel": channel,
                "rows": [int(dataset["source_lines"][start]), int(dataset["source_lines"][stop - 1])],
                "band_hz": band, "method": "measurement-v1"}
    evidence = sha256(json.dumps(settings, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    result = dict(settings=settings, evidence_id=f"measurement.{evidence}", time=time, values=values,
                  original=original, missing=missing, duplicates=duplicates, reversals=reversals, hz=hz,
                  interval_deviation=spread, eligible=eligible,
                  rms=float(np.sqrt(np.mean(finite**2))) if len(finite) else None,
                  dynamic_rms=math.sqrt(variance) if len(finite) else None,
                  peak=float(values[peak_index]) if peak_index is not None else None,
                  peak_line=int(dataset["source_lines"][start + peak_index]) if peak_index is not None else None,
                  peak_time_s=float(time[peak_index]) if peak_index is not None else None,
                  kurtosis=float(np.mean(centered**4) / variance**2) if variance else None,
                  outliers=int(np.count_nonzero(np.abs(finite - median) > 6 * 1.4826 * mad)) if mad else None)
    if eligible:
        window = min(2048, len(time))
        taper = np.hanning(len(time) + 1)[:-1]
        fft = 2 * np.abs(np.fft.rfft((values - np.mean(values)) * taper)) / taper.sum()
        fft[0] /= 2
        if len(time) % 2 == 0:
            fft[-1] /= 2
        f, psd = welch(values, fs=hz, window="hann", nperseg=window, noverlap=window // 2)
        sf, st, z = stft(values, fs=hz, window="hann", nperseg=min(512, window),
                         boundary=None, padded=False, detrend="constant")
        peak_hz = float(f[1 + np.argmax(psd[1:])]) if np.max(psd[1:]) > 0 else None
        result.update(ff=np.fft.rfftfreq(len(time), d=1 / hz), fft=fft, f=f, psd=psd,
                      dominant_hz=peak_hz, sf=sf, st=st + time[0], magnitude=np.abs(z))
    return result


def measurement_evidence(result):
    """Return deterministic summaries suitable for local review without raw samples."""
    fields = result["settings"]
    manifest = fields["manifest"]
    return {
        "evidence_id": result["evidence_id"],
        "title": manifest["title"],
        "source": manifest["source"],
        "source_kind": SOURCE_LABELS[manifest.get("source_kind", "unknown")],
        "sha256": fields["file"],
        "channel": fields["channel"],
        "rows": fields["rows"],
        "band_hz": fields["band_hz"],
        "sample_rate_hz": result["hz"],
        "rms_m_s2": result["rms"],
        "dynamic_rms_m_s2": result["dynamic_rms"],
        "peak_m_s2": result["peak"],
        "peak_line": result["peak_line"],
        "peak_time_s": result["peak_time_s"],
        "kurtosis": result["kurtosis"],
        "welch_peak_hz": result.get("dominant_hz"),
        "frequency_eligible": result["eligible"],
    }


def teaching_comparison(speed, scale, axis):
    """Use the actual 31-DOF solver for an uncalibrated sensitivity exercise."""
    from dataclasses import replace
    from rail_vehicle.nonlinear_vehicle import WheelRailCase, run_vehicle

    np, _ = signal_libraries()
    if axis not in ("body_y", "body_z"):
        raise ValueError("请选择车体横向或垂向加速度。")
    base = WheelRailCase(speed_m_s=speed)
    changed = (replace(base, secondary_lateral_k_scale=scale) if axis == "body_y" else
               replace(base, secondary_left=replace(base.secondary_left, stiffness_n_m=base.secondary_left.stiffness_n_m * scale),
                       secondary_right=replace(base.secondary_right, stiffness_n_m=base.secondary_right.stiffness_n_m * scale)))
    curves = []
    for case in (base, changed):
        result = run_vehicle(case)
        values = np.asarray(result["ddq"])[:, result["dofs"].index(axis)]
        curves.append({"time": result["time_s"], "values": values, "rms": float(np.sqrt(np.mean(values**2))),
                       "evidence_id": result["evidence_id"], "settings": result["case"]})
    return curves


def measurement_pdf(result, *, report_title="RailVehicle-Lab 实测振动实验报告", extra_notes=()):
    """Build a local PDF with a plot from the calculated data and exact input identity."""
    from xml.sax.saxutils import escape
    from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, String
    from reportlab.lib.colors import HexColor
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from rail_vehicle.analysis_report import _font_names

    np, _ = signal_libraries()
    regular, bold = _font_names()
    paragraph = ParagraphStyle("record", fontName=regular, fontSize=10, leading=16, wordWrap="CJK")
    heading = ParagraphStyle("title", parent=paragraph, fontName=bold, fontSize=15, leading=22)
    fields = result["settings"]
    meta = fields["manifest"]
    def number(value):
        return "—" if value is None else f"{value:.6g}"

    labels = [
        meta["title"], f"来源 {meta['source']}", f"许可 {meta['license']}", f"工况 {meta['condition']}",
        f"来源类型 {SOURCE_LABELS[meta.get('source_kind', 'unknown')]} · 时基 {meta['time_base']}",
        f"通道 {fields['channel']} · 输入数据行 {fields['rows'][0]}–{fields['rows'][1]}",
        f"采样率估计 {number(result['hz'])} Hz · 标称 {meta.get('nominal_hz') or '未核实'}",
        f"缺测 {result['missing']} · 重复时刻 {result['duplicates']} · 倒序 {result['reversals']}",
        f"RMS {number(result['rms'])} m/s^2 · 有符号峰值 {number(result['peak'])} m/s^2 · 峭度 {number(result['kurtosis'])}",
        f"分析频带 {fields['band_hz'] or '未滤波'} · Welch 主峰 {number(result.get('dominant_hz'))} Hz",
        "CSV SHA-256 " + fields["file"], "证据编号 " + result["evidence_id"],
        "来源和工况由导入清单登记。本报告供科研教学和辅助分析，不能用作运营安全决策。",
    ]
    if result.get("peak_line") is not None:
        labels.insert(7, f"峰值位置 CSV 第 {result['peak_line']} 行 · 记录相对时间 {result['peak_time_s']:.9g} s")
    if origin := meta.get("original_sha256"):
        labels.insert(-1, "原始发布文件 SHA-256 " + origin)
    doc = [Paragraph(escape(report_title), heading),
           *(Paragraph(escape(item), paragraph) for item in (*labels, *extra_notes)), Spacer(1, 10)]
    charts = [("时域加速度 m/s^2", result["time"], result["values"], "s")]
    if result["eligible"]:
        charts.append(("Welch PSD (m/s^2)^2/Hz", result["f"], result["psd"], "Hz"))
    for title, x, y, unit in charts:
        plot = Drawing(440, 120)
        plot.add(String(0, 107, title, fontName=regular, fontSize=9))
        plot.add(Line(40, 25, 435, 25))
        plot.add(Line(40, 25, 40, 95))
        valid = np.isfinite(y)
        if np.any(valid):
            lower, upper = float(np.min(y[valid])), float(np.max(y[valid]))
            x0, x1 = float(np.min(x)), float(np.max(x))
            indices = plot_indices(y, 650)
            x, y = x[indices], y[indices]
            valid = np.isfinite(y)
            edges = np.diff(np.r_[False, valid, False].astype(int))
            for start, stop in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1), strict=True):
                run = slice(start, stop)
                xy = list(zip(40 + 390 * (x[run] - x0) / (x1 - x0 or 1),
                              25 + 67 * (y[run] - lower) / (upper - lower or 1)))
                if len(xy) == 1:
                    plot.add(Circle(*xy[0], 1, fillColor=HexColor("#176BCE"), strokeColor=None))
                else:
                    plot.add(PolyLine(xy, strokeColor=HexColor("#176BCE")))
            plot.add(String(40, 10, f"{x0:.4g}", fontSize=8))
            plot.add(String(376, 10, f"{x1:.4g} {unit}", fontSize=8))
            plot.add(String(0, 25, f"{lower:.3g}", fontSize=8))
            plot.add(String(0, 86, f"{upper:.3g}", fontSize=8))
        doc.append(plot)
    stream = BytesIO()
    SimpleDocTemplate(stream).build(doc)
    return stream.getvalue()
