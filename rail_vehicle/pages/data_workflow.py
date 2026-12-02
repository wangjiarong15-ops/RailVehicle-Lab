"""Navigation between local vehicle, CSV import and single-batch analysis pages."""

import streamlit as st

from rail_vehicle.ui import AI, ANALYSIS, ANOMALIES, ANALYSIS_MODE, BATCH_VIEWS, BOGIE, COMPARISON, DEMO_DATA, REPORT, analysis_inputs, navigate


ANALYSIS_TARGET = "analysis_batch_target"
ANALYSIS_REPLAY_SCOPE = "analysis_replay_scope"
REPORT_COMPARISON = "analysis_report_comparison"
IMPORT_VEHICLE = "import_vehicle_target"
WORKBENCH_SOURCE = "workbench_analysis_source"
WORKBENCH_RETURN = "workbench_analysis_return"
DEMO_EVIDENCE_SCOPE = "workbench_demo_evidence_scope"
EVIDENCE_RETURN = "workbench_evidence_return"
BATCH_HANDOFF = "workbench_batch_handoff"
AI_REPLAY_SCOPE = "workbench_ai_replay_scope"


def evidence_replay_scope(selection):
    scoped = st.session_state.get(AI_REPLAY_SCOPE)
    return scoped[1] if scoped and scoped[0] == selection else None


def remember_workbench_selection():
    """Keep UI inputs across a visit to the existing 3D or evidence view."""
    route = st.session_state.get("navigation_page")
    if route not in BATCH_VIEWS:
        return
    inputs = analysis_inputs()
    handoff = st.session_state.get(BATCH_HANDOFF)
    if route == ANOMALIES and handoff and handoff.get("event_index") is not None:
        inputs["anomaly_review_event"] = handoff["event_index"]
    st.session_state[WORKBENCH_RETURN] = (route, inputs)


def return_to_workbench(comparison=None, *, prepare_report=False):
    route, inputs = st.session_state.pop(WORKBENCH_RETURN)
    if comparison is not None:
        inputs[REPORT_COMPARISON] = comparison
        if comparison.fictional:
            inputs[WORKBENCH_SOURCE] = "demo"
    if prepare_report and route == DEMO_DATA:
        inputs[WORKBENCH_SOURCE] = "demo"
    if comparison is not None or prepare_report:
        route = REPORT
    navigate(route, **{**inputs, ANALYSIS_MODE: "single"})


def open_copilot():
    from rail_vehicle.ui import COPILOT
    handoff = st.session_state.get(BATCH_HANDOFF)
    settings = {}
    if handoff and handoff.get("copilot_data"):
        remember_workbench_selection()
        settings = dict(cp_handoff=handoff, cp_source="当前分析窗口")
    navigate(COPILOT, **settings)


def open_replay_copilot(selection, track, window, threshold):
    from rail_vehicle.copilot.context import MAX_ROWS
    from rail_vehicle.pages.bogie import DEMO
    from rail_vehicle.replay_evidence import ReplayEvidenceScope
    from rail_vehicle.ui import COPILOT
    import sqlite3

    scope = ReplayEvidenceScope.from_window(track, window)
    if scope.count > MAX_ROWS:
        st.session_state["cp_window_notice"] = f"回放窗口超过 {MAX_ROWS:,} 条，请缩小窗口后再进入 AI 助手。"
        return
    fictional = selection[0] == DEMO
    batch_id = selection[-1]
    if fictional:
        from rail_vehicle.demo_data import analysis_demo_data
        vehicle, batches, _ = analysis_demo_data()
    else:
        from rail_vehicle.run_data import list_vehicle_batches
        from rail_vehicle.vehicle_data import get_vehicle
        try:
            vehicle = get_vehicle(selection[1])
            batches = list_vehicle_batches(selection[1]) if vehicle else ()
        except (sqlite3.Error, OSError):
            vehicle, batches = None, ()
    batch = next((row for row in batches if row["id"] == batch_id), None)
    if not vehicle or not batch or batch["sample_count"] != scope.batch_count:
        st.session_state["cp_window_notice"] = "回放批次已变化或暂时不可用，请重新选择批次核查。"
        return
    rows = [dict(row, timestamp=row.get("source_time", row["timestamp"]))
            for row in track.samples[scope.first_row:scope.last_row+1]]
    current = st.session_state.get(BATCH_HANDOFF)
    preferred = None
    if current:
        target = current["target"]
        if (target["vehicle_id"], target["batch_id"], target["threshold"], target.get("scope")) == (
                vehicle["id"], batch_id, threshold, scope):
            preferred = current["evidence_id"]
    navigate(COPILOT, cp_source="当前分析窗口", cp_handoff={
        "target": dict(fictional=fictional, scope=scope),
        "evidence_selection": dict(threshold=threshold, row_span=(scope.first_row+1, scope.last_row+1)),
        "copilot_data": (vehicle, batch, rows), "evidence_id": preferred,
    })


