"""Offline measurement review with source evidence and a separate solver exercise."""

import json
import math

import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.measurement_lab import (
    SOURCE_LABELS, analyze_measurement, load_measurement, measurement_evidence, measurement_pdf, plot_indices,
    teaching_comparison,
)
from rail_vehicle.ui import COPILOT, navigate, page_title, plot_chart
from rail_vehicle.vibration import VibrationUnavailableError


def _line(x, y, label, x_axis, key):
    indices = plot_indices(y, 3000)
    figure = go.Figure(go.Scatter(x=x[indices], y=y[indices], mode="lines", name=label, connectgaps=False))
    figure.update_layout(xaxis_title=x_axis, yaxis_title=label, height=265)
    plot_chart(figure, key=key)


def _render_record(dataset, result, peers):
    meta = dataset["manifest"]
    fields = result["settings"]
    channel_metadata = meta["channels"][fields["channel"]]
    title = meta["title"]
    st.subheader(title)
    st.link_button("数据发布来源", meta["source"])
    st.text(f"{SOURCE_LABELS[meta.get('source_kind', 'unknown')]} · {meta['license']} · {meta['condition']} · {meta['time_base']}")
    st.caption(f"通道 {fields['channel']} · 文件行 {fields['rows'][0]}–{fields['rows'][1]} · 证据 {result['evidence_id']}")
    st.caption(f"测量方向 {channel_metadata['axis']} · 安装位置 {channel_metadata['position']}")
    quality = (f"采样率估计 {result['hz']:.6g} Hz" if result["hz"] else "采样率不可估计")
    st.caption(f"{quality} · 标称 {meta.get('nominal_hz') or '未核实'} · 缺测 {result['missing']} · "
               f"重复时刻 {result['duplicates']} · 倒序 {result['reversals']}")
    columns = st.columns(3)
    for col, label, value in zip(columns, ("RMS（m/s²）", "有符号峰值（m/s²）", "峭度"),
                                 (result["rms"], result["peak"], result["kurtosis"])):
        col.metric(label, "—" if value is None else f"{value:.5g}")
    if result.get("peak_line") is not None:
        st.caption(f"绝对值最大点位于 CSV 第 {result['peak_line']} 行 · 记录相对时间 {result['peak_time_s']:.9g} s")
    if result["outliers"] is not None:
        st.caption(f"稳健偏离点 {result['outliers']} 条（6 倍缩放 MAD）。保留原样本，供复核。")
    if peers:
        st.dataframe([{"通道": record["settings"]["channel"], "位置": meta["channels"][record["settings"]["channel"]]["position"],
                       "轴向": meta["channels"][record["settings"]["channel"]]["axis"], "RMS（m/s²）": record["rms"],
                       "峰值（m/s²）": record["peak"], "证据": record["evidence_id"]} for record in (result, *peers)],
                     hide_index=True)
    st.subheader("时域波形")
    _line(result["time"], result["values"], "加速度（m/s²）", "记录相对时间（s）", "measurement_time")
    if not result["eligible"]:
        st.info("频域结果需要至少 64 条连续、无缺测和无重复的样本，采样间隔及估计频率须通过 1% 校验。")
    else:
        fft, psd, tf = st.tabs(("FFT", "Welch PSD", "短时傅里叶"))
        with fft:
            _line(result["ff"], result["fft"], "峰值幅值（m/s²）", "Hz", "measurement_fft")
        with psd:
            _line(result["f"], result["psd"], "功率谱密度（(m/s²)²/Hz）", "Hz", "measurement_psd")
        with tf:
            hop = max(1, math.ceil(len(result["st"]) / 400))
            figure = go.Figure(go.Heatmap(x=result["st"][::hop], y=result["sf"],
                                         z=result["magnitude"][:, ::hop], colorbar={"title": "m/s²"}))
            figure.update_layout(xaxis_title="记录相对时间（s）", yaxis_title="频率（Hz）", height=280)
            plot_chart(figure, key="measurement_stft")
    with st.expander("原始记录与分析参数"):
        st.json(fields)
        line_min, line_max = fields["rows"]
        line = st.number_input("定位 CSV 行号", min_value=line_min, max_value=line_max, value=result.get("peak_line") or line_min,
                               key=f"measurement_row_{result['evidence_id']}")
        if line in dataset["source_lines"]:
            offset = int(dataset["source_lines"].searchsorted(line))
            st.text(f"{dataset['time_s'][offset]:.9g} s")
            st.json({key: float(values[offset]) if math.isfinite(values[offset]) else None
                     for key, values in dataset["channels"].items()})
        else:
            st.info("所选行没有采样记录，请核对 CSV 空行或跨行字段。")
    st.download_button("下载带图实验报告", measurement_pdf(result), "measurement-lab.pdf", "application/pdf")
    st.button("在 AI 助手中核查实验摘要", on_click=navigate, args=(COPILOT,),
              kwargs={"cp_measurement_evidence": measurement_evidence(result)})


