"""Suspension degradation, benchtop identification and synthetic maintenance research."""

import json

import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.prognostics import LEVELS, bench_study, evidence_id, operating_controls, plans, solve_scenario, synthetic_life_study
from rail_vehicle.ui import COPILOT, navigate, page_title, plot_chart


MODES = {"primary_stiffness": "一系垂向刚度", "primary_damping": "一系垂向阻尼", "secondary_stiffness": "二系空气弹簧等效垂向刚度",
         "secondary_damping": "二系垂向阻尼", "asymmetric": "右侧二系刚度与阻尼", "joint": "一系与二系联合变化"}
STAGES = {"nominal": "名义", "light": "轻度研究", "moderate": "中度研究", "severe": "严重研究",
          "speed_control": "仅改变速度", "load_control": "仅改变载荷", "route_control": "仅改变线路"}
METRICS = {"body_y_rms_m_s2": "车体横向 RMS（m/s²）", "body_z_rms_m_s2": "车体垂向 RMS（m/s²）",
           "roll_peak_mrad": "侧滚峰值（mrad）", "primary_travel_peak_mm": "一系最大增量行程（mm）",
           "secondary_travel_peak_mm": "二系最大增量行程（mm）", "wheel_normal_min_kn": "最小轮轨法向力（kN）",
           "wheel_unloading": "相对静态轮重最大减载率", "tread_lateral_peak_kn": "踏面横向力峰值（kN）"}


@st.cache_data(max_entries=12, show_spinner=False)
def _solve(case):
    return solve_scenario(case)


def _report_pdf(report):
    from io import BytesIO
    from xml.sax.saxutils import escape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from rail_vehicle.analysis_report import _font_names

    output = BytesIO()
    regular, bold = _font_names()
    title = ParagraphStyle("title", fontName=bold, fontSize=16, leading=23, wordWrap="CJK")
    body = ParagraphStyle("body", fontName=regular, fontSize=10, leading=15, wordWrap="CJK", spaceAfter=4)
    lines = [report["evidence_id"], "科研教学研究。模型参数、台架样本与寿命轨迹为合成或教学条件。",
             "数据不足以用于实车健康评级、检修指令或寿命承诺。"]
    if study := report.get("dynamics"):
        lines.append("31 自由度整车对照")
        for row in study:
            lines.append(f"{row['label']} · {row.get('solver_evidence', row.get('reason', ''))}")
            for key, label in METRICS.items():
                if "metrics" in row:
                    lines.append(f"{label.replace('²', '^2')}　{row['metrics'][key]:.6g}")
    if bench := report.get("bench"):
        low, high = bench["noisy_fit"]["conditional_ci95"][1]
        lines.extend(("同步台架信号辨识", bench["evidence_id"],
                      f"刚度 {bench['noisy_fit']['stiffness_n_m']:.5g} N/m，阻尼 {bench['noisy_fit']['damping_ns_m']:.5g} N·s/m",
                      f"阻尼条件 95% 区间 {low:.6g} 至 {high:.6g} N·s/m",
                      f"独立激励 RMSE {bench['independent_input_rmse_m_s2']['noisy']:.5g} m/s^2",
                      f"质量偏大 15% 时 RMSE {bench['independent_input_rmse_m_s2']['mass_plus_15pct']:.5g} m/s^2"))
    if life := report.get("life"):
        lines.extend(("合成轨迹阈值外推", life["evidence_id"]))
        for row in life["scenarios"]:
            quantiles = " / ".join("超出观察期" if value is None else f"{value:.3g}" for value in row["q05_q50_q95_cycles"])
            lines.append(f"阈值 {row['threshold']:.0%} · 教学周期 q05 / q50 / q95 为 {quantiles}")
    SimpleDocTemplate(output).build([Paragraph("RailVehicle-Lab 悬挂健康研究报告", title),
                                     *(Paragraph(escape(line), body) for line in lines)])
    return output.getvalue()


