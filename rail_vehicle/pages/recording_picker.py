"""Local file mapping and session selection for analysis and condition screening."""
from hashlib import sha256
import json
import re

import streamlit as st

from rail_vehicle.measurement_lab import SOURCE_LABELS, load_measurement
from rail_vehicle.recordings import activate, demo_pair, identity, register_csv, remember, set_pair, suggest_columns
from rail_vehicle.ui import CONDITION, MEASUREMENTS, TWIN, navigate
from rail_vehicle.vibration import VibrationUnavailableError


def _label(key):
    return st.session_state["session_recordings"][key]["manifest"]["title"] + " · " + key[:7]


def _local_file():
    upload = st.file_uploader("手机或实验设备 CSV", type="csv", max_upload_size=16)
    if not upload:
        st.caption("UTF-8 · 数值时间列（秒或毫秒）与加速度列。请核实设备轴向、单位及重力分量。")
        return
    blob = upload.getvalue()
    fields, clock, axes = suggest_columns(blob)
    scope = "mapping_" + sha256(blob).hexdigest()
    with st.container(key=scope):
        a, b, c = st.columns([2, 1, 3])
        time = a.selectbox("时间列", fields, index=fields.index(clock), key=f"{scope}_time")
        unit = b.selectbox("时间单位", ["s", "ms"], index=int(bool(re.search("ms|毫秒", time, re.I))), key=f"{scope}_unit_{time}")
        names = c.multiselect("加速度列", [f for f in fields if f != time],
                              default=[f for f in axes if f != time], max_selections=16, key=f"{scope}_names_{time}")
        mapping = {}
        for name in names:
            a, b, c = st.columns(3)
            label = a.selectbox(f"{name} · 单位", ["待确认", "m/s²", "g"], key=f"{scope}_unit_a_{name}")
            position = b.text_input(f"{name} · 测点", max_chars=100, key=f"{scope}_pos_{name}")
            axis = c.text_input(f"{name} · 正方向", max_chars=100, key=f"{scope}_axis_{name}")
            mapping[name] = dict(unit=label, position=position.strip() or "未知", axis=axis.strip() or "未知")
        a, b, c = st.columns(3)
        kind = a.selectbox("来源声明", ["unknown", "test", "measurement", "synthetic"], format_func=SOURCE_LABELS.get, key=f"{scope}_source")
        speed = b.text_input("运行速度（km/h）", placeholder="未知留空", key=f"{scope}_speed")
        route = c.text_input("线路或试验位置", max_chars=100, key=f"{scope}_route")
        condition = st.text_input("工况与载荷", max_chars=300, key=f"{scope}_condition")
        if st.button("确认映射并登记", type="primary", disabled=not names):
            if any(item["unit"] == "待确认" for item in mapping.values()):
                raise ValueError("请先核实每个加速度通道的原始单位。")
            remember(st.session_state, register_csv(blob, upload.name, time, unit, mapping,
                                                    kind=kind, condition=condition, speed=speed, route=route))


def _examples():
    if st.button("载入两段合成振动", icon=":material/science:"):
        remember(st.session_state, *demo_pair())


def _monitor(key):
    state = st.session_state
    others = [i for i in state["session_recordings"] if i != key]
    state.update(monitor_target=key, monitor_reference=others[-1] if others else None)
    navigate(CONDITION)


def select_recording():
    state = st.session_state
    try:
        with st.container(horizontal=True, vertical_alignment="center"):
            _examples()
            st.caption("记录仅在当前会话复用，刷新前请下载结果。")
        with st.expander("导入手机或设备数据", expanded="measurement_record" not in state):
            _local_file()
        with st.expander("公开数据 · CSV 与来源清单"):
            with st.form("measurement_upload"):
                csv_file = st.file_uploader("实测 CSV", type=["csv"], max_upload_size=16)
                metadata = st.file_uploader("来源清单 JSON", type=["json"], max_upload_size=1)
                submitted = st.form_submit_button("校验并登记")
            if submitted:
                if not csv_file or not metadata or metadata.size > 32_768:
                    raise ValueError("请提供 CSV 和不超过 32 KiB 的来源清单。")
                remember(state, load_measurement(csv_file.getvalue(), json.loads(metadata.getvalue())))
    except (VibrationUnavailableError, ValueError) as error:
        st.error(str(error))
    records = state.get("session_recordings", {})
    if not records:
        return None
    current = identity(state["measurement_record"])
    a, b, c = st.columns([3, 2, 2], vertical_alignment="bottom")
    choice = a.selectbox("当前振动记录", list(records), index=list(records).index(current), format_func=_label)
    selected = records[choice]
    activate(state, selected)
    b.button("用此记录做状态监测", on_click=_monitor, args=(choice,))
    c.download_button("下载来源清单", json.dumps(selected["manifest"], ensure_ascii=False, indent=2),
                      "measurement-manifest.json", "application/json", on_click="ignore")
    return selected


def select_pair(legacy_upload):
    state = st.session_state
    with st.container(horizontal=True):
        st.button("打开在线采集与状态估计", on_click=navigate, args=(TWIN,),
                  kwargs={"twin_section": "在线采集与状态估计"})
        st.button("到数据中心登记", on_click=navigate, args=(MEASUREMENTS,), icon=":material/database:")
        try:
            _examples()
        except (ValueError, VibrationUnavailableError) as error:
            st.error(str(error))
    with st.expander("直接登记两组公开数据"):
        legacy_upload()
    records = state.get("session_recordings", {})
    if len(records) < 2:
        st.info("请选择两个独立批次做基线对照，或载入合成记录体验 18–20 秒的振动变化。")
        return None
    keys = list(records)
    pair = state.get("condition_pair")
    a, b = st.columns(2)
    selected = []
    for i, (col, label, key) in enumerate(((a, "参考基线", "monitor_reference"), (b, "待监测记录", "monitor_target"))):
        preferred = state.get(key) or (identity(pair[i]) if pair else keys[i-2])
        if preferred not in keys:
            preferred = keys[i-2]
        selected.append(col.selectbox(label, keys, index=keys.index(preferred), format_func=_label))
    state.update(monitor_reference=selected[0], monitor_target=selected[1])
    try:
        set_pair(state, [records[key] for key in selected])
    except ValueError as error:
        st.warning(str(error))
        return None
    return state["condition_pair"]
