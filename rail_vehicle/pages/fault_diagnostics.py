"""Bounded vehicle–track diagnostic experiments for the local workbench."""

from dataclasses import asdict, replace
from io import BytesIO
import json
from xml.sax.saxutils import escape

import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.fault_diagnostics import CHANNELS, assemble_library, diagnose, features, inversion_study
from rail_vehicle.fault_injection import Fault, KINDS, MOUNTS, TRACK, WHEEL, WHEELS
from rail_vehicle.nonlinear_vehicle import WheelRailCase, case_config, run_vehicle
from rail_vehicle.ui import COPILOT, navigate, page_title, plot_chart


LABELS = {"stiffness_loss": "悬挂刚度退化", "damping_loss": "减振器衰减", "flat": "车轮扁疤等效激励",
          "polygon": "多边形等效激励", "vertical_bump": "局部高低不平顺", "alignment_bump": "局部方向不平顺",
          "vertical_wave": "周期性高低不平顺"}
DECISIONS = {"nominal": "低于检出下限", "suspension": "悬挂类", "track": "轨道类", "wheel": "车轮类",
             "compound": "复合类", "uncertain": "不确定"}
MOUNT_NAMES = {"primary_left": "左一系", "primary_right": "右一系", "secondary_left": "左二系",
               "secondary_right": "右二系"}
CHANNEL_LABELS = dict(zip(CHANNELS, ("车体横向加速度", "车体垂向加速度", "前构架垂向加速度", "后构架垂向加速度",
                                    "第一轮对垂向加速度", "第三轮对垂向加速度", "前左二系行程", "后左二系行程"), strict=True))


def _names(keys):
    return "、".join(CHANNEL_LABELS[key] for key in keys) or "无"


@st.cache_data(max_entries=16, show_spinner=False)
def _solve(case, *, accuracy="standard"):
    return run_vehicle(case, accuracy=accuracy)


def diagnostic_pdf(report):
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from rail_vehicle.analysis_report import _font_names

    regular, bold = _font_names()
    body = ParagraphStyle("diagnostic", fontName=regular, fontSize=10, leading=16, wordWrap="CJK", spaceAfter=6)
    title = ParagraphStyle("diagnostic_title", parent=body, fontName=bold, fontSize=17, leading=24)
    lines = ["合成教学工况。本报告用于比较机理和验证方法。",
             report["evidence_id"], f"筛查结果 {DECISIONS[report['decision']]}",
             report["reason"], "工程严重度 未验证",
             f"名义证据 {report['inputs']['nominal']} · 注入证据 {report['inputs']['scenario']}"]
    for row in report["candidates"]:
        lines.extend((f"{DECISIONS[row['class']]} · 相对残差 {row['relative_residual']:.4f} · {row['template_evidence']}",
                      f"一致测点 {_names(row['supports'])} · 偏差测点 {_names(row['contradicts'])}"))
    for item in report["scenario"]:
        unit = "m" if item["kind"] in (*WHEEL, *TRACK) else "比例"
        coordinate = "里程（m）" if item["kind"] in TRACK else "时间（s）"
        lines.append(f"已知注入 {LABELS[item['kind']]} · {item['target']} · 幅值 {item['magnitude']:g} {unit} "
                     f"· {coordinate} {item['start']:g}–{item['start'] + item['length']:g}")
    output = BytesIO()
    SimpleDocTemplate(output).build([Paragraph("RailVehicle-Lab 车辆—轨道耦合诊断", title),
                                     *(Paragraph(escape(line), body) for line in lines)])
    return output.getvalue()