def _dynamics():
    with st.form("prognostics_parameters"):
        mode = st.selectbox("退化参数", tuple(MODES), format_func=MODES.get, index=3)
        level = st.selectbox("教学退化程度", tuple(LEVELS), index=2, format_func=STAGES.get)
        a, b, c = st.columns(3)
        speed = a.number_input("模型速度（m/s）", 5., 55., 20.)
        load = b.number_input("车体质量倍率", .8, 1.4, 1., step=.05)
        track = c.selectbox("线路", ("curve", "straight"), format_func={"curve": "曲线", "straight": "直线"}.get)
        sweep = st.checkbox("逐级扫描四组工况")
        controls = st.checkbox("追加速度、载荷和线路单因素对照")
        queued = st.form_submit_button("运行整车对照", type="primary")
    if queued:
        st.session_state.pop("prognostics_dynamic", None)
        progress = st.progress(0., text="准备实验队列")
        try:
            queue = plans(mode, level, speed, load, track, sweep)
            if controls:
                queue.extend(operating_controls(mode, speed, load, track))
            records, solutions = [], {}
            for index, (stage, case, changes) in enumerate(queue, 1):
                progress.progress((index - 1) / len(queue), text=f"求解 {STAGES[stage]} · {index}/{len(queue)}")
                row, response = _solve(case)
                records.append({"label": STAGES[stage], "level": stage, "mode": mode, "changes": changes, **row})
                if response is not None:
                    solutions[stage] = response
            st.session_state["prognostics_dynamic"] = records, solutions
        except ValueError as error:
            st.error(str(error))
        finally:
            progress.empty()
    if saved := st.session_state.get("prognostics_dynamic"):
        records, solutions = saved
        st.caption(f"当前结果 · {MODES[records[0]['mode']]}。增长率为居中直线静平衡附近的切线指标。")
        st.dataframe([{"工况": row["label"], **{label: row.get("metrics", {}).get(key) for key, label in METRICS.items()},
                       "切线增长率（1/s）": row.get("straight_tangent_growth_per_s"),
                       "求解证据或拒绝原因": row.get("solver_evidence", row.get("reason"))}
                      for row in records], hide_index=True)
        if "metrics" in records[0] and any(row["level"].endswith("_control") for row in records):
            st.caption("相对名义工况的响应差值可用于比较工况和退化的影响量级。")
            baseline = records[0]["metrics"]
            st.dataframe([{"工况": row["label"], **{label: row["metrics"][key] - baseline[key] for key, label in METRICS.items()}}
                          for row in records[1:] if "metrics" in row], hide_index=True)
        with st.expander("参数变化与单位"):
            st.caption("刚度单位 N/m，线性阻尼单位 N·s/m。保留率为工况参数除以同载荷名义参数。")
            st.json({row["label"]: row["changes"] for row in records})
        alternatives = tuple(stage for stage in solutions if stage != "nominal" and not stage.endswith("_control"))
        if "nominal" in solutions and alternatives and st.toggle("打开双视窗同步回放"):
            from rail_vehicle.pages.wheelrail_lab import _viewer

            selected = st.selectbox("对照解", alternatives, format_func=STAGES.get)
            _viewer(solutions["nominal"], "prognostics_pair", solutions[selected])


