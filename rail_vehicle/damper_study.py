"""Bounded single-factor damper studies. All response data come from run_vehicle."""
from dataclasses import replace
import re

from rail_vehicle.engineering_trials import vary
from rail_vehicle.nonlinear_vehicle import WheelRailCase
from rail_vehicle.wheel_track import template

STAGES = {"primary": "一系", "secondary": "二系"}
AXES = {"vertical": "垂向", "lateral": "横向"}
TRACKS = {"straight": "直线", "curve": "缓和曲线", "reverse": "反向曲线"}
NUMBER = r"([+-]?\d+(?:\.\d+)?)"


def accepts(text):
    return (any(word in text for word in ("阻尼", "减振器", "减震器"))
            and any(word in text for word in ("下降", "降低", "衰退", "衰减", "退化", "减小", "降至")))


def parse(text, defaults=None):
    """Only parse quantities with unambiguous labels or units. Show defaults before approval."""
    text = text.lower().replace("％", "%").replace("，", ",")
    config = dict(stage="secondary", axis="vertical", speed_m_s=20., radius_m=450.,
                  track="curve", mass_kg=32000., stiffness=1., loss=.30)
    config.update(defaults or {})
    for key, labels in (("stage", STAGES), ("axis", AXES), ("track", TRACKS)):
        matches = [name for name, label in labels.items() if label in text]
        if len(matches) > 1:
            raise ValueError("一次研究请选择一个悬挂级别、阻尼方向和线路。")
        if matches:
            config[key] = matches[0]
    if "曲线" in text and "反向曲线" not in text:
        config["track"] = "curve"
    if "曲线" in text and "直线" in text:
        raise ValueError("请选择一种线路。")
    # A single-side change or a different excitation is not part of this design.
    if re.search(r"左侧|右侧|左边|右边|单侧|失效|不对称|单边|左轮|右轮", text):
        raise ValueError("该实验只支持双侧同步变化。单侧衰退请在轮轨故障注入实验中设置。")
    if re.search(r"\d\s*(?:mm|cm|km(?!/?h)|毫米|厘米|公里(?!/小时))", text):
        raise ValueError("半径以米输入，速度请标明 m/s 或 km/h。")
    remaining = text

    def extract(pattern, key, convert):
        nonlocal remaining
        matches = list(re.finditer(pattern, remaining))
        if len(matches) > 1:
            raise ValueError("同一参数请给出一个目标值，中间工况由计划生成。")
        if matches:
            match = matches[0]
            config[key] = convert(float(match[1]), match)
            remaining = remaining[:match.start()] + remaining[match.end():]

    extract(NUMBER + r"\s*(km/h|kmh|公里/小时|m/s|米/秒)",
            "speed_m_s", lambda value, m: value if m[2] in ("m/s", "米/秒") else value/3.6)
    extract(r"半径\s*(?:为|改为|=)?\s*" + NUMBER + r"\s*(?:米|m)?", "radius_m", lambda value, _: value)
    extract(NUMBER + r"\s*(kg|千克|吨|t)", "mass_kg",
            lambda value, m: value * (1000 if m[2] in ("吨", "t") else 1))
    extract(r"刚度\s*(?:为|改为|=)?\s*" + NUMBER + r"\s*([%倍])", "stiffness",
            lambda value, m: value / 100 if m[2] == "%" else value)
    extract(NUMBER + r"\s*%", "loss",
            lambda value, m: round(1-value/100 if any(w in m.string[:m.start()] for w in ("降至","下降到","降低到")) else value/100, 6))
    if ("刚度" in remaining and "%" in text) or re.search(r"\d", remaining):
        raise ValueError("请核对参数和单位。示例：二系垂向阻尼下降 30%，72 km/h，半径 450 m，车体 32 t，刚度 100%。")
    return config


def case_for(args):
    route = template(args["track"], args["radius_m"])
    nominal = WheelRailCase(route=route, speed_m_s=args["speed_m_s"])
    case = vary(nominal, "load", args["mass_kg"]/nominal.vehicle.body_mass_kg)
    stage = args["stage"]
    if args["axis"] == "lateral":
        case = vary(case, stage+"_k", args["stiffness"])
        return vary(case, stage+"_c", args["ratio"])
    updates = {}
    for side in ("left", "right"):
        key = f"{stage}_{side}"
        mount = getattr(case, key)
        updates[key] = replace(mount, stiffness_n_m=mount.stiffness_n_m*args["stiffness"],
                               damping_ns_m=mount.damping_ns_m*args["ratio"],
                               quadratic_damping_ns2_m2=mount.quadratic_damping_ns2_m2*args["ratio"])
    return replace(case, **updates)


def plan(config, prefix="r0_", constraints=None):
    base = dict(config)
    loss = base.pop("loss")
    if not .01 <= loss <= .40:
        raise ValueError("本实验支持 1%–40% 阻尼下降。")
    limits = constraints or {}
    steps = []

    def add(name, tool, deps=(), **args):
        key = prefix + name
        steps.append(dict(id=key, tool=tool, args=args, depends=list(deps)))
        return key

    runs = [add(name, "damper31", accuracy="standard", ratio=round(ratio, 8), **base)
            for name, ratio in (("base", 1.), ("mid", 1-loss/2), ("worn", 1-loss))]
    rank = add("front", "pareto31", runs, unloading_ratio=limits.get("unloading_ratio", .4),
               travel_mm=limits.get("travel_mm", 35.))
    check = add("repeat", "damper31", [runs[-1]], accuracy="independent", ratio=round(1-loss, 8), **base)
    verify = add("verify", "verify_solve", [runs[-1], check], rms_tolerance_m_s2=.0001,
                 travel_tolerance_mm=.02, unloading_tolerance=.001)
    view = add("pair", "paired_view", [runs[0], runs[-1]], focus="front_"+base["stage"])
    add("report", "evidence_report", [*runs, rank, verify, view])
    return steps


