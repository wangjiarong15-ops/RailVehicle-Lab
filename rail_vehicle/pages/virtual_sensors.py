"""Local virtual-sensor lab with recoverable simulated capture and measured-file replay."""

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
        add_noise = st.checkbox("注入模拟测量噪声", value=False,
                                help="关闭时不叠加随机测量噪声。倍率仍定义滤波器假设和漂移的参考标准差。")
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
            packets = virtual_packets(truth, specs, seed=2026, add_noise=add_noise)
            _bind(Replay(specs, packets, end, "simulated"), solution=solution, truth=truth, base=base, seed=2026, add_noise=add_noise)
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
    _invalidate_binding()


def _invalidate_binding():
    for key in ("cp_virtual_sensors", "cp_virtual_result"):
        st.session_state.pop(key, None)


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
        with st.expander(f"事件记录 · 共 {replay.filter.event_count} 条"):
            if replay.filter.event_count > len(replay.filter.events):
                st.caption("明细仅保留最早 2,000 条，以下为所存记录的最后 50 条。")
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


def _estimate_payload(observed, nominal, replay, evidence_id):
    """Project available estimates onto a nominal guide without changing either solution."""
    rows = replay.filter.rows
    if (not replay.done or len(rows) != len(nominal["time_s"])
            or not np.array_equal(nominal["time_s"], np.arange(len(rows)) / HZ)
            or any(row["tick"] != i for i, row in enumerate(rows))):
        raise ValueError("估计记录与回放时钟不一致，请完成同一工况的接收后再回放。")
    estimates = {key: [row["estimates"][key]["value"] for row in rows] for key in OUTPUTS}
    q = np.array(nominal["q"], dtype=float, copy=True)
    contact = dict(nominal["contact"])
    for group, column in (("body_y", 0), ("body_roll", 2), ("wheel_y", 15)):
        for i, value in enumerate(estimates[group]):
            if value is not None:
                q[i, column] = value
    # Derive minimum load and unloading from the same forces used by the vector layer.
    for group, key in (("normal_force", "normal"), ("lateral_force", "fy")):
        forces = np.array(contact[key], dtype=float, copy=True)
        for i, value in enumerate(estimates[group]):
            if value is not None:
                forces[i, 0, 0] = value
        contact[key] = forces.tolist()
    payload = playback(observed, {**nominal, "q": q.tolist(), "contact": contact, "evidence_id": evidence_id})
    other = payload["alternative"]
    other["parameters"]["nominal_id"] = nominal["evidence_id"]
    alternate = other["advanced"]
    # These sensors report increments already. Do not subtract another t=0 reading.
    for group, column, channel in (("primary_z", 4, "front_primary_m"), ("secondary_z", 0, "support_side_l_m")):
        for i, value in enumerate(estimates[group]):
            if value is not None:
                alternate["mount_travel"][i][column] = value
                other["channels"][channel][i] = value
    other["channels"]["travel_m"] = other["channels"]["support_side_l_m"]
    # Null samples remain gaps on the estimated trace. Only the model uses a nominal fallback.
    alternate["estimated"] = {
        "body_y_m": estimates["body_y"], "roll_rad": estimates["body_roll"],
        "front_wheel_y_m": estimates["wheel_y"], "front_primary_m": estimates["primary_z"],
        "support_side_l_m": estimates["secondary_z"], "travel_m": estimates["secondary_z"],
        **{channel: [None if value is None else value / 1000 for value in estimates[group]]
           for group, channel in (("normal_force", "front_left_normal_kn"), ("lateral_force", "front_left_lateral_kn"))},
    }
    mounts = {SENSORS[spec.name][0] for spec in replay.filter.sensors.values()}
    placement = [PLACEMENTS[name] for name in PLACEMENTS if name in mounts]
    payload["advanced"]["virtual_sensors"] = placement
    alternate["virtual_sensors"] = placement
    payload["pane_labels"] = ["独立仿真真值", "估计与名义参考"]
    return payload, {key: sum(v is not None for v in values) for key, values in estimates.items()}


def _preview(session, evidence_id):
    if not webgl_available():
        st.info("当前环境缺少 WebGL 资源。")
        return
    replay = session["replay"]
    try:
        payload, counts = _estimate_payload(session["solution"], _solve(session["base"], "standard"), replay, evidence_id)
    except ValueError as exc:
        st.error(str(exc))
        return
    st.caption("左窗为独立仿真，右窗用有效估计更新姿态和首轴左轮力。缺测时模型回到名义参考，估计曲线留空。")
    st.caption("紫色为虚拟测点。悬挂行程读数来自位移估计，几何仍由刚体姿态驱动。其余轮重采用名义计算。")
    with st.expander("查看七个通道的估计覆盖率"):
        st.table([{"通道": OUTPUTS[k][0], "有效估计帧": f"{n} / {len(replay.filter.rows)}"} for k, n in counts.items()])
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
    if "study" in session:
        inputs["study"] = session["study"]
    if "add_noise" in session:
        inputs["add_noise"] = session["add_noise"]
    return {"evidence_id": digest(inputs), "inputs": inputs, "sensors": [asdict(spec) for spec in specs],
            "rank": observability(specs), "events": replay.filter.events, "history": replay.filter.rows,
            "event_count": replay.filter.event_count, "events_truncated": replay.filter.event_count > len(replay.filter.events),
            "metrics": score(replay.filter.rows, session["truth"]) if "truth" in session else None}, log