def select_workspace_page(page):
    """Carry only the result actually computed on the active batch view."""
    current = st.session_state.get("navigation_page")
    if current == page:
        return
    handoff = st.session_state.get(BATCH_HANDOFF) if current in BATCH_VIEWS else None
    from rail_vehicle.ui import COPILOT, LINKED, SIMULATION
    if page == BOGIE and current in (LINKED, SIMULATION):
        navigate(BOGIE, bogie_source="独立教学动画")
        return
    if handoff and page == COPILOT:
        open_copilot()
        return
    if handoff and page == SIMULATION:
        remember_workbench_selection()
        navigate(SIMULATION)
        return
    if page == COPILOT and current == COMPARISON:
        from rail_vehicle.ai.center_state import current_context
        context = current_context(st.session_state,"batch")
        if context:
            sel = context["selection"]
            ids = sel["batch_ids"]
            if len(ids)>=2:
                vehicle = sel["vehicle_id"]
                prefix = "历史导入批次_"+str(vehicle)
                navigate(COPILOT, cp_source="历史导入批次", cp_vehicle=vehicle,
                         **{"cp_batch_"+prefix:ids[0],"cp_other_"+prefix:ids[1]})
                return
    if page == COPILOT and current in (BOGIE, LINKED):
        from rail_vehicle.pages.bogie import LOOP_KEY
        selected = st.session_state.get("bogie_selection",())
        loop = st.session_state.get(LOOP_KEY)
        track = st.session_state.get("bogie_track")
        if loop and track is not None and loop["track"] is track:
            open_replay_copilot(selected, track, loop["window"], loop["threshold"])
            return
        if selected and selected[0] in ("历史运行批次","内置虚构演示") and len(selected)>=2:
            demo = selected[0]=="内置虚构演示"
            if demo or len(selected)==3:
                vehicle,batch = (-1,selected[-1]) if demo else selected[1:]
                source = "内置虚构批次" if demo else "历史导入批次"
                threshold = st.session_state.get("bogie_threshold",1.)
                if st.session_state.get("cp_bound_batch") != ("demo" if demo else "history",vehicle,batch,threshold):
                    suffix = source+"_"+str(vehicle)
                    navigate(COPILOT,cp_source=source,cp_vehicle=vehicle,cp_threshold=threshold,
                             **{"cp_batch_"+suffix:batch,"cp_other_"+suffix:None})
                    return
    if handoff and page == AI:
        # Local imports keep the link helpers reusable without an import cycle.
        from rail_vehicle.pages.ai_link import _open_center
        from rail_vehicle.pages.run_analysis import _open_demo_evidence
        if handoff["target"]["fictional"]:
            _open_demo_evidence(*handoff["demo_evidence"])
        else:
            _open_center("single", handoff["evidence_id"], handoff["evidence_selection"], handoff["target"].get("scope"))
        return
    if handoff and page in (BOGIE, LINKED):
        from rail_vehicle.pages.bogie_link import _open_replay
        event = handoff.get("event_target") if page == LINKED else None
        _open_replay("bogie_evidence_target" if event else "bogie_batch_target",
                     event or handoff["target"], True, page=page)
        return
    if current == COMPARISON and page == AI:
        from rail_vehicle.ai.center_state import current_context
        from rail_vehicle.pages.ai_link import _open_center
        if current_context(st.session_state, "batch") is not None:
            _open_center("batch")
            return
    settings = {ANALYSIS_MODE: "single"}
    if current == DEMO_DATA and page in BATCH_VIEWS:
        settings[WORKBENCH_SOURCE] = "demo"
    if handoff and not handoff["target"]["fictional"]:
        vehicle_id = handoff["target"]["vehicle_id"]
        if page == COMPARISON:
            settings["comparison_vehicle_id"] = vehicle_id
        elif page == "车辆参数":
            settings["vehicle_focus_target"] = vehicle_id
        elif page == "CSV 数据导入":
            settings[IMPORT_VEHICLE] = vehicle_id
    navigate(page, **settings)


