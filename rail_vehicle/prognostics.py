"""Reproducible suspension research using the existing vehicle and bench models."""

from dataclasses import asdict, replace
from hashlib import sha256
import json

import numpy as np

from rail_vehicle.nonlinear_vehicle import WheelRailCase, case_config, performance, run_vehicle, tangent_stability
from rail_vehicle.state_monitoring import DT, ObserverCase, matrices
from rail_vehicle.wheel_track import template

LEVELS = {"nominal": 1., "light": .9, "moderate": .8, "severe": .65}
MODES = {
    "primary_stiffness": ("primary", ("stiffness_n_m",), ("left", "right")),
    "primary_damping": ("primary", ("damping_ns_m",), ("left", "right")),
    "secondary_stiffness": ("secondary", ("stiffness_n_m",), ("left", "right")),
    "secondary_damping": ("secondary", ("damping_ns_m",), ("left", "right")),
    "asymmetric": ("secondary", ("stiffness_n_m", "damping_ns_m"), ("right",)),
}


def evidence_id(payload):
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return "suspension." + sha256(canonical.encode()).hexdigest()


def degraded_case(base, mode, level):
    if mode not in (*MODES, "joint") or level not in LEVELS:
        raise ValueError("请选择已登记的退化工况和程度。")
    factor = LEVELS[level]
    if mode == "joint":
        group = tuple((stage, ("stiffness_n_m", "damping_ns_m"), ("left", "right"))
                      for stage in ("primary", "secondary"))
    else:
        group = (MODES[mode],)
    mounts, changes = {}, {}
    for stage, fields, sides in group:
        for side in sides:
            name = f"{stage}_{side}"
            original = getattr(base, name)
            values = {key: getattr(original, key) * factor for key in fields}
            mounts[name] = replace(original, **values)
            changes[name] = {key: {"nominal": getattr(original, key), "scenario": value, "retention": factor}
                             for key, value in values.items()}
    return replace(base, **mounts), changes


def plans(mode, level, speed, load, route, sweep):
    if not 5 <= speed <= 55 or not .8 <= load <= 1.4 or route not in ("straight", "curve"):
        raise ValueError("速度、载荷倍率或线路模板超出实验范围。")
    base = WheelRailCase(speed_m_s=speed, route=template(route))
    if load != 1:
        base = replace(base, vehicle=replace(base.vehicle, body_mass_kg=base.vehicle.body_mass_kg * load,
                                             body_inertia_kg_m2=base.vehicle.body_inertia_kg_m2 * load))
    levels = tuple(LEVELS) if sweep else tuple(dict.fromkeys(("nominal", level)))
    return [(item, *degraded_case(base, mode, item)) for item in levels]


def operating_controls(mode, speed, load, route):
    """Nominal one-factor controls expose how operating changes can mimic degradation."""
    alternatives = (
        ("speed_control", (speed + 2 if speed <= 53 else speed - 2, load, route)),
        ("load_control", (speed, load + .1 if load <= 1.29 else load - .1, route)),
        ("route_control", (speed, load, "straight" if route == "curve" else "curve")),
    )
    return [(name, plans(mode, "nominal", *conditions, False)[0][1], {}) for name, conditions in alternatives]


def solve_scenario(case, *, accuracy="standard"):
    try:
        result = run_vehicle(case, accuracy=accuracy)
    except ValueError as error:
        return {"status": "rejected", "reason": str(error), "configuration": case_config(case)}, None
    metrics = performance(result)
    try:
        growth = tangent_stability(case, [case.speed_m_s])["rows"][0]["growth_per_s"]
    except (ValueError, np.linalg.LinAlgError):
        growth = None
    return {"status": "computed", "metrics": metrics, "straight_tangent_growth_per_s": growth,
            "solver_evidence": result["evidence_id"],
            "configuration": {key: result[key] for key in ("model", "case", "source", "solver", "configuration_sha256")}}, result


def _bench(case, frequencies, count=600):
    a, b, _, h = matrices(case)
    t = np.arange(count) * DT
    excitation = sum(amplitude * np.sin(2 * np.pi * frequency * t)
                     for amplitude, frequency in zip((1900., 1200., 650.), frequencies, strict=True))
    x = np.zeros(2)
    motion = np.empty((count, 3))
    for index, force in enumerate(excitation):
        motion[index] = (*x, h @ x + force / case.mass_kg)
        x = a @ x + b * force
    return t, excitation, motion


def fit_window(force, motion, mass):
    """Conditional OLS for F - m*a = k*x + c*v, on synchronized, calibrated bench channels."""
    from scipy.stats import t as student

    if len(force) < 16 or not np.isfinite(force).all() or not np.isfinite(motion).all():
        raise ValueError("辨识窗口需要至少 16 个完整、有限的同步样本。")
    design = motion[:, :2]
    scale = np.linalg.norm(design, axis=0)
    if np.any(scale <= 1e-10) or np.linalg.cond(design / scale) > 50:
        raise ValueError("当前位移和速度激励不足或共线，参数不可辨识。")
    condition = float(np.linalg.cond(design / scale))
    target = force - mass * motion[:, 2]
    beta, _, _, _ = np.linalg.lstsq(design, target, rcond=None)
    if np.any(beta <= 0):
        raise ValueError("辨识结果超出正刚度和正阻尼的物理范围。")
    residual = target - design @ beta
    covariance = (residual @ residual) / (len(force) - 2) * np.linalg.inv(design.T @ design)
    half = student.ppf(.975, len(force) - 2) * np.sqrt(np.diag(covariance))
    return {"stiffness_n_m": float(beta[0]), "damping_ns_m": float(beta[1]), "condition": condition,
            "conditional_ci95": np.column_stack((beta - half, beta + half)).tolist()}


