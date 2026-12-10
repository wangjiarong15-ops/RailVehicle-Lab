"""Extract only published vehicle-frame acceleration from OnboardEU v1.0.0."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
from io import StringIO
import json
import math
from pathlib import Path


SOURCE = "https://doi.org/10.5281/zenodo.16368240"
ORIGINAL_SHA256 = "3ed11194813ed77e0ff1b3cab72dbbcc9a8d2cc35f1701f9d54b326ffde9216b"
FIELDS = ("acc_x", "acc_y", "acc_z")


def prepare(source: Path, output: Path, journey: int):
    import h5py

    if source.stat().st_size != 13_459_744 or sha256(source.read_bytes()).hexdigest() != ORIGINAL_SHA256:
        raise ValueError("HDF5 与官方 OnboardEU 1.0.0 记录不一致。")
    group = f"journey_{journey:02d}"
    with h5py.File(source, "r") as archive:
        dataset = archive[f"{group}/IMU"]
        metadata = json.loads(dataset.attrs["IMU"])
        if metadata["reference_frame"] != "vehicle" or metadata["times"]["unit"] != "s":
            raise ValueError("HDF5 车辆坐标系或记录时间单位不匹配。")
        if any(metadata[field]["unit"] != "m/s^2" for field in FIELDS):
            raise ValueError("实测加速度单位不匹配。")
        rows = dataset.fields(("times", *FIELDS))[:]
    csv_buffer = StringIO(newline="")
    writer = csv.writer(csv_buffer, lineterminator="\n")
    writer.writerow(("time_s", *FIELDS))
    first = float(rows[0]["times"])
    for row in rows:
        writer.writerow([float(row["times"]) - first, *(float(row[field]) if math.isfinite(row[field]) else ""
                                                         for field in FIELDS)])
    blob = csv_buffer.getvalue().encode()
    manifest = {
        "title": f"OnboardEU 1.0.0 · {group}",
        "source_kind": "measurement",
        "source": SOURCE, "license": "CC BY 4.0 · DLR、AIT、i4M；Heusel 等，2025",
        "condition": "Braunschweig 港区铁路，发布行程；具体安装坐标、载荷和线路激励未核实",
        "time_column": "time_s", "time_base": "原始 IMU 秒时钟减去该行程第一条记录，保留实测时距",
        "nominal_hz": None, "channels": {field: {"unit": "m/s^2", "position": "车载 IMU，安装坐标未核实",
                                                "axis": metadata[field]["axis"]} for field in FIELDS},
        "original_sha256": ORIGINAL_SHA256, "sha256": sha256(blob).hexdigest(), "source_dataset": f"{group}/IMU",
        "original_record_first": 0, "original_record_count": len(rows),
    }
    output.mkdir(parents=True, exist_ok=True)
    with (output / f"{group}.csv").open("xb") as file:
        file.write(blob)
    with (output / f"{group}.json").open("x", encoding="utf-8") as file:
        json.dump(manifest, file, ensure_ascii=False, indent=2)
    return manifest


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--journey", type=int, default=0, choices=range(52))
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.output, args.journey), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
