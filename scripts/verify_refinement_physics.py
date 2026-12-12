"""Offline numerical audit of the 31-DOF model. No measurements or standards limits."""

import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from rail_vehicle.bogie_model_spec import DIMENSIONS
from rail_vehicle.contact_calibration import DATA, fit_compliance, load_reference
from rail_vehicle.manchester_contact import LOADED_SHA, REFERENCE, REVISION
from rail_vehicle.nonlinear_vehicle import (
    DOFS, VehicleSystem, WheelRailCase, case_config, equilibrium_diagnostics, frequency_response, run_vehicle,
)
from rail_vehicle.vehicle_dynamics import matrices
from rail_vehicle.wheel_rail import Contact, G
from rail_vehicle.wheel_track import template
from scripts.check_vertical_energy import audit as release_audit


def vertical_transfer(speed=20.):
    """Check the centred tangent against the separate 10-coordinate vertical system.

    For the symmetric nominal car, vertical and pitch motions decouple from
    lateral, yaw and roll. Both rails see the same unit input, delayed per axle.
    The two Hertz tangents on each axle add to 3 Q / delta (Q per wheel).
    """
    case = WheelRailCase(speed_m_s=speed, route=template("straight", left=0., right=0., align=0.),
                         disturbance_m=0.)
    v = case.vehicle
    mass, damping, stiffness, *_ = matrices(v)
    load = G*(v.body_mass_kg + 2*v.bogie_mass_kg + 4*v.wheelset_mass_kg)/8
    indentation = (load/case.contact.normal_n_m32)**(2/3)
    axle_tangent = 3*load/indentation
    # Replace only the contact contribution on a private matrix. The nominal
    # summed suspension parameters already agree between the two models.
    stiffness[6:, 6:] += (axle_tangent-v.contact_k_n_m)*np.eye(4)
    span, spacing = DIMENSIONS["wheelbase"], 2*v.bogie_half_spacing_m
    delays = np.array([0., span, spacing, spacing+span])/speed
    # A half-cycle between bogie centres cancels carbody bounce by symmetry.
    cancellation_hz = speed/(2*spacing)
    frequencies = [.05, .7, 1., 1.4, 2., 3., 5., 7., 14.5, 17., 23., cancellation_hz]
    rows = []
    for row in frequency_response(case, frequencies):
        omega = 2*np.pi*row["hz"]
        forces = np.r_[np.zeros(6), axle_tangent*np.exp(-1j*omega*delays)]
        expected = float(abs(np.linalg.solve(stiffness-omega**2*mass+1j*omega*damping, forces)[0]))
        error = abs(row["vertical_gain"]-expected)
        if error > 1e-9 + 1e-5*expected:
            raise ArithmeticError(f"Vertical tangent disagreement at {row['hz']} Hz")
        rows.append({**row, "analytic_gain":expected, "absolute_error":error,
                     "relative_error":error/expected if expected > 1e-9 else None})
    return {"scope":"nominal symmetric straight-track tangent, common vertical input, unitless gains",
            "case":case_config(case), "wheel_load_n":load, "axle_tangent_n_m":axle_tangent,
            "cancellation_hz":cancellation_hz, "rows":rows}


def contact_audit():
    """Use the pinned public numerical tabulation, not an independent vehicle trial."""
    ref = load_reference()
    if ref["revision"] != REVISION or ref["manchester_sha256"] != LOADED_SHA:
        raise ValueError("Unrecognized CONTACT reference version")
    points = ref["manchester"]
    centre, = [p for p in points if p["case"] == 1 and p["side"] == "left"]
    fit = fit_compliance(points, initial=Contact().normal_n_m32)
    if 1 in fit["errors"]["fit"]["cases"] or 1 not in fit["errors"]["held_out"]["cases"]:
        raise ArithmeticError("Centred reference must be held out")
    # At fixed load, every scalar Q=K*delta^1.5 has tangent*delta/Q=1.5,
    # irrespective of K. Use vertical quantities in N and mm throughout.
    force = centre["vertical_force_n"]
    reference_index = centre["tangent_n_mm"]*centre["vertical_approach_mm"]/force
    return {"source":REFERENCE, "revision":REVISION, "upstream_sha256":LOADED_SHA,
            "local_table_sha256":sha256(DATA.read_bytes()).hexdigest(),
            "scope":"CONTACT vertical compliance, centred left wheel. No adjustment to vehicle coefficients.",
            "centred_reference":centre, "contact_index":reference_index,
            "tangent_error_if_approach_matched":1.5/reference_index-1, "fit":fit}


