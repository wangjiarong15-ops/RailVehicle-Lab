"""Run and replay six local engineering tasks using isolated synthetic batches."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from rail_vehicle.copilot.context import Dataset
from rail_vehicle.copilot.tools import Work
from rail_vehicle.db import init_db
from rail_vehicle.demo_data import spectral_demo_data
from rail_vehicle.workbench_planning import local_proposal
from rail_vehicle.workbench_queue import (
    archived_round, create, duplicate_for_replay, job, record_round, results, run_queue, update,
)


GOALS = (
    "横向异常与悬挂优化", "垂向振动频谱与响应分析", "多车辆运行质量比较",
    "轮轨接触误差研究", "悬挂参数辨识及独立验证", "曲线工况多目标优化与三维复核",
)


def datasets():
    vehicle, batches, samples = spectral_demo_data()
    second = {**vehicle, "id": -8, "vehicle_code": "FICTIONAL-SPECTRUM-B"}
    return Work(*(Dataset("demo", car, batch, samples[batch["id"]], batches=(batch,))
                  for car, batch in zip((vehicle, second), batches)))


def confirm(identifier, steps, origin, db):
    record_round(identifier, steps, origin, db)
    update(identifier, "pause", db)
    if job(identifier, db)["status"] != "paused":
        raise RuntimeError("queue did not persist pause")
    update(identifier, "resume", db)
    run_queue(db)
    record, proof = job(identifier, db), results(identifier, db)
    if record["status"] != "review" or any(value["status"] != "done" for value in proof.values()):
        raise RuntimeError((record["error"], [(key, item.get("error_type")) for key, item in proof.items()]))
    return record, proof


def receipt(step, item):
    output = item["output"]
    row = {**step, "evidence": item["proof"], "input": item["execution"]["input_sha256"],
           "elapsed_ms": item["elapsed_ms"], "references": output["references"], "source": output["source"]}
    for key in ("metrics", "pareto", "paired_view", "patch_shape", "load_check", "rows", "text"):
        if key in output:
            row[key] = output[key]
    if figure := output.get("figure"):
        row["figure_points"] = len(figure["x"])
        row["frequency_axis"] = figure["xlabel"]
        row["peaks"] = {name: figure["x"][values.index(max(values))]
                        for name, values in figure["columns"].items() if values}
    if response := output.get("response"):
        row["solver"] = response["solver"]
        row["model"] = response["model"]
        row["samples"] = len(response["time_s"])
    return row


def execute(what, db):
    identifier = create(what, datasets(), db_path=db)
    record, observed = job(identifier, db), {}
    prompts = [what]
    if what == GOALS[0]:
        prompts += ["细化试验", "复核候选"]
    for prompt in prompts:
        steps = local_proposal(prompt, record["steps"], observed)
        record, observed = confirm(identifier, steps, "local", db)
    update(identifier, "finish", db)
    clone = duplicate_for_replay(identifier, db)
    while proposal := archived_round(job(clone, db), db):
        confirm(clone, proposal, "replay", db)
    restored = results(clone, db)
    if {key: item["proof"] for key, item in restored.items()} != {key: item["proof"] for key, item in observed.items()}:
        raise RuntimeError("archived replay differs from original tool outputs")
    return {"goal": what, "mode": "offline", "job": identifier, "replay_job": clone,
            "context_digest": record["context"]["sha256"], "cloud_calls": record["cloud_calls"],
            "rounds": len(prompts), "replayed_identically": True,
            "tools": [receipt(step, observed[step["id"]]) for step in record["steps"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new JSON receipt for all six tasks")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("choose a new output path")
    with TemporaryDirectory(prefix="rail-xi-local-") as folder:
        db = Path(folder) / "synthetic.sqlite"
        init_db(db)
        reports = []
        for task in GOALS:
            reports.append(execute(task, db))
            print(task, len(reports[-1]["tools"]), flush=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({"source": "synthetic observations, teaching solver, published numerical reference",
                   "tasks": reports}, stream, ensure_ascii=False, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
