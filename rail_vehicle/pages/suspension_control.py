"""Approval, experiments, archives and visual comparison for suspension control."""

from dataclasses import replace
from io import BytesIO
import json
import re
from uuid import uuid4
from xml.sax.saxutils import escape

import numpy as np
import plotly.graph_objects as go
import streamlit as st

from rail_vehicle.bogie import PARTS
from rail_vehicle.bogie_viewer import render_webgl, webgl_available
from rail_vehicle.replay import ReplayState
from rail_vehicle.suspension_control import (LEGACY_MODEL, METHODS, Control, compare, optimize, plan_json,
                                             read_plan, reduced, scenario, trajectory)
from rail_vehicle.ui import COPILOT, SUSPENSION_CONTROL, navigate, page_title, plot_chart
from rail_vehicle.wheelrail_playback import playback


LABELS = {"passive":"被动", "skyhook":"Skyhook 半主动", "pid":"PID 主动", "lqr":"LQR 主动", "mpc":"MPC 主动"}
METRICS = {
    "weighted_z_rms_m_s2":"垂向带限 RMS（m/s²）", "weighted_y_rms_m_s2":"横向带限 RMS（m/s²）",
    "body_z_rms_m_s2":"车体垂向 RMS（m/s²）", "body_y_rms_m_s2":"车体横向 RMS（m/s²）",
    "roll_peak_mrad":"车体侧滚峰值（mrad）", "primary_travel_peak_mm":"一系动行程（mm）",
    "secondary_travel_peak_mm":"二系动行程（mm）", "wheel_normal_min_kn":"最小踏面轮重（kN）",
    "wheel_normal_max_kn":"最大踏面轮重（kN）", "tread_lateral_peak_kn":"踏面横向力峰值（kN）",
    "wheel_unloading":"最大相对减载", "tread_y_over_q":"踏面 |Y|/Q 参考比",
    "separated_samples":"轮轨接触脱离帧数", "force_peak_n":"执行器力峰值（N/安装点）",
    "positive_work_j":"正机械功（J）", "absorbed_work_j":"吸收或耗散机械功（J）",
    "controller_p95_ms":"控制器单步 p95（ms）",
}
UPPER_BETTER = {"wheel_normal_min_kn"}
SAFETY_KEYS = ("wheel_normal_min_kn","wheel_unloading","tread_y_over_q","separated_samples")


@st.cache_data(max_entries=8,show_spinner=False)
def _trajectory(case,control,accuracy):
    return trajectory(case,control,accuracy)


def _calculate(case,control,accuracy="standard"):
    # Cache individual trajectories, never a mutable report or an optimization decision.
    return compare(case,control,accuracy,solve=_trajectory)


def _text(value):
    return "—" if value is None else f"{value:.5g}"


def control_pdf(report):
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from rail_vehicle.analysis_report import _font_names

    font, bold = _font_names()
    body = ParagraphStyle("control", fontName=font,fontSize=10,leading=15,wordWrap="CJK",spaceAfter=5)
    title = ParagraphStyle("control_title",parent=body,fontName=bold,fontSize=16,leading=23)
    config = report["inputs"]["control"]
    stage = {"primary":"一系","secondary":"二系"}[config["stage"]]
    feedback = {"ideal":"理想全状态反馈","estimated":"传感器估计反馈"}[config["feedback"]]
    lines = ["31 自由度闭环合成研究。0.5–10 Hz 为带限研究指标。踏面 |Y|/Q 是模型参考量。",
             f"{report['inputs']['model']} · {report['inputs']['case']['case']['speed_m_s']:g} m/s · {report['inputs']['accuracy']}",
             f"控制器 {LABELS[config['method']]} · {stage} · {feedback} · 增益 {config['gain']:g}",
             f"证据 {report['evidence_id']}", f"被动 {report['baseline_id']} · 对照 {report['candidate_id']}",
             "各指标按 被动 / 对照 顺序排列。"]
    for key,label in METRICS.items():
        lines.append(f"{label}  {_text(report['baseline'].get(key))} / {_text(report['candidate'].get(key))}")
    if holdout := report.get("holdout"):
        lines.append(f"独立工况 {holdout['evidence_id']} · 垂向带限 RMS "
                     f"{_text(holdout['baseline']['weighted_z_rms_m_s2'])} / {_text(holdout['candidate']['weighted_z_rms_m_s2'])}")
    if checks := report.get("full_vehicle_constraint_check"):
        label = {"nominal":"名义工况","holdout":"独立工况"}
        for name, row in checks.items():
            lines.append(f"{label[name]}研究约束 · 行程 {'通过' if row['travel'] else '超限'} · "
                         f"减载 {'通过' if row['unloading'] else '超限'}")
    lines.append("工程依据为合成轨道、局部线化设计模型及非线性整车积分。尚未获得台架、装车或安全认证证据。")
    out = BytesIO()
    SimpleDocTemplate(out).build([Paragraph("RailVehicle-Lab 悬挂控制试验报告",title),
                                  *(Paragraph(escape(line).replace("²","<super>2</super>"),body) for line in lines)])
    return out.getvalue()


