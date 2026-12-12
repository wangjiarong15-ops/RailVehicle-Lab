"""Exploratory vibration dashboard, explicitly outside certified comfort grading."""

import sqlite3
from datetime import timedelta

import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.analysis_history import SOURCES, source_kind
from rail_vehicle.presentation import is_synthetic_batch
from rail_vehicle import analysis_context
from rail_vehicle.review_labels import batch_label
from rail_vehicle.timestamp_utils import parse_iso_timestamp
from rail_vehicle.ui import data_table
from rail_vehicle.ui import page_title, render_synthetic_badge
from rail_vehicle.ui import plot_chart, record_analysis, source_caption
from rail_vehicle.deployment import demo_source_options

from rail_vehicle.demo_data import vibration_demo_samples
from rail_vehicle.data_quality import analyze_sampling_times
from rail_vehicle.replay import prepare_replay
from rail_vehicle.run_data import list_batch_samples, list_vehicle_batches
from rail_vehicle.vehicle_data import list_vehicles
from rail_vehicle.pages.experiment_export import render_export
from rail_vehicle.pages.experiment_ai import render_experiment_ai
from rail_vehicle.ai.center_state import clear_context
from rail_vehicle.pages.ai_link import restore_source_widgets
from rail_vehicle.vibration import (
    STATE_KEY, VibrationInputError, VibrationUnavailableError, analyze_vibration,
    signal_libraries, vibration_fingerprint,
)


LABELS = dict(lateral_accel="横向", vertical_accel="垂向")
COLORS = dict(lateral_accel="#2563eb", vertical_accel="#7c3aed")


def vibration_chart(result, *, rolling=False, fft=False):
    figure = go.Figure()
    for field, label in LABELS.items():
        channel = result["channels"][field]
        x = channel["rolling_end_seconds"] if rolling else channel["fft_hz" if fft else "frequencies"]
        y = channel["rolling_rms"] if rolling else channel["fft_amplitude" if fft else "psd"]
        figure.add_trace(go.Scatter(x=x, y=y, name=label, line_color=COLORS[field],
                                    mode="markers" if len(x) == 1 else "lines"))
    figure.update_layout(height=320, margin=dict(l=20, r=20, t=20, b=20),
                         legend=dict(orientation="h", y=1.12),
                         xaxis_title="窗口结束时刻（相对秒）" if rolling else "频率（Hz）",
                         yaxis_title="去均值滑动 RMS（m/s²）" if rolling else "峰值幅值（m/s²）" if fft else "PSD（(m/s²)²/Hz）")
    return figure


def _batch_comparison(current, vehicle, batch, labels, sources, lower, upper):
    candidates = [key for key in labels if key != batch]
    if not candidates or not st.toggle("与同车另一批次对照", key="vibration_compare"):
        return
    reference = st.selectbox("参照批次", candidates, format_func=labels.get, key=f"vibration_ref_{vehicle}_{batch}")
    st.caption(f"两批次均按各自起点后的 {lower:g}–{upper:g} 秒取样，采用相同频带和窗口。采样率及频率分辨率按各自数据计算。")
    try:
        ref_track = prepare_replay(list_batch_samples(vehicle, reference))
        rows = [row for t, row in zip(ref_track.offsets, ref_track.samples) if lower <= t <= upper]
        ref = analyze_vibration(rows, band_low=current["band_low"], band_high=current["band_high"],
                                window_seconds=current["window_seconds"])
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, VibrationUnavailableError):
        st.warning("参照批次在此范围内没有可分析的数据。")
        return
    for issue in ref["issues"]:
        st.caption(f"参照批次：{issue}")
    table = []
    for batch_id, result in ((batch, current), (reference, ref)):
        for field, axis in LABELS.items():
            channel = result["channels"][field]
            table.append(dict(批次=labels[batch_id], 来源=sources[batch_id], 方向=axis,
                              样本=result["sample_count"], 采样率_Hz=result["sampling_rate_hz"],
                              动态RMS_ms2=channel["dynamic_rms"], 峭度=channel["kurtosis"],
                              峰值因子=channel["crest_factor"], 频带RMS_ms2=channel["band_rms"]))
    data_table(table, hide_index=True, width="stretch")


