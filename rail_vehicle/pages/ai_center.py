"""Opt-in AI interpretation and local review of saved evidence snapshots."""

from dataclasses import replace
from collections import Counter
from datetime import datetime, timezone
from sqlite3 import Error as DatabaseError

import streamlit as st

from rail_vehicle import db
from rail_vehicle.ai.center_state import CONTEXTS, STALE_KEY, STATE_KEY, current_context, evidence_rule_version
from rail_vehicle.ai.config import AIConfig
from rail_vehicle.ai.evidence_view import (CATEGORY_NAMES, batch_ref_name, display_evidence_rows, event_option_label,
                                           evidence_detail_catalog, has_unverified_numbers)
from rail_vehicle.ai.history import delete_history, list_history, load_history, save_history
from rail_vehicle.ai.openai_provider import build_evidence_request, create_configured_provider
from rail_vehicle.ai.provider import AIProviderUnavailable, serialize_request_json
from rail_vehicle.ai.ui import (ai_configuration_message, clear_result, invalidate_stale_result,
                               render_validated_result, request_ai_analysis, selection_fingerprint,
                               status_message)
from rail_vehicle.deployment import public_demo_enabled
from rail_vehicle.event_anchor import anchors_by_evidence
from rail_vehicle.pages.bogie_link import event_replay_button
from rail_vehicle.pages.data_workflow import (
    DEMO_EVIDENCE_SCOPE, WORKBENCH_RETURN, WORKBENCH_SOURCE, evidence_replay_scope,
    render_original_report_link, render_workbench_return, return_to_workbench,
)
from rail_vehicle.review_labels import batch_label
from rail_vehicle.run_data import list_vehicle_batches
from rail_vehicle.timestamp_utils import format_evidence_timestamp
from rail_vehicle.ui import ANALYSIS_MODE, navigate, page_title


_HISTORY_LABELS = {analysis_type: label for label, analysis_type, _ in CONTEXTS.values()}
_DESTINATIONS = {"single": "运行分析", "batch": "批次对比", "ml": "机器学习异常检测",
                 "vibration": "振动与平稳性分析", "fleet": "多车辆运行对比"}


def _batch_labels(payload, selection):
    local = selection.get("selection", selection)
    vehicle = local.get("vehicle_id", local.get("vehicle"))
    batch_ids = local.get("batch_ids", ())
    if local.get("batch_id", local.get("batch")):
        batch_ids = (local.get("batch_id", local.get("batch")),)
    if "reference" in local and "target" in local:
        batch_ids = (local["reference"], local["target"])
    entries = [(vehicle, batch) for batch in batch_ids] if vehicle else []
    if "entries" in local:
        entries = [(entry["vehicle_id"], entry["batch_id"]) for entry in local["entries"]]
    refs = [item["batch_ref"] for item in payload.get("batches", ())]
    if not refs and payload.get("selection", {}).get("batch_ref"):
        refs = [payload["selection"]["batch_ref"]]
    result, batches = {}, {}
    try:
        for ref, (vehicle, batch) in zip(refs, entries):
            if vehicle not in batches and vehicle > 0:
                batches[vehicle] = {row["id"]: batch_label(row) for row in list_vehicle_batches(vehicle, db.DB_PATH)}
            result[ref] = (f"虚构批次 {-batch}" if batch < 0 else
                           batches.get(vehicle, {}).get(batch, f"#{batch} · 批次明细未记录"))
    except (DatabaseError, OSError):
        pass
    return result


