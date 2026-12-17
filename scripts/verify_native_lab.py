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


def verify_approvals(archive):
    task, receipts = archive["task"], archive["tools"]
    require(task["cloud_calls"] == 0 and len(task["rounds"]) == 2, "task or provider")
    seen = set()
    approvals = []
    for entry in task["rounds"]:
        approved = digest({k: entry[k] for k in ("origin", "steps")})
        require(approved == entry["approval"] and len(entry["steps"]) == 8, "approval")
        approvals.append(approved)
        for step in entry["steps"]:
            key = step["id"]
            require(key not in seen and set(step["depends"]) <= seen, "dependency order")
            seen.add(key)
            item = receipts[key]
            if item["status"] == "done":
                require(digest(item["output"]) == item["proof"], key)
    require(seen == receipts.keys(), "receipt mismatch")
    return approvals


def verify_recovery(archive, trajectory):
    approvals = verify_approvals(archive)
    first, second = archive["task"]["rounds"]
    tools = archive["tools"]
    for step in first["steps"]:
        item = tools[step["id"]]
        if step["tool"] == "damper31" and step["args"]["accuracy"] == "standard":
            require(step["args"]["speed_m_s"] == 55 and item["status"] == "failed"
                    and item["error_type"] == "DisplacementLimit", "missing limit")
        else:
            require(item["status"] == "skipped", "incomplete run used")
    require(all(tools[s["id"]]["status"] == "done" for s in second["steps"]), "recovery")
    response = tools["r8_base"]["output"]["response"]
    require(trajectory["termination"] == tools["r0_base"] and
            trajectory["evidence"] == response["evidence_id"] and
            trajectory["verification"] == tools["r8_verify"]["output"]["metrics"]
            and trajectory["verification"]["passed"], "recovery binding")
    require(response["case"]["speed_m_s"] == 40 and trajectory["case"] == response["case"], "case")
    frames = trajectory["samples"]
    require([s["t_s"] for s in frames] == [.2, .55, 1.2, 2.5, 3.], "sample times")
    for sample in frames:
        i = round(sample["t_s"]*100)
        station = response["station_m"][i][0]
        yaw = response["q"][i][4]
        bearing = 0. if station <= 8 else ((station-8)**2/96000 if station <= 32 else (station-20)/2000)
        require(sample["station_m"] == station and sample["yaw_rad"] == yaw
                and abs(bearing - sample["bearing_rad"]) < 1e-10
                and abs(bearing + yaw - sample["heading_rad"]) < 1e-10, "trajectory")
    return approvals


def verify(folder):
    def load(name):
        return json.loads((folder/name).read_text(encoding="utf-8"))

    original, revised, sensor = map(load, ("proof.json", "revision.json", "sensor.json"))
    task, receipts = revised["task"], revised["tools"]
    require(task["id"] == original["task"]["id"] and task["cloud_calls"] == 0, "task or provider")
    approvals = verify_approvals(revised)
    require(original["task"]["rounds"] == task["rounds"][:1] and len(original["tools"]) == 8,
            "missing original approvals or receipts")
    require(all(receipts[k] == v for k,v in original["tools"].items()), "first round changed")
    evidence = []
    for index, entry in enumerate(task["rounds"]):
        for step in entry["steps"]:
            key = step["id"]
            item = receipts[key]
            out = item["output"]
            require(item["status"] == "done", key)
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
    recovery = verify_recovery(load("upper-speed.json"), load("trajectory.json"))
    return dict(job=task["id"], cloud_calls=task["cloud_calls"], steps=evidence,
                approvals=approvals, recovery_approvals=recovery,
                checked_observations=total, sensor_inputs=source, sensor_errors=sensor["metrics"],
                edge_samples=load("check.json"))


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1])), ensure_ascii=False, indent=2, allow_nan=False))
