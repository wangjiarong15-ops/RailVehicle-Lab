"""Local evidence-first vehicle condition workflow."""

import json

import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.condition_monitor import analyze_condition, evaluate_labels, simulation_cases
from rail_vehicle.measurement_lab import SOURCE_LABELS, analyze_measurement, load_measurement, measurement_pdf
from rail_vehicle.ml_anomaly import MLUnavailableError
from rail_vehicle.pages.recording_picker import select_pair
from rail_vehicle.recordings import remember
from rail_vehicle.ui import COPILOT, navigate, page_title, plot_chart
from rail_vehicle.vibration import VibrationUnavailableError


GROUPS = {"both": "两种方法标记", "robust_only": "仅稳健阈值", "forest_only": "仅 Isolation Forest", "neither": "未标记"}
CASES = {"nominal": "仿真基线", "secondary_stiffness_70pct": "二系横向刚度 70%",
         "secondary_damping_70pct": "二系横向阻尼 70%", "track_lateral_150pct": "横向线路激励 150%",
         "contact_friction_70pct": "踏面摩擦系数 70%", "different_speed": "运行速度 80%"}


def _load_pair():
    with st.form("condition_upload"):
        reference, target = st.columns(2)
        files = []
        for col, label in ((reference, "参考"), (target, "待监测")):
            files.append((col.file_uploader(f"{label} CSV", type="csv", max_upload_size=16),
                          col.file_uploader(f"{label}来源 JSON", type="json", max_upload_size=1)))
        submitted = st.form_submit_button("登记两个独立批次")
    if submitted:
        try:
            if any(not csv_file or not meta or meta.size > 32_768 for csv_file, meta in files):
                raise ValueError("请提供两份 CSV 和各自的来源清单（每份 JSON 至多 32 KiB）。")
            remember(st.session_state, *(
                load_measurement(csv_file.getvalue(), json.loads(meta.getvalue())) for csv_file, meta in files
            ))
        except (ValueError, VibrationUnavailableError) as error:
            st.error(str(error))



def _review_window(target, result, window):
    channels = result["settings"]["channels"]
    first, last = max(0, window["start"] - 50), min(len(target["time_s"]), window["stop"] + 50)
    sample = st.slider("回放样本", first + 1, last, window["start"] + 1, key=f"condition_cursor_{window['evidence_id']}") - 1
    time = target["time_s"]
    figure = go.Figure()
    for channel in channels:
        figure.add_scatter(x=time[first:last], y=target["channels"][channel][first:last], name=channel,
                           mode="lines", connectgaps=False)
    # Large malformed clock windows are excluded upstream; valid windows retain raw relative times.
    figure.add_vrect(x0=window["time_s"][0], x1=window["time_s"][1], opacity=0.16, line_width=0, fillcolor="#f59e0b")
    figure.add_vline(x=float(time[sample]), line_dash="dot", line_color="#14b8a6")
    figure.update_layout(xaxis_title="记录相对时间（s）", yaxis_title="原始加速度（m/s²）", height=315)
    plot_chart(figure, key="condition_wave", synthetic=target["manifest"].get("source_kind") == "synthetic")
    st.caption(f"原始 CSV 第 {target['source_lines'][sample]} 行 · {time[sample]:.6f} s")
    if st.toggle("观察转向架结构", key="condition_structure"):
        from rail_vehicle.bogie import PARTS
        from rail_vehicle.bogie_viewer import render_webgl, webgl_available
        from rail_vehicle.replay import ReplayState

        st.info("波形使用文件时钟。当前模型提供静态结构参考，来源清单没有可核验的实车安装坐标。")
        focus = st.selectbox("手动查看结构", ("完整转向架", "轴箱", "构架", "一系悬挂", "二系悬挂"))
        if webgl_available():
            render_webgl(mode="正常运行", phase=0, state=ReplayState(), visible=PARTS,
                         highlight=() if focus == "完整转向架" else (focus,), view="整体视图", focus=None,
                         labels=False, rails=True, exploded=False, spread=0, camera_revision=0,
                         continuous=False, height=450, key="condition_static", compact_toolbar=True)
        else:
            st.info("三维资源当前不可用，波形和证据仍可查阅。")
    channel = st.selectbox("报告波形通道", channels)
    state = {"window": window, "settings": result["settings"], "quality": result["quality"],
             "hypotheses": result["hypotheses"], "summary": result["summary"]}
    st.session_state["condition_review"] = state
    st.button("交给 AI 助手复核", on_click=navigate, args=(COPILOT,), kwargs={"cp_condition_review": state})
    notes = (
        f"监测窗口证据 {window['evidence_id']} · {GROUPS[window['group']]}",
        f"方法 {result['settings']['method']}：分窗去均值 RMS、稳健阈值与 Isolation Forest。",
        f"参考批次 {result['settings']['reference']['title']} · SHA-256 {result['settings']['reference']['sha256']}",
        f"参考有效窗 {result['reference_quality']['valid']} · 目标有效窗 {result['quality']['valid']}"
        f" · 目标剔除窗 {result['quality']['excluded']}",
        f"稳健分数 {window['robust_score']:.6g} · Isolation Forest 分数 {window['forest_score']:.6g}",
        *result["comparability"],
        *result["hypotheses"].values(),
    )
    record = analyze_measurement(target, channel, window["start"], window["stop"])
    st.download_button("下载状态分析 PDF", measurement_pdf(record, report_title="RailVehicle-Lab 状态分析报告",
                       extra_notes=notes), "condition-report.pdf", "application/pdf", on_click="ignore")