def render():
    page_title("虚拟传感器与实时孪生", "可选噪声、因果状态估计、传感器可观测性与同步回放。", primary=True)
    st.info("合成验证使用 31 自由度真值评分。历史或外部数据仅使用登记观测，真实列车在线性能尚待验证。")
    state = st.session_state
    study = (state.get("xv_session") or {}).get("study")
    if study:
        with st.expander("新建独立试验或导入其他记录"):
            _setup()
    else:
        _setup()
    if not (session := state.get("xv_session")):
        return
    if source := session.get("study"):
        if source["project"] != state.get("x_project"):
            st.warning("传感器回放绑定了另一工程，请切回原工程或新建试验。")
            return
        st.caption(f"来源 · 阻尼对照 {source['job'][:10]} / {source['step']} · RK45 · {session['base'].speed_m_s:g} m/s")
        st.button("返回阻尼研究", on_click=navigate, args=(COPILOT,), kwargs={"damper_open":source["job"]})
    if "add_noise" in session:
        st.caption("合成观测 · " + ("已叠加模拟测量噪声" if session["add_noise"] else "未注入随机测量噪声") +
                   " · 恒速模型未求解纵向加速度，X 通道基值设为 0。频率低于 100 Hz 时按点抽样，存在混叠风险。")
    replay = session["replay"]
    label = {"simulated":"仿真生成", "declared_field":"声明实测 · 待核验", "declared_test":"声明试验 · 待核验",
             "unknown":"来源未确认"}[replay.source]
    st.caption(f"当前数据 · {label} · {'接收播放中' if state.get('xv_running') else '已结束' if replay.done else '暂停或单步回放'}")
    if state.get("xv_running"):
        _live()
        return
    a, b = st.columns(2)
    if a.button("接收或恢复实时播放", disabled=replay.done):
        _invalidate_binding()
        state.update(xv_running=True, xv_origin=monotonic()-replay.clock/HZ)
        st.rerun()
    if b.button("推进 0.25 秒", disabled=replay.done):
        _invalidate_binding()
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
    return assess_layouts(session["truth"], replay.end_tick, specs[0], session["seed"], failures=failures,
                          add_noise=session.get("add_noise", True))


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
        output = {"events": current["events"], "count": current["event_count"], "truncated": current["events_truncated"]}
    else:
        replay = Replay(specs, original.packets, original.end_tick, original.source, original.filter.lag)
        replay.poll(original.clock + 1)
        output = {"observability": observability(specs), "frames": len(replay.filter.rows),
                  "metrics": score(replay.filter.rows, session["truth"]) if "truth" in session else None}
    return {"evidence_id": current["evidence_id"], "input": prompt, "result": output}


def study_stream(solution, base, layout, rate, noisy, seed=2026):
    """Sample the RK45 endpoint. Only time-stamped packets go to the estimator."""
    from rail_vehicle.nonlinear_vehicle import read_case

    config = {k:solution[k] for k in ("schema","model","source","case")}
    if (read_case(json.dumps(config)) != base or solution["solver"]["method"] != "RK45"
            or not np.array_equal(solution["time_s"], np.arange(len(solution["q"]))/HZ)):
        raise ValueError("复算参数、积分器或采样时钟与研究记录不一致。")
    specs = tuple(Sensor(name, rate) for name in LAYOUTS[layout])
    truth = reference_values(solution)
    packets = virtual_packets(truth, specs, seed, add_noise=noisy)
    return Replay(specs, packets, len(solution["time_s"])-1, "simulated"), truth


def study_handoff(record, steps, proof):
    from rail_vehicle.damper_study import case_for
    from rail_vehicle.ui import VIRTUAL_SENSORS

    endpoint, check = (proof[s["id"]] for s in steps[4:6])
    if not check["output"]["metrics"]["passed"]:
        st.warning("复算未通过，暂停生成传感器观测。")
        return
    with st.popover("转入虚拟传感器"):
        st.caption("从末组 RK45 响应重采样，接收后可查看七项状态估计与误差。")
        layout = st.selectbox("安装方案", tuple(LAYOUTS), index=2, format_func=LAYOUT_LABELS.get)
        rate = st.selectbox("观测采样频率（Hz）", (20,25,50,100), index=2)
        noisy = st.checkbox("叠加模拟测量噪声（固定种子 2026）")
        allow = not st.session_state.get("xv_session") or st.checkbox("替换当前会话的传感器回放")
        if st.button("生成并打开观测", disabled=not allow):
            base = case_for(steps[4]["args"])
            solution = endpoint["output"]["response"]
            try:
                replay, truth = study_stream(solution, base, layout, rate, noisy)
            except ValueError as exc:
                st.error(str(exc))
                return
            source = {"job":record["id"], "step":steps[4]["id"], "receipt":endpoint["proof"],
                      "project":(record["context"].get("engineering") or {}).get("project")}
            _bind(replay, solution=solution, truth=truth, base=base, seed=2026, add_noise=noisy, study=source)
            navigate(VIRTUAL_SENSORS)
            st.rerun()
