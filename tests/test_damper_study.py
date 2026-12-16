import numpy as np
import pytest

from rail_vehicle.damper_study import case_for, parse, plan
from rail_vehicle.copilot.tools import Work
from rail_vehicle.workbench_planning import local_proposal
from rail_vehicle.workbench_queue import validate
from rail_vehicle.workbench_tools import invoke


def test_planner_physical_units_and_scope():
    steps = validate(local_proposal("研究一系横向阻尼下降20%，90 km/h，半径600米，车体30吨，刚度90%"))
    args = steps[2]["args"]
    c = case_for(args)
    assert c.speed_m_s == 25 and c.vehicle.body_mass_kg == 30000
    assert c.primary_lateral_c_scale == .8 and c.primary_lateral_k_scale == .9
    assert c.secondary_lateral_c_scale == 1 and c.primary_left.damping_ns_m == 12500
    assert args["radius_m"] == 600
    assert parse("二系阻尼降至70%")["loss"] == .3
    for text in ("阻尼下降90%", "阻尼下降20%与40%", "阻尼下降 500 km/h", "一系和二系阻尼衰减", "阻尼下降-8%"):
        with pytest.raises(ValueError):
            validate(plan(parse(text)))


def test_damper_solve_and_independent_replay():
    work = Work(None, None)
    results = {}
    for step in validate(local_proposal("研究减振器阻尼下降对车辆振动的影响")):
        deps = {key: results[key] for key in step["depends"]}
        results[step["id"]] = invoke(step["tool"], step["args"], work, deps, lambda: None)["output"]
    assert results["r0_verify"]["metrics"]["passed"]
    assert len(results["r0_front"]["rows"]) == 3
    assert results["r0_pair"]["metrics"]["frames"] == 301
    for name, coeff in (("base", 22500), ("mid", 19125), ("worn", 15750)):
        out = results["r0_" + name]
        run = out["response"]
        assert run["case"]["secondary_left"]["damping_ns_m"] == pytest.approx(coeff)
        assert run["case"]["secondary_right"] == run["case"]["secondary_left"]
        assert run["case"]["primary_left"]["damping_ns_m"] == 12500
        assert out["metrics"]["body_z_rms_m_s2"] == pytest.approx(np.sqrt(np.mean(np.asarray(run["ddq"])[:, 1]**2)))
    assert not np.allclose(results["r0_base"]["response"]["mount_z_m"], results["r0_worn"]["response"]["mount_z_m"])


def test_sweep_rejects_mixed_conditions_and_false_replication():
    from rail_vehicle.pages.damper_study import is_sweep

    for index, key, value in [(1, "speed_m_s", 28.), (4, "accuracy", "standard"), (4, "ratio", .95)]:
        steps = validate(plan(parse("一系横向减振器衰退20%")))
        assert is_sweep(steps)
        steps[index]["args"][key] = value
        assert not is_sweep(steps)