def _result(target, result):
    columns = st.columns(4)
    for column, (group, label) in zip(columns, GROUPS.items(), strict=True):
        column.metric(label, result["summary"][group])
    for col, label, quality in zip(st.columns(2), ("参考", "目标"), (result["reference_quality"], result["quality"])):
        col.caption(f"{label} · {quality['hz']:.5g} Hz · 有效 {quality['valid']} 窗 · 剔除 {quality['excluded']} 窗"
                   f" · 未成窗尾部 {quality['tail_rows']} 行 · 重复时刻 {quality['duplicate_times']}"
                   f" · 倒序 {quality['reversals']} · 缺测 {sum(quality['missing_by_channel'].values())} 项")
    if result["comparability"]:
        st.warning(" · ".join(result["comparability"]) + "。仅比较振动特征，部件状态未知。")
    st.text(f"参考工况 {result['settings']['reference']['condition']}\n待监测工况 {result['settings']['target']['condition']}")
    windows = result["windows"]
    valid = [row for row in windows if "group" in row]
    flagged = [row for row in valid if row["group"] != "neither"]
    time = [row["time_s"][0] for row in windows]
    figure = go.Figure()
    for index, channel in enumerate(result["settings"]["channels"]):
        figure.add_scatter(x=time, y=[row["rms"][index] if "rms" in row else None for row in windows],
                           mode="lines+markers", name=channel, connectgaps=False)
    if flagged:
        figure.add_scatter(x=[row["time_s"][0] for row in flagged], y=[max(row["rms"]) for row in flagged],
                           mode="markers", name="标记窗口的通道最大值", marker={"symbol": "diamond-open", "color": "#f59e0b"})
    figure.update_layout(height=300, yaxis_title="去均值 RMS（m/s²）", xaxis_title="记录相对时间（s）")
    plot_chart(figure, key="condition_trend", synthetic=target["manifest"].get("source_kind") == "synthetic")
    if result["correlations"]:
        with st.expander("窗口 RMS 通道相关性"):
            st.write(result["correlations"])
            st.caption("相关性来自同一时钟的有效窗口，可用于比较趋势。")
    with st.expander("评分参数与运行耗时"):
        st.write({key: value for key, value in result.items() if key not in ("windows", "hypotheses")})
        labels = st.file_uploader("可选独立复核标签 JSON", type="json", max_upload_size=1, key="condition_label_file")
        if labels is not None:
            try:
                review = evaluate_labels(result, json.loads(labels.getvalue()))
                st.caption(f"标签来源 {review['source']} · 已标注有效窗口 {review['n']}。")
                st.dataframe(review["methods"])
            except ValueError as error:
                st.error(str(error))
        else:
            st.caption("当前缺少独立标签，准确率、精确率、召回率和 F1 暂不计算。")
    st.download_button("下载检测证据 JSON", json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
                       "condition-evidence.json", "application/json", on_click="ignore")
    if not flagged:
        st.info("当前设置下没有标记窗口。可选取有效窗口复核波形。")
    options = flagged or valid
    by_id = {row["evidence_id"]: row for row in options}
    event = st.selectbox("证据时间轴", tuple(by_id), format_func=lambda item: (
        f"{by_id[item]['time_s'][0]:.3f}–{by_id[item]['time_s'][1]:.3f} s · "
        f"CSV {by_id[item]['rows'][0]}–{by_id[item]['rows'][1]} 行 · {GROUPS[by_id[item]['group']]}"))
    with st.expander("可能解释与复核建议"):
        for statement in result["hypotheses"].values():
            st.caption(statement)
    _review_window(target, result, by_id[event])


