from dataclasses import replace
import json

import numpy as np
import pytest

from rail_vehicle.nonlinear_vehicle import VehicleSystem, WheelRailCase, run_vehicle
from rail_vehicle.suspension_control import Control, Regulator, compare, optimize, plan_json, read_plan, reduced, scenario
from rail_vehicle.wheel_track import template


@pytest.mark.parametrize("delay",[0,1,2,10])
def test_delayed_observer_matches_timestamped_pid_reference(delay):
    from rail_vehicle.suspension_control import DT, OBS

    regulator = Regulator(WheelRailCase(), Control("pid",sensor_delay=delay,sensor_noise_m=0.,
                                                   actuator_delay=0,actuator_tau_s=0.))
    # Reference processes every observation at its acquisition time. At k only
    # the posterior at k-delay and forces actually applied since then are used.
    prior = np.zeros(6)
    states, forces = [], []
    integral = 0.
    for k in range(24):
        sample = np.array([.001,.0001*k,0.,0.,0.,0.])
        posterior = prior + regulator.observer_gain @ (OBS @ (sample-prior))
        states.append(posterior)
        expected = np.zeros(6)
        if k >= delay:
            expected = states[k-delay]
            for u in forces[k-delay:]:
                expected = regulator.ad @ expected + regulator.bd[:,0]*u
        integral += DT*expected[0]
        force = regulator.tick(k*DT,sample)
        assert force == pytest.approx(-18000*expected[0]-4800*expected[3]-3500*integral,abs=1e-10,rel=0)
        forces.append(force)
        prior = regulator.ad @ posterior + regulator.bd[:,0]*force


def test_v1_archive_migrates_and_copilot_resets_dependent_results(monkeypatch):
    from rail_vehicle.pages import suspension_control as ui
    from rail_vehicle.suspension_control import LEGACY_MODEL, MODEL

    state = {"xvi_matrix":[1],"xvi_optimum":{"old":True},"cp_control_result":{"old":True}}
    monkeypatch.setattr(ui.st,"session_state",state)
    assert ui.copilot_draft("天棚阻尼 72 km/h")
    case,control = read_plan(state["cp_control_plan"][0])
    assert case.speed_m_s == 20 and control.method=="skyhook"
    old = dict(json.loads(plan_json(case,control)),schema=LEGACY_MODEL)
    assert read_plan(json.dumps(old)) == (case,control)
    ui._publish(state,case,control,({}, {}, {"evidence_id":"new"}),copilot=True)
    assert json.loads(state["xvi_plan"])["schema"] == MODEL != LEGACY_MODEL
    assert not {"cp_control_plan","xvi_matrix","xvi_optimum"}.intersection(state)
    assert state["cp_control_result"] == {"evidence_id":"new"}
    assert ui.copilot_draft("被动悬挂控制")
    assert read_plan(state["cp_control_plan"][0])[1].method == "passive"
    for prompt in ("半主动悬挂控制 -20m/s","PID 和 MPC 悬挂控制","悬挂控制 18m/s 和 20m/s"):
        with pytest.raises(ValueError):
            ui.copilot_draft(prompt)


def test_trajectory_cache_separates_case_and_accuracy_and_detaches_reports(monkeypatch):
    from rail_vehicle.pages import suspension_control as ui

    calls = []
    def solve(case,control,accuracy):
        calls.append((case,control,accuracy))
        return {"q":[case.speed_m_s]}
    monkeypatch.setattr(ui,"trajectory",solve)
    ui._trajectory.clear()
    try:
        case = scenario()
        ui._trajectory(case,None,"standard")["q"][0] = -1
        assert ui._trajectory(case,None,"standard")["q"][0] == case.speed_m_s
        ui._trajectory(case,None,"refined")
        ui._trajectory(case,Control(),"standard")
        ui._trajectory(replace(case,speed_m_s=21.),None,"standard")
        assert len(calls)==4
    finally:
        ui._trajectory.clear()


