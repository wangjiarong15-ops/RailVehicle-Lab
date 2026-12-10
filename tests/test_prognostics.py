import numpy as np
import pytest

from rail_vehicle.nonlinear_vehicle import WheelRailCase
from rail_vehicle.prognostics import bench_study, degraded_case, fit_window, operating_controls, plans, synthetic_life_study


@pytest.mark.parametrize("mode,mount,field", [
    ("primary_stiffness", "primary_left", "stiffness_n_m"),
    ("primary_damping", "primary_left", "damping_ns_m"),
    ("secondary_stiffness", "secondary_left", "stiffness_n_m"),
    ("secondary_damping", "secondary_left", "damping_ns_m"),
    ("asymmetric", "secondary_right", "damping_ns_m"),
    ("joint", "primary_right", "damping_ns_m"),
])
def test_physical_parameters_and_nominal(mode, mount, field):
    base = WheelRailCase()
    changed, changes = degraded_case(base, mode, "moderate")
    assert getattr(getattr(changed, mount), field) == pytest.approx(.8 * getattr(getattr(base, mount), field))
    assert changes[mount][field]["retention"] == .8
    assert degraded_case(base, mode, "nominal")[0] == base
    assert changed.contact == base.contact
    assert changed.route == base.route
    if mode == "asymmetric":
        assert changed.secondary_left == base.secondary_left


def test_queue_conditions_are_held_fixed_within_sweep():
    cases = plans("joint", "severe", 23., 1.2, "straight", True)
    assert len(cases) == 4
    assert all(case.speed_m_s == 23. and case.vehicle.body_mass_kg == 38_400 for _, case, _ in cases)
    assert cases[0][1].route.sections[0].end_curvature_m_inv == 0.
    assert cases[-1][1].secondary_right.stiffness_n_m < cases[0][1].secondary_right.stiffness_n_m
    controls = dict((name, case) for name, case, _ in operating_controls("joint", 23., 1.2, "straight"))
    assert controls["speed_control"].speed_m_s == 25.
    assert controls["load_control"].vehicle.body_mass_kg == pytest.approx(41_600)
    assert controls["route_control"].route != cases[0][1].route
    assert all(case.primary_left == cases[0][1].primary_left for case in controls.values())


def test_bench_recovers_known_coefficients_and_detects_mass_confounding():
    result = bench_study()
    assert result["clean_fit"]["stiffness_n_m"] == pytest.approx(110_000)
    assert result["clean_fit"]["damping_ns_m"] == pytest.approx(7200)
    errors = result["independent_input_rmse_m_s2"]
    assert errors["clean"] < 1e-11
    assert 0 < errors["noisy"] < .02
    assert errors["mass_plus_15pct"] > errors["noisy"] * 4
    assert len(result["windows"]) == 5
    assert result["windows"][-1]["end_s"] == pytest.approx(11.98)
    noisier = bench_study(noise=.16)
    low, high = result["noisy_fit"]["conditional_ci95"][1]
    low2, high2 = noisier["noisy_fit"]["conditional_ci95"][1]
    assert high2 - low2 == pytest.approx(2 * (high - low))


def test_singular_excitation_is_rejected():
    with pytest.raises(ValueError, match="不可辨识"):
        fit_window(np.ones(20), np.ones((20, 3)), 1500)


def test_life_recovers_analytic_crossing_and_keeps_unreached_horizon():
    exact = synthetic_life_study(sigma=0.)
    for row in exact["scenarios"]:
        assert row["q05_q50_q95_cycles"] == pytest.approx([row["known_noise_free_crossing_cycles"]] * 3)
    uncertain = synthetic_life_study(sigma=.05, horizon=7)
    assert uncertain["scenarios"][1]["horizon_crossing_fraction"] < 1.
    assert uncertain["scenarios"][1]["q05_q50_q95_cycles"][2] is None