def _holdout(case,control):
    independent = scenario(min(case.speed_m_s+3,55), 600., "random", 331, .15, control.stage, case.duration_s)
    return _calculate(independent,replace(control,seed=(control.seed+1)%2**32),"independent")[2]


def _optimize(case,control,stroke,unloading):
    trials = optimize(case,control,stroke,unloading)
    return {"trials":trials,"maximum_stroke_mm":stroke,"maximum_unloading":unloading}


def _constraint_check(report,optimum):
    checks = {}
    for name,case_report in (("nominal",report),("holdout",report.get("holdout"))):
        if case_report:
            row = case_report["candidate"]
            checks[name] = {"travel":max(row["primary_travel_peak_mm"],row["secondary_travel_peak_mm"])
                            <= optimum["maximum_stroke_mm"],
                            "unloading":row["wheel_unloading"]<=optimum["maximum_unloading"]}
    return checks


def _show_comparison(item):
    base,candidate,report = item
    st.subheader("被动与控制方案")
    config = report["inputs"]["control"]
    case = base["case"]
    st.caption(f"已计算 · {LABELS[config['method']]} · {'一系' if config['stage']=='primary' else '二系'} · "
               f"增益 {config['gain']:g} · {case['speed_m_s']:g} m/s · {case['duration_s']:g} s · "
               f"{base['solver']['method']} · {report['inputs']['model']}")
    st.caption(f"证据 {report['evidence_id']} · 未提交的表单修改不影响本次结果。")
    worse = [METRICS[key] for key in SAFETY_KEYS
             if all(report[x].get(key) is not None for x in ("baseline","candidate"))
             and (report["candidate"][key]-report["baseline"][key])*(-1 if key in UPPER_BETTER else 1)>1e-5]
    if worse:
        st.warning("相对被动基线，以下轮轨参考指标变差： " + "、".join(worse))
    if checks := report.get("full_vehicle_constraint_check"):
        if not all(all(row.values()) for row in checks.values()):
            st.warning("至少一个整车复算工况超过本次研究约束，详见证据。")
        else:
            st.caption("名义与独立整车工况均满足本次所填行程和减载约束。")
    st.dataframe([{"指标":label,"被动":report["baseline"].get(key),"方案":report["candidate"].get(key)}
                  for key,label in METRICS.items()],hide_index=True)
    chart = go.Figure()
    axis = st.radio("响应曲线",("车体垂向加速度","车体横向加速度","执行器力"),horizontal=True)
    for result,name in ((base,"被动基线"),(candidate,"对照方案")):
        if axis == "执行器力":
            force = result.get("actuator_force_n")
            if force is None:
                values = np.zeros(len(result["time_s"]))
            else:
                force = np.asarray(force)
                values = force[:,0 if report["inputs"]["control"]["stage"] == "secondary" else 4]
        else:
            values = np.asarray(result["ddq"])[:,int(axis == "车体垂向加速度")]
        chart.add_scatter(x=result["time_s"],y=values,name=name,mode="lines")
    chart.update_layout(height=290,xaxis_title="时间（s）",yaxis_title="前左执行器力（N）" if axis=="执行器力" else "加速度（m/s²）")
    plot_chart(chart,key="xvi_curve",synthetic=True)
    if st.toggle("三维同步对比"):
        if webgl_available():
            model = playback(base,candidate)
            model["pane_labels"] = ["被动基线","对照控制"]
            st.caption("打开接触力矢量可同时观察紫色执行器箭头。紫色箭长 0.2 m/kN，显示上端受力方向。")
            render_webgl(mode="正常运行",phase=0,state=ReplayState(),visible=PARTS,highlight=(),view="整体视图",focus=None,
                         labels=False,rails=True,exploded=False,spread=0,camera_revision=0,continuous=False,
                         height=650,key="xvi_scene",simulation=model,synthetic=True)
        else:
            st.info("三维资源不可用，仍可查看响应和报告。")
    with st.expander("稳定性与独立工况"):
        st.caption("开环或无约束线化设计的谱半径须小于 1。真实闭环还有饱和、时延、线路和接触切换。")
        st.json(candidate.get("control_diagnostics",{}))
        if holdout := report.get("holdout"):
            st.json(holdout,expanded=False)
    cols = st.columns(3)
    cols[0].download_button("下载试验与证据 JSON",json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),
                            "suspension-control.json","application/json",on_click="ignore")
    cols[1].download_button("下载控制试验 PDF",control_pdf(report),"suspension-control.pdf","application/pdf",on_click="ignore")
    cols[2].button("在 AI 助手中复核控制试验",on_click=navigate,args=(COPILOT,),
                   kwargs={"cp_control_review":report,"cp_mode_ix":"对话"})