def _input(kind):
    st.markdown(f"**{LABELS[kind]}**")
    if kind in TRACK:
        choices = ("center",) if kind == "alignment_bump" else ("both", "left", "right")
        labels = {"center": "轨道中心线", "both": "双轨", "left": "左轨", "right": "右轨"}
        magnitude, start, length = (1., 12., 5.)
    elif kind in WHEEL:
        choices, labels = WHEELS, dict(zip(WHEELS, (f"第{key[0]}轴{'左轮' if key[-1]=='L' else '右轮'}"
                                                   for key in WHEELS), strict=True))
        magnitude, start, length = (.18, .35, 2.)
    else:
        choices, labels = MOUNTS, MOUNT_NAMES
        magnitude, start, length = (20. if kind == "stiffness_loss" else 50., .35, 2.)
    a, b, c, d = st.columns(4)
    target = a.selectbox("注入位置", choices, format_func=labels.get, key=f"xiv_target_{kind}")
    percent = kind not in (*TRACK, *WHEEL)
    maximum = 100. if kind == "damping_loss" else 30. if percent else 8. if kind in TRACK else 1.
    magnitude = b.number_input("幅值（%）" if percent else "幅值（mm）", 1. if percent else .01, maximum,
                               magnitude, key=f"xiv_mag_{kind}")
    start = c.number_input("起点里程（m）" if kind in TRACK else "开始时间（s）",
                           0., 400. if kind in TRACK else 7., start, key=f"xiv_from_{kind}")
    length = d.number_input("区段长度（m）" if kind in TRACK else "作用时长（s）",
                            .6 if kind in TRACK else .15, 80. if kind in TRACK else 8., length, key=f"xiv_len_{kind}")
    order = st.number_input("周期数或阶次", 2, 12, 3, key=f"xiv_order_{kind}") if kind in ("polygon", "vertical_wave") else 3
    return kind, target, magnitude / (100 if percent else 1000), start, length, order


def _render_results(nominal, result, report):
    st.subheader("候选解释")
    st.info(f"{DECISIONS[report['decision']]} · {report['reason']}")
    st.caption(f"工程严重度未验证 · 证据 {report['evidence_id']}")
    st.dataframe([{"候选": DECISIONS[row["class"]], "相对残差": row["relative_residual"], "幅值拟合系数": row["scale"],
                   "一致测点": _names(row["supports"]), "偏差测点": _names(row["contradicts"]),
                   "模板证据": row["template_evidence"]} for row in report["candidates"]], hide_index=True)
    if report["decision"] == "uncertain" and report["candidates"]:
        st.caption("待区分的候选：" + "、".join(DECISIONS[row["class"]] for row in report["candidates"][:2]))
    if report["scenario"]:
        st.caption("已知注入位置：" + "、".join(f"{LABELS[item['kind']]} {item['target']} ({item['start']:g})"
                                              for item in report["scenario"]))
    st.caption("仅在超过检出下限时列出测点。按通道残差占响应范数的比例筛选偏差测点（≥10%），每类最多两个。")
    channel = st.selectbox("对照信号通道", CHANNELS, index=1, format_func=CHANNEL_LABELS.get)
    data = features(nominal, result, channel)
    unit = "mm" if channel.endswith("_mm") else "m/s²"
    lag = data["rear_lag_s"]
    delay = f"{lag:+.4g} s（正值为后架滞后）" if lag is not None else "未定义"
    if len(data["lag_candidates_s"]) > 1:
        delay = f"{len(data['lag_candidates_s'])} 个等强相关峰，时延不唯一"
    kurtosis = f"{data['kurtosis']:.4g}" if data["kurtosis"] is not None else "未定义"
    st.caption(f"残差 RMS {data['rms']:.5g} {unit} · 峰值 {data['peak']:.5g} {unit} · 峭度 {kurtosis}")
    st.caption(f"前后构架垂向加速度残差 · 相关峰时延 {delay}")
    view = st.segmented_control("振动特征", ("时域", "FFT", "时频", "包络谱", "阶次", "相干性"), default="时域")
    chart = go.Figure()
    if view == "时频":
        chart.add_heatmap(x=data["stft_s"], y=data["stft_hz"], z=data["stft"], colorbar={"title": unit})
        x_label, y_label = "时间（s）", "频率（Hz）"
    else:
        keys = {"时域": ("time_s", "response", "时间（s）"), "FFT": ("frequency_hz", "fft", "频率（Hz）"),
                "包络谱": ("frequency_hz", "envelope", "频率（Hz）"), "阶次": ("order", "fft", "等效旋转阶次"),
                "相干性": ("coherence_hz", "coherence", "频率（Hz）")}
        x_key, y_key, x_label = keys[view or "时域"]
        chart.add_scatter(x=data[x_key], y=data[y_key], mode="lines")
        y_label = "前后构架相干性" if view == "相干性" else unit
    chart.update_layout(height=300, xaxis_title=x_label, yaxis_title=y_label)
    if view == "相干性" and not len(data["coherence"]):
        st.info("前后构架残差缺少变化或不足两个有效分段，无法估计相干性。")
    else:
        plot_chart(chart, key="xiv_features", synthetic=True)
    if st.toggle("显示名义与注入双视窗"):
        from rail_vehicle.pages.wheelrail_lab import _viewer

        focus = {"suspension": "front_secondary", "wheel": "front_wheel"}.get(report["decision"], "vehicle")
        _viewer(nominal, "xiv_pair", result, initial_focus=focus)
        st.caption("三维橙色路标显示已知轨道注入区段中心。回放使用求解时间轴和接触力。")
    a, b, c = st.columns(3)
    a.download_button("下载溯源 JSON", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
                      "fault-diagnostics.json", "application/json", on_click="ignore")
    b.download_button("下载诊断 PDF", diagnostic_pdf(report), "fault-diagnostics.pdf", "application/pdf", on_click="ignore")
    c.button("在 AI 助手中复核溯源证据", on_click=navigate, args=(COPILOT,), kwargs={"cp_fault_diagnostic": report})


