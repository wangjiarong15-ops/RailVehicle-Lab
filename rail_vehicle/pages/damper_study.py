"""Shared supervisor for approved damper experiments in Copilot and the twin."""
import streamlit as st

from rail_vehicle.damper_study import AXES, STAGES, TRACKS, parse, plan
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


def preview(task, steps):
    args = steps[2]["args"]
    stage, axis = args["stage"], args["axis"]
    label = STAGES[stage] + AXES[axis]
    st.markdown(f"**{label}减振器**　检验阻尼降低后车体振动是否上升")
    st.caption("教学仿真 · 左右同步调整 · 固定其余条件 · 3 s / 100 Hz · 垂向同时缩放线性和二次阻尼")
    st.write(" → ".join(f"阻尼 {s['args']['ratio']:.1%}" for s in steps[:3]) +
             " → 约束筛选 → 末组 RK45 核验 → 双视窗 → 报告")
    with st.form("damper_edit_" + task):
        left, center, right = st.columns(3)
        speed = left.number_input("速度（m/s）", 5., 55., float(args["speed_m_s"]))
        mass = center.number_input("车体质量（kg）", 24000., 40000., float(args["mass_kg"]), step=500.)
        radius = right.number_input("曲线半径（m）", 125., 2000., float(args["radius_m"]), help="直线工况不使用曲线半径。")
        stiffness = left.number_input("刚度（标称值 %）", 60., 130., round(100*args["stiffness"], 6))
        loss = center.number_input("阻尼下降（%）", 1., 40., round(100*(1-args["ratio"]), 6))
        track = right.selectbox("线路", list(TRACKS), index=list(TRACKS).index(args["track"]), format_func=TRACKS.get)
        if st.form_submit_button("更新试验计划"):
            limits = job(task)["limits"]
            config = dict(stage=stage, axis=axis, speed_m_s=speed, radius_m=radius, mass_kg=mass,
                          track=track, stiffness=stiffness/100, loss=loss/100)
            prefix = steps[0]["id"].removesuffix("base")
            changed = plan(config, prefix, steps[3]["args"])
            st.session_state.ix_proposed = (task, "local", validate(changed, job(task)["steps"], limits))
            st.rerun()
    st.caption("编辑后点「更新试验计划」。批准只执行下方计划表中的参数。")


def is_sweep(steps):
    # Other planners can combine the same tools in different orders or change several factors.
    if len(steps) != 8 or steps[0]["tool"] != "damper31" or not steps[0]["id"].endswith("base"):
        return False
    try:
        config = {k:v for k,v in steps[2]["args"].items() if k not in ("ratio", "accuracy")}
        config["loss"] = round(1-steps[2]["args"]["ratio"], 8)
        expected = plan(config, steps[0]["id"][:-4], steps[3]["args"])
        return all(not actual.get("recover") and all(actual.get(k)==v for k,v in proposed.items())
                   for actual, proposed in zip(steps, expected, strict=True))
    except (KeyError, ValueError, TypeError):
        return False


def latest(record, proof):
    for entry in reversed(record["rounds"]):
        steps = entry["steps"]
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
        _viewer(runs[0]["response"], "damper_twin_"+record["id"], runs[-1]["response"],
                initial_focus="front_"+args["stage"])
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
    st.dataframe(rows, hide_index=True)
    rank = steps[3]["args"]
    st.caption(f"行程列取{STAGES[args['stage']]}峰值。筛选约束为二系行程 ≤ {rank['travel_mm']:g} mm、"
               f"减载率 ≤ {rank['unloading_ratio']:.1%} 且无脱离与线性越界。仅比较本次教学工况。")


def twin_panel(identifier):
    record = job(identifier)
    if (record["context"].get("engineering") or {}).get("project") != st.session_state.get("x_project"):
        st.warning("请切回原工程查看试验。")
        return
    st.button("返回 AI 研究与报告", on_click=navigate, args=(COPILOT,), kwargs={"damper_open":identifier})
    proof = results(identifier)
    if not latest(record, proof):
        st.info("当前试验尚未完成全部证据步骤。")
        return
    render_results(record, proof, twin=True)