def render():
    page_title(SUSPENSION_CONTROL,"31 自由度闭环求解、传感器估计反馈与方案对照。",primary=True)
    st.caption("合成仿真。踏面 |Y|/Q 用于模型内比较。实车控制、乘坐舒适度和运行安全仍需独立验证。")
    s = st.session_state
    with st.form("xvi_control_form"):
        a,b,c = st.columns(3)
        method = a.selectbox("控制器",METHODS,index=2,format_func=LABELS.get)
        stage = b.selectbox("执行器安装",("secondary","primary"),format_func={"secondary":"二系","primary":"一系"}.get)
        feedback = c.selectbox("反馈方式",("estimated","ideal"),format_func={"estimated":"传感器估计","ideal":"理想全状态"}.get)
        a,b,c = st.columns(3)
        speed = a.number_input("速度（m/s）",10.,35.,20.)
        radius = b.number_input("曲线半径（m，0 为直线）",0.,1800.,450.)
        excitation = c.selectbox("轨道激励",("rough","random","impact"),format_func={"rough":"周期不平顺","random":"可复现随机不平顺","impact":"局部冲击"}.get)
        with st.expander("控制与故障参数"):
            a,b,c = st.columns(3)
            gain = a.number_input("控制增益倍率",.1,3.,1.,step=.1)
            force = b.number_input("力限幅（N/安装点）",100.,20_000.,4000.,step=100.)
            slew = c.number_input("主动执行器力变化率上限（N/s）",1000.,1e6,80_000.,step=1000.)
            a,b,c = st.columns(3)
            max_d = a.number_input("额外阻尼上限（N·s/m）",0.,90_000.,28_000.,step=500.)
            min_d = b.number_input("额外阻尼设定下限（N·s/m）",0.,90_000.,0.,step=500.)
            tau = c.number_input("执行器响应时间常数（ms）",0,250,40,step=5)
            a,b,c = st.columns(3)
            sensor_delay = a.number_input("观测延迟（ms）",0,200,0,step=20)
            act_delay = b.number_input("控制指令延迟（ms）",0,200,20,step=20)
            noise = c.number_input("行程观测噪声（mm，标准差）",0.,3.,.12,step=.01)
            a,b,c = st.columns(3)
            loss = a.number_input("被动阻尼退化（%）",0,60,0)
            failed = b.checkbox("执行器在 1 s 失效")
            seed = c.number_input("随机种子",0,1_000_000,42)
        duration = st.selectbox("仿真时长（s）",(1.,2.,3.,4.),index=1)
        submitted = st.form_submit_button("运行被动与控制对照",type="primary")
    if submitted:
        try:
            if sensor_delay%20 or act_delay%20:
                raise ValueError("延迟须落在 20 ms 控制网格上。")
            case = scenario(speed,radius,excitation,seed,loss/100,stage,duration)
            control = Control(method=method,stage=stage,feedback=feedback,gain=gain,force_n=force,slew_n_s=slew,
                              damping_max_ns_m=max_d,damping_min_ns_m=min_d,actuator_delay=act_delay//20,
                              sensor_delay=sensor_delay//20,sensor_noise_m=noise/1000,actuator_tau_s=tau/1000,
                              failure_s=1. if failed else None,seed=seed)
            _run(case,control)
        except (ValueError,np.linalg.LinAlgError) as exc:
            st.error(str(exc))
    with st.expander("从历史配置或证据恢复"):
        archive = st.file_uploader("控制试验 JSON",type="json",max_upload_size=1,key="xvi_archive")
        if st.button("读取并复算历史配置",disabled=archive is None):
            try:
                raw = archive.getvalue()
                if len(raw)>64_000:
                    raise ValueError("试验配置最大为 64 KiB。")
                data = json.loads(raw)
                if not isinstance(data,dict):
                    raise ValueError("需要试验配置或证据对象。")
                if "inputs" in data:
                    data = {"schema":data["inputs"]["model"],"case":data["inputs"]["case"],"control":data["inputs"]["control"]}
                _run(*read_plan(json.dumps(data)))
                if data["schema"] == LEGACY_MODEL:
                    st.warning("已读取 v1 参数，按修正时延预测的 v2 重新计算。旧证据未被覆盖。")
            except (ValueError,KeyError,TypeError,RecursionError,OverflowError,np.linalg.LinAlgError) as exc:
                st.error(f"无法恢复该试验。{exc}")
    if "xvi_result" not in s:
        return
    case,control = read_plan(s["xvi_plan"])
    st.download_button("保存可复算配置",s["xvi_plan"],"control-plan.json","application/json",on_click="ignore")
    _show_comparison(s["xvi_result"])
    with st.expander("同一工况比较全部控制器"):
        st.caption("降阶垂向筛查保留相同车辆、线路和噪声种子。整车对照可按所选方案复算。")
        if st.button("比较五种控制方案"):
            s["xvi_matrix"] = [{"控制器":LABELS[name],**reduced(case,replace(control,method=name))["metrics"]}
                               for name in METHODS]
        if matrix := s.get("xvi_matrix"):
            st.dataframe(matrix,hide_index=True)
    if control.method != "passive":
        _show_optimization(case,control)