def bench_study(retention=.8, noise=.08, seed=54):
    if not .65 <= retention <= 1 or not 0 <= noise <= .5:
        raise ValueError("台架模拟参数超出范围。")
    nominal = ObserverCase()
    actual = replace(nominal, damping_ns_m=nominal.damping_ns_m * retention)
    train_frequencies, holdout_frequencies = (.85, 1.42, 2.15), (.65, 1.12, 2.38)
    t, force, clean = _bench(actual, train_frequencies)
    _, held_force, held = _bench(actual, holdout_frequencies)
    observed = clean.copy()
    observed[:, 2] += np.random.default_rng(seed).normal(0, noise, len(t))
    clean_fit = fit_window(force, clean, actual.mass_kg)
    noisy_fit = fit_window(force, observed, actual.mass_kg)
    wrong_mass = fit_window(force, observed, 1.15 * actual.mass_kg)
    held_out = {}
    for name, fit, mass in (("clean", clean_fit, actual.mass_kg), ("noisy", noisy_fit, actual.mass_kg),
                            ("mass_plus_15pct", wrong_mass, 1.15 * actual.mass_kg)):
        replay = (held_force - held[:, 0] * fit["stiffness_n_m"] - held[:, 1] * fit["damping_ns_m"]) / mass
        held_out[name] = float(np.sqrt(np.mean((held[:, 2] - replay)**2)))
    windows = []
    for start in range(0, len(t) - 199, 100):
        end = start + 200
        windows.append({"end_s": float(t[end - 1]), **fit_window(force[start:end], observed[start:end], actual.mass_kg)})
    config = {"method": "rail.suspension.bench-ols.v1", "source": "synthetic_bench", "seed": seed,
              "bench": asdict(actual), "sample_hz": 1 / DT, "acceleration_noise_sigma_m_s2": noise,
              "training_frequencies_hz": train_frequencies, "holdout_frequencies_hz": holdout_frequencies}
    return {"evidence_id": evidence_id(config), "configuration": config, "clean_fit": clean_fit, "noisy_fit": noisy_fit,
            "wrong_mass_fit": wrong_mass, "independent_input_rmse_m_s2": held_out, "windows": windows,
            "damping_retention_estimate": noisy_fit["damping_ns_m"] / nominal.damping_ns_m}


def synthetic_life_study(seed=91, sigma=.012, horizon=20):
    """Synthetic linear degradation with right-censored time to teaching thresholds."""
    if not 0 <= sigma <= .05 or type(horizon) is not int or not 1 <= horizon <= 100:
        raise ValueError("教学退化噪声或外推周期超出范围。")
    rng = np.random.default_rng(seed)
    past = np.arange(11, dtype=float)
    observed = 1. - .018 * past + rng.normal(0, sigma, len(past))
    design = np.column_stack((np.ones(len(past)), past))
    fit = np.linalg.lstsq(design, observed, rcond=None)[0]
    residual = observed - design @ fit
    covariance = residual @ residual / (len(past) - 2) * np.linalg.inv(design.T @ design)
    draws = rng.multivariate_normal(fit, covariance, size=2000)
    scenarios = []
    for threshold in (.75, .65):
        remaining = np.full(len(draws), np.inf)
        current = draws @ np.array([1., past[-1]])
        remaining[current <= threshold] = 0.
        declining = (draws[:, 1] < 0) & (current > threshold)
        remaining[declining] = (threshold - current[declining]) / draws[declining, 1]
        remaining[remaining > horizon] = np.inf
        quantiles = np.quantile(remaining, [.05, .5, .95], method="inverted_cdf")
        scenarios.append({"threshold": threshold, "horizon_crossing_fraction": float(np.isfinite(remaining).mean()),
                          "q05_q50_q95_cycles": [float(q) if np.isfinite(q) else None for q in quantiles],
                          "known_noise_free_crossing_cycles": float(max(0., (1 - threshold) / .018 - past[-1]))})
    future = np.arange(past[-1], past[-1] + horizon + 1)
    band = np.quantile(draws @ np.vstack((np.ones(len(future)), future)), [.05, .5, .95], axis=0)
    config = {"method": "rail.suspension.synthetic-linear.v1", "source": "synthetic_degradation",
              "seed": seed, "noise_sigma": sigma, "draws": len(draws), "horizon_cycles": horizon,
              "true_loss_per_cycle": .018, "thresholds": [.75, .65]}
    return {"evidence_id": evidence_id(config), "configuration": config, "history_cycles": past.tolist(),
            "observations": observed.tolist(), "forecast_cycles": future.tolist(), "forecast_quantiles": band.tolist(),
            "scenarios": scenarios}
