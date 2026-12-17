"""Shared supervisor for approved damper experiments in Copilot and the twin."""
import streamlit as st

from rail_vehicle.damper_study import AXES, STAGES, TRACKS, expanded, is_sweep, parse, plan, playback_command, reuse
from rail_vehicle.workbench_queue import create, job, results, validate
from rail_vehicle.ui import COPILOT, TWIN, navigate


def start(question, context, *, draft=None):
    from rail_vehicle.copilot.tools import Work

    steps = validate(draft or plan(parse(question), constraints=context.get("constraints")))
    # An isolated simulation requires no copy of the user's observation batches.
    scope = {k: context[k] for k in ("project", "constraints", "page", "schema") if k in context}
    task = create(question, Work(None, None, engineering=scope), cost=34)
    st.session_state.update(damper_open=task, ix_proposed=(task, "local", steps))
    st.rerun()


def preview(steps):
    args = steps[2]["args"]
    stage, axis = args["stage"], args["axis"]
    label = STAGES[stage] + AXES[axis]
    st.markdown(f"**{label}减振器**　检验阻尼降低后车体振动是否上升")
    st.caption("教学仿真 · 左右同步调整 · 固定其余条件 · 3 s / 100 Hz · 垂向同时缩放线性和二次阻尼")
    st.write(" → ".join(f"阻尼 {s['args']['ratio']:.1%}" for s in steps[:3]) +
             " → 约束筛选 → 末组 RK45 核验 → 双视窗 → 报告")
    with st.expander("调整工况参数"):
        left, center, right = st.columns(3)
        speed = left.number_input("速度（m/s）", 5., 55., float(args["speed_m_s"]))
        mass = center.number_input("车体质量（kg）", 24000., 40000., float(args["mass_kg"]), step=500.)
        radius = right.number_input("曲线半径（m）", 125., 2000., float(args["radius_m"]), help="直线工况不使用曲线半径。")
        stiffness = left.number_input("刚度（标称值 %）", 60., 130., round(100*args["stiffness"], 6))
        loss = center.number_input("阻尼下降（%）", 1., 40., round(100*(1-args["ratio"]), 6))
        track = right.selectbox("线路", list(TRACKS), index=list(TRACKS).index(args["track"]), format_func=TRACKS.get)
        update = st.form_submit_button("更新试验计划")
    if (speed, mass, radius, track, stiffness, loss) == (
            args["speed_m_s"], args["mass_kg"], args["radius_m"], args["track"],
            round(100*args["stiffness"], 6), round(100*(1-args["ratio"]), 6)):
        return update, None
    return update, dict(stage=stage, axis=axis, speed_m_s=speed, radius_m=radius, mass_kg=mass,
                        track=track, stiffness=stiffness/100, loss=loss/100)


def revise(record, steps, config):
    prefix = steps[3]["id"].removesuffix("front")
    changed = reuse(plan(config, prefix, steps[3]["args"]), record["steps"])
    return validate(changed, record["steps"], record["limits"])


def latest(record, proof):
    for entry in reversed(record.get("rounds", [])):
        steps = expanded(entry["steps"], record["steps"])
        if is_sweep(steps):
            if all(proof.get(s["id"], {}).get("status") == "done" for s in steps):
                return steps
            return None
    return None


def findings(steps, proof):
    args = steps[0]["args"]
    axis = "y" if args["axis"] == "lateral" else "z"
    metric = f"body_{axis}_rms_m_s2"
    runs = [proof[s["id"]]["output"] for s in steps[:3]]
    values = [r["metrics"][metric] for r in runs]
    travel = args["stage"] + "_travel_peak_mm"
    label = STAGES[args["stage"]] + AXES[args["axis"]]
    verification = proof[steps[5]["id"]]["output"]
    change = values[-1] - values[0]
    conclusion = f"{label}阻尼对照 · 同向车体 RMS 变化 {change:+.6g} m/s²"
    if not verification["metrics"]["passed"]:
        conclusion += " · 数值复核超差，暂停解释"
    elif abs(change) <= verification["metrics"][metric]:
        conclusion += " · 变化未超过末组积分器差异"
    else:
        conclusion += " · " + ("支持" if change > 0 else "不支持") + "本工况下振动增大的假设"
    other, name = ("body_y_rms_m_s2", "横向") if axis == "z" else ("body_z_rms_m_s2", "垂向")
    before, after = runs[0]["metrics"], runs[-1]["metrics"]
    conclusion += (f"。末组相对基线的{name} RMS 变化 {after[other]-before[other]:+.4g} m/s²，"
                   f"{STAGES[args['stage']]}峰值行程变化 {after[travel]-before[travel]:+.4g} mm。")
    rows = []
    ranked = proof[steps[3]["id"]]["output"]
    for step, run in zip(steps, runs):
        m = run["metrics"]
        rows.append({"阻尼": f"{step['args']['ratio']:.1%}", "横向 RMS (m/s²)": m["body_y_rms_m_s2"],
                     "垂向 RMS (m/s²)": m["body_z_rms_m_s2"], "峰值行程 (mm)": m[travel],
                     "减载率 (%)": m["wheel_unloading"]*100,
                     "筛选": "非支配" if step["id"] in ranked["pareto"] else
                     "可行" if ranked["rows"][step["id"]]["feasible"] else "越界"})
    return conclusion, rows, runs