def _evidence_selector(details, events, key, *, label="核查证据", grouped=False, batch_labels=None):
    options = sorted(details, key=lambda item: item not in events)
    if grouped:
        categories = [category for category in CATEGORY_NAMES
                      if any(details[item][0]["类别"] == category for item in options)]
        groups = ["all", *categories]
        group_key = f"{key}_group"
        if st.session_state.get(group_key) not in groups:
            st.session_state.pop(group_key, None)
        group = st.selectbox("证据类型", groups, format_func=lambda value: CATEGORY_NAMES.get(value, "全部类型"),
                             key=group_key)
        if group != "all":
            options = [item for item in options if details[item][0]["类别"] == group]
    if st.session_state.get(key) not in options:
        st.session_state.pop(key, None)

    def option(item):
        if item in events:
            return event_option_label(events[item])
        row = display_evidence_rows(details[item][:1], batch_labels)[0]
        return f"{row['指标']} · {row['值']} {row['单位']} · {row['批次范围']}"

    names = {item: option(item).strip() for item in options}
    totals = Counter(names.values())
    duplicates = Counter()
    for item, name in names.items():
        if totals[name] > 1:
            duplicates[name] += 1
            names[item] = f"{name}（第 {duplicates[name]} 项）"
    evidence_id = st.selectbox(label, options, format_func=names.__getitem__, key=key)
    st.caption(f"证据 ID · {evidence_id}")
    return evidence_id


def _render_history():
    with st.expander("本会话 AI 分析记录"):
        history = st.session_state.get("ai_center_history", ())
        if not history:
            st.caption("本会话还没有通过校验的 AI 解读。")
        for label, metadata in history:
            st.write(f"{label} · {metadata['provider']} / {metadata['model']}")
            st.caption(format_evidence_timestamp(metadata["generated_at"]))
            if metadata.get("evidence_settings_fingerprint"):
                st.caption(f"证据设置指纹 · {metadata['evidence_settings_fingerprint']}")
        if history:
            st.caption("仅保留最近 10 次通过校验的生成记录。")


def _event_button(event, selection, key, label, *, from_evidence=False, anchor=None, scope=None):
    event_replay_button(label=label, key=key, vehicle_id=selection["vehicle_id"],
                        batch_id=selection["batch_id"], threshold=selection["threshold"],
                        timestamp=event["start_timestamp"], axis=event["type"], row_span=selection.get("row_span"),
                        from_evidence=from_evidence, anchor=anchor, scope=scope)


def _cited_event_links(analysis, events, selection, *, key_prefix="ai_center", from_evidence=False, replay_anchors=None,
                       scope=None):
    claims = [analysis["summary"]]
    for section in ("observations", "possible_causes", "further_checks", "limitations"):
        claims.extend(analysis[section])
    cited = {evidence_id for claim in claims for evidence_id in claim["evidence_ids"]}
    matches = {event["evidence_id"]: event for event in events if event["evidence_id"] in cited}
    if matches:
        details = {eid: None for eid in matches}
        evidence_id = _evidence_selector(details, matches, f"{key_prefix}_cited_event", label="AI 解读引用的异常区段")
        _event_button(matches[evidence_id], selection, f"{key_prefix}_cited_event_jump", "回放 AI 引用的统计区段",
                      from_evidence=from_evidence, anchor=(replay_anchors or {}).get(evidence_id), scope=scope)
        st.caption("定位依据为原统计区段。高亮表示关联结构，不能确认部件故障。")
    else:
        st.caption("本次 AI 解读未引用可定位的异常区段。")


def _render_archived_scope(payload, selection, record):
    kind = payload["analysis_type"]
    if record["data_source"] == "demo":
        st.info("此记录来自内置虚构实验，不是实际车辆测量。")
    if kind == "single_batch":
        st.caption(f"保存时的分析范围：{format_evidence_timestamp(selection['selected_start'])} 至 "
                   f"{format_evidence_timestamp(selection['selected_end'])}")
        st.caption(f"加速度阈值：{selection['threshold']:g} m/s²")
        if "row_span" in selection:
            first, last = selection["row_span"]
            st.caption(f"三维回放窗口：批次第 {first:,}–{last:,} 条观测。")
    mapping = []
    if kind == "batch_comparison":
        mapping = [(selection["vehicle_id"], batch) for batch in selection["batch_ids"]]
    elif record["data_source"] == "history" and kind != "single_batch":
        local = selection["selection"]
        if kind == "ml_experiment":
            mapping = [(local["vehicle"], local["reference"]), (local["vehicle"], local["target"])]
        elif kind == "vibration_experiment":
            mapping = [(local["vehicle"], local["batch"])]
        elif kind == "fleet_comparison":
            mapping = [(entry["vehicle_id"], entry["batch_id"]) for entry in local["entries"]]
    labels = _batch_labels(payload, selection)
    if mapping:
        with st.expander("匿名批次对应的本机记录"):
            st.dataframe([{"证据批次": f"批次 {index}", "车辆 ID": vehicle,
                           "运行批次": labels.get(f"B{index}", f"#{batch}")}
                          for index, (vehicle, batch) in enumerate(mapping, 1)], hide_index=True)
    ranges = payload.get("experiment", {}).get("ranges", ())
    if ranges:
        with st.expander("保存时的实验时间范围"):
            st.dataframe([{"证据批次": batch_ref_name(row["batch_ref"], labels),
                           "开始时间": format_evidence_timestamp(row["start"]),
                           "结束时间": format_evidence_timestamp(row["end"])}
                          for row in ranges], hide_index=True)


