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


def parse(text):
    """Only parse quantities with unambiguous labels or units. Show defaults before approval."""
    text = text.lower().replace("％", "%").replace("，", ",")
    config = dict(stage="secondary", axis="vertical", speed_m_s=20., radius_m=450.,
                  track="curve", mass_kg=32000., stiffness=1., loss=.30)
    for key, labels in (("stage", STAGES), ("axis", AXES), ("track", TRACKS)):
        matches = [name for name, label in labels.items() if label in text]
        if len(matches) > 1:
            raise ValueError("一次研究请选择一个悬挂级别、阻尼方向和线路。")
        if matches:
            config[key] = matches[0]
    if "曲线" in text and "直线" in text:
        raise ValueError("请选择一种线路。")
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
            lambda value, m: round(1-value/100 if "降至" in m.string[:m.start()] else value/100, 6))
    if re.search(r"\d", remaining) or "失效" in text or "单侧" in text:
        raise ValueError("请核对参数和单位。示例：二系垂向阻尼下降 30%，72 km/h，半径 450 m，车体 32 t，刚度 100%。")
    return config


def case_for(args):
    route = template(args["track"], args["radius_m"])
    case = vary(WheelRailCase(route=route, speed_m_s=args["speed_m_s"]), "load", args["mass_kg"]/32000.)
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