def remember_evidence_selection(*, fictional):
    """Keep one evidence-to-replay return step within the originating analysis."""
    if (WORKBENCH_RETURN not in st.session_state
            or fictional != (DEMO_EVIDENCE_SCOPE in st.session_state)):
        return
    keys = ("ai_demo_evidence",) if fictional else (
        "ai_center_evidence_single", "ai_center_cited_event", "ai_center_timeout",
    )
    settings = {key: st.session_state[key] for key in keys if key in st.session_state}
    settings.update(ai_center_demo=fictional, ai_center_show_history=False)
    if not fictional:
        settings.update((key, value) for key, value in st.session_state.items()
                        if key.startswith("ai_center_model_"))
        settings["ai_center_requested_kind"] = "single"
    st.session_state[EVIDENCE_RETURN] = settings


def return_to_evidence():
    navigate(AI, **st.session_state.pop(EVIDENCE_RETURN))


def clear_workbench_navigation(page):
    from rail_vehicle.ui import COPILOT, SIMULATION
    if page != SIMULATION:
        st.session_state.pop("frame_sensor_target", None)
    if page not in (AI, BOGIE, COPILOT, SIMULATION):
        st.session_state.pop(WORKBENCH_RETURN, None)
        st.session_state.pop(AI_REPLAY_SCOPE, None)
    if page != BOGIE:
        st.session_state.pop(EVIDENCE_RETURN, None)
    if page != AI and EVIDENCE_RETURN not in st.session_state:
        st.session_state.pop(DEMO_EVIDENCE_SCOPE, None)


def render_workbench_return(key):
    if WORKBENCH_RETURN in st.session_state:
        st.button("返回原分析范围", key=key, icon=":material/arrow_back:", on_click=return_to_workbench)


def render_original_report_link(key):
    origin = st.session_state.get(WORKBENCH_RETURN)
    if origin is not None and origin[0] in BATCH_VIEWS and origin[0] != REPORT:
        st.button("按原分析范围准备报告", key=key, icon=":material/description:",
                  help="沿用进入当前页面前的批次、范围和异常阈值。",
                  on_click=return_to_workbench, kwargs={"prepare_report": True})


def render_replay_return():
    if EVIDENCE_RETURN in st.session_state:
        st.button("返回证据核查", key="bogie_return_evidence", icon=":material/arrow_back:",
                  on_click=return_to_evidence)
    origin = st.session_state.get(WORKBENCH_RETURN)
    if origin is None:
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        render_workbench_return("bogie_return_analysis")
        if EVIDENCE_RETURN not in st.session_state:
            render_original_report_link("bogie_original_report")


def open_analysis(vehicle_id, batch_id=None, *, threshold=None, scope=None, page=ANALYSIS, saved=None):
    settings = {ANALYSIS_TARGET: {"vehicle_id": vehicle_id, "batch_id": batch_id},
                "dynamics_vehicle_id": vehicle_id, WORKBENCH_SOURCE: "history", ANALYSIS_MODE: "single"}
    if batch_id is not None:
        settings["dynamics_batch_id"] = batch_id
    if threshold is not None:
        settings[ANALYSIS_TARGET]["threshold"] = threshold
    if scope is not None:
        settings[ANALYSIS_TARGET]["scope"] = scope
    if saved is not None:
        settings[ANALYSIS_TARGET]["saved"] = saved
    navigate(page, **settings)


def analysis_button(container, *, label, key, vehicle_id, batch_id=None, threshold=None, scope=None, primary=False,
                    page=ANALYSIS):
    container.button(label, key=key, width="stretch", type="primary" if primary else "secondary",
                     on_click=open_analysis, args=(vehicle_id, batch_id),
                     kwargs=dict(threshold=threshold, scope=scope, page=page))


def import_button(container, *, label, key, vehicle_id=None, primary=False):
    container.button(label, key=key, width="stretch", type="primary" if primary else "secondary", on_click=navigate,
                     args=("CSV 数据导入",), kwargs={IMPORT_VEHICLE: vehicle_id})
