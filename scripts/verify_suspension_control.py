"""Independent synthetic closed-loop checks and machine-readable evidence."""

import argparse
from dataclasses import replace
import json
from pathlib import Path

import numpy as np

from rail_vehicle.suspension_control import METHODS, Control, compare, optimize, reduced, scenario


def validate():
    nominal = scenario()
    low = {method: reduced(nominal,Control(method)) for method in METHODS}
    rows = []
    for method in METHODS[1:]:
        spec = Control(method)
        _,_,report = compare(nominal,spec)
        rows.append(report)
    holdout = scenario(23.,0.,"random",1083,.20,"primary")
    spec = Control("mpc","primary",sensor_delay=2,sensor_noise_m=.00028,failure_s=1.2,
                   force_n=500.,slew_n_s=10_000.)
    _,trajectory,reference = compare(holdout,spec,"independent")
    _,other,refined = compare(holdout,spec,"refined")
    _,_,ideal = compare(holdout,replace(spec,feedback="ideal"),"independent")
    force = np.asarray(trajectory["actuator_force_n"])
    ticks = np.asarray(trajectory["time_s"])
    if np.max(abs(force)) > spec.force_n or np.max(abs(np.diff(force,axis=0))) > spec.slew_n_s*.02+1e-9:
        raise ValueError("Holdout force or slew limit failed.")
    if np.max(abs(force[ticks>=1.6])) >= .1 or np.max(abs(force[ticks<1.2])) <= 1:
        raise ValueError("Holdout failed to exercise active forces and decay to passive.")
    deviation = float(np.max(abs(np.asarray(trajectory["q"])-np.asarray(other["q"]))))
    rms_delta = abs(reference["candidate"]["weighted_z_rms_m_s2"]-refined["candidate"]["weighted_z_rms_m_s2"])
    if deviation > 2e-4 or rms_delta > .015:
        raise ValueError(f"Independent solver discrepancy {deviation:g}, {rms_delta:g}")
    _,_,impact = compare(scenario(17.,450.,"impact",duration=1.5),Control("skyhook","primary"),"independent")
    if impact["candidate"]["positive_work_j"]!=0:
        raise ValueError("Semi-active case put energy into the mechanical system.")
    return {"nominal_reduced":low,"nominal_31dof":rows,"holdout_estimated_rk45":reference,
            "holdout_estimated_dop853":refined,"holdout_ideal_rk45":ideal,"impact_primary_skyhook":impact,
            "holdout_max_q_difference_m_or_rad":deviation,"holdout_weighted_z_rms_difference":rms_delta,
            "post_failure_peak_force_n":float(np.max(abs(force[ticks>=1.6]))),
            "pareto":optimize(nominal,Control("mpc"))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    report = validate()
    (args.output/"control-validation.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),
                                                     encoding="utf-8")
    print("Independent maximum coordinate difference:",report["holdout_max_q_difference_m_or_rad"])
    print("Independent vertical band-limited RMS difference:",report["holdout_weighted_z_rms_difference"])