def _section_reference(case, ticks):
    """Restart tight integration at each track-frame derivative discontinuity."""
    from scipy.integrate import solve_ivp

    system = VehicleSystem(case)
    initial, _, _ = system.equilibrium()
    initial[DOFS.index("wheel_1_y")] += case.disturbance_m
    n = len(initial)
    state = np.r_[initial, np.zeros(n)]
    switches = (system.track.distance[:, None]+system.distances)/case.speed_m_s
    edges = np.unique(np.r_[0., switches[(switches > 0) & (switches < ticks[-1])], ticks[-1]])
    settings = dict(method="DOP853", max_step=.0015, rtol=1e-9, atol=1e-12)
    states = [state]
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        def rhs(t, x):
            # Evaluate each exact section endpoint from inside its own interval.
            if t == lo or t == hi:
                t = lo+1e-12 if t == lo else hi-1e-12
            return np.r_[x[n:], system.evaluate(t, x[:n], x[n:])]

        requested = ticks[(ticks > lo) & (ticks <= hi)]
        result = solve_ivp(rhs, (lo,hi), state, t_eval=np.unique(np.r_[requested,hi]), **settings)
        if not result.success:
            raise ArithmeticError(result.message)
        states.extend(result.y.T[:len(requested)])
        state = result.y[:, -1]
    q = np.asarray(states)[:, :n]
    forces = [system.evaluate(t, x[:n], x[n:], metrics=True)[1]["wheel"]["normal"]
              for t, x in zip(ticks,states,strict=True)]
    return q, np.asarray(forces), {"settings":settings, "edges_s":edges.tolist()}


def _max_errors(result, reference_q, reference_load):
    linear = np.array([name.endswith(("_y","_z")) for name in result["dofs"]])
    error = np.abs(np.asarray(result["q"])-reference_q)
    force_error = np.abs(np.asarray(result["contact"]["normal"])-reference_load)
    if not np.isfinite(error).all() or not np.isfinite(force_error).all():
        raise ArithmeticError("Nonfinite transient response")
    return {"max_translation_difference_m":float(error[:, linear].max()),
            "max_angle_difference_rad":float(error[:, ~linear].max()),
            "max_normal_force_difference_n":float(force_error.max())}


def transient_audit():
    """Independent time-steppers, same equations. Separate translation from angle."""
    case = WheelRailCase(duration_s=2., speed_m_s=21., route=template("curve", radius_m=520.))
    case = replace(case, secondary_right=replace(case.secondary_right, damping_ns_m=18000.))
    reference = run_vehicle(case, accuracy="independent")
    q, force, settings = _section_reference(case, np.asarray(reference["time_s"]))
    comparisons = {"independent":{"vs_section":_max_errors(reference,q,force)}}
    for accuracy in ("standard", "refined"):
        result = run_vehicle(case, accuracy=accuracy)
        if result["time_s"] != reference["time_s"]:
            raise ArithmeticError("Time grids differ")
        comparisons[accuracy] = {"evidence_id":result["evidence_id"], "solver":result["solver"],
                                 "vs_section":_max_errors(result,q,force),
                                 "vs_rk45":_max_errors(result,reference["q"],reference["contact"]["normal"])}
    return {"scope":"synthetic asymmetric curved-track response, shared equations",
            "case":case_config(case), "reference_id":reference["evidence_id"], "solver":reference["solver"],
            "static":equilibrium_diagnostics(reference), "section_reference":settings, "comparison":comparisons}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    dest = parser.parse_args().output
    dest.parent.mkdir(parents=True,exist_ok=True)
    checks = {"vertical_transfer":vertical_transfer(), "contact":contact_audit(),
              "transient":transient_audit(), "release":release_audit()}
    with dest.open("x",encoding="utf-8") as stream:
        json.dump(checks,stream,indent=2,allow_nan=False)
        stream.write("\n")
    print(dest)
