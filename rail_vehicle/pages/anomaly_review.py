"""Interactive local inspection of existing threshold events."""

from dataclasses import asdict

import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
from rail_vehicle.ui import plot_chart

from rail_vehicle.ai.ui import selection_fingerprint
from rail_vehicle.anomaly import ACCELERATION_CHANNELS, EVENT_DURATION_NOTE, SegmentRules
from rail_vehicle.dashboard_chart import sample_label, share_time_hover
from rail_vehicle.anomaly_review import event_window
from rail_vehicle.pages.bogie_link import event_replay_button
from rail_vehicle.presentation import format_number
from rail_vehicle.review_labels import ACCELERATION_DIRECTIONS, declared_channel_sensors, threshold_event_label
from rail_vehicle.threshold_review_state import REVIEW_CHOICES, REVIEW_SORTS
from rail_vehicle.timestamp_utils import format_evidence_timestamp
from rail_vehicle.workspace_resume import EVENT, REVIEW_JUMP, prior_event


ADVANCED_SEGMENT_NOTE = (
    "各方向独立。|a| 严格大于进入阈值时开始；启用回差后，|a| 降至退出阈值或以下时结束，"
    "退出样本不计入区段。启用合并后，同一通道前段末样本到后段起点的时间差严格小于设定间隔时合并，"
    "再应用最小时长或严格超阈采样点数。区段时长按首末纳入样本计算；采样空档和合并间隔内可能没有超阈观测。"
)


def render_threshold_settings(batch, threshold):
    sensors = declared_channel_sensors(batch)
    labels = {field: f"{direction}加速度" + (f" · {sensors[field]}" if field in sensors else "")
              for field, direction in ACCELERATION_DIRECTIONS.items()}
    with st.expander("高级判定参数", expanded=False):
        left, middle, right = st.columns(3)
        with left:
            unit = st.selectbox("最小持续条件", REVIEW_CHOICES["anomaly_review_minimum_unit"],
                                key="anomaly_review_minimum_unit")
            duration, min_samples = 0., 0
            if unit == "秒":
                duration = st.number_input("最小持续时间（秒）", min_value=0., step=.1, format="%.3f",
                                           key="anomaly_review_min_duration")
            else:
                min_samples = st.number_input("最小采样点数", min_value=0, step=1,
                                              key="anomaly_review_min_samples", help="只计严格超阈的采样点。")
        merge_gap = middle.number_input("合并间隔（秒）", min_value=0., step=.1, format="%.3f",
                                        key="anomaly_review_merge_gap",
                                        help="只合并同一通道，间隔严格小于设定值。")
        hysteresis = right.number_input("回差（m/s²）", min_value=0., step=.1, format="%.3f", key="anomaly_review_hysteresis",
                                        help="退出阈值为加速度阈值减去回差，回差不能大于加速度阈值。")
        channel, signal = st.columns(2)
        channel_choice = channel.selectbox("通道/测点", REVIEW_CHOICES["anomaly_review_channel"],
                                           format_func=lambda field: labels.get(field, "横向与垂向加速度"),
                                           key="anomaly_review_channel")
        signal_state = signal.selectbox("信号处理状态", REVIEW_CHOICES["anomaly_review_signal_state"],
                                         key="anomaly_review_signal_state",
                                         help="仅记录已导入信号的处理状态，分析仍使用现有样本。")
        band = signal.text_input("频带（Hz，可选）", placeholder="例如 0.5–30", max_chars=60,
                                 key="anomaly_review_band").strip() if signal_state == "已滤波" else ""
    channels = ACCELERATION_CHANNELS if channel_choice == "both" else (channel_choice,)
    rules = SegmentRules(duration or 0., min_samples or 0, merge_gap or 0., hysteresis or 0.)
    metadata = {"rule_version": "threshold-segments-v1", "threshold_m_s2": threshold,
                "segment_rules": asdict(rules), "channels": list(channels),
                "declared_sensors": {field: sensors[field] for field in channels if field in sensors},
                "signal_processing": {"state": signal_state, "band_hz": band or None}}
    return rules, channels, labels, metadata


