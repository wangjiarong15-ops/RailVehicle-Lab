"""Audit the 31-DOF solver's symmetric vertical subspace on a smooth level track."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.integrate import simpson, solve_ivp

from rail_vehicle.nonlinear_vehicle import DOFS, VehicleSystem, WheelRailCase, case_config
from rail_vehicle.wheel_rail import G
from rail_vehicle.wheel_track import template


def free_release(method, lift):
    case = WheelRailCase(route=template("straight", left=0, right=0, align=0),
                         duration_s=1., disturbance_m=0)
    system = VehicleSystem(case)
    equilibrium, _, _ = system.equilibrium()
    initial = equilibrium.copy()
    initial[1] += .008
    wheel_z = system.indices[3:] + 1
    if lift:
        initial[wheel_z[0]] += 2 * system.indentation
    count = len(DOFS)
    # Dense output resolves the short changes of damping power during contact recovery.
    ticks = np.linspace(0, 1., 8001)

    def rhs(t, state):
        return np.r_[state[count:], system.evaluate(t, state[:count], state[count:])]

    solution = solve_ivp(rhs, (0., 1.), np.r_[initial, np.zeros(count)], method=method,
                         t_eval=ticks, rtol=1e-9, atol=1e-12, max_step=.002)
    if not solution.success or len(solution.t) != len(ticks):
        raise RuntimeError(solution.message)
    q, dq = solution.y[:count], solution.y[count:]
    # Integrate the mount force law analytically, including preload and both stops.
    extension = system.vertical @ q
    rate = system.vertical @ dq
    k, c, start, progressive, stop, buffer, quadratic = system.mounts[:, :, None]
    spring = (k * (extension + system.free_offset[:, None])**2
              + progressive * np.maximum(abs(extension) - start, 0)**2
              + buffer * np.maximum(abs(extension) - stop, 0)**2).sum(axis=0) / 2
    # Each level wheelset has two equal compressive contacts, including after re-entry.
    compression = np.maximum(system.indentation - q[wheel_z], 0.)
    hertz = 2 * (2/5) * case.contact.normal_n_m32 * (compression**2.5).sum(axis=0)
    vertical = system.indices + 1
    energy = ((system.mass[:, None] * dq**2).sum(axis=0) / 2 + spring + hertz
              + G * (system.mass[vertical] @ q[vertical]))
    loss_rate = ((c + quadratic * abs(rate)) * rate**2).sum(axis=0)
    dissipated = float(simpson(loss_rate, x=ticks))
    coarse_work = float(simpson(loss_rate[::4], x=ticks[::4]))
    released = float(energy[0] - energy[-1])
    residual = abs(released - dissipated)
    # The accounting assumes left/right symmetry. Independently verify that motion stays in that subspace.
    allowed = np.r_[vertical, system.indices[:3] + 3]
    other = np.delete(q - equilibrium[:, None], allowed, axis=0)
    row = dict(method=method, duration_s=float(ticks[-1]), samples=len(ticks), body_release_m=.008,
               front_wheel_lift_m=float(initial[wheel_z[0]] - equilibrium[wheel_z[0]]),
               released_j=released, damping_work_j=dissipated, closure_j=residual,
               quadrature_coarse_closure_j=abs(coarse_work - released),
               max_energy_rise_j=float(max(0., np.max(np.diff(energy)))),
               off_subspace_peak=float(abs(other).max()),
               front_separated_samples=int(np.count_nonzero(compression[0] == 0)),
               front_in_contact_at_end=bool(compression[0, -1] > 0))
    if (released <= 0 or residual > 1e-6 * released or
            row["max_energy_rise_j"] > 1e-7 or row["off_subspace_peak"] > 1e-10):
        raise ArithmeticError(f"Energy audit failed: {row}")
    if bool(row["front_separated_samples"]) != lift or not row["front_in_contact_at_end"]:
        raise ArithmeticError(f"Contact sequence differs from initial conditions: {row}")
    return row, q[1], case


def audit():
    results = []
    for lift in (False, True):
        base, first, case = free_release("DOP853", lift)
        check, second, _ = free_release("RK45", lift)
        difference = float(abs(first - second).max())
        if difference > 1e-8:
            raise ArithmeticError("Integrators disagree on carbody bounce.")
        results.append(dict(front_wheel_initially_lifted=lift, runs=[base, check],
                            max_body_position_difference_m=difference))
    return dict(scope="synthetic passive vertical release on level smooth track",
                solver_model=case_config(case), results=results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    dest = cli.parse_args().output
    data = audit()
    with dest.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