def _run(case,control):
    with st.spinner("在同一工况下求解被动和控制车辆"):
        result = _calculate(case,control)
    _publish(st.session_state,case,control,result)


def _control_context(state):
    # Copilot resolves cp_active against the full dataset / attachment fingerprints.
    return tuple(state.get(key) for key in ("cp_active","x_project","cp_source","cp_bound_batch"))


def _discard_draft(state):
    for key in ("cp_control_plan","cp_control_approval"):
        state.pop(key,None)


def _publish(state,case,control,result,*,copilot=False):
    state.update(xvi_result=result,xvi_plan=plan_json(case,control))
    _discard_draft(state)
    for key in ("xvi_optimum","xvi_matrix","cp_control_result","cp_control_review","cp_control_context"):
        state.pop(key,None)
    if copilot:
        state["cp_control_result"] = result[2]
        state["cp_control_context"] = _control_context(state)


def _show_optimization(case,control):
    s = st.session_state
    with st.expander("Pareto 筛选与独立工况复算"):
        a,b = st.columns(2)
        stroke = a.number_input("筛选最大行程（mm）",.1,100.,15.)
        unloading = b.number_input("筛选最大减载比",.01,1.,.4)
        if st.button("扫描六个控制增益"):
            s["xvi_optimum"] = _optimize(case,control,stroke,unloading)
        if optimum := s.get("xvi_optimum"):
            if (stroke,unloading) != (optimum["maximum_stroke_mm"],optimum["maximum_unloading"]):
                st.warning("筛选约束已改变，请重新扫描后再复算。")
                return
            st.caption(f"降阶模型门槛 · 行程 {optimum['maximum_stroke_mm']:g} mm · 减载比 {optimum['maximum_unloading']:g}")
            st.dataframe(optimum["trials"],hide_index=True)
            feasible = [item["gain"] for item in optimum["trials"] if item["pareto"]]
            if feasible:
                selected = st.selectbox("复算候选增益",feasible)
                if st.button("整车复算并对照独立工况"):
                    try:
                        tuned = replace(control,gain=selected)
                        with st.spinner("在名义和独立工况重新求解"):
                            result = _calculate(case,tuned)
                            result[2]["holdout"] = _holdout(case,tuned)
                            result[2]["optimization"] = optimum
                            result[2]["full_vehicle_constraint_check"] = _constraint_check(result[2],optimum)
                        _publish(s,case,tuned,result)
                        st.rerun()
                    except (ValueError,np.linalg.LinAlgError) as exc:
                        st.error(str(exc))
            else:
                st.info("没有满足筛选约束的候选。")


