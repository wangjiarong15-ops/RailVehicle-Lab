"""Compute synthetic hold-out cases without passing model states to the filter."""

import argparse
from dataclasses import replace
import json
from pathlib import Path

import numpy as np

from rail_vehicle.fault_injection import Fault
from rail_vehicle.nonlinear_vehicle import WheelRailCase, run_vehicle
from rail_vehicle.virtual_sensors import (ESTIMATOR, LAYOUTS, Replay, Sensor, assess_layouts, cheapest_teaching_layout,
                                         digest, observability, reference_values, score, virtual_packets)
from rail_vehicle.wheel_track import template


def validate():
    compound = (Fault("damping_loss", "secondary_left", .3, .4, 1.9), Fault("vertical_bump", "both", .00065, 11., 4.))
    cases = (
        ("nominal", WheelRailCase(), 1., 0., None, 4),
        ("curve_noise", WheelRailCase(speed_m_s=22., route=template("curve", radius_m=650., left=.0018)), 2., .10, None, 8),
        ("failure", WheelRailCase(speed_m_s=21., route=template("curve", radius_m=500., left=.0017)), 1., .08,
         "body_lateral", 8),
        ("compound", WheelRailCase(speed_m_s=20., route=template("curve", radius_m=420., left=.0017), faults=compound),
         1.5, .12, "vertical_force", 7),
    )
    cases_report = []
    for index, (label, case, noise, dropout, fail, delay) in enumerate(cases, 1):
        seed = 881 + index
        try:
            truth_result = run_vehicle(case, accuracy="independent")
        except ValueError as exc:
            cases_report.append({"case": label, "error": str(exc)})
            continue
        truth = reference_values(truth_result)
        specs = tuple(Sensor(name, 50, noise, .15, delay, 150 if name == fail else None, dropout)
                      for name in LAYOUTS["full"])
        packets = virtual_packets(truth, specs, seed)
        end = len(truth_result["time_s"]) - 1
        replay = Replay(specs, packets, end, "simulated")
        replay.poll(end + replay.filter.lag + 1)
        result = {"case": label, "configuration": truth_result["case"], "truth_solution": truth_result["evidence_id"],
                  "estimator": ESTIMATOR, "seed": seed, "sensor_layout": "full", "noise_scale": noise,
                  "dropout": dropout, "fail": fail, "delay_ticks": delay, "observability": observability(specs),
                  "metrics": score(replay.filter.rows, truth), "events": replay.filter.events,
                  "filter_p95_ms": float(np.percentile(replay.filter.timings, 95))}
        if label == "nominal":
            result["layout_comparison"] = assess_layouts(truth, end, replace(specs[0], drift_sigma_per_s=0.), seed)
            result["lowest_sampling_cost"] = cheapest_teaching_layout(result["layout_comparison"])
        result["evidence_id"] = digest({k: result[k] for k in ("truth_solution", "estimator", "seed", "sensor_layout",
                                                             "noise_scale", "dropout", "fail", "delay_ticks")})
        cases_report.append(result)
    return cases_report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    report = validate()
    (args.output / "synthetic-validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in report:
        print(row["case"], row.get("error") or [row["metrics"]["body_y"], row["metrics"]["normal_force"],
                                                row["filter_p95_ms"]])
