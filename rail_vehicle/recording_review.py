"""Read-only, local replay of evidence. Never submit file names or rows to a chat provider."""
from rail_vehicle.condition_monitor import analyze_condition
from rail_vehicle.measurement_lab import analyze_measurement, measurement_evidence


def bind_review(state, current, settings):
    from rail_vehicle.ui import CONDITION, MEASUREMENTS
    if current == CONDITION and state.get("condition_review"):
        settings["cp_condition_review"] = state["condition_review"]
    if current == MEASUREMENTS and state.get("measurement_result"):
        settings["cp_measurement_evidence"] = measurement_evidence(state["measurement_result"][0])
    for key in ("cp_condition_review", "cp_measurement_evidence", "cp_condition_inspection", "cp_recording_check"):
        state.pop(key, None)
    if settings.keys() & {"cp_condition_review", "cp_measurement_evidence"}:
        settings.update(cp_recording_project=state.get("x_project"), cp_mode_ix="对话")


def verify_recording(state):
    if state.get("cp_recording_project") != state.get("x_project"):
        raise ValueError("工程项目已切换，请重新选择要核查的记录。")
    if review := state.get("cp_condition_review"):
        pair = state.get("condition_pair")
        if not pair:
            raise ValueError("缺少监测记录，请重新登记。")
        settings, prior = review["settings"], review["window"]
        result = analyze_condition(*pair, settings["channels"], settings["requested_window_s"])
        match = next((w for w in result["windows"] if w.get("evidence_id") == prior["evidence_id"]), None)
        if (match != prior or result["settings"] != settings or result["summary"] != review["summary"]
                or result["quality"] != review["quality"]):
            raise ValueError("监测来源、窗口或结果已变化，请重新筛查。")
        return dict(tool="analyze_condition", evidence_id=match["evidence_id"], rows=match["rows"],
                    rms=dict(zip(settings["channels"], match["rms"], strict=True)), group=match["group"],
                    limits=result["comparability"], quality=result["quality"], scores={
                        "robust": match["robust_score"], "forest": match["forest_score"]})
    if item := state.get("cp_measurement_evidence"):
        data = state.get("measurement_record")
        if not data or item["sha256"] != data["sha256"] or item["channel"] not in data["channels"]:
            raise ValueError("当前记录与分析证据不匹配。")
        start, stop = map(int, data["source_lines"].searchsorted(item["rows"]))
        result = analyze_measurement(data, item["channel"], start, stop + 1, band=item["band_hz"])
        if measurement_evidence(result) != item:
            raise ValueError("测点、窗口或计算结果已变化，请重新分析。")
        return dict(tool="analyze_measurement", evidence_id=item["evidence_id"], rows=item["rows"],
                    rms={item["channel"]: result["rms"]}, frequency_hz=result.get("dominant_hz"),
                    quality={key: result[key] for key in ("missing", "duplicates", "reversals", "eligible")})
    raise ValueError("请从状态监测或实测数据实验室打开分析记录。")
