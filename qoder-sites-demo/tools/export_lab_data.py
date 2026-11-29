"""Export real 31-DOF wheel-rail solver outputs and the offline Copilot tool
plan from the full Python engine into assets/wheelrail-lab.json.

Run from the repository root:
    .venv/Scripts/python.exe qoder-sites-demo/tools/export_lab_data.py

Every number in the output is produced by rail_vehicle.nonlinear_vehicle at
export time.  The file records git revision, solver evidence ids and a
teaching-simulation disclaimer so the hosted demo can label provenance honestly.
"""

import json
import subprocess
import sys
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from rail_vehicle.nonlinear_vehicle import WheelRailCase, case_config, performance, run_vehicle  # noqa: E402
from rail_vehicle.wheel_track import template  # noqa: E402
from rail_vehicle.copilot.planning import local_plan  # noqa: E402

OUT = ROOT / "qoder-sites-demo" / "assets" / "wheelrail-lab.json"
MAX_POINTS = 150


def git_revision():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=10).stdout.strip() or None
    except Exception:
        return None


def series(result):
    t = np.asarray(result["time_s"], dtype=float)
    acc = np.asarray(result["ddq"], dtype=float)
    q = np.asarray(result["q"], dtype=float)
    mount = np.asarray(result["mount_z_m"], dtype=float)
    loads = np.asarray(result["contact"]["normal"], dtype=float)
    flange = np.asarray(result["contact"]["fy"], dtype=float)
    initial = np.asarray(result["static_wheel_n"], dtype=float)
    travel = mount - mount[0]
    unload = 1.0 - loads.min(axis=(1, 2)) / float(np.min(initial))
    stride = max(1, t.shape[0] // MAX_POINTS)
    idx = np.arange(0, t.shape[0], stride)
    return {
        "t_s": np.round(t[idx], 3).tolist(),
        "body_lat_m_s2": np.round(acc[idx, 0], 5).tolist(),
        "body_vert_m_s2": np.round(acc[idx, 1], 5).tolist(),
        "roll_mrad": np.round(1000.0 * (q[idx, 2] - q[0, 2]), 3).tolist(),
        "wheel_unload_max": np.round(np.maximum(unload[idx], 0.0), 4).tolist(),
        "secondary_travel_max_mm": np.round(1000.0 * np.abs(travel[idx, :4]).max(axis=1), 3).tolist(),
        "flange_y_peak_kn": np.round(np.abs(flange[idx]).max(axis=(1, 2)) / 1000.0, 3).tolist(),
    }


def solve_case(label, note, case):
    started = time.perf_counter()
    result = run_vehicle(case)
    elapsed = time.perf_counter() - started
    return {
        "label": label, "note": note,
        "metrics": {k: (float(v) if isinstance(v, (int, float, np.floating)) and not isinstance(v, bool) else v)
                    for k, v in performance(result).items()},
        "series": series(result),
        "samples": int(np.asarray(result["time_s"]).shape[0]),
        "solve_seconds": round(elapsed, 2),
        "evidence_id": result["evidence_id"],
        "configuration_sha256": result["configuration_sha256"],
        "case": case_config(case)["case"],
    }, result


def main():
    base = WheelRailCase()
    plans = {
        "straight": ("直线区段", "300 m 直线，名义悬挂，20 m/s", replace(base, route=template("straight"))),
        "curve": ("450 m 曲线", "缓和曲线 + 圆曲线，超高 80 mm，20 m/s", replace(base, route=template("curve", 450., .08))),
        "reverse": ("反向曲线", "450 m 反曲线序，超高 80 mm，20 m/s", replace(base, route=template("reverse", 450., .08))),
    }
    cases = {}
    for key, (label, note, case) in plans.items():
        payload, _ = solve_case(label, note, case)
        cases[key] = payload

    degraded_case = None
    left = base.secondary_left
    degraded_case = replace(
        replace(base, route=template("curve", 450., .08)),
        secondary_right=replace(left, stiffness_n_m=left.stiffness_n_m * 0.8, damping_ns_m=left.damping_ns_m * 0.8))
    degraded, std_result = solve_case("曲线·右二系衰减 20%",
                                      "同一曲线工况，右侧二系刚度与阻尼降为 0.8 倍（参数敏感性对照）",
                                      degraded_case)

    ref = run_vehicle(degraded_case, accuracy="independent")
    ref_metrics = performance(ref)
    std_metrics = degraded["metrics"]
    solver_check = {
        "method": "同工况分别以标准积分器与独立 RK45 复算，对比指标偏差",
        "body_y_rms_delta_m_s2": abs(std_metrics["body_y_rms_m_s2"] - float(ref_metrics["body_y_rms_m_s2"])),
        "travel_peak_delta_mm": abs(std_metrics["secondary_travel_peak_mm"] - float(ref_metrics["secondary_travel_peak_mm"])),
        "tolerance": {"body_y_rms_m_s2": 0.025, "secondary_travel_peak_mm": 0.20},
        "evidence_id": ref["evidence_id"],
    }

    prompts = [
        "定位横向加速度异常事件 event.lateral.1，然后开始回放",
        "把当前分析导出成 PDF 报告",
    ]
    copilot = {
        "note": "无 API 密钥时完整版 Copilot 的规则驱动本地工具规划（真实输出，非大模型回复）",
        "plans": [{"prompt": p, "steps": json.loads(json.dumps(local_plan(p), default=str))} for p in prompts],
    }

    payload = {
        "schema": "rail.sites.lab.v1",
        "source": "experimental_teaching",
        "disclaimer": "全部结果由本地完整工程版 rail_vehicle.nonlinear_vehicle 于导出时刻计算，为 31 自由度教学模型（实验性），"
                      "非实车测量数据，不构成故障诊断、运行安全或法规结论。",
        "model": "rail.vehicle-wheel-rail.v1",
        "dof": 31,
        "bodies": ["车体", "前构架", "后构架"],
        "wheelsets": 4,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_revision": git_revision(),
        "solver": "scipy 积分 + 非线性轮轨接触（详见 rail_vehicle/nonlinear_vehicle.py）",
        "speed_m_s": base.speed_m_s,
        "duration_s": base.duration_s,
        "sample_hz": 100,
        "cases": cases,
        "degraded": degraded,
        "solver_check": solver_check,
        "copilot": copilot,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size / 1024:.1f} KiB) revision={payload['git_revision']}")
    for key, item in {**cases, "degraded": degraded}.items():
        print(f"  {key}: body_y_rms={item['metrics']['body_y_rms_m_s2']:.4f} "
              f"travel={item['metrics']['secondary_travel_peak_mm']:.2f}mm solve={item['solve_seconds']}s")


if __name__ == "__main__":
    main()
