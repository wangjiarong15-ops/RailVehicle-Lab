"""Local virtual-sensor lab with recoverable simulated capture and measured-file replay."""

from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from time import monotonic

import numpy as np
import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.bogie import PARTS
from rail_vehicle.bogie_viewer import render_webgl, webgl_available
from rail_vehicle.fault_injection import Fault
from rail_vehicle.nonlinear_vehicle import WheelRailCase, run_vehicle
from rail_vehicle.replay import ReplayState
from rail_vehicle.ui import COPILOT, navigate, page_title, plot_chart
from rail_vehicle.virtual_sensors import (ESTIMATOR, HZ, LAYOUTS, SENSORS, TEACHING_RMSE_LIMITS, Replay,
                                         Sensor, assess_layouts, cheapest_teaching_layout, digest, observability,
                                         read_recording, recording, reference_values, score, virtual_packets)
from rail_vehicle.wheel_track import template
from rail_vehicle.wheelrail_playback import playback


LAYOUT_LABELS = {"inertial": "惯性传感器", "pose": "姿态与轮对", "full": "完整虚拟布置", "lean": "估计通道布置"}
OUTPUTS = {"body_y": ("车体相对横移", "m", "body_lateral"),
           "body_roll": ("车体相对轨面侧滚", "rad", "body_inclinometer"),
           "wheel_y": ("第一轮对相对横移", "m", "wheel_lateral"),
           "primary_z": ("前左一系增量行程", "m", "primary_travel"),
           "secondary_z": ("前左二系增量行程", "m", "secondary_travel"),
           "normal_force": ("第一轴左轮法向力", "N", "vertical_force"),
           "lateral_force": ("第一轴左轮横向力", "N", "lateral_force")}
PLACEMENTS = {"车体": (0, 0., 1.1, .8), "第一轮对": (3, 0., .0, .1),
              "前构架左一系": (1, 1.0, 1.2, -.07), "前构架左二系": (1, 0., 1.16, .28),
              "前轮对轴端": (3, 0., 1.05, .02), "首轴": (3, 0., 0., -.3),
              "第一轮对左侧等效接触点": (3, 0., .75, -.42)}


@st.cache_data(max_entries=6, show_spinner=False)
def _solve(case, accuracy):
    return run_vehicle(case, accuracy=accuracy)


