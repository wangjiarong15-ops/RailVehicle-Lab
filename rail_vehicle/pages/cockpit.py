"""Historical running-data cockpit; no device feeds or AI calls."""

import csv
import io
import sqlite3
from bisect import bisect_left, bisect_right
from dataclasses import replace
from datetime import timezone
from time import monotonic

import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
from rail_vehicle.ui import page_title
from rail_vehicle.presentation import is_synthetic_batch
from rail_vehicle.ui import plot_chart, source_caption, chart_container, kpi, render_synthetic_badge
from rail_vehicle.deployment import demo_source_options

from rail_vehicle.demo_data import demo_csv_content
from rail_vehicle.anomaly import detect_anomalies
from rail_vehicle.data_quality import review_sampling_timestamps
from rail_vehicle.timestamp_utils import parse_iso_timestamp
from rail_vehicle.replay import (
    ReplayState, ReplayTrack, advance_replay, control_replay, prepare_replay, sample_status, event_replay_window,
    replay_long_gap_at,
)
from rail_vehicle.run_data import list_batch_samples, list_vehicle_batches
from rail_vehicle.vehicle_data import list_vehicles


STATE_KEY = "cockpit_state"
SELECTION_KEY = "cockpit_selection"
EVENT_CACHE_KEY = "cockpit_event_cache"
QUALITY_CACHE_KEY = "cockpit_quality_cache"
EVENTS_PER_PAGE = 100
CHART_EVENT_LIMIT = 40


def _cached_events(state, track, threshold):
    """Reuse facts only for this exact in-session track and threshold."""
    cached = state.get(EVENT_CACHE_KEY)
    if not cached or cached["track"] is not track or cached["threshold"] != threshold:
        cached = {"track": track, "threshold": threshold,
                  "events": detect_anomalies(track.samples, threshold)["events"]}
        state[EVENT_CACHE_KEY] = cached
    return cached["events"]


def _cached_sampling_review(state, track, expected, multiplier):
    """Sampling rules affect only presentation, never the stored samples."""
    cached = state.get(QUALITY_CACHE_KEY)
    if (not cached or cached["track"] is not track or cached["expected"] != expected
            or cached["multiplier"] != multiplier):
        cached = {"track": track, "expected": expected, "multiplier": multiplier,
                  "review": review_sampling_timestamps((row["timestamp"] for row in track.samples),
                              expected_interval_seconds=expected or None, gap_multiplier=multiplier)}
        state[QUALITY_CACHE_KEY] = cached
    return cached["review"]


def _offset(track, timestamp):
    def instant(value):
        dt = parse_iso_timestamp(value)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return (instant(timestamp) - instant(track.samples[0]["timestamp"])).total_seconds()


def _seek_changed():
    state = st.session_state[STATE_KEY]
    st.session_state[STATE_KEY] = replace(state, position=float(st.session_state["cockpit_seek"]),
                                           playing=False, last_tick=None)


def _demo_track() -> ReplayTrack:
    return prepare_replay(list(csv.DictReader(io.StringIO(demo_csv_content(0)))))