def _render_archived_evidence(payload, record_id):
    catalog = evidence_detail_catalog(payload)
    if not catalog:
        return
    with st.expander("查看全部已保存证据"):
        st.caption("这些是保存时的 Python 计算结果，包括 AI 没有引用的指标。")
        events = {event["evidence_id"]: event for event in payload.get("anomaly_events", ())}
        evidence_id = _evidence_selector(catalog, events, f"ai_history_evidence_{record_id}", grouped=True)
        st.dataframe(display_evidence_rows(catalog[evidence_id]), hide_index=True, width="stretch")


def _render_local_history():
    st.subheader("本机保存的 AI 解读")
    st.caption("这里展示保存当时的证据快照。查看或删除不会调用 AI；三维跳转会在当前批次中重新查找对应样本。")
    history_filter = st.selectbox("筛选分析类型", ["all", *_HISTORY_LABELS],
                                  format_func=lambda value: _HISTORY_LABELS.get(value, "全部类型"),
                                  key="ai_history_filter")
    analysis_type = None if history_filter == "all" else history_filter
    page_key = f"ai_local_history_page_{history_filter}"
    try:
        records, page, last = list_history(st.session_state.get(page_key, 0), analysis_type=analysis_type)
    except (DatabaseError, OSError):
        st.warning("暂时无法读取本机历史。当前会话的分析和报告不受影响。")
        return
    st.session_state[page_key] = page
    if st.session_state.pop("ai_local_history_deleted", False):
        st.success("所选历史记录已删除。")
    if not records:
        st.info("当前类型没有已保存的解读。" if analysis_type else
                "本机还没有保存的解读。生成通过校验的 AI 解读后，可点击“保存到本机历史”。")
        return
    if last:
        previous, position, following = st.columns([1, 2, 1])
        with previous:
            if st.button("上一页", key="ai_history_prev", disabled=page == 0):
                st.session_state[page_key] = page - 1
                st.rerun()
        position.caption(f"第 {page + 1} / {last + 1} 页")
        with following:
            if st.button("下一页", key="ai_history_next", disabled=page == last):
                st.session_state[page_key] = page + 1
                st.rerun()
    by_id = {record["id"]: record for record in records}

    def label(record_id):
        row = by_id[record_id]
        date = format_evidence_timestamp(row["generated_at"])
        kind = _HISTORY_LABELS.get(row["analysis_type"], "未知类型")
        origin = "虚构实验" if row["data_source"] == "demo" else "历史批次"
        vehicle = f" · 车辆 #{row['vehicle_id']}" if row["vehicle_id"] else ""
        batch = f" / 批次 #{row['batch_id']}" if row["batch_id"] else ""
        return f"#{record_id} · {kind} · {origin}{vehicle}{batch} · {date}"

    record_key = f"ai_history_record_{history_filter}_{page}"
    if st.session_state.get(record_key) not in by_id:
        st.session_state[record_key] = next(iter(by_id))
    record_id = st.selectbox("保存的分析记录", list(by_id), format_func=label, key=record_key)
    with st.expander("管理此记录"):
        confirmed = st.checkbox("确认只删除这条 AI 解读及其证据快照", key=f"ai_history_confirm_{record_id}")
        if st.button("删除所选记录", key=f"ai_history_delete_{record_id}", disabled=not confirmed):
            try:
                delete_history(record_id)
            except (DatabaseError, OSError):
                st.warning("暂时无法删除，请检查本机数据库权限后重试。")
            else:
                st.session_state["ai_local_history_deleted"] = True
                st.rerun()
    try:
        saved = load_history(record_id)
    except (DatabaseError, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        st.warning("这条历史记录无法读取或证据校验未通过，已阻止显示。")
        return
    if saved is None:
        st.info("所选记录已不存在，请选择其他记录。")
        return
    payload, selection, result = saved
    st.caption(f"服务商 · {by_id[record_id]['provider']}")
    if result.get("evidence_settings_fingerprint"):
        st.caption(f"证据设置指纹 · {result['evidence_settings_fingerprint']} · {result['evidence_rule_version']}")
    _render_archived_scope(payload, selection, by_id[record_id])
    if render_validated_result(result, payload, st, review_numbers=True, batch_labels=_batch_labels(payload, selection)):
        if payload["analysis_type"] == "single_batch":
            _cited_event_links(result["analysis"], payload["anomaly_events"], selection,
                               key_prefix=f"ai_history_{record_id}")
        else:
            st.caption("这份证据没有可直接定位的单批次阈值区段，无法跳转至三维样本。")
        _render_archived_evidence(payload, record_id)


def _render_save_history(payload, selection, result):
    st.caption("保存后可离线回查。仅写入本机 SQLite，包括当前范围、聚合证据和通过校验的解读。")
    if st.button("保存到本机历史", key="ai_center_save_history"):
        try:
            created = save_history(payload, selection, result)
        except (DatabaseError, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            st.warning("本次解读未能写入本机历史。当前会话的解读仍可查看。")
        else:
            st.success("已保存到本机历史。" if created else "这次解读已在本机历史中。")


def _render_demo_evidence():
    from rail_vehicle.ai.context import build_single_batch_payload
    from rail_vehicle.anomaly import detect_anomalies_with_anchors
    from rail_vehicle.demo_data import analysis_demo_data
    from rail_vehicle.dynamics import analyze_run_data

    st.info("虚构数据证据演示 · 数值由 Python 计算；本演示未生成 AI 解读，也不读取 AI 配置。")
    scoped = st.session_state.get(DEMO_EVIDENCE_SCOPE)
    playback_scope = None
    if scoped:
        payload, selection, replay_anchors = scoped
        playback_scope = evidence_replay_scope(selection)
        vehicle_id, batch, threshold = (selection[name] for name in ("vehicle_id", "batch_id", "threshold"))
        st.caption(f"虚构批次 {-batch} · 阈值 {threshold:g} m/s² · 当前分析范围："
                   f"{format_evidence_timestamp(selection['selected_start'])} — {format_evidence_timestamp(selection['selected_end'])}")
    else:
        vehicle, batches, samples = analysis_demo_data()
        vehicle_id = vehicle["id"]
        batch = st.selectbox("虚构证据批次", [item["id"] for item in batches],
                             format_func=lambda value: f"虚构批次 {-value}", key="ai_demo_batch")
        if "ai_demo_threshold" not in st.session_state:
            st.session_state["ai_demo_threshold"] = 1.0
        threshold = st.number_input("加速度绝对值阈值（m/s²）", min_value=0.0, value=None,
                                    step=0.1, key="ai_demo_threshold")
        threshold = 1.0 if threshold is None else threshold
        analysis = analyze_run_data(samples[batch], threshold)
        anomalies, anchors = detect_anomalies_with_anchors(analysis["samples"], threshold)
        payload = build_single_batch_payload(analysis=analysis, anomalies=anomalies, vehicle=vehicle,
                                             batch_ref="B1", selected_start=analysis["samples"][0]["timestamp"],
                                             selected_end=analysis["samples"][-1]["timestamp"])
        replay_anchors = anchors_by_evidence(payload, anchors)
    events = {event["evidence_id"]: event for event in payload["anomaly_events"]}
    catalog = evidence_detail_catalog(payload)
    facts, guide = st.columns([2, 1])
    with facts, st.container(border=True):
        st.subheader("核查 Python 计算的证据")
        evidence_id = _evidence_selector(catalog, events, "ai_demo_evidence", label="虚构证据 ID", grouped=True)
        rows = display_evidence_rows(catalog[evidence_id])
        st.dataframe([{"指标": row["指标"], "值 / 单位": f"{row['值']} {row['单位']}".strip()}
                      for row in rows], hide_index=True, width="stretch")
        st.caption(f"计算口径：{rows[0]['口径']}")
        if evidence_id in events:
            event = events[evidence_id]
            event_replay_button(label="在三维回放中查看虚构区段", key="ai_demo_bogie_jump",
                                vehicle_id=vehicle_id, batch_id=batch, threshold=threshold,
                                timestamp=event["start_timestamp"], axis=event["type"], fictional=True,
                                from_evidence=bool(scoped), anchor=replay_anchors.get(evidence_id),
                                scope=playback_scope)
    with guide, st.container(border=True):
        st.subheader("如何解释证据")
        st.write("证据 ID 对应聚合指标或异常区段，可以回查计算口径和样本。")
        st.caption("超过阈值描述的是数据状态。即使 AI 引用了正确证据，可能原因也需要进一步验证。")
        if WORKBENCH_RETURN in st.session_state:
            render_workbench_return("ai_demo_return_analysis")
            render_original_report_link("ai_demo_original_report")
        else:
            public = public_demo_enabled()
            st.button("返回分析工作台" if public else "返回演示中心", key="ai_demo_back", on_click=navigate,
                      args=("统计与异常演示" if public else "演示中心",))


def _service_settings():
    try:
        config = AIConfig.from_sources()
    except Exception:
        st.warning("AI 配置读取失败，请检查本地配置；离线分析和报告仍可使用。")
        config = AIConfig(enabled=False)
    with st.expander("AI 服务设置"):
        st.caption(f"服务商：{config.provider}。密钥仅从本机配置读取。")
        model_key = f"ai_center_model_{config.provider}"
        source_key = f"ai_center_config_model_{config.provider}"
        # Preserve manual edits unless this provider's default config changes.
        if model_key not in st.session_state or (source_key in st.session_state and st.session_state[source_key] != config.model):
            st.session_state[model_key] = config.model
        st.session_state[source_key] = config.model
        model = st.text_input("模型名称", key=model_key)
        timeout = st.number_input("超时（秒）", min_value=1, max_value=300,
                                  value=int(config.timeout), key="ai_center_timeout")
        st.caption("模型与超时调整仅作用于当前会话。")
    config = replace(config, model=model.strip(), timeout=float(timeout))
    unavailable = ai_configuration_message(config)
    if unavailable:
        st.warning(unavailable)
    else:
        st.success("AI 服务已配置；仅在主动点击后请求。")
    return config, unavailable


def _render_evidence(payload, selection, events, labels, kind, can_jump, replay_anchors, playback_scope):
    st.subheader("数据与证据")
    st.caption("下列信息为 Python 已计算事实；证据范围匹配不证明自然语言推理正确。")
    with st.expander("分析范围（仅本地）"):
        st.json(selection)
    try:
        details = evidence_detail_catalog(payload)
        if can_jump:
            st.metric("规则异常区段（按方向）", f"{len(events):,}", border=True)
            if events:
                lateral = sum(event["type"] == "lateral" for event in events.values())
                st.caption(f"横向 {lateral:,} 个 · 垂向 {len(events) - lateral:,} 个。")
            else:
                st.caption("本次筛选未检出超阈值区段；这一结果不能用于判定车辆安全。")
        st.caption(f"当前可引用 {len(details)} 个证据 ID。")
        if not details:
            st.info("当前分析没有可展示的证据。")
            return
        evidence_id = _evidence_selector(details, events, f"ai_center_evidence_{kind}", grouped=True, batch_labels=labels)
        rows = display_evidence_rows(details[evidence_id], labels)
        st.dataframe([{"指标": row["指标"], "值 / 单位": f"{row['值']} {row['单位']}".strip()} for row in rows],
                     hide_index=True, width="stretch")
        st.caption(f"类别 · {rows[0]['类别']} / 轴向 · {rows[0]['轴向']} / 批次 · {rows[0]['批次范围']}")
        st.caption(f"计算口径：{rows[0]['口径']}")
        if can_jump and (event := events.get(evidence_id)):
            _event_button(event, selection, "ai_center_evidence_jump", "在三维回放中查看此区段",
                          from_evidence=True, anchor=replay_anchors.get(evidence_id), scope=playback_scope)
            st.caption("跳转使用原始统计证据的时间和阈值。")
    except (ValueError, TypeError, KeyError):
        st.warning("当前证据目录无法读取，请返回分析页面重新计算。")


def render():
    page_title("AI 分析中心", "核查计算证据 / 主动生成解读 / 回查本机记录")
    st.caption("AI 内容仅供辅助参考，不构成故障、事故、安全、法规或标准舒适等级结论。")
    banner = st.empty()
    public = public_demo_enabled()
    if public or st.toggle("查看离线虚构证据演示", key="ai_center_demo"):
        banner.warning("虚构演示数据 · 非实际测量。离线演示中的证据由 Python 计算，不调用 AI 服务。")
        if public:
            st.info("公开演示模式仅使用内置虚构证据，不调用 AI 服务。")
        _render_demo_evidence()
        return
    if st.toggle("查看本机 AI 历史", key="ai_center_show_history"):
        _render_local_history()
        return

    state = st.session_state
    recorded = state.get(STATE_KEY, {})
    expired = state.get(STALE_KEY, ())
    available = {kind: current_context(state, kind) for kind in CONTEXTS if kind in recorded or kind in expired}
    if not available:
        st.info("当前会话还没有可核查的分析结果。先选择车辆和运行批次，完成分析后再回来解读证据。")
        st.button("前往分析工作台", key="ai_center_open_analysis", type="primary", on_click=navigate,
                  args=("运行分析",), kwargs={ANALYSIS_MODE: "single"})
        _render_history()
        return

    requested = state.pop("ai_center_requested_kind", None)
    if requested in available:
        state["ai_center_kind"] = requested
    if state.get("ai_center_kind") not in available:
        state["ai_center_kind"] = next((kind for kind, item in available.items() if item), next(iter(available)))
    analysis_control, navigation = st.columns([2, 1], vertical_alignment="bottom")
    kind = analysis_control.selectbox("分析类型", list(available), format_func=lambda value: CONTEXTS[value][0],
                                      key="ai_center_kind")
    with navigation:
        if kind == "single" and WORKBENCH_RETURN in state:
            st.button("返回分析页面", on_click=return_to_workbench)
            render_original_report_link("ai_center_original_report")
        else:
            options = {ANALYSIS_MODE: "single", WORKBENCH_SOURCE: "history"} if kind == "single" else None
            st.button("返回分析页面", on_click=navigate, args=(_DESTINATIONS[kind],), kwargs=options)

    key = CONTEXTS[kind][2]
    item = available[kind]
    if item is None:
        clear_result(state, key)
        state.pop("ai_center_last_failure", None)
        st.warning("证据已过期")
        st.caption("请返回分析页面，按当前车辆、批次、时间范围、阈值和规则重新生成证据。")
        st.button("生成 AI 辅助解读", key="ai_center_generate", type="primary", disabled=True)
        _render_history()
        return

    payload, selection = item["payload"], item["selection"]
    labels = _batch_labels(payload, selection)
    playback_scope = evidence_replay_scope(selection) if kind == "single" else None
    if kind == "single" and "row_span" in selection:
        first, last = selection["row_span"]
        st.caption(f"当前证据范围：批次第 {first:,}–{last:,} 条观测。")
    elif kind == "single" and "selected_start" in selection:
        st.caption(f"当前分析范围：{format_evidence_timestamp(selection['selected_start'])} — "
                   f"{format_evidence_timestamp(selection['selected_end'])}")
    replay_anchors = item.get("replay_anchors", {})
    can_jump = kind == "single" and all(field in selection for field in ("vehicle_id", "batch_id", "threshold"))
    events = {event["evidence_id"]: event for event in payload.get("anomaly_events", ())}

    request_controls = st.container()
    controls, evidence = st.columns([1, 2])
    with controls:
        config, unavailable = _service_settings()
        st.info("仅发送已计算的聚合指标与异常事件，不发送原始 CSV、样本、备注或 PDF。")
        st.caption("可能原因和排查建议是待验证的假设。故障部位、成因和运行安全仍需独立确认。")
    with request_controls:
        action, preview = st.columns([1, 2], vertical_alignment="top")
        generate = action.button("生成 AI 辅助解读", key="ai_center_generate", type="primary", disabled=bool(unavailable))
        with preview.expander("查看将发送的内容"):
            try:
                request = build_evidence_request(payload, config)
            except AIProviderUnavailable as exc:
                st.caption(exc.user_message)
            else:
                serialized = serialize_request_json(request)
                st.caption(f"服务商 · {config.provider} / 模型 · {request['model'] or '未配置'}")
                st.caption(f"请求 JSON（UTF-8）· {len(serialized.encode('utf-8')):,} 字节")
                st.code(serialized, language="json", wrap_lines=True, height=320)
    with evidence:
        _render_evidence(payload, selection, events, labels, kind, can_jump,
                         replay_anchors, playback_scope)

    st.subheader("AI 辅助解读")
    failure_key = "ai_center_last_failure"
    fingerprint = item["evidence_settings_fingerprint"]
    failure_identity = (kind, item["input_fingerprint"], fingerprint, config.provider, config.model, config.timeout)
    previous_failure = state.get(failure_key)
    if unavailable or not isinstance(previous_failure, dict) or previous_failure.get("identity") != failure_identity:
        state.pop(failure_key, None)
    invalidate_stale_result(state, key, payload, selection)
    previous = state.get(key)
    metadata = previous.get("ai_metadata", {}) if isinstance(previous, dict) else {}
    if unavailable or (previous and previous.get("evidence_settings_fingerprint", fingerprint) != fingerprint) or (
            metadata and (metadata.get("provider") != config.provider or metadata.get("model") != config.model)):
        clear_result(state, key)

    if generate:
        clear_result(state, key)
        state.pop(failure_key, None)
        with st.spinner("正在解读已计算结果……"):
            result = request_ai_analysis(payload, config, has_data=True, provider_factory=create_configured_provider)
        if result.get("status") == "available" and result.get("scope_validation") == "verified":
            result["selection_fingerprint"] = selection_fingerprint(selection)
            result["evidence_settings_fingerprint"] = fingerprint
            result["numerical_validation"] = ("unverified" if has_unverified_numbers(result["analysis"], payload)
                                              else "verified")
            result["ai_metadata"] = dict(provider=config.provider, model=config.model,
                                         generated_at=datetime.now(timezone.utc).isoformat(), status="success",
                                         evidence_settings_fingerprint=fingerprint,
                                         evidence_rule_version=evidence_rule_version(payload))
            state[key] = result
            if result["numerical_validation"] == "verified":
                history = state.get("ai_center_history", ())
                state["ai_center_history"] = ((CONTEXTS[kind][0], result["ai_metadata"].copy()), *history)[:10]
        else:
            message = status_message(result)
            if result.get("code") == "incomplete_response" and not isinstance(result.get("diagnostics"), dict):
                message += "\n服务未提供安全诊断，请确认已刷新到最新页面后重试。"
            state[failure_key] = {"identity": failure_identity, "message": message}

    failure = state.get(failure_key)
    if isinstance(failure, dict):
        st.warning(failure["message"])
    saved = state.get(key)
    if saved is None:
        st.caption("尚未生成 AI 解读；可先在「数据与证据」核查本地计算结果。")
    elif saved.get("status") != "available" or saved.get("scope_validation") != "verified":
        clear_result(state, key)
        st.warning("AI 结果尚未完整验证，未展示。")
    elif not render_validated_result(saved, payload, st, review_numbers=True, batch_labels=labels):
        clear_result(state, key)
    else:
        if can_jump:
            _cited_event_links(saved["analysis"], events.values(), selection, from_evidence=True,
                               replay_anchors=replay_anchors, scope=playback_scope)
        if saved.get("numerical_validation") == "unverified":
            st.warning("上方高亮句子尚未核符，本次解读暂不可存入本机历史或写入报告。")
        else:
            _render_save_history(payload, selection, saved)
    _render_history()