def _select_replay_row(index):
    st.session_state["anomaly_review_event"] = index
    st.session_state[REVIEW_JUMP] = [index, st.session_state.get("anomaly_review_fingerprint")]


def render_segment_table(events, channel_labels, display_timestamp):
    st.subheader("区段明细")
    page_size = 10
    page_count = (len(events) + page_size - 1) // page_size
    if st.session_state.get("anomaly_review_table_page", 0) >= max(1, page_count):
        st.session_state.pop("anomaly_review_table_page", None)
    if not events:
        st.info("当前范围与判定参数下没有可列出的超阈区段。")
        return
    field = REVIEW_SORTS[st.selectbox("区段排序", tuple(REVIEW_SORTS), key="anomaly_review_sort")]
    ordered = sorted(enumerate(events), key=lambda item: -item[1][field]) if field else list(enumerate(events))
    if page_count > 1:
        page = st.selectbox("区段表页码", range(page_count),
                            format_func=lambda index: f"第 {index + 1} 页", key="anomaly_review_table_page")
        ordered = ordered[page * page_size:(page + 1) * page_size]

    widths = [.48, .62, 2.05, .95, 1.05, 1.95, 1.2, 1.4]
    with st.container(key="anomaly-review-detail-table", border=True, gap="small"):
        headers = ("序号", "方向", "起止时间", "时长（秒）", "峰值（m/s²）", "峰值时刻", "涉及通道", "操作")
        for col, heading in zip(st.columns(widths, gap="small"), headers, strict=True):
            col.markdown(f"**{heading}**")
        for index, event in ordered:
            cols = st.columns(widths, gap="small", vertical_alignment="center")
            peak = event["maximum_signed_value"]
            fields = (str(index + 1), ACCELERATION_DIRECTIONS[event["field"]],
                      "  \n".join(display_timestamp(event[key]) for key in ("start_timestamp", "end_timestamp")),
                      format_number(event["duration_seconds"]), ("+" if peak > 0 else "") + format_number(peak),
                      display_timestamp(event["maximum_timestamp"]), channel_labels[event["field"]])
            for col, value in zip(cols[:-1], fields, strict=True):
                col.markdown(value)
            cols[-1].button("定位到三维回放", key=f"anomaly_review_replay_{index}",
                            on_click=_select_replay_row, args=(index,))


def event_chart(window, threshold):
    event = window["event"]
    rows = {row["source_index"]: row for row in window["rows"]}
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True,
                           subplot_titles=("速度（km/h）", f"{threshold_event_label(event)}对应通道（m/s²）"))
    for row, field in ((1, "speed_kmh"), (2, event["field"])):
        figure.add_trace(go.Scatter(
            x=[sample["relative_seconds"] for sample in window["visible"]],
            y=[sample[field] for sample in window["visible"]],
            text=[sample_label(sample, sample["source_index"], window.get("first_row", 0))
                  for sample in window["visible"]],
            hovertemplate="%{y:.4f}<br>%{text}<extra></extra>",
            mode="markers", name="窗口样本" if row == 1 else "加速度样本",
            marker=dict(color="#2563eb", size=6)), row=row, col=1)
        for boundary in (0, window["duration"]):
            figure.add_vline(x=boundary, line_dash="dot", line_color="#7c3aed", row=row, col=1)
    figure.add_trace(go.Scatter(
        x=[point["relative_seconds"] for point in window["visible_points"]],
        y=[point["value"] for point in window["visible_points"]],
        text=[sample_label(rows[p["sample_index"]], p["sample_index"], window.get("first_row", 0))
              for p in window["visible_points"] if p.get("sample_index") in rows] or None,
        hovertemplate="%{y:.4f} m/s²<br>%{text}<extra></extra>",
        mode="markers", name="窗口内同轴超阈采样点",
        marker=dict(color="#dc2626", symbol="diamond", size=9)), row=2, col=1)
    for value in (-threshold, threshold):
        figure.add_hline(y=value, line_dash="dash", line_color="#ea580c", row=2, col=1)
    figure.update_xaxes(title_text="相对所选区段开始时间（秒）", row=2, col=1)
    figure.update_layout(height=550, margin=dict(l=20, r=20, t=45, b=20))
    return share_time_hover(figure, "y2", "相对所选区段开始时间（秒）")