def _bench_panel():
    st.caption("用已知受力、位移、速度、加速度和质量研究局部等效刚度与阻尼。输入为合成同步台架信号。")
    with st.form("prognostics_bench_inputs"):
        retention = st.slider("设定阻尼保留率", .65, 1., .8, step=.01)
        noise = st.slider("加速度噪声标准差（m/s²）", 0., .5, .08, step=.01)
        run = st.form_submit_button("运行辨识与独立复核")
    if run:
        st.session_state.pop("prognostics_bench", None)
        try:
            st.session_state["prognostics_bench"] = bench_study(retention, noise)
        except ValueError as error:
            st.error(str(error))
    if result := st.session_state.get("prognostics_bench"):
        st.caption(result["evidence_id"])
        st.dataframe([{"工况": title, "刚度（N/m）": result[key]["stiffness_n_m"],
                       "阻尼（N·s/m）": result[key]["damping_ns_m"],
                       "独立激励 RMSE（m/s²）": result["independent_input_rmse_m_s2"][label]}
                      for title, key, label in (("无噪声", "clean_fit", "clean"), ("含噪声", "noisy_fit", "noisy"),
                                                 ("声明质量偏大 15%", "wrong_mass_fit", "mass_plus_15pct"))], hide_index=True)
        st.metric("等效阻尼保留率估计", f"{result['damping_retention_estimate']:.1%}")
        intervals = result["noisy_fit"]["conditional_ci95"]
        st.caption(f"刚度条件 95% 区间 {intervals[0][0]:,.0f}–{intervals[0][1]:,.0f} N/m · "
                   f"阻尼条件 95% 区间 {intervals[1][0]:,.0f}–{intervals[1][1]:,.0f} N·s/m")
        st.caption("保留率仅使用阻尼辨识值 / 名义阻尼，单指标权重 100%。置信区间以质量及其余输入准确为前提。")
        windows = result["windows"]
        chart = go.Figure(go.Scatter(x=[row["end_s"] for row in windows], y=[row["damping_ns_m"] for row in windows],
                                     error_y={"array": [row["conditional_ci95"][1][1] - row["damping_ns_m"] for row in windows]},
                                     mode="lines+markers"))
        chart.update_layout(xaxis_title="辨识窗终点（s）", yaxis_title="等效阻尼（N·s/m）", height=310)
        plot_chart(chart, key="prognostics_bench_chart", synthetic=True)


def _life_panel():
    st.caption("对合成参数轨迹外推。阈值是教学情景，单位为抽象周期。")
    if st.button("运行合成寿命研究"):
        st.session_state["prognostics_life"] = synthetic_life_study()
    if result := st.session_state.get("prognostics_life"):
        k = result["forecast_cycles"]
        low, middle, high = result["forecast_quantiles"]
        chart = go.Figure()
        chart.add_scatter(x=k, y=low, line={"width": 0}, showlegend=False)
        chart.add_scatter(x=k, y=high, line={"width": 0}, fill="tonexty", name="90% 参数均值区间")
        chart.add_scatter(x=k, y=middle, name="中位趋势")
        chart.add_scatter(x=result["history_cycles"], y=result["observations"], mode="markers", name="合成观测")
        chart.update_layout(xaxis_title="教学周期", yaxis_title="参数保留比例", height=325)
        plot_chart(chart, key="prognostics_life_chart", synthetic=True)
        st.dataframe([{"教学阈值": row["threshold"], "20 周期内越阈样本比例": row["horizon_crossing_fraction"],
                       "到阈值周期 q05 / q50 / q95": " / ".join("超出观察期" if x is None else f"{x:.2f}"
                                                                 for x in row["q05_q50_q95_cycles"])}
                      for row in result["scenarios"]], hide_index=True)


def render():
    page_title("悬挂健康研究", "受控退化、同步台架辨识与合成趋势外推。", primary=True)
    st.info("当前工作台使用教学模型和合成数据。实车健康等级、检修建议和剩余寿命需独立数据验证。")
    section = st.segmented_control("悬挂研究工具", ("整车对照", "台架辨识", "合成寿命"), default="整车对照")
    if section:
        {"整车对照": _dynamics, "台架辨识": _bench_panel, "合成寿命": _life_panel}[section]()
    state = st.session_state
    summary = {"dynamics": state.get("prognostics_dynamic", (None,))[0], "bench": state.get("prognostics_bench"),
               "life": state.get("prognostics_life")}
    if any(summary.values()):
        report = {"evidence_id": evidence_id(summary), **summary}
        a, b, c = st.columns(3)
        a.download_button("下载研究证据 JSON", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
                          "suspension-study.json", "application/json", on_click="ignore")
        b.download_button("下载维护研究 PDF", _report_pdf(report), "suspension-study.pdf", "application/pdf", on_click="ignore")
        c.button("在 AI 助手中查看研究证据", on_click=navigate, args=(COPILOT,), kwargs={"cp_prognostics": report})