def build_replay_chart(track: ReplayTrack, index: int, position: float, threshold: float,
                       *, event_index=None, playhead=False, window=None, seekable=False, selected_channel=None):
    """Bounded observed samples: trailing while playing, either side when seeking."""
    by_row = window is not None and window.start == window.end
    # At a repeated timestamp, keep rows through the explicitly selected sample only.
    first = min(index, max(bisect_left(track.offsets, max(0, position - 60)), index - 999,
                           window.first_row if window else 0))
    last = index
    if seekable:
        upper = window.last_row if window else len(track.samples)-1
        first = max(first, index-499)
        last = min(upper, index+500, bisect_right(track.offsets, position+60, lo=index)-1)
    rows = track.samples[first:last + 1]
    x_values = list(range(first + 1, last + 2)) if by_row else track.offsets[first:last + 1]
    shapes = []
    channels = (
        ("speed_kmh", "速度（km/h）", "#2563eb"),
        ("lateral_accel", "横向加速度（m/s²）", "#0891b2"),
        ("vertical_accel", "垂向加速度（m/s²）", "#7c3aed"),
    )
    if selected_channel is not None:
        channels = tuple(c for c in channels if c[0] == selected_channel)
        if not channels:
            raise ValueError("未知运行数据通道。")
    figure = make_subplots(rows=len(channels), cols=1, shared_xaxes=True, vertical_spacing=0.09)
    suffixes = {field: str(i) if i > 1 else "" for i, (field, _, _) in enumerate(channels, 1)}
    for row_index, (field, label, color) in enumerate(channels, start=1):
        values = [row[field] for row in rows]
        figure.add_trace(go.Scatter(x=x_values, y=values, name=label,
                                   customdata=list(range(first, last+1)) if seekable else None,
                                   mode="markers", marker_size=5 if seekable else 4,
                                   line_color=color), row=row_index, col=1)
        figure.update_yaxes(title_text=label, row=row_index, col=1)
        if field != "speed_kmh":
            abnormal = [i for i, value in enumerate(values) if abs(value) > threshold]
            figure.add_trace(go.Scatter(
                x=[x_values[i] for i in abnormal], y=[values[i] for i in abnormal],
                customdata=[first+i for i in abnormal] if seekable else None,
                mode="markers", marker={"color": "#dc2626", "size": 10, "symbol": "diamond"},
                name=f"{label}超阈值",
            ), row=row_index, col=1)
            for value in (-threshold, threshold):
                shapes.append(dict(type="line", xref=f"x{suffixes[field]} domain", yref=f"y{suffixes[field]}",
                                   x0=0, x1=1, y0=value, y1=value, line=dict(dash="dash", color="#dc2626")))
    if by_row:
        spans = ()  # Temporal bands have no width here; the individual flags are still shown.
    elif event_index is None:
        spans = ((event["field"], _offset(track, event["start_timestamp"]), _offset(track, event["end_timestamp"]))
                 for event in detect_anomalies(rows, threshold)["events"][:CHART_EVENT_LIMIT])
    else:
        spans = event_index.window(track.offsets, first, last, CHART_EVENT_LIMIT)
    for field, start, end in spans:
        if field not in suffixes:
            continue
        location = dict(xref=f"x{suffixes[field]}", yref=f"y{suffixes[field]} domain", x0=start, x1=end, y0=0, y1=1)
        if start == end:
            shapes.append(dict(type="line", **location, line=dict(color="#dc2626"), opacity=.5))
        else:
            shapes.append(dict(type="rect", **location, fillcolor="#dc2626", opacity=.13, line=dict(width=0)))
    if playhead:
        observed = index + 1 if by_row else track.offsets[index]
        for suffix in suffixes.values():
            shapes.append(dict(type="line", xref=f"x{suffix}", yref=f"y{suffix} domain", x0=observed,
                               x1=observed, y0=0, y1=1, line=dict(color="#39c4ce", dash="dash")))
    if by_row:
        stride = max(1, (window.last_row - window.first_row + 9) // 10)
        figure.update_xaxes(range=[window.first_row + .5, window.last_row + 1.5],
                            tickformat="d", tick0=window.first_row + 1, dtick=stride)
        axis_label = "批次样本序号（同一 UTC 时刻）"
    else:
        x_range = [window.start, window.end] if window else [max(0, position - 60), max(10, position + 1, track.offsets[last])]
        figure.update_xaxes(range=x_range)
        axis_label = "相对运行时间（秒）"
    figure.update_xaxes(title_text=axis_label, row=len(channels), col=1)
    figure.update_layout(height=570 if len(channels)>1 else 280, showlegend=False,
                         margin=dict(l=20, r=20, t=15, b=20), shapes=shapes)
    if seekable:
        figure.update_layout(clickmode="event+select")
    return figure


def build_response_schematic(sample, threshold):
    """Symbolic direction and threshold status; no displacement is inferred."""
    figure = go.Figure()
    # Fixed geometry: the drawings never translate/rotate in response to acceleration.
    figure.add_shape(type="path", path="M 0.9,3.3 L 8.8,3.3 Q 9.3,3.3 9.15,3.9 L 8.6,5.05 Q 8.3,5.5 7.8,5.5 L 1.3,5.5 Q 0.9,5.5 0.9,5.1 Z",
                     line=dict(color="#58a6ff", width=2), fillcolor="rgba(74,130,192,0.16)")
    figure.add_shape(type="line", x0=1, x1=8.9, y0=3.85, y1=3.85,
                     line=dict(color="#41b8c8", width=3))
    for x in (1.5, 2.8, 5.5, 6.8):
        figure.add_shape(type="rect", x0=x, x1=x+.85, y0=4.4, y1=5.05,
                         line=dict(color="#58a6ff", width=1), fillcolor="rgba(54,143,212,0.24)")
    figure.add_shape(type="path", path="M 8.05,5.08 L 8.45,5.0 L 8.8,4.42 L 8.05,4.42 Z",
                     line=dict(color="#58a6ff", width=1), fillcolor="rgba(54,143,212,0.24)")
    figure.add_shape(type="rect", x0=4.05, x1=5.05, y0=3.4, y1=5.1,
                     line=dict(color="#809bb9", width=1), fillcolor="rgba(0,0,0,0)")
    figure.add_shape(type="line", x0=4.55, x1=4.55, y0=3.4, y1=5.1,
                     line=dict(color="#809bb9", width=1))
    for x in (2.5, 7.4):
        figure.add_shape(type="rect", x0=x-.8, x1=x+.8, y0=2.95, y1=3.3,
                         line=dict(color="#809bb9", width=1), fillcolor="#273c56")
        for wheel in (x-.5, x+.5):
            figure.add_shape(type="circle", x0=wheel-.24, x1=wheel+.24, y0=2.57, y1=3.05,
                             line=dict(color="#91a9c9", width=2), fillcolor="#273c56")
    figure.add_shape(type="line", x0=.4, x1=9.6, y0=2.53, y1=2.53,
                     line=dict(color="#809bb9", width=1))
    figure.add_annotation(x=5, y=6.25, text="车辆侧视 · 非物理位移模型", showarrow=False,
                          font=dict(size=11))
    for field, label, x, y in (("lateral_accel", "横向", 5, 1.6),
                               ("vertical_accel", "垂向", 5, .65)):
        value = sample[field]
        marker = "●" if value == 0 else ("→" if value > 0 else "←") if field == "lateral_accel" else ("↑" if value > 0 else "↓")
        color = "#f46d7a" if abs(value) > threshold else "#58a6ff"
        figure.add_annotation(x=x, y=y, text=f"{label} {marker} {value:+.3f} m/s²",
                              showarrow=False, font=dict(color=color, size=14))
    figure.update_layout(height=230, margin=dict(l=5, r=5, t=5, b=5),
                         xaxis=dict(range=[0, 10], visible=False, fixedrange=True),
                         yaxis=dict(range=[0, 7], visible=False, fixedrange=True),
                         showlegend=False)
    return figure


def _render_instruments(track: ReplayTrack, threshold: float, max_speed: float, gap_cutoff: float | None, synthetic: bool) -> None:
    previous = st.session_state[STATE_KEY]
    state = advance_replay(previous, monotonic(), track.duration)
    st.session_state[STATE_KEY] = state
    if previous.playing and not state.playing:
        st.rerun()  # Stop the timer and refresh the control buttons at end-of-run.
    index = track.index_at(state.position)
    sample = track.samples[index]
    exceeded = sample_status(sample, threshold)
    state_label = "播放中" if state.playing else (
        "回放结束" if state.position >= track.duration else "已暂停"
    )
    cols = st.columns(4)
    kpi(cols[0], "当前速度（km/h）", f"{sample['speed_kmh']:.1f}", "最近观测样本")
    kpi(cols[1], "横向加速度（m/s²）", f"{sample['lateral_accel']:.3f}", "横向通道 · 带符号原值")
    kpi(cols[2], "垂向加速度（m/s²）", f"{sample['vertical_accel']:.3f}", "垂向通道 · 带符号原值")
    kpi(cols[3], "回放状态", state_label, f"{state.rate:g}× · 历史数据模拟")
    gap = replay_long_gap_at(track, state.position, gap_cutoff)
    if gap:
        observed = "超阈值：" + "、".join(exceeded) if exceeded else "未超过设定阈值"
        st.warning(f"当前回放时刻处于历史长采样间隔；仪表沿用间隔前最后一个观测样本，该样本{observed}，不代表空档内状态。")
    elif exceeded:
        st.error("当前样本数据超阈值：" + "、".join(exceeded))
    else:
        st.success("当前样本未超过设定的加速度阈值。")
    st.progress(state.position / track.duration if track.duration else 1.0,
                text=f"回放进度 {state.position:.1f} / {track.duration:.1f} 秒 · 样本 {index + 1}/{len(track.samples)}")
    st.caption(f"当前样本时间（UTC）：{sample['timestamp']} · 样本距回放时刻 {state.position - track.offsets[index]:.1f} 秒")
    gauge_col, chart_col = st.columns([1.15, 2.85])
    with gauge_col, chart_container("rv-panel-cockpit-instruments"):
        st.subheader("车辆状态")
        st.caption("当前样本 / 仪表与响应示意")
        gauge = go.Figure(go.Indicator(
            mode="gauge+number", value=sample["speed_kmh"],
            title={"text": "速度 · km/h"},
            gauge={"axis": {"range": [0, max(1, max_speed, sample['speed_kmh']) * 1.1]},
                   "bar": {"color": "#58a6ff", "thickness": .22},
                   "bgcolor": "rgba(111,146,181,0.1)", "borderwidth": 0},
        ))
        gauge.update_layout(height=210, margin=dict(l=20, r=20, t=45, b=10))
        plot_chart(gauge, width="stretch", key="cockpit_gauge", synthetic=synthetic)
        st.markdown("**车辆响应示意**")
        plot_chart(build_response_schematic(sample, threshold), width="stretch", key="cockpit_schematic",
                   config={"displayModeBar": False}, synthetic=synthetic)
        st.caption("箭头仅表示当前加速度符号，颜色表示是否超阈值；图形不表示位移或姿态。")
        st.caption("状态仅描述当前样本的统计阈值，不构成车辆故障或运行安全判断。")
    with chart_col, chart_container("rv-panel-cockpit-curves"):
        st.subheader("运行信号")
        st.caption("最近 60 秒 · 红色菱形为超阈值样本，高亮仅表示异常样本首末时间范围")
        plot_chart(build_replay_chart(track, index, state.position, threshold),
                        width="stretch", key="cockpit_curves", synthetic=synthetic)
    st.caption(f"仅显示最近 60 秒最多 1,000 个观测点；区段高亮最多前 {CHART_EVENT_LIMIT} 段，菱形仍标示全部显示样本的超阈值点。"
               "不连接或补造采样空档；区段高亮不代表空档内持续观测异常。高倍速可能跳过部分仪表帧。")


def render() -> None:
    page_title("动态运行驾驶舱", "HISTORICAL REPLAY / 历史运行回放")
    source_col, threshold_col = st.columns([2, 1], vertical_alignment="bottom")
    with source_col:
        source = st.radio("回放数据来源", demo_source_options("历史运行批次", "内置虚构演示"), horizontal=True,
                          key="cockpit_source")
    with threshold_col:
        threshold = st.number_input("加速度绝对值阈值（m/s²）", min_value=0.0,
                                    value=1.0, step=0.1, key="cockpit_threshold")
    synthetic = source == "内置虚构演示"
    badge = st.empty()
    source_caption(fictional=synthetic)
    with st.expander("回放说明"):
        st.info("历史数据模拟回放 · 使用已保存的运行样本，不代表真实实时监测。")
        if source == "内置虚构演示":
            st.caption("虚构城轨车辆 DEMO-001 · 120 条、每秒一条；不写入数据库。第 30–32 秒与 70–71 秒设置了测试波动。")
    try:
        if source == "内置虚构演示":
            selection = ("demo",)
            max_speed = 120.0
            load_track = _demo_track
        else:
            vehicles = list_vehicles()
            if not vehicles:
                st.session_state.pop(STATE_KEY, None)
                st.info("尚无车辆。可先登记车辆并导入 CSV，或选择“内置虚构演示”直接体验。")
                return
            vehicle_id = st.selectbox("选择车辆", [v["id"] for v in vehicles],
                                      format_func=lambda vid: next(v["vehicle_code"] for v in vehicles if v["id"] == vid),
                                      key="cockpit_vehicle")
            vehicle = next(v for v in vehicles if v["id"] == vehicle_id)
            batches = list_vehicle_batches(vehicle_id)
            if not batches:
                st.session_state.pop(STATE_KEY, None)
                st.info("该车辆尚无历史运行批次，请先到“运行分析”导入 CSV，或选择内置演示。")
                return
            batch_id = st.selectbox("选择运行批次", [b["id"] for b in batches],
                                    format_func=lambda bid: next(f"批次 {b['id']} · {b['file_name']} · {b['sample_count']} 条" for b in batches if b["id"] == bid),
                                    key=f"cockpit_batch_{vehicle_id}")
            synthetic = is_synthetic_batch(next(b for b in batches if b["id"] == batch_id))
            selection = (vehicle_id, batch_id)
            max_speed = float(vehicle.get("max_speed_kmh") or 120)
            load_track = lambda: prepare_replay(list_batch_samples(vehicle_id, batch_id))
        if synthetic:
            with badge.container():
                render_synthetic_badge()
        if st.session_state.get(SELECTION_KEY) != selection or "cockpit_track" not in st.session_state:
            st.session_state[STATE_KEY] = ReplayState()
            st.session_state["cockpit_track"] = load_track()
            st.session_state[SELECTION_KEY] = selection
            st.session_state.pop("cockpit_window", None)
            st.session_state.pop(EVENT_CACHE_KEY, None)
            st.session_state.pop(QUALITY_CACHE_KEY, None)
        full_track = st.session_state["cockpit_track"]
    except (ValueError, TypeError, KeyError, OverflowError):
        st.session_state.pop(STATE_KEY, None)
        st.session_state.pop("cockpit_track", None)
        st.error("所选批次没有可回放的有效数据，请检查时间戳和数值后重新导入。")
        return
    except (sqlite3.Error, OSError):
        st.session_state.pop(STATE_KEY, None)
        st.error("暂时无法读取历史运行数据，请稍后重试。")
        return

    controls_slot = st.container()
    events = _cached_events(st.session_state, full_track, threshold)
    active_window = st.session_state.get("cockpit_window")
    if active_window and active_window["threshold"] != threshold:
        st.session_state.pop("cockpit_window", None)
        st.session_state[STATE_KEY] = ReplayState(rate=st.session_state.get(STATE_KEY, ReplayState()).rate)
        active_window = None
    with st.expander("异常事件与窗口回放"):
        st.caption("事件按当前阈值与完整批次计算，连续指相邻异常样本；采样空档不能证明持续异常。")
        if events:
            page_count = (len(events) + EVENTS_PER_PAGE - 1) // EVENTS_PER_PAGE
            page = 1
            if page_count > 1:
                # A narrower threshold or a different batch can shrink the list.
                previous_page = st.session_state.get("cockpit_event_page")
                if previous_page is not None and not 1 <= previous_page <= page_count:
                    st.session_state["cockpit_event_page"] = max(1, min(previous_page, page_count))
                page = st.number_input("事件页（每页最多 100 条）", min_value=1, max_value=page_count,
                                       value=1 if previous_page is None else None, step=1, key="cockpit_event_page")
            start = (page - 1) * EVENTS_PER_PAGE
            stop = min(start + EVENTS_PER_PAGE, len(events))
            st.caption(f"共 {len(events):,} 个事件；当前显示 #{start + 1}–#{stop}。")
            previous_event = st.session_state.get("cockpit_event")
            if previous_event is not None and not start <= previous_event < stop:
                st.session_state["cockpit_event"] = start
            chosen = st.selectbox("选择统计异常事件", range(start, stop),
                                  format_func=lambda i: f"#{i+1} · {events[i]['type']} · {events[i]['start_timestamp']} → {events[i]['end_timestamp']}",
                                  key="cockpit_event")
            margin = st.number_input("事件前后窗口（秒）", min_value=0.0, max_value=3600.0,
                                     value=5.0, step=1.0, key="cockpit_margin")
            jump_col, window_col = st.columns(2)
            if jump_col.button("定位事件起点", key="cockpit_event_jump", width="stretch"):
                event = events[chosen]
                st.session_state.pop("cockpit_window", None)
                rate = st.session_state.get(STATE_KEY, ReplayState()).rate
                st.session_state[STATE_KEY] = ReplayState(position=_offset(full_track, event["start_timestamp"]), rate=rate)
                st.rerun()
            if window_col.button("回放事件窗口", key="cockpit_event_play", width="stretch"):
                event = events[chosen]
                window = event_replay_window(full_track, _offset(full_track, event["start_timestamp"]),
                                             _offset(full_track, event["end_timestamp"]), margin)
                st.session_state["cockpit_window"] = {"track": window, "threshold": threshold, "event": chosen + 1}
                initial = ReplayState(rate=st.session_state.get(STATE_KEY, ReplayState()).rate)
                st.session_state[STATE_KEY] = control_replay(initial, "play", monotonic(), window.duration)
                st.rerun()
            st.caption("定位后暂停在完整批次的事件时间；同一时刻有多条记录时，仪表显示该时刻最后一条。")
        else:
            st.info("当前阈值下没有统计异常事件。")
        if active_window and st.button("返回完整批次", key="cockpit_window_clear"):
            st.session_state.pop("cockpit_window", None)
            st.session_state[STATE_KEY] = ReplayState(rate=st.session_state.get(STATE_KEY, ReplayState()).rate)
            st.rerun()
    with st.expander("采样间隔与空档定位"):
        columns = st.columns(2)
        expected = columns[0].number_input("预期采样间隔（秒，0 表示自动）", min_value=0.0, max_value=1000000000.0,
                                           value=0.0, step=0.01, format="%.6f", key="cockpit_gap_expected")
        multiplier = columns[1].number_input("长间隔判定倍数", min_value=1.1, max_value=1000.0,
                                             value=3.0, step=0.5, key="cockpit_gap_multiplier")
        review = _cached_sampling_review(st.session_state, full_track, expected, multiplier)
        baseline = review["baseline_seconds"]
        st.write(f"完整批次：重复时刻额外记录 {review['duplicate_timestamp_rows']} 条，长采样间隔 {review['long_gap_count']} 处。")
        if baseline is None:
            st.info("不足两个独立时刻，无法判断采样间隔。")
        else:
            source = "手动指定" if expected else "去重后间隔中位数自动估计"
            st.caption(f"基准 {baseline:.6g} 秒（{source}）；严格大于 {review['gap_cutoff_seconds']:.6g} 秒标为长间隔。"
                       "自动估计可能漏掉持续低采样率或规则性缺测，已知采集间隔时请手动填写。")
        if review["long_gaps"]:
            gaps = review["long_gaps"]
            selected_gap = st.selectbox("选择长采样间隔", range(len(gaps)),
                format_func=lambda i: f"#{i+1} · {gaps[i]['start_timestamp']} → {gaps[i]['end_timestamp']} · {gaps[i]['interval_seconds']:.3f} 秒",
                key="cockpit_gap")
            gap_start, gap_end = st.columns(2)
            for column, label, boundary, key in ((gap_start, "定位间隔前样本", "start_timestamp", "cockpit_gap_before"),
                                                  (gap_end, "定位间隔后样本", "end_timestamp", "cockpit_gap_after")):
                if column.button(label, key=key, width="stretch"):
                    st.session_state.pop("cockpit_window", None)
                    rate = st.session_state.get(STATE_KEY, ReplayState()).rate
                    st.session_state[STATE_KEY] = ReplayState(position=_offset(full_track, gaps[selected_gap][boundary]), rate=rate)
                    st.rerun()
            if review["details_truncated"]:
                st.caption(f"共 {review['long_gap_count']} 处，仅提供前 {len(gaps)} 处定位；计数覆盖完整批次。")
        st.caption("仅检查时间分布，不判断数据是否完整或合格；历史样本已排序，原 CSV 顺序请查看导入检查。")
    track = active_window["track"] if active_window else full_track
    if active_window:
        st.caption(f"事件 #{active_window['event']} 窗口：实际样本 {track.samples[0]['timestamp']} 至 {track.samples[-1]['timestamp']}；仅使用该窗口观测点。")
    with controls_slot:
        controls = st.columns([1, 1, 1, 2], vertical_alignment="bottom")
        state = st.session_state.get(STATE_KEY, ReplayState())
        action = None
        if controls[0].button("播放", icon=":material/play_arrow:", type="primary", disabled=state.playing or track.duration == 0):
            action = "play"
        if controls[1].button("暂停", icon=":material/pause:", disabled=not state.playing):
            action = "pause"
        if controls[2].button("重置", icon=":material/restart_alt:"):
            action = "reset"
        rate = controls[3].selectbox("回放速度", [0.5, 1.0, 2.0, 4.0, 8.0], index=1,
                                     format_func=lambda value: f"{value:g}×", key="cockpit_rate")
    if rate != state.rate:
        state = control_replay(state, "rate", monotonic(), track.duration, rate=rate)
    if action:
        state = control_replay(state, action, monotonic(), track.duration)
    st.session_state[STATE_KEY] = state
    if action:
        st.rerun()
    st.session_state["cockpit_seek"] = min(state.position, track.duration)
    st.slider("时间轴定位（相对当前回放范围，秒；暂停时可拖动）", min_value=0.0,
              max_value=max(1.0, track.duration), key="cockpit_seek", disabled=state.playing or track.duration == 0,
              on_change=_seek_changed)
    if track.duration == 0:
        st.info("所有记录位于同一时刻，当前仅展示最后一条样本，无可播放的时间跨度。")
    st.fragment(run_every=0.5 if state.playing else None)(_render_instruments)(
        track, threshold, max_speed, review["gap_cutoff_seconds"], synthetic)