def render():
    page_title("实测数据实验室", "来源登记、采样校验和可追溯的车载振动分析。", primary=True)
    st.caption("可导入同一采集时钟的多通道 CSV。导入和计算在本地会话执行。")
    with st.form("measurement_upload"):
        csv_file = st.file_uploader("实测 CSV", type=["csv"])
        metadata = st.file_uploader("来源清单 JSON", type=["json"])
        submitted = st.form_submit_button("校验并登记")
    if submitted:
        st.session_state.pop("measurement_record", None)
        st.session_state.pop("measurement_result", None)
        st.session_state.pop("measurement_model", None)
        try:
            if not csv_file or not metadata or metadata.size > 32_768:
                raise ValueError("请提供 CSV 和不超过 32 KiB 的来源清单。")
            st.session_state["measurement_record"] = load_measurement(csv_file.getvalue(), json.loads(metadata.getvalue()))
        except (VibrationUnavailableError, ValueError) as error:
            st.error(str(error))
    dataset = st.session_state.get("measurement_record")
    if dataset is None:
        st.info("上传 CSV 和来源清单开始。来源清单格式见工程验证文档的测量数据示例。")
        return
    names = tuple(dataset["channels"])
    all_rows = len(dataset["time_s"])
    st.caption(f"已登记 {dataset['manifest']['title']} · {all_rows:,} 条记录")
    with st.form("measurement_analyze"):
        channel = st.selectbox("主通道", names)
        comparisons = st.multiselect("对照通道", names)
        first, last = st.slider("记录范围（由 1 开始，包含两端）", 1, all_rows, (1, min(10000, all_rows)))
        filtered = st.checkbox("零相位 Butterworth 带通")
        low = st.number_input("滤波下限（Hz）", min_value=0.001, value=0.5)
        high = st.number_input("滤波上限（Hz）", min_value=0.002, value=20.0)
        analyze = st.form_submit_button("计算所选窗口")
    if analyze:
        st.session_state.pop("measurement_result", None)
        st.session_state.pop("measurement_model", None)
        try:
            kwargs = {"band": (low, high) if filtered else None}
            result = analyze_measurement(dataset, channel, first - 1, last, **kwargs)
            peers = [analyze_measurement(dataset, name, first - 1, last, **kwargs)
                     for name in comparisons if name != channel]
            st.session_state["measurement_result"] = result, peers
        except (VibrationUnavailableError, ValueError) as error:
            st.error(str(error))
    if not (saved := st.session_state.get("measurement_result")):
        return
    result, peers = saved
    _render_record(dataset, result, peers)
    with st.expander("31 自由度悬挂敏感性与实测对照"):
        st.info("模型使用教学参数。缺少同车参数、同测点传递关系、线路激励和共同时间基准时，仅列统计量，禁用点对点误差和校准。")
        axis = st.selectbox("车体仿真通道", ("body_y", "body_z"), format_func={"body_y": "横向", "body_z": "垂向"}.get)
        speed = st.number_input("模型速度（m/s）", 5., 55., 20.)
        scale = st.number_input("二系刚度倍率", 0.5, 1.6, 1.2)
        if st.button("计算基线与参数扰动"):
            st.session_state.pop("measurement_model", None)
            try:
                st.session_state["measurement_model"] = (axis, speed, scale, teaching_comparison(speed, scale, axis))
            except ValueError as error:
                st.error(str(error))
        if (model := st.session_state.get("measurement_model")) and model[:3] == (axis, speed, scale):
            baseline, candidate = model[3]
            source_label = SOURCE_LABELS[dataset["manifest"].get("source_kind", "unknown")]
            st.dataframe([{"来源": label, "RMS（m/s²）": row["rms"], "证据": row["evidence_id"]}
                          for label, row in zip((source_label, "仿真基线", "仿真参数扰动"),
                                                (result, baseline, candidate))], hide_index=True)
            figure = go.Figure()
            for label, row in (("教学基线", baseline), ("教学参数扰动", candidate)):
                figure.add_scatter(x=row["time"], y=row["values"], name=label, mode="lines")
            figure.update_layout(xaxis_title="仿真时间（s）", yaxis_title="车体加速度（m/s²）")
            plot_chart(figure, key="measurement_sensitivity")
