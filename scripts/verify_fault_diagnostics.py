"""Run a labelled synthetic hold-out matrix and the independent rail-profile inverse."""

import argparse
from dataclasses import replace
import json
from pathlib import Path

from rail_vehicle.fault_diagnostics import CLASS_NAMES, assemble_library, diagnose, inversion_study
from rail_vehicle.fault_injection import Fault
from rail_vehicle.nonlinear_vehicle import WheelRailCase, run_vehicle


def validate():
    matrix = {key: dict.fromkeys(CLASS_NAMES, 0) for key in CLASS_NAMES[:-1]}
    records = []
    tests = (
        ("nominal", ()),
        ("suspension", (Fault("damping_loss", "secondary_left", .37, .45, 1.9),)),
        ("track", (Fault("vertical_bump", "both", .00125, 13., 4.5),)),
        ("wheel", (Fault("polygon", "1L", .00013, .5, 1.8, 3),)),
        ("compound", (Fault("vertical_bump", "both", .00125, 13., 4.5),
                      Fault("damping_loss", "secondary_left", .37, .45, 1.9))),
        ("track", (Fault("alignment_bump", "center", .001, 15., 6.),)),
    )
    for speed in (20., 22.):
        base = WheelRailCase(speed_m_s=speed)
        nominal = run_vehicle(base)
        library = assemble_library(base)
        for actual, faults in tests:
            try:
                target = run_vehicle(replace(base, faults=faults), accuracy="independent")
            except ValueError as exc:
                records.append({"speed_m_s": speed, "label": actual, "status": "rejected", "reason": str(exc)})
                continue
            for noise in (0., .002):
                result = diagnose(nominal, target, library, acceleration_noise=noise)
                matrix[actual][result["decision"]] += 1
                records.append({"speed_m_s": speed, "label": actual, "status": "scored", **result})
    count = sum(sum(row.values()) for row in matrix.values())
    nominal_count = sum(matrix["nominal"].values())
    return {"source": "synthetic_holdout", "count": count, "confusion": matrix,
            "accuracy_including_abstention": sum(matrix[key][key] for key in matrix) / count if count else None,
            "recall": {key: row[key] / sum(row.values()) if sum(row.values()) else None for key, row in matrix.items()},
            "nominal_false_positive_rate": sum(matrix["nominal"][key] for key in CLASS_NAMES[1:-1])/nominal_count
            if nominal_count else None, "nominal_abstained": matrix["nominal"]["uncertain"], "runs": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = validate()
    (args.output / "synthetic-holdout.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    inverse = inversion_study()
    (args.output / "track-inversion.json").write_text(json.dumps(inverse, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Scored", report["count"], "accuracy", report["accuracy_including_abstention"], "matrix", report["confusion"])
    print("Inverse profile errors in mm", [row["profile_rmse_mm"] for row in inverse["controls"]])
