"""Numerical model cross-checks. These do not establish real train performance."""

from dataclasses import replace

import numpy as np
import pytest

from rail_vehicle.nonlinear_vehicle import VehicleSystem, WheelRailCase, run_vehicle
from rail_vehicle.wheel_rail import G
from rail_vehicle.wheel_track import template


def test_equilibrium_outside_validity_domain_cannot_produce_a_trajectory():
    # Both high stiffness and mass are admissible individually. In combination
    # they put the preloaded equilibrium outside the solver's 220 mm heave limit.
    case = WheelRailCase(route=template("straight",left=0.,right=0.,align=0.),
                         disturbance_m=0.,duration_s=1.)
    spring = replace(case.secondary_left, stiffness_n_m=3_000_000.)
    overloaded = replace(case, vehicle=replace(case.vehicle,body_mass_kg=65000.),
                         secondary_left=spring, secondary_right=spring)
    # Independent static expression above the stop with nominal preload offset.
    weight = overloaded.vehicle.body_mass_kg*G/4
    stiffness = spring.stiffness_n_m
    height = (weight*(stiffness/case.secondary_left.stiffness_n_m-1)
              + spring.stop_m*spring.stop_n_m + spring.progression_start_m*spring.progression_n_m
              )/(stiffness+spring.progression_n_m+spring.stop_n_m)
    assert height > .22
    with pytest.raises(ValueError,match="小位移"):
        VehicleSystem(overloaded).equilibrium()
    with pytest.raises(ValueError,match="小位移"):
        run_vehicle(overloaded)
    # Same loading with nominal springs stays at the reference height.
    balanced = replace(case,vehicle=overloaded.vehicle)
    q,_,_ = VehicleSystem(balanced).equilibrium()
    assert abs(q[1]) < 1e-9


@pytest.mark.parametrize("speed",[17.,20.,28.])
def test_31dof_transfer_matches_vertical_analytic_model_and_phase_null(speed):
    from scripts.verify_refinement_physics import vertical_transfer

    results = vertical_transfer(speed)
    rows = results["rows"]
    np.testing.assert_allclose([r["vertical_gain"] for r in rows],
                               [r["analytic_gain"] for r in rows],rtol=1e-5,atol=1e-9)
    null, = [r for r in rows if r["hz"] == results["cancellation_hz"]]
    assert null["vertical_gain"] < 1e-9 and null["relative_error"] is None
    assert rows[0]["vertical_gain"] > .95


def test_public_contact_incompatibility_is_independent_of_scalar_coefficient():
    from scripts.verify_refinement_physics import contact_audit

    result = contact_audit()
    centre = result["centred_reference"]
    # Derive the same mismatch numerically by differentiating the force law
    # fitted to this one displacement. No tuning of the vehicle coefficient.
    depth = centre["vertical_approach_mm"]
    coefficient = centre["vertical_force_n"]/depth**1.5
    h = depth*1e-5
    slope = coefficient*((depth+h)**1.5-(depth-h)**1.5)/(2*h)
    mismatch = slope/centre["tangent_n_mm"]-1
    assert result["tangent_error_if_approach_matched"] == pytest.approx(mismatch,abs=1e-9)
    assert mismatch < -.10


def test_track_switches_preserve_sample_grid_and_controller_cadence():
    from rail_vehicle.suspension_control import Control, Regulator

    # At 20 m/s the leading axle reaches 8 m at an exact controller instant.
    case = WheelRailCase(duration_s=1.)
    system = VehicleSystem(case)
    times = system.track_switches()
    np.testing.assert_allclose(times, [.4, .465, .53, .89])
    assert not VehicleSystem(replace(case, route=template("straight"))).track_switches().size
    regulator = Regulator(case, Control("passive"))
    output = run_vehicle(case, control=regulator)
    assert len(regulator.timings) == 50
    np.testing.assert_array_equal(output["time_s"], np.arange(101)/100)
    assert output["solver"]["track_switches_s"] == times.tolist()
    reference = run_vehicle(case, accuracy="independent")
    np.testing.assert_allclose(output["contact"]["normal"], reference["contact"]["normal"], atol=10., rtol=0)