def render_simulation(prefix):
    with st.expander("31 自由度教学对照"):
        st.caption("每次仅改变一个参数。模型使用独立仿真时钟，结果供假设复核。")
        speed = st.number_input("基线速度（m/s）", 6.25, 55.0, 20.0, key=f"{prefix}_speed")
        key = f"{prefix}_cases"
        if st.button("运行六组受控仿真", key=f"{prefix}_run"):
            st.session_state.pop(key, None)
            with st.spinner("正在运行 31 自由度求解器"):
                try:
                    st.session_state[key] = (speed, simulation_cases(speed))
                except (ValueError, RuntimeError) as error:
                    st.error(str(error))
        if (saved := st.session_state.get(key)) and saved[0] == speed:
            cases = saved[1]
            st.dataframe([{"工况": CASES[name], "横向去均值 RMS（m/s²）": row.get("rms_m_s2"),
                           "求解证据或拒绝原因": row.get("evidence_id", row.get("reason"))}
                          for name, row in cases.items()], hide_index=True)
            export = {name: {key: value for key, value in row.items() if key != "solution"} for name, row in cases.items()}
            st.download_button("下载仿真案例 JSON", json.dumps(export, ensure_ascii=False, indent=2, allow_nan=False),
                               "condition-simulation.json", "application/json", on_click="ignore")
            candidates = [name for name in CASES if name != "nominal" and cases[name]["status"] == "computed"]
            if candidates and cases["nominal"]["status"] == "computed" and st.toggle(
                "显示双视窗仿真对比", key=f"{prefix}_viewer"
            ):
                from rail_vehicle.pages.wheelrail_lab import _viewer

                other = st.selectbox("对照工况", candidates, format_func=CASES.get, key=f"{prefix}_other")
                _viewer(cases["nominal"]["solution"], f"{prefix}_pair", cases[other]["solution"])


def render():
    page_title("车辆状态监测", "在独立参考行程上建立振动基线，核查目标行程的偏离窗口。", primary=True)
    st.session_state.pop("condition_review", None)
    if not (pair := select_pair(_load_pair)):
        return
    reference, target = pair
    kinds = [row["manifest"].get("source_kind", "unknown") for row in pair]
    if "synthetic" in kinds:
        st.warning("含合成演示数据 · 非实际测量")
    else:
        st.caption("离线对照 · 参考 / 目标来源　" + " / ".join(SOURCE_LABELS[k] for k in kinds))
    common = [channel for channel in target["channels"] if channel in reference["channels"]]
    with st.form("condition_settings", border=False):
        left, right, run = st.columns([3, 1, 1], vertical_alignment="bottom")
        channels = left.multiselect("同步监测通道", common, default=common)
        seconds = right.number_input("窗口长度（秒）", 0.5, 8.0, 1.0, step=0.5)
        with run:
            analyze = st.form_submit_button("运行状态筛查", type="primary", width="stretch")
    if analyze:
        for key in ("condition_result", "condition_review", "cp_condition_review", "cp_condition_inspection"):
            st.session_state.pop(key, None)
        try:
            st.session_state["condition_result"] = analyze_condition(reference, target, channels, seconds)
        except (MLUnavailableError, ValueError) as error:
            st.error(str(error))
    if result := st.session_state.get("condition_result"):
        _result(target, result)
    render_simulation("condition")