def _inverse():
    st.caption("估计预先声明的两个轨道基底幅值。使用独立求解器产生合成目标，评估加速度噪声和质量失配。")
    if st.button("批准并运行合成轨道反演", type="primary"):
        with st.spinner("运行六次 31 自由度求解"):
            try:
                st.session_state["xiv_inverse"] = inversion_study(solve=_solve)
            except ValueError as error:
                st.error(str(error))
    if report := st.session_state.get("xiv_inverse"):
        chart = go.Figure()
        chart.add_scatter(x=report["track_s_m"], y=report["truth_mm"][0], name="左轨已知注入")
        for row in report["controls"]:
            chart.add_scatter(x=report["track_s_m"], y=row["estimated_mm"][0], name=f"噪声 {row['noise_m_s2']:g} m/s²")
        chart.update_layout(height=320, xaxis_title="轨道里程（m）", yaxis_title="高低扰动（mm）")
        plot_chart(chart, key="xiv_inverse_chart", synthetic=True)
        st.dataframe([{"噪声标准差（m/s²）": row["noise_m_s2"], "双轨轮廓 RMSE（mm）": row["profile_rmse_mm"],
                       "基底幅值（mm）": row["amplitudes_mm"]} for row in report["controls"]], hide_index=True)
        st.caption(f"车体质量偏大 10% 时双轨轮廓 RMSE {report['increased_mass_profile_rmse_mm']:.5g} mm")
        st.download_button("下载反演证据 JSON", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
                           "track-inversion.json", "application/json", on_click="ignore")


def render():
    page_title("车辆—轨道故障诊断", "合成注入、候选溯源和轨道反演研究。", primary=True)
    st.info("仅用于合成验证与科研教学。证据不足时保留不确定，工程严重度需独立验证。")
    scope = st.segmented_control("研究工具", ("故障注入与溯源", "轨道反演"), default="故障注入与溯源")
    if scope == "轨道反演":
        _inverse()
        return
    kinds = st.multiselect("注入类型", KINDS, default=("vertical_bump",), max_selections=4, format_func=LABELS.get)
    with st.form("xiv_experiment"):
        speed = st.number_input("速度（m/s）", 15., 30., 20.)
        settings = tuple(_input(kind) for kind in kinds)
        st.caption("提交将启动名义、注入与四类参考模板，最多六次求解。候选模板参数独立于待判工况。")
        approve = st.form_submit_button("批准并运行溯源试验", type="primary")
    if approve:
        st.session_state.pop("xiv_result", None)
        try:
            faults = tuple(Fault(*spec) for spec in settings)
            base = WheelRailCase(speed_m_s=speed)
            case = replace(base, faults=faults)
            with st.spinner("运行受控轮轨求解和候选对照"):
                baseline, actual = _solve(base), _solve(case)
                report = diagnose(baseline, actual, assemble_library(base, _solve))
                report["scenario"] = [asdict(fault) for fault in faults]
                report["scenario_config"] = case_config(case)
                st.session_state["xiv_result"] = baseline, actual, report
        except ValueError as error:
            st.error(str(error))
    if saved := st.session_state.get("xiv_result"):
        _render_results(*saved)