def render():
    restore_source_widgets("vibration")
    shared = analysis_context.consume(st.session_state, analysis_context.VIBRATION)
    st.session_state.pop(analysis_context.STATE_KEY, None)
    if shared and shared.source == "history":
        st.session_state["vibration_source"] = "历史运行批次"
    clear_context(st.session_state, "vibration")
    page_title("振动与平稳性分析")
    st.caption("智能分析工作台 / 数据与参数 → 计算结果 → 证据与报告")
    st.info("探索性振动分析 · 提供未加权指标，不输出标准舒适等级、故障诊断或运行安全结论。")
    try:
        signal_libraries()
    except VibrationUnavailableError:
        st.session_state.pop(STATE_KEY, None)
        st.warning("振动分析可选依赖尚未安装，其他功能仍可使用。")
        st.code('.venv\\Scripts\\python.exe -m pip install -e ".[signal]"', language="powershell")
        return
    source = st.radio("振动数据来源", demo_source_options("历史运行批次", "内置高频虚构信号"), horizontal=True, key="vibration_source")
    synthetic = source == "内置高频虚构信号"
    source_caption(fictional=synthetic)
    try:
        if source == "内置高频虚构信号":
            samples = vibration_demo_samples()
            selection = dict(source="demo")
            st.caption("100 Hz、30 秒虚构数据。横向主成分 1.5 Hz，垂向主成分 6 Hz；18–20 秒设置幅值上升，不写入数据库。")
        else:
            vehicles = list_vehicles()
            if not vehicles:
                st.session_state.pop(STATE_KEY, None)
                st.info("请先登记车辆并导入数据，或选择内置高频虚构信号。")
                return
            if shared and shared.vehicle_id in [v["id"] for v in vehicles]:
                st.session_state["vibration_vehicle"] = shared.vehicle_id
            vehicle = st.selectbox("振动分析车辆", [v["id"] for v in vehicles],
                                   format_func=lambda vid: next(v["vehicle_code"] for v in vehicles if v["id"] == vid), key="vibration_vehicle")
            batches = list_vehicle_batches(vehicle)
            if not batches:
                st.session_state.pop(STATE_KEY, None)
                st.info("该车辆尚无运行批次，请先导入数据。")
                return
            labels = {b["id"]: batch_label(b) for b in batches}
            sources = {b["id"]: SOURCES[source_kind(b.get("source_kind"), b.get("engineering_json"))] for b in batches}
            if shared:
                if (vehicle, shared.batch_id) == shared.identity and shared.batch_id in labels:
                    st.session_state[f"vibration_batch_{vehicle}"] = shared.batch_id
                else:
                    st.warning("共享分析车辆或批次已不可用，请重新选择；未沿用原时间范围。")
                    shared = None
            batch = st.selectbox("振动分析批次", list(labels), format_func=labels.get, key=f"vibration_batch_{vehicle}")
            samples = list_batch_samples(vehicle, batch)
            synthetic = is_synthetic_batch(next(row for row in batches if row["id"] == batch))
            if not synthetic:
                st.caption(f"批次来源 · {sources[batch]}")
            selection = dict(source="history", vehicle=vehicle, batch=batch)
        if synthetic:
            render_synthetic_badge()
        # Validation also establishes UTC chronology before relative range selection.
        track = prepare_replay(samples)
        origin = parse_iso_timestamp(track.samples[0]["timestamp"])
        inherited_key = "vibration_inherited_analysis_range"
        range_key = f"vibration_range_{selection}"
        if shared and shared.identity == (selection.get("vehicle"), selection.get("batch")):
            slider_range = tuple(max(0., min(float(track.duration), (bound - origin).total_seconds()))
                                 for bound in (shared.start, shared.end))
            st.session_state[range_key] = slider_range
            st.session_state[inherited_key] = (shared, slider_range)
        inherited = st.session_state.get(inherited_key)
        if inherited and (selection.get("source") != "history" or
                          inherited[0].identity != (selection.get("vehicle"), selection.get("batch"))):
            st.session_state.pop(inherited_key, None)
            inherited = None
        if track.duration > 0:
            lower, upper = st.slider("分析相对时间范围（秒）", 0.0, float(track.duration),
                                     None if range_key in st.session_state else (0.0, float(track.duration)), step=0.01,
                                     key=range_key)
            selected = [row for row, offset in zip(track.samples, track.offsets) if lower <= offset <= upper]
        else:
            lower = upper = 0.
            selected = track.samples
        if inherited and (lower, upper) != inherited[1]:
            st.session_state.pop(inherited_key, None)
            inherited = None
        chosen_start, chosen_end = origin + timedelta(seconds=lower), origin + timedelta(seconds=upper)
        row_scope = None
        if inherited:
            chosen_start, chosen_end = inherited[0].start, inherited[0].end
            row_scope = inherited[0].row_scope
            if row_scope:
                if not row_scope.matches_track(track):
                    st.warning("共享样本范围与当前批次不匹配，请回到运行分析重新选择范围。")
                    st.session_state.pop(STATE_KEY, None)
                    return
                selected = track.samples[row_scope.first_row:row_scope.last_row + 1]
                st.caption(f"沿用共享分析范围：批次第 {row_scope.first_row + 1}–{row_scope.last_row + 1} 行，保留重复时间戳下的具体观测。")
            else:
                selected = [row for row in track.samples if chosen_start <= parse_iso_timestamp(row["timestamp"]) <= chosen_end]
            st.caption(f"共享分析时间范围（UTC）：{chosen_start.isoformat()} — {chosen_end.isoformat()}")
        if selection["source"] == "history":
            analysis_context.publish(st.session_state, source="history", vehicle_id=vehicle, batch_id=batch,
                                     start=chosen_start, end=chosen_end, row_scope=row_scope)
        else:
            # The 100 Hz signal is a different data source from the running demo.
            st.session_state.pop(analysis_context.STATE_KEY, None)
        if not selected:
            st.info("所选时间范围内没有运行数据，请调整时间范围；不能计算振动指标。")
        sampling = analyze_sampling_times(selected) if selected else None
        interval = sampling["interval_median_seconds"] if sampling else None
        estimated_rate = 1 / interval if interval else None
        nyquist = estimated_rate / 2 if estimated_rate else None
        default_high = min(20.0, 0.8 * nyquist) if nyquist else 20.0
        default_low = min(0.5, default_high / 2)
        defaults_source = (tuple(sorted(selection.items())), estimated_rate)
        previous_source = st.session_state.get("vibration_band_defaults_source")
        changed_source = previous_source is not None and previous_source != defaults_source
        if changed_source or "vibration_band_high" not in st.session_state:
            st.session_state["vibration_band_high"] = default_high
        if changed_source or "vibration_band_low" not in st.session_state:
            st.session_state["vibration_band_low"] = default_low
        st.session_state["vibration_band_defaults_source"] = defaults_source
        columns = st.columns(3)
        band_low = columns[0].number_input("频带下限（Hz）", min_value=0.0, value=None, step=0.1, format="%.6g", key="vibration_band_low")
        band_high = columns[1].number_input("频带上限（Hz）", min_value=0.0, value=None, step=1.0, format="%.6g", key="vibration_band_high")
        window_seconds = columns[2].number_input("滑动 RMS 窗口（秒）", min_value=0.01, value=1.0, step=0.1, key="vibration_window")
        window_samples = int(round(window_seconds * estimated_rate)) if estimated_rate else None
        st.caption("计算前采样预检（当前时间范围）：" +
                   (f"估算采样率 {estimated_rate:.6g} Hz · 奈奎斯特频率 {nyquist:.6g} Hz · "
                    f"滑动 RMS 窗口样本数 {window_samples} 行。" if estimated_rate else
                    "估算采样率不可用 · 奈奎斯特频率不可用 · 滑动 RMS 窗口样本数不可用。"))
        st.caption("采样率按去重后的 UTC 间隔中位数取倒数；窗口行数按采样率×窗口秒数四舍五入。预检不代表采样均匀或频域条件已满足。")
        nyquist_invalid = nyquist is not None and band_high >= nyquist
        if nyquist_invalid:
            columns[1].error(f"频带上限必须严格小于奈奎斯特频率 {nyquist:.6g} Hz；频域计算已停用。")
        elif nyquist is None:
            columns[1].warning("当前范围没有有效采样间隔，无法估计奈奎斯特频率；频域计算已停用。")
        invalid_band = not 0 < band_low < band_high
        if invalid_band:
            columns[0].error("频带须满足 0 < 下限 < 上限，请调整频带。")
        if window_samples is not None and window_samples < 5:
            columns[2].warning(f"滑动 RMS 窗口仅约 {window_samples} 行，少于 5 行；请核实窗口时长。")
        frequency_disabled = nyquist_invalid or nyquist is None
        if frequency_disabled:
            st.caption("频域计算已停用；仍可主动计算未加权时域指标。")
        fingerprint = vibration_fingerprint(selected, selection, band_low=band_low,
                                             band_high=band_high, window_seconds=window_seconds)
    except (ValueError, TypeError, KeyError, OverflowError):
        st.session_state.pop(STATE_KEY, None)
        st.error("当前批次没有有效的运行数据，或参数无效，无法分析。")
        return
    except (sqlite3.Error, OSError):
        st.session_state.pop(STATE_KEY, None)
        st.error("暂时无法读取运行数据，请稍后重试。")
        return
    saved = st.session_state.get(STATE_KEY)
    if saved and saved["fingerprint"] != fingerprint:
        st.session_state.pop(STATE_KEY, None)
        saved = None
    if st.button("仅计算时域指标" if frequency_disabled else "计算振动指标", type="primary",
                 key="vibration_calculate", disabled=invalid_band or not selected):
        st.session_state.pop(STATE_KEY, None)
        try:
            result = analyze_vibration(selected, band_low=band_low, band_high=band_high, window_seconds=window_seconds)
            saved = dict(fingerprint=fingerprint, result=result)
            st.session_state[STATE_KEY] = saved
        except (VibrationInputError, VibrationUnavailableError) as exc:
            st.warning(str(exc))
            return
        except Exception:
            st.error("振动计算失败，未展示结果；其他分析与报告功能仍可使用。")
            return
    if not saved:
        st.session_state.pop("experiment_vibration_ai", None)
        st.info("点击“计算振动指标”查看采样质量、时域与适用的频域结果。")
        return
    result = saved["result"]
    record_analysis("振动与平稳性分析", fingerprint, result["sample_count"], fictional=synthetic)
    columns = st.columns(4)
    columns[0].metric("分析样本数", result["sample_count"], border=True)
    columns[0].caption("数据量单位：行。")
    columns[1].metric("记录时长（秒）", f"{result['duration_seconds']:.2f}", border=True)
    rate = result["sampling_rate_hz"]
    columns[2].metric("估算采样率（Hz）", f"{rate:.2f}" if rate else "不可用", border=True)
    columns[3].metric("频域可用性", "可计算" if result["spectral_available"] else "条件不足", border=True)
    deviation = result["interval_deviation"]
    deviation_text = f"{deviation:.3%}" if deviation is not None else "不可计算"
    st.caption(f"重复 UTC 时间戳：{result['sampling']['duplicate_timestamp_rows']} 行；采样间隔最大相对偏差：{deviation_text}。频域门槛采用不超过 1% 的间隔偏差，不自动重采样。")
    st.subheader("未加权时域指标")
    rows = []
    for field, label in LABELS.items():
        channel = result["channels"][field]
        rows.append(dict(方向=label, 均值_ms2=channel["raw_mean"], 原始RMS_ms2=channel["raw_rms"],
                         去均值RMS_ms2=channel["dynamic_rms"], 去均值绝对峰值_ms2=channel["dynamic_peak"],
                         峰值因子=channel["crest_factor"], Pearson峭度=channel["kurtosis"]))
    data_table(rows, hide_index=True, width="stretch")
    correlation = result["axis_correlation"]
    st.write("横向与垂向同一行观测的 Pearson 相关系数：" +
             (f"{correlation:.4f}" if correlation is not None else "无法计算（需要至少三行、不同时间戳及两路变化信号）"))
    st.caption("峭度采用四阶中心矩除以方差平方，正态总体参照值为 3。少于四行或通道恒定时留空。")
    st.caption("原始 RMS=√mean(a²)；去均值 RMS=√mean((a−mean(a))²)；峰值因子=去均值绝对峰值/去均值 RMS，零振动时不定义。均值去除不等同于标准频率加权或姿态/重力校正。")
    for issue in result["issues"]:
        st.warning(issue)
    if selection["source"] == "history":
        _batch_comparison(result, vehicle, batch, labels, sources, lower if track.duration else 0.,
                          upper if track.duration else 0.)
    if result["spectral_available"]:
        if result["channels"]["lateral_accel"]["fft_hz"]:
            spectrum = st.radio("频谱显示", ["Welch 功率谱密度", "单边 FFT 幅值谱"], horizontal=True, key="vibration_spectrum")
        else:
            spectrum = "Welch 功率谱密度"
            st.info("所选频带内没有整段 FFT 频点，当前显示 Welch 功率谱密度。请扩大频带后重算以查看 FFT。")
        fft = spectrum == "单边 FFT 幅值谱"
        peaks = st.columns(2)
        for column, (field, label) in zip(peaks, LABELS.items()):
            channel = result["channels"][field]
            peak = channel["dominant_frequency_hz"]
            if fft:
                amplitudes = channel["fft_amplitude"]
                maximum = max(amplitudes, default=0.)
                peak = channel["fft_hz"][amplitudes.index(maximum)] if maximum else None
            column.metric(f"{label}频带内主峰（Hz）", f"{peak:.3f}" if peak is not None else "无非零振动")
        plot_chart(vibration_chart(result, fft=fft), width="stretch", key="vibration_fft" if fft else "vibration_psd", synthetic=synthetic)
        if fft:
            st.caption(f"整段去均值并校正周期 Hann 窗增益。FFT 频点间隔 {rate/result['sample_count']:.4f} Hz，纵轴为峰值幅值。")
        else:
            st.caption(f"Welch 采用周期 Hann 窗，每段 {result['segment_samples']} 点，50% 重叠，每段去均值。共 {result['segment_count']} 段，频点间隔 {result['frequency_resolution_hz']:.4f} Hz。")
        data_table([dict(方向=label, 频带_Hz=f"{band_low:g}–{band_high:g}",
                           未加权频带RMS_ms2=result["channels"][field]["band_rms"]) for field, label in LABELS.items()],
                      hide_index=True, width="stretch")
        st.caption("频带 RMS=√(Σ频带内 PSD×频率间隔)，使用闭区间内的离散频点，存在频率分辨率与谱泄漏误差；不代表加权舒适性指标。")
        st.subheader("滑动振动强度")
        if result["channels"]["lateral_accel"]["rolling_rms"]:
            plot_chart(vibration_chart(result, rolling=True), width="stretch", key="vibration_rolling", synthetic=synthetic)
            st.caption("每个滑动窗口对整段去均值后的加速度计算 RMS；窗口点数按采样率四舍五入，横轴表示窗口结束时刻。")
        else:
            st.info("当前滑动窗口不足 2 个样本或长于记录，未生成滑动曲线。")
    st.caption("本功能未实施标准频率加权或舒适等级判定。传感器安装位置、轴向、重力、抗混叠与测量链路均需核实；仅凭 CSV 不能确认这些条件。振动计算不调用 AI；可单独导出实验 PDF 或主动请求聚合指标解读。")
    ai_context, ai_result = render_experiment_ai(saved, fingerprint, selection, "vibration")
    render_export(saved, fingerprint, selection, "vibration", ai_context=ai_context, ai_result=ai_result, synthetic=synthetic)
