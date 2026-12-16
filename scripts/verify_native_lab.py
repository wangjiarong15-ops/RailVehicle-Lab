"""Verify the two-round, noise-free Edge study independently of the UI and filter.
Run via python -m scripts.verify_native_lab <browser-output>/ai-native.
"""
import json
import math
import sys
from pathlib import Path

from rail_vehicle.workbench_tools import digest


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expected(r, i):
    # Direct state-vector indexing, independent of virtual_sensors.reference_values.
    q, v, a = (r[k][i] for k in ("q", "dq", "ddq"))
    mounts = r["mount_z_m"]
    return dict(body_accel_x=0., body_accel_y=a[0], body_accel_z=a[1],
                body_gyro_x=v[2], body_gyro_y=v[3], body_gyro_z=v[4],
                body_inclinometer=q[2], body_lateral=q[0], wheel_lateral=q[15],
                primary_travel=mounts[i][4]-mounts[0][4],
                secondary_travel=mounts[i][0]-mounts[0][0],
                speed=r["case"]["speed_m_s"], station=r["station_m"][i][3],
                vertical_force=r["contact"]["normal"][i][0][0],
                lateral_force=r["contact"]["fy"][i][0][0])


def verify(folder):
    def load(name):
        return json.loads((folder/name).read_text(encoding="utf-8"))

    original, revised, sensor = map(load, ("proof.json", "revision.json", "sensor.json"))
    task, receipts = revised["task"], revised["tools"]
    require(task["id"] == original["task"]["id"] and task["cloud_calls"] == 0, "task or provider")
    require(len(task["rounds"]) == 2 and len(receipts) == 16, "missing steps")
    require(all(receipts[k] == v for k,v in original["tools"].items()), "first round changed")
    evidence = []
    for index, entry in enumerate(task["rounds"]):
        require(digest({k:entry[k] for k in ("origin","steps")}) == entry["approval"], "approval")
        for step in entry["steps"]:
            key = step["id"]
            item = receipts[key]
            out = item["output"]
            require(item["status"] == "done" and digest(out) == item["proof"], key)
            row = dict(step=key, tool=step["tool"], proof=item["proof"], elapsed_ms=item["elapsed_ms"])
            if step["tool"] == "damper31":
                r = out["response"]
                args = step["args"]
                require(r["solver"]["method"] == ("RK45" if args["accuracy"]=="independent" else "DOP853"), key)
                require(r["case"]["speed_m_s"] == (24,25)[index] and
                        r["case"]["vehicle"]["body_mass_kg"] == (32000,30000)[index], key)
                require(len(r["time_s"]) == len(r["ddq"]) == len(r["station_m"]) == 301, key)
                for i, t in enumerate(r["time_s"]):
                    require(t == i/100 and all(math.isclose(s-s0, t*args["speed_m_s"], abs_tol=1e-9)
                            for s,s0 in zip(r["station_m"][i],r["station_m"][0],strict=True)), key)
                for j, axis in enumerate("yz"):
                    rms = math.sqrt(math.fsum(a[j]**2 for a in r["ddq"])/len(r["ddq"]))
                    require(math.isclose(rms,out["metrics"][f"body_{axis}_rms_m_s2"],abs_tol=1e-12), key)
                row.update(args=args, evidence=r["evidence_id"], method=r["solver"]["method"],
                           model=r["model"], metrics=out["metrics"])
            elif step["tool"] == "verify_solve":
                require(out["metrics"]["passed"], key)
                row.update(metrics=out["metrics"])
            evidence.append(row)
    source = sensor["inputs"]
    endpoint = receipts["r8_repeat"]
    solution = endpoint["output"]["response"]
    require(source["study"]["job"] == task["id"] and source["study"]["receipt"] == endpoint["proof"]
            and source["solution"] == solution["evidence_id"] and not source["add_noise"], "sensor binding")
    require(len(sensor["history"]) == 301, "sensor clock")
    total = 0
    for i, frame in enumerate(sensor["history"]):
        values = frame["observations"]
        require(i == frame["tick"] and values == ({} if i%2 else expected(solution,i)), f"tick {i}")
        total += len(values)
    return dict(job=task["id"], cloud_calls=task["cloud_calls"], steps=evidence,
                checked_observations=total, sensor_inputs=source, sensor_errors=sensor["metrics"],
                edge_samples=load("check.json"))


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1])), ensure_ascii=False, indent=2, allow_nan=False))
