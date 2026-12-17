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
    for text in ("左侧阻尼下降20%", "阻尼下降30% 半径500mm", "阻尼下降90%", "阻尼下降20%与40%", "阻尼下降 500 km/h", "一系和二系阻尼衰减", "阻尼下降-8%"):
        with pytest.raises(ValueError):
            validate(plan(parse(text)))


def test_damper_solve_and_independent_replay(monkeypatch):
    work = Work(None, None)
    results = {}
    for step in validate(local_proposal("研究减振器阻尼下降对车辆振动的影响")):
        deps = {key: results[key] for key in step["depends"]}
        results[step["id"]] = invoke(step["tool"], step["args"], work, deps, lambda: None)["output"]
    previous = validate(plan(parse("研究减振器阻尼下降对车辆振动的影响")))
    proof = {k:dict(output=v, status="done") for k,v in results.items()}
    from rail_vehicle.pages.workbench_research import _pdf
    from reportlab.pdfgen.canvas import Canvas

    labels = []
    draw = Canvas.drawString
    def observe(page,x,y,text,*args,**kwargs):
        labels.append(text)
        return draw(page,x,y,text,*args,**kwargs)
    monkeypatch.setattr(Canvas, "drawString", observe)
    record = {"id":"offline", "status":"review", "title":"阻尼对照", "rounds":[{"steps":previous}], "steps":previous}
    assert _pdf(record, proof).startswith(b"%PDF")
    assert any("r0_worn · 阻尼 70.0%" in label for label in labels)
    assert any("车体垂向加速度" in label for label in labels)
    for query in ("细化试验","速度改为90 km/h"):
        revised = validate(local_proposal(query, previous, proof), previous)
        from rail_vehicle.damper_study import expanded, is_sweep
        sweep = expanded(revised, previous)
        assert is_sweep(sweep)
        args = sweep[2]["args"]
        if query == "细化试验":
            assert len(revised) == 7 and sweep[0]["id"] == "r0_base"
            assert args["ratio"] in (.775, .925)
        else:
            assert args["ratio"] == .7 and args["speed_m_s"] == 25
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
    from rail_vehicle.wheelrail_playback import playback

    a, b = (results[name]["response"] for name in ("r0_base", "r0_worn"))
    from rail_vehicle.pages.virtual_sensors import study_stream
    import json
    rk = json.loads(json.dumps(results["r0_repeat"]["response"]))
    base = case_for(previous[4]["args"])
    replay, truth = study_stream(rk,base,"full",50,False)
    replay.poll(400)
    assert len(replay.filter.rows) == 301
    for tick,row in enumerate(replay.filter.rows):
        if tick % 2:
            assert not row["observations"]
        else:
            assert row["observations"] == {name:series[tick] for name,series in truth.items()}
    assert replay.filter.rows[162]["observations"]["body_accel_z"] == rk["ddq"][162][1]
    assert "body_accel_z" not in replay.filter.rows[163]["observations"]
    with pytest.raises(ValueError):
        study_stream(rk,case_for(previous[0]["args"]),"full",50,False)
    panes = playback(a,b)
    for pane, run in ((panes,a), (panes["alternative"],b)):
        channels = pane["channels"]
        assert channels["frame_z_accel_m_s2"] == np.array(run["ddq"])[:,6].tolist()
        assert channels["frame_y_accel_m_s2"] == np.array(run["ddq"])[:,5].tolist()
        assert channels["body_roll_rate_rad_s"] == np.array(run["dq"])[:,2].tolist()
        assert channels["front_left_normal_kn"] == (np.array(run["contact"]["normal"])[:,0,0]/1000).tolist()
        assert pane["advanced"]["speed_m_s"] == run["case"]["speed_m_s"]
    assert not np.allclose(results["r0_base"]["response"]["mount_z_m"], results["r0_worn"]["response"]["mount_z_m"])


def test_sweep_rejects_mixed_conditions_and_false_replication():
    from rail_vehicle.pages.damper_study import is_sweep

    for index, key, value in [(1, "speed_m_s", 28.), (4, "accuracy", "standard"), (4, "ratio", .95)]:
        steps = validate(plan(parse("一系横向减振器衰退20%")))
        assert is_sweep(steps)
        steps[index]["args"][key] = value
        assert not is_sweep(steps)


def test_noise_opt_in_and_spectrum():
    from rail_vehicle.virtual_sensors import Sensor, virtual_packets
    from rail_vehicle.wheelrail_playback import _spectrum

    sensor = Sensor("body_lateral", sample_hz=50, delay_ticks=3)
    x = np.cos(2*np.pi*12*np.arange(100)/100)
    trace = {sensor.name:x}
    clean = virtual_packets(trace, (sensor,), 22, add_noise=False)
    noisy = virtual_packets(trace, (sensor,), 22, add_noise=True)
    assert [p.value for p in clean] == list(x[::2])
    assert not np.array_equal([p.value for p in noisy], x[::2])
    assert all(p.arrival_tick == p.sample_tick+3 for p in clean)
    assert _spectrum(x+10, 100)["peak_hz"] == 12
    assert _spectrum(np.ones(100), 100)["peak_hz"] is None


def test_camera_instruction_bounds_and_evidence_gate():
    from rail_vehicle.damper_study import playback_command

    cmd = playback_command("查看轮轨，1.62 秒暂停", 3)
    assert cmd["seek"]["seconds"] == 1.62
    assert cmd["target"] == "front_wheel"
    assert cmd["transport"]["action"] == "pause"
    for text in ("查看一系和二系", "删除车辆", "播放暂停", "查看 -1 秒", "播放 4 秒"):
        with pytest.raises(ValueError):
            playback_command(text, 3)
    with pytest.raises(ValueError, match="证据不完整"):
        local_proposal("细化试验", validate(plan(parse("二系阻尼衰减20%"))), {})


def test_high_speed_limit_is_diagnostic_not_a_partial_run():
    from rail_vehicle.nonlinear_vehicle import DisplacementLimit, run_vehicle

    steps = validate(local_proposal("研究二系垂向阻尼下降 20%，速度 198 km/h，半径 2000 m"))
    case = case_for(steps[0]["args"])
    times = []
    for method in ("standard", "independent"):
        with pytest.raises(DisplacementLimit, match="小位移范围") as failure:
            run_vehicle(case, accuracy=method)
        assert failure.value.dof == "body_y"
        assert failure.value.value_si == pytest.approx(-.065, abs=1e-10)
        times.append(failure.value.time_s)
    assert 0 < times[0] < case.duration_s
    assert abs(times[0] - times[1]) < 1e-5


def test_position_limits_cover_all_bodies_and_both_signs():
    from rail_vehicle.nonlinear_vehicle import DOFS, VehicleSystem, WheelRailCase

    system = VehicleSystem(WheelRailCase())
    assert len(DOFS) == 31
    for index, name in enumerate(DOFS):
        axis = name.rsplit("_", 1)[1]
        bound = {"y": .065, "z": .22, "roll": .15, "pitch": .15, "yaw": .15}[axis]
        q = np.zeros(len(DOFS))
        for sign in (-1, 1):
            for offset in (-1e-6, 0, 1e-6):
                q[index] = sign * (bound + offset)
                assert system.validity_margin(q) == pytest.approx(-offset, abs=1e-14), name