def _setup():
    with st.form("xv_parameters"):
        a, b, c = st.columns(3)
        layout = a.selectbox("传感器布置", tuple(LAYOUTS), index=2, format_func=LAYOUT_LABELS.get)
        rate = b.selectbox("采样频率（Hz）", (20, 25, 50, 100), index=2)
        delay = c.number_input("到达延迟（ms）", 0, 500, 40, step=10)
        a, b, c = st.columns(3)
        speed = a.number_input("速度（m/s）", 15., 32., 20.)
        radius = b.number_input("曲线半径（m）", 150., 1300., 450.)
        amplitude = c.number_input("左轨高低激励（mm）", .2, 4., 1.5)
        a, b, c = st.columns(3)
        noise = a.number_input("测量噪声倍率", .05, 10., 1., step=.1)
        drift = b.number_input("零点漂移（每秒噪声标准差）", 0., 5., 0., step=.1)
        dropout = c.number_input("随机丢样比例", 0., .9, 0., step=.02)
        failed = st.selectbox("模拟失效通道（1.5 s 后）", ("无", *SENSORS))
        compound = st.checkbox("叠加悬挂阻尼下降与局部高低扰动")
        submitted = st.form_submit_button("生成独立仿真与虚拟观测", type="primary")
    if submitted:
        try:
            base = WheelRailCase(speed_m_s=speed, route=template("curve", radius_m=radius, left=amplitude/1000))
            faults = (Fault("damping_loss", "secondary_left", .30, .4, 1.9),
                      Fault("vertical_bump", "both", .00065, 11., 4.)) if compound else ()
            if failed != "无" and failed not in LAYOUTS[layout]:
                raise ValueError("请选择当前布置中已登记的失效通道。")
            specs = tuple(Sensor(name, rate, noise, drift, delay//10, 150 if failed == name else None, dropout)
                          for name in LAYOUTS[layout])
            with st.spinner("计算独立 RK45 验证真值"):
                solution = _solve(replace(base, faults=faults), "independent")
            truth = reference_values(solution)
            end = len(solution["time_s"]) - 1
            packets = virtual_packets(truth, specs, seed=2026)
            _bind(Replay(specs, packets, end, "simulated"), solution=solution, truth=truth, base=base, seed=2026)
        except ValueError as error:
            st.error(str(error))
    with st.expander("导入历史或外部记录"):
        st.caption("使用 100 Hz 基准时间戳的传感器 JSONL。导入记录按其声明展示，不提供仿真真值评分。")
        file = st.file_uploader("传感器 JSONL", type=["jsonl"], max_upload_size=2, key="xv_packet_file")
        if st.button("载入历史记录", disabled=file is None):
            try:
                _bind(Replay(*read_recording(file.getvalue())))
            except ValueError as error:
                st.error(str(error))


def _bind(replay, **reference):
    state = st.session_state
    state["xv_session"] = {"replay": replay, **reference}
    for key in ("xv_running", "xv_layouts", "xv_scene"):
        state.pop(key, None)


def _chart(rows, group):
    label, unit, source = OUTPUTS[group]
    window = rows[-160:]
    x = [row["tick"]/HZ for row in window]
    values = [row["estimates"][group]["value"] for row in window]
    bounds = [(None, None) if value is None else (value - 1.96*row["estimates"][group]["sigma"],
                                                  value + 1.96*row["estimates"][group]["sigma"])
              for row, value in zip(window, values, strict=True)]
    chart = go.Figure()
    chart.add_scatter(x=x, y=[pair[0] for pair in bounds], mode="lines", line={"width":0}, showlegend=False)
    chart.add_scatter(x=x, y=[pair[1] for pair in bounds], mode="lines", line={"width":0}, fill="tonexty",
                      name="模型条件 95% 区间")
    chart.add_scatter(x=x, y=values, name="因果估计", connectgaps=False)
    chart.add_scatter(x=x, y=[row["observations"].get(source) for row in window], mode="markers", name="传感器观测")
    chart.update_layout(height=300, xaxis_title="采样相对时间（s）", yaxis_title=f"{label}（{unit}）")
    plot_chart(chart, key="xv_live_chart")


def _vibration_chart(rows):
    window = rows[-160:]
    chart = go.Figure()
    for axis in "xyz":
        channel = f"body_accel_{axis}"
        samples = [(row["tick"]/HZ, row["observations"][channel]) for row in window if channel in row["observations"]]
        if samples:
            x, values = zip(*samples)
            chart.add_scatter(x=x, y=values, name=axis.upper(), mode="markers", marker={"size": 4})
    if not chart.data:
        st.info("当前窗口没有按时到达的车体加速度观测。")
        return
    chart.update_layout(height=300, xaxis_title="采样相对时间（s）", yaxis_title="车体观测加速度（m/s²）")
    plot_chart(chart, key="xv_live_chart")
    st.caption("仅显示已收到的三轴观测采样点。空档对应缺测或超出当前接收窗口。")


def _dashboard(replay):
    rows = replay.filter.rows
    if not rows:
        st.info("等待完整的接收窗口。使用步进或模拟实时播放开始估计。")
        return
    last = rows[-1]
    a, b, c = st.columns(3)
    a.metric("已处理采样帧", f"{len(rows)} / {replay.end_tick+1}")
    b.metric("固定重排延迟", f"{1000*replay.filter.lag/HZ:g} ms")
    c.metric("滤波单帧 p95", f"{np.percentile(replay.filter.timings,95):.3f} ms")
    group = st.selectbox("监测量", (*OUTPUTS, "vibration"),
                         format_func=lambda name: "车体三轴振动观测" if name == "vibration" else OUTPUTS[name][0],
                         key="xv_chart_group")
    if group == "vibration":
        _vibration_chart(rows)
    else:
        _chart(rows, group)
    st.caption("估计依赖本地运动模型与在时限内收到的观测。间断区段保留空值。")
    st.dataframe([{"状态": label, "SI 单位": unit, "估计": last["estimates"][name]["value"],
                   "标准差": last["estimates"][name]["sigma"],
                   "状态来源": {"unobservable": "缺少绝对参考", "stale": "参考超时",
                                "updated": "时刻有锚点观测", "predicted": "锚点间预测"}[last["estimates"][name]["status"]]}
                  for name, (label, unit, _) in OUTPUTS.items()], hide_index=True)
    if replay.filter.events:
        with st.expander(f"事件记录 · {len(replay.filter.events)} 条"):
            st.dataframe(replay.filter.events[-50:], hide_index=True)


@st.fragment(run_every=.20)
def _live():
    state = st.session_state
    replay = state["xv_session"]["replay"]
    tick = int((monotonic() - state["xv_origin"]) * HZ)
    if st.button("模拟断连并暂停", key="xv_pause"):
        state["xv_running"] = False
        st.rerun()
    if tick > replay.clock:
        replay.poll(min(100, tick - replay.clock))
    if replay.done:
        state["xv_running"] = False
        st.rerun()
    _dashboard(replay)


def _preview(session, evidence_id):
    if not webgl_available():
        st.info("当前环境缺少 WebGL 资源。")
        return
    observed = session["solution"]
    replay = session["replay"]
    nominal = deepcopy(_solve(session["base"], "standard"))
    q = np.asarray(nominal["q"])
    flags = {}
    for group, column in (("body_y", 0), ("body_roll", 2), ("wheel_y", 15)):
        known = [row["estimates"][group]["value"] is not None for row in replay.filter.rows]
        flags[group] = sum(known)
        for row in replay.filter.rows:
            estimate = row["estimates"][group]["value"]
            if estimate is not None:
                q[row["tick"], column] = estimate
    nominal["q"] = q.tolist()
    payload = playback(observed, nominal)
    # Estimated-side vector values for the two tracked force components use
    # observations-backed state outputs. Missing estimates retain the nominal guide.
    alternate = payload["alternative"]["advanced"]
    for group, key in (("normal_force", "tread_normal_n"), ("lateral_force", "tread_lateral_n")):
        for item in replay.filter.rows:
            estimate = item["estimates"][group]["value"]
            if estimate is not None:
                alternate[key][item["tick"]][0][0] = estimate
    mounts = {SENSORS[spec.name][0] for spec in replay.filter.sensors.values()}
    placement = [PLACEMENTS[name] for name in PLACEMENTS if name in mounts]
    payload["advanced"]["virtual_sensors"] = placement
    alternate["virtual_sensors"] = placement
    payload["parameters"]["alternative"] = evidence_id
    payload["pane_labels"] = ["独立仿真真值", "估计与名义参考"]
    st.caption("左侧为独立仿真真值，右侧为估计与名义几何参考。缺少估计的自由度使用名义参考，覆盖帧数见下表。")
    st.caption("紫色标记为可穿透车体显示的虚拟布置位置。两侧共用时间轴，右侧第一轴左轮力矢量优先使用估计值。")
    st.caption("有效估计帧 · " + "　".join(f"{OUTPUTS[key][0]} {count}/{len(q)}" for key, count in flags.items()))
    render_webgl(mode="正常运行", phase=0, state=ReplayState(), visible=PARTS, highlight=(),
                 view="整体视图", focus=None, labels=False, rails=True, exploded=False, spread=0,
                 camera_revision=0, continuous=False, height=650, key="xv_compare", simulation=payload, synthetic=True)


def _evidence(session):
    replay = session["replay"]
    specs = tuple(replay.filter.sensors.values())
    log = recording(specs, replay.packets, replay.end_tick, replay.source)
    checksum = sha256(log.encode()).hexdigest()
    inputs = {"recording_sha256": checksum, "source": replay.source, "estimator": ESTIMATOR, "watermark_ticks": replay.filter.lag,
              "processed_frames": len(replay.filter.rows), "solution": session.get("solution", {}).get("evidence_id"),
              "seed": session.get("seed")}
    return {"evidence_id": digest(inputs), "inputs": inputs, "sensors": [asdict(spec) for spec in specs],
            "rank": observability(specs), "events": replay.filter.events, "history": replay.filter.rows,
            "metrics": score(replay.filter.rows, session["truth"]) if "truth" in session else None}, log


def render():
    page_title("虚拟传感器与实时孪生", "带噪观测、因果状态估计、传感器可观测性与同步回放。", primary=True)
    st.info("合成验证使用 31 自由度真值评分。历史或外部数据仅使用登记观测，真实列车在线性能尚待验证。")
    _setup()
    state = st.session_state
    if not (session := state.get("xv_session")):
        return
    replay = session["replay"]
    label = {"simulated":"仿真生成", "declared_field":"声明实测 · 待核验", "declared_test":"声明试验 · 待核验",
             "unknown":"来源未确认"}[replay.source]
    st.caption(f"当前数据 · {label} · {'接收播放中' if state.get('xv_running') else '已结束' if replay.done else '暂停或单步回放'}")
    if state.get("xv_running"):
        _live()
        return
    a, b = st.columns(2)
    if a.button("接收或恢复实时播放", disabled=replay.done):
        state.update(xv_running=True, xv_origin=monotonic()-replay.clock/HZ)
        st.rerun()
    if b.button("推进 0.25 秒", disabled=replay.done):
        replay.poll(25)
    _dashboard(replay)
    if replay.filter.rows:
        report, log = _evidence(session)
        with st.expander("观测、可观测性及验证指标"):
            st.json(report["rank"])
            if report["metrics"]:
                st.dataframe(report["metrics"])
        a, b, c = st.columns(3)
        a.download_button("下载原始传感器 JSONL", log, "sensors.jsonl", "application/jsonl", on_click="ignore")
        b.download_button("下载状态估计证据", json.dumps(report, ensure_ascii=False, allow_nan=False),
                          "state-estimate.json", "application/json", on_click="ignore")
        c.button("在 Copilot 中分析本次状态", on_click=navigate, args=(COPILOT,),
                 kwargs={"cp_virtual_sensors": {key: value for key, value in report.items() if key != "history"}})
    if replay.done and "truth" in session:
        if st.button("对比传感器布置"):
            state["xv_layouts"] = _compare_layouts(session)
        if layouts := state.get("xv_layouts"):
            errors = ["body_y", "body_roll", "wheel_y"]
            st.dataframe([{"布置": LAYOUT_LABELS[item["layout"]], "Hz": item["sample_hz"],
                           "数值点/s": item["values_per_s"], "可观测状态": sum(
                               state["position_observable"] for state in item["observability"].values()),
                           "滤波 p95（ms）": item["filter_p95_ms"],
                           **{OUTPUTS[name][0] + " RMSE": item["errors"][name].get("rmse") for name in errors}}
                          for item in layouts], hide_index=True)
            best = cheapest_teaching_layout(layouts)
            if best:
                st.success(f"当前合成工况下，最低采样负担方案为 {LAYOUT_LABELS[best['layout']]} "
                           f"{best['sample_hz']} Hz · {best['values_per_s']} 数值点/s。")
            else:
                st.info("当前工况下，候选布置未达到设定的七状态教学门槛。")
            with st.expander("教学布置筛选门槛"):
                st.caption("要求七个位置或输出状态均可观测，且每项可用率至少 95%。成本按每秒数值点计。")
                st.json({OUTPUTS[key][0] + "（" + OUTPUTS[key][1] + "）": value
                         for key, value in TEACHING_RMSE_LIMITS.items()})
        if st.toggle("打开真值与估计三维同步回放"):
            _preview(session, report["evidence_id"])


def copilot_intent(prompt):
    return any(term in prompt for term in ("虚拟传感器", "虚拟孪生")) and any(
        term in prompt for term in ("估计", "布置", "异常", "验证"))


def _compare_layouts(session):
    replay = session["replay"]
    specs = tuple(replay.filter.sensors.values())
    failures = {spec.name: spec.failure_tick for spec in specs if spec.failure_tick is not None}
    return assess_layouts(session["truth"], replay.end_tick, specs[0], session["seed"], failures=failures)


def copilot_run(session, bound, prompt):
    current, _ = _evidence(session)
    if current["evidence_id"] != bound["evidence_id"]:
        raise ValueError("请从虚拟传感器工作台重新绑定当前接收进度。")
    original = session["replay"]
    specs = tuple(original.filter.sensors.values())
    if "布置" in prompt:
        if "truth" not in session:
            raise ValueError("布置误差比较需要独立合成验证样本。")
        layouts = _compare_layouts(session)
        output = {"layouts": layouts, "lowest_sampling_cost": cheapest_teaching_layout(layouts)}
    elif "异常" in prompt:
        output = {"events": current["events"], "count": len(current["events"])}
    else:
        replay = Replay(specs, original.packets, original.end_tick, original.source, original.filter.lag)
        replay.poll(original.clock + 1)
        output = {"observability": observability(specs), "frames": len(replay.filter.rows),
                  "metrics": score(replay.filter.rows, session["truth"]) if "truth" in session else None}
    return {"evidence_id": current["evidence_id"], "input": prompt, "result": output}