def render_event_review(samples, anomalies, selection, *, allow_bogie=False, fictional=False, anchors=None,
                        playback_scope=None, display_timestamp=format_evidence_timestamp, advanced_duration=False):
    if not anomalies["events"]:
        st.session_state.pop("anomaly_review_event", None)
        st.session_state.pop("anomaly_review_fingerprint", None)
        return
    events = anomalies["events"]
    # The widget selects an event by index. Other observation changes affect
    # its freshly computed chart, but do not change which event the index names.
    legacy_events = [{key: value for key, value in event.items()
                      if key not in ("first_index", "last_index", "peak_index")} for event in events]
    fingerprint = selection_fingerprint(dict(selection=selection, threshold=anomalies["threshold"], events=legacy_events))
    if st.session_state.get("anomaly_review_fingerprint") != fingerprint:
        st.session_state.pop("anomaly_review_event", None)
        st.session_state["anomaly_review_fingerprint"] = fingerprint
    restored = st.session_state.get(EVENT)
    if restored is None and "anomaly_review_event" not in st.session_state:
        restored = prior_event()
    if restored is not None:
        index, identity = restored
        if identity == fingerprint and index < len(events):
            st.session_state["anomaly_review_event"] = index
    with st.expander("超阈区段复核 · 定位局部运行变化", expanded=allow_bogie):
        # Send the restored index as the widget default as well as retaining its keyed state.
        # During a browser rerun, the keyed value can still be an incoming label.
        default_index = st.session_state.get("anomaly_review_event")
        if type(default_index) is not int or not 0 <= default_index < len(events):
            default_index = 0
        index = st.selectbox("选择超阈区段", range(len(events)), key="anomaly_review_event",
                             index=default_index,
                             format_func=lambda i: f"{i + 1}. {threshold_event_label(events[i])} · "
                                                   f"{display_timestamp(events[i]['start_timestamp'])}")
        seconds = st.slider("区段前后窗口（秒）", 0, 60, 5, key="anomaly_review_seconds")
        window = event_window(samples, anomalies, index, seconds)
        window["first_row"] = playback_scope.first_row if playback_scope else 0
        event = window["event"]
        if allow_bogie:
            event_replay_button(label="在三维回放中查看此区段", key="run_analysis_bogie_jump",
                                vehicle_id=selection["vehicle_id"], batch_id=selection["batch_id"],
                                threshold=anomalies["threshold"], timestamp=event["start_timestamp"],
                                axis="lateral" if event["field"] == "lateral_accel" else "vertical",
                                fictional=fictional, row_span=selection.get("row_span"),
                                anchor=None if anchors is None else anchors[index], from_workbench=True,
                                scope=playback_scope)
            st.caption("三维页暂停在区段首条超阈样本。可开启未超阈值对照，并返回本页继续分析。")
        st.table([{"类型": threshold_event_label(event), "开始时间": display_timestamp(event["start_timestamp"]),
                   "结束时间": display_timestamp(event["end_timestamp"]),
                   "超阈样本数（行）": event["sample_count"], "绝对峰值（m/s²）": event["maximum_absolute_value"]}])
        st.caption("紫色虚线为所选区段起止边界；红色标记为窗口内同轴既有超阈点，也可能属于相邻区段。"
                   "重复时间戳仍保留；仅凭时间边界不能区分同一时刻的不同区段。")
        st.caption(f"窗口含 {len(window['rows'])} 行当前筛选内记录，绘制 {len(window['visible'])} 行；"
                   f"同轴超阈观测 {len(window['points'])} 行，绘制 {len(window['visible_points'])} 行。"
                   "各图层最多绘制 2,000 点，按序抽样可能省略局部细节；不插值、不重新检测。")
        plot_chart(event_chart(window, anomalies["threshold"]), width="stretch", key="anomaly_review_chart")
        duration_note = ("时长按区段首末纳入样本计算，区段内可能包含未超阈样本和采样空档。"
                         if advanced_duration else EVENT_DURATION_NOTE)
        st.caption(duration_note + "此视图用于数据回查，不构成故障原因或安全结论。")
    return index