def render_results(record, proof, *, twin=False):
    steps = latest(record, proof)
    if not steps:
        if record.get("rounds"):
            current = expanded(record["rounds"][-1]["steps"], record["steps"])
            if is_sweep(current):
                failed = [s for s in current if proof.get(s["id"], {}).get("status") == "failed"]
                if failed:
                    step = failed[0]
                    detail = proof[step["id"]]["detail"]
                    st.warning(f"本轮阻尼对照未完成 · {step['id']} · {detail}"
                               "未生成本轮对照回放。请复核速度、线路与悬挂参数，修改后重新审批。")
        return
    from rail_vehicle.pages.wheelrail_lab import _viewer
    import plotly.graph_objects as go

    conclusion, rows, runs = findings(steps, proof)
    args = steps[0]["args"]
    st.subheader("阻尼对照实验")
    st.write(conclusion)
    st.caption(f"模型计算 · {TRACKS[args['track']]} · {args['speed_m_s']:g} m/s · "
               f"{args['mass_kg']:g} kg · {record['id'][:10]} · {proof[steps[5]['id']]['output']['text']}")
    if twin:
        command = None
        with st.form("local_replay_"+record["id"], border=False):
            text, action, back, switch = st.columns([4,1,1.5,1.5], vertical_alignment="center")
            instruction = text.text_input("助手回放指令", placeholder="本地回放指令，如「定位到 1.62 秒，查看左二系」", label_visibility="collapsed")
            if action.form_submit_button("执行指令", width="stretch"):
                try:
                    command = playback_command(instruction, runs[0]["response"]["time_s"][-1])
                except ValueError as error:
                    st.warning(str(error))
            back.form_submit_button("返回 AI 研究与报告", on_click=navigate, args=(COPILOT,), kwargs={"damper_open":record["id"]})
            switch.form_submit_button("切换至观测与回放", on_click=st.session_state.update, kwargs={"twin_section":"观测与回放"})
        _viewer(runs[0]["response"], "damper_twin_"+record["id"], runs[-1]["response"],
                initial_focus="front_"+args["stage"], initial_axis=args["axis"], command=command)
    else:
        figure = go.Figure()
        index = int(args["axis"] == "vertical")
        for row, run in zip(rows, runs, strict=True):
            response = run["response"]
            figure.add_scatter(x=response["time_s"], y=[a[index] for a in response["ddq"]],
                               name=row["阻尼"], mode="lines")
        figure.update_layout(height=254, margin=dict(t=12,b=4,l=6,r=6), hovermode="x unified",
                             xaxis_title="求解时间（s）", yaxis_title="车体"+AXES[args["axis"]]+"加速度（m/s²）",
                             legend=dict(orientation="h", y=1.03))
        st.plotly_chart(figure,key="damper_chart_"+record["id"])
        st.button("同步回放基线与衰退工况", type="primary", on_click=navigate, args=(TWIN,),
                  kwargs={"damper_twin":record["id"], "twin_section":"阻尼对照"})
        if st.button("调整参数并新建对照"):
            start("调整阻尼试验 · 来源 " + record["id"][:10],
                  record["context"].get("engineering") or {}, draft=steps)
    if twin:
        from rail_vehicle.pages.virtual_sensors import study_handoff
        study_handoff(record, steps, proof)
    st.dataframe(rows, hide_index=True)
    rank = steps[3]["args"]
    st.caption(f"行程列取{STAGES[args['stage']]}峰值。筛选约束为二系行程 ≤ {rank['travel_mm']:g} mm、"
               f"减载率 ≤ {rank['unloading_ratio']:.1%} 且无脱离与线性越界。仅比较本次教学工况。")


def twin_panel(identifier):
    record = job(identifier)
    if (record["context"].get("engineering") or {}).get("project") != st.session_state.get("x_project"):
        st.warning("请切回原工程查看试验。")
        return

    proof = results(identifier)
    if not latest(record, proof):
        st.info("当前试验尚未完成全部证据步骤。")
        return
    render_results(record, proof, twin=True)


def draw_response_chart(page, steps, runs):
    """Draw the same native accelerations as the interactive plot, without any display gain."""
    axis = steps[0]["args"]["axis"]
    times = runs[0]["response"]["time_s"]
    traces = [[pair[int(axis == "vertical")] for pair in r["response"]["ddq"]] for r in runs]
    extent = max(abs(value) for trace in traces for value in trace)
    page.saveState()
    page.drawString(36, 761, "教学仿真 · 车体" + AXES[axis] + "加速度 (m/s^2) · 已批准的最近一轮")
    page.setLineWidth(.45)
    for sign in (-1, 0, 1):
        page.setStrokeColorRGB(.8, .84, .88)
        y = 676 + sign*51
        page.line(85,y,540,y)
        page.drawRightString(81,y-3,f"{sign*extent:.4g}")
    for tick in range(4):
        x = 85 + 455*tick/3
        page.drawCentredString(x,610,f"{times[-1]*tick/3:g} s")
    for i, (step, trace, color) in enumerate(zip(steps[:3], traces, ("#24579d","#ae501f","#087562"), strict=True)):
        page.setStrokeColor(color)
        page.setFillColor(color)
        page.setLineWidth(1.1)
        page.setDash([4,2] if i==1 else [])
        path = page.beginPath()
        for j, (t,value) in enumerate(zip(times,trace,strict=True)):
            draw = path.lineTo if j else path.moveTo
            draw(85+455*t/times[-1], 676+51*value/(extent or 1))
        page.drawPath(path)
        page.drawString(85+i*150,740,f"{step['id']} · 阻尼 {step['args']['ratio']:.1%}")
    page.restoreState()
    return 587