def reuse(steps, previous):
    """Point dependencies at the existing DOP853 receipt when physical inputs match."""
    aliases = {}
    remaining = []
    for step in steps:
        if step["tool"] == "damper31" and step["args"]["accuracy"] == "standard":
            old = next((s for s in previous if s["tool"] == "damper31" and s["args"] == step["args"]), None)
            if old:
                aliases[step["id"]] = old["id"]
                continue
        remaining.append(dict(step, depends=[aliases.get(k,k) for k in step["depends"]]))
    return remaining


def expanded(steps, previous):
    # Recover the three original solves from the actual ranking dependencies.
    if not 6 <= len(steps) <= 8 or steps[-5]["tool"] != "pareto31":
        return steps
    known = {s["id"]:s for s in [*previous,*steps[:-5]]}
    ids = steps[-5]["depends"]
    if len(ids)!=3 or not all(k in known for k in ids):
        return steps
    return [known[k] for k in ids] + steps[-5:]


def is_sweep(steps):
    # Other planners can combine the same tools in different orders or change several factors.
    if len(steps) != 8 or steps[0]["tool"] != "damper31" or not steps[3]["id"].endswith("front"):
        return False
    try:
        config = {k:v for k,v in steps[2]["args"].items() if k not in ("ratio", "accuracy")}
        config["loss"] = round(1-steps[2]["args"]["ratio"], 8)
        expected = plan(config, steps[3]["id"][:-5], steps[3]["args"])
        aliases = {s["id"]:t["id"] for s,t in zip(expected[:3], steps[:3], strict=True)}
        expected = [dict(s, id=aliases.get(s["id"],s["id"]),
                         depends=[aliases.get(k,k) for k in s["depends"]]) for s in expected]
        return all(not actual.get("recover") and all(actual.get(k)==v for k,v in proposed.items())
                   for actual, proposed in zip(steps, expected, strict=True))
    except (KeyError, ValueError, TypeError):
        return False


def followup(question, previous, proof):
    """Adapt only a verified single-variable sweep. Never pool responses across speeds."""
    prior = expanded(previous[-8:], previous)
    if not is_sweep(prior):
        return None
    target = prior[2]["args"]
    settings = {k:v for k,v in target.items() if k not in ("accuracy", "ratio")}
    settings["loss"] = round(1-target["ratio"], 8)
    if "细化试验" in question or "复核候选" in question:
        def output(i):
            record = proof.get(prior[i]["id"], {})
            if record.get("status") != "done":
                raise ValueError("上一轮证据不完整，无法细化试验。")
            return record["output"]

        if not output(5)["metrics"]["passed"]:
            raise ValueError("独立积分器未通过，暂不继续优化。")
        rows = output(3)["rows"]
        axis = "z" if target["axis"] == "vertical" else "y"
        metric = "body_"+axis+"_rms_m_s2"
        candidates = sorted((output(i)["metrics"][metric], i) for i in range(3)
                            if rows[prior[i]["id"]]["feasible"])
        if not candidates:
            raise ValueError("无可行候选，请先检查约束与工况。")
        best = candidates[0][1]
        if "复核候选" in question:
            if best == 2:
                raise ValueError("末组已由 RK45 复算。可输入「细化试验」。")
            prefix = f"r{len(previous)}_"
            selected = prior[best]
            return [
                dict(id=prefix+"repeat", tool="damper31", depends=[selected["id"]],
                     args=dict(selected["args"], accuracy="independent")),
                dict(id=prefix+"check", tool="verify_solve", depends=[selected["id"], prefix+"repeat"],
                     args=prior[5]["args"]),
                dict(id=prefix+"report", tool="evidence_report", depends=[selected["id"], prefix+"repeat", prefix+"check"], args={})]
        neighbor = 1 if best != 1 else (candidates[1][1] if len(candidates)>1 else 0)
        settings["loss"] *= (best+neighbor)/4
    elif accepts(question) or any(token in question for token in ("改为","调整为","改成","换成")):
        revised = parse(question, settings)
        if revised == settings:
            raise ValueError("没有识别到变化，请指定新速度、半径、质量、刚度或阻尼下降比例。")
        settings = revised
    else:
        return None
    return reuse(plan(settings, f"r{len(previous)}_", prior[3]["args"]), previous)


def playback_command(text, duration):
    """Read-only, local transport vocabulary. No command evaluation or solver access."""
    from uuid import uuid4

    names = {"整车":"vehicle", "前转向架":"front_frame", "后转向架":"rear_frame",
             "一系":"front_primary", "二系":"front_secondary", "轮轨":"front_wheel", "轮对":"front_wheel"}
    targets = {target for token,target in names.items() if token in text}
    times = re.findall(NUMBER+r"\s*(?:秒|s)", text.lower())
    play = "播放" in text or "继续" in text
    pause = "暂停" in text or "停止" in text
    if (len(targets)>1 or len(times)>1 or (play and pause)
            or (not targets and not times and not play and not pause)
            or (times and not 0 <= float(times[0]) <= duration)):
        raise ValueError(f"请指定单个观察部位、播放或暂停，时间须在 0–{duration:g} 秒内。")
    token = uuid4().hex
    command = {"id":token, "target":next(iter(targets), None)}
    if play or pause or times:
        command["transport"] = {"action":"play" if play else "pause"}
    if times:
        command["seek"] = {"id":token, "seconds":float(times[0])}
    return command