def test_actuator_maps_equal_opposite_force_and_mount_moment():
    system = VehicleSystem(WheelRailCase())
    state, _, _ = system.equilibrium()
    load = np.zeros(12)
    load[0] = 1500
    before = system.evaluate(0,state,np.zeros_like(state))
    after = system.evaluate(0,state,np.zeros_like(state),actuator=lambda _ : load)
    delta = (after-before)*system.mass
    np.testing.assert_allclose(delta,system.vertical.T@load,atol=1e-8)
    assert abs(delta[system.indices+1].sum()) < 1e-8
    assert delta[1] == pytest.approx(1500)
    assert delta[6] == pytest.approx(-1500)


def test_estimated_feedback_has_no_truth_velocity_or_absolute_position_access():
    case = WheelRailCase()
    spec = Control(method="pid",sensor_delay=2)
    left,right = Regulator(case,spec),Regulator(case,spec)
    for i in range(12):
        state = np.array([.001*i,0,0,.1,0,0])
        unmeasured = np.array([.09,.09,.09,30,-30,5])
        assert left.tick(i*.02,state) == pytest.approx(right.tick(i*.02,state+unmeasured))
    assert left.diagnostics()["observability_rank"] == 6
    assert left.diagnostics()["observer_spectral_radius"] < 1


def test_zero_input_has_zero_response_and_poles_are_stable():
    route = template("straight",left=0.,right=0.,align=0.)
    case = WheelRailCase(route=route,duration_s=1.)
    spec = Control("lqr",feedback="ideal",sensor_noise_m=0.)
    result = reduced(case,spec)
    assert result["metrics"]["weighted_z_rms_m_s2"] == 0
    assert result["metrics"]["wheel_unloading"] == 0
    assert result["diagnostics"]["nominal_spectral_radius"] < 1


def test_skyhook_is_passive_under_saturation_delay_and_reversal():
    controller = Regulator(WheelRailCase(),Control("skyhook",force_n=100.,damping_max_ns_m=80_000.))
    velocity = np.array([-10.,-.03,0.,.04,5.])
    for coefficient in (0.,1000.,80_000.):
        force = controller.force(coefficient,velocity)
        assert np.all(force*velocity <= 0)
        assert np.max(abs(force)) <= 100
    case = scenario(duration=1.)
    _,result,report = compare(case,Control("skyhook",stage="primary",feedback="ideal"))
    force = np.array(result["actuator_force_n"])
    speeds = np.array(result["actuator_speed_m_s"])
    assert np.any(abs(force)>1.)
    assert np.max(force*speeds) <= 0.
    assert np.max(abs(force[:,:4])) == 0.
    assert report["candidate"]["positive_work_j"] == 0.


def test_active_slew_limit_and_failure_return_to_passive_mount_law():
    spec = Control("mpc",force_n=150.,slew_n_s=1000.,failure_s=.5,actuator_delay=0,actuator_tau_s=0.,feedback="ideal")
    controller = Regulator(WheelRailCase(),spec)
    x = np.array([.06,.01,0.,1.,0.,0.])
    commands = np.array([controller.tick(i*.02,x) for i in range(40)])
    assert np.max(abs(commands)) == pytest.approx(spec.force_n)
    assert np.max(abs(np.diff(np.r_[0.,commands]))) <= 20.00001
    assert commands[-1] == 0.


def test_31_dof_zero_command_matches_existing_passive_solver_and_archive():
    case = scenario(speed=17.,radius=0.,excitation="random",duration=1.)
    original = run_vehicle(case)
    zero = run_vehicle(case,control=Regulator(case,Control("passive")))
    assert original["static_q"] == zero["static_q"]
    np.testing.assert_allclose(original["q"],zero["q"],atol=2e-6,rtol=2e-4)
    assert original["evidence_id"] != zero["evidence_id"]
    plan = plan_json(case,Control("lqr"))
    assert read_plan(plan) == (case,Control("lqr"))
    bad = json.loads(plan)
    bad["control"]["force_n"] = 1e200
    with pytest.raises(ValueError):
        read_plan(json.dumps(bad))


def test_pareto_is_deterministic_and_excludes_constraint_failures():
    case = scenario(duration=1.)
    spec = Control("pid")
    rows = optimize(case,spec,max_stroke_mm=15.)
    repeat = optimize(case,replace(spec),max_stroke_mm=15.)
    assert rows == repeat
    assert any(row["pareto"] for row in rows)
    assert not any(row["pareto"] for row in optimize(case,spec,max_stroke_mm=.1))