def copilot_draft(prompt):
    if not any(word in prompt for word in ("悬挂控制","半主动","天棚阻尼")):
        return False
    # Even a rejected replacement invalidates the previous approval button.
    s = st.session_state
    _discard_draft(s)
    methods = {name for name in METHODS if name in prompt.lower()}
    if "半主动" in prompt or "天棚阻尼" in prompt:
        methods.add("skyhook")
    if "被动" in prompt and not methods:
        methods.add("passive")
    if len(methods)>1 or ("一系" in prompt and "二系" in prompt):
        raise ValueError("每次审批请选择一种控制器和一个安装级别，系统会同时计算被动基线。")
    method = next(iter(methods),"lqr")
    if method=="passive" and "优化" in prompt:
        raise ValueError("被动悬挂没有可调控制增益，请指定主动或半主动控制器。")
    stage = "primary" if "一系" in prompt else "secondary"
    radius = 0. if "直线" in prompt else 450.
    speeds = re.findall(r"([+\-−]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*(m/s|米/秒|km/h|公里/小时)",prompt.lower())
    if len(speeds)>1:
        raise ValueError("一次试验只支持一个速度，请分别提交。")
    speed = float(speeds[0][0].replace("−","-"))/(3.6 if speeds[0][1] in ("km/h","公里/小时") else 1) if speeds else 20.
    case = scenario(speed,radius,"impact" if "冲击" in prompt else "random" if "随机" in prompt else "rough",stage=stage)
    control = Control(method=method,stage=stage,feedback="ideal" if "全状态" in prompt else "estimated")
    s["cp_control_plan"] = (plan_json(case,control),"优化" in prompt,"验证" in prompt or "优化" in prompt)
    s["cp_control_context"] = _control_context(s)
    s["cp_control_approval"] = uuid4().hex
    return True


def copilot_panel(*, allow_approval=True):
    s = st.session_state
    context = _control_context(s)
    if review := s.pop("cp_control_review",None):
        _discard_draft(s)
        s["cp_control_result"] = review
        s["cp_control_context"] = context
    elif s.get("cp_control_context") != context:
        if s.get("cp_control_plan"):
            st.warning("会话、项目或数据范围已改变，原控制试验计划已失效。请重新提交。")
        _discard_draft(s)
        s.pop("cp_control_context",None)
        s.pop("cp_control_result",None)
        return
    if allow_approval and (plan := s.get("cp_control_plan")):
        config,tune,validate = plan
        case,control = read_plan(config)
        with st.expander("悬挂控制 · 待审批",expanded=True):
            st.caption(f"{case.speed_m_s:g} m/s · {LABELS[control.method]} · {'一系' if control.stage=='primary' else '二系'} · "
                       f"{'理想全状态' if control.feedback=='ideal' else '传感器估计'} · "
                       f"至多 {4 if validate else 2} 次整车求解" + ("、六次降阶筛选" if tune else ""))
            st.json(json.loads(config),expanded=False)
            if tune:
                st.caption("筛选上限固定为行程 15 mm、减载比 0.4。自定义约束请使用悬挂控制实验室。")
            if st.button("批准并执行控制试验",key="cp_approve_control_" + s["cp_control_approval"]):
                try:
                    with st.spinner("正在执行计算计划"):
                        search = _optimize(case,control,15.,.4) if tune else None
                        if search:
                            candidates = [row for row in search["trials"] if row["pareto"]]
                            if not candidates:
                                raise ValueError("没有满足约束的候选，未启动整车复算。请调整工况。")
                            best = min(candidates,key=lambda row:row["weighted_z_rms_m_s2"])
                            control = replace(control,gain=best["gain"])
                        result = _calculate(case,control)
                        if search:
                            result[2]["optimization"] = search
                        if validate:
                            result[2]["holdout"] = _holdout(case,control)
                        if search:
                            result[2]["full_vehicle_constraint_check"] = _constraint_check(result[2],search)
                    _publish(s,case,control,result,copilot=True)
                    st.rerun()
                except (ValueError,np.linalg.LinAlgError) as exc:
                    st.error(str(exc))
            if st.button("取消控制试验计划"):
                _discard_draft(s)
                st.rerun()
    if report := s.get("cp_control_result"):
        with st.expander("悬挂控制 · 计算证据",expanded=True):
            st.text(report["evidence_id"])
            st.dataframe({k:[report[name][k] for name in ("baseline","candidate")] for k in SAFETY_KEYS})
            st.download_button("下载试验报告 PDF",control_pdf(report),"control-copilot.pdf","application/pdf",on_click="ignore")
            st.button("打开悬挂控制实验室",on_click=navigate,args=(SUSPENSION_CONTROL,))
