"""Physics-backed comparisons and a limited spatial inverse experiment."""

from dataclasses import replace
from hashlib import sha256
import json

import numpy as np
from scipy import signal
from scipy.optimize import lsq_linear

from rail_vehicle.fault_injection import Fault, track_offsets
from rail_vehicle.nonlinear_vehicle import DOFS, WheelRailCase, run_vehicle


CHANNELS = ("body_y", "body_z", "front_bogie_z", "rear_bogie_z", "wheel_1_z", "wheel_3_z",
            "front_mount_mm", "rear_mount_mm")
HYPOTHESES = {
    "suspension": (Fault("damping_loss", "secondary_left", .5, .35, 2.),),
    "track": (Fault("vertical_bump", "both", .001, 12., 5.),),
    "wheel": (Fault("polygon", "1L", .00018, .35, 2., 3),),
}
CLASS_NAMES = ("nominal", "suspension", "track", "wheel", "compound", "uncertain")
LIMITS = {"absolute_residual": .45, "candidate_margin": .08, "signal_floor": .035}


def _id(content):
    encoded = json.dumps(content, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return "coupled-fault." + sha256(encoded).hexdigest()


def response_channels(solution):
    acceleration = np.asarray(solution["ddq"])
    travel = np.asarray(solution["mount_z_m"])
    return np.column_stack((acceleration[:, [DOFS.index(channel) for channel in CHANNELS[:6]]],
                            (travel[:, [0, 2]] - travel[0, [0, 2]]) * 1000))


def _synchronized(nominal, observed):
    t = np.asarray(nominal["time_s"], dtype=float)
    if not np.array_equal(t, observed["time_s"]) or len(t) < 64 or not np.isfinite(t).all():
        raise ValueError("特征对照至少需要 64 个同步样点。")
    dt = np.diff(t)
    if np.min(dt) <= 0 or not np.allclose(dt, dt[0], rtol=.001):
        raise ValueError("频域与时延分析要求等间隔采样。")
    return t, 1 / dt[0]


def features(nominal, observed, channel):
    """Analyze scenario minus the matched nominal response, in the channel's SI scale."""
    t, rate = _synchronized(nominal, observed)
    raw = response_channels(observed) - response_channels(nominal)
    values = raw[:, CHANNELS.index(channel)]
    samples = values - np.mean(values)
    f = np.fft.rfftfreq(len(samples), 1/rate)
    taper = np.hanning(len(samples))
    amplitude = 2 * np.abs(np.fft.rfft(samples * taper)) / taper.sum()
    amplitude[0] /= 2
    if not len(samples) % 2:
        amplitude[-1] /= 2
    sf, st, z = signal.stft(samples, fs=rate, nperseg=48, boundary=None, padded=False)
    band = signal.sosfiltfilt(signal.butter(3, (5., 35.), fs=rate, btype="bandpass", output="sos"), samples)
    envelope = np.abs(signal.hilbert(band))
    envelope_amplitude = 2 * np.abs(np.fft.rfft((envelope - envelope.mean()) * taper)) / taper.sum()
    envelope_amplitude[0] /= 2
    if not len(samples) % 2:
        envelope_amplitude[-1] /= 2
    front, rear = raw[:, 2], raw[:, 3]
    fc = f[:0]
    coherence = f[:0]
    correlation = delay = peak_correlation = None
    if min(np.std(front), np.std(rear)) > 1e-10:
        fc, coherence = signal.coherence(front, rear, fs=rate, nperseg=48)
        valid = np.isfinite(coherence)
        fc, coherence = fc[valid], coherence[valid]
        correlation = float(np.corrcoef(front, rear)[0, 1])
        candidates = []
        lag_limit = min(round(rate * 1.5), len(t) // 3)
        for lag in range(-lag_limit, lag_limit + 1):
            a, b = ((front[:-lag], rear[lag:]) if lag > 0 else
                    (front[-lag:], rear[:lag]) if lag < 0 else (front, rear))
            if min(np.std(a), np.std(b)) > 1e-10:
                candidates.append((lag / rate, float(np.corrcoef(a, b)[0, 1])))
        if candidates:
            delay, peak_correlation = max(candidates, key=lambda value: abs(value[1]))
    speed = observed["case"]["speed_m_s"]
    radius = observed["case"]["contact"]["radius_m"]
    return dict(time_s=t, response=values, frequency_hz=f, fft=amplitude, envelope=envelope_amplitude,
                envelope_band_hz=[5., 35.], stft_hz=sf, stft_s=st+t[0], stft=np.abs(z),
                order=f * (2 * np.pi * radius / speed), coherence_hz=fc, coherence=coherence,
                zero_lag_correlation=correlation, rear_lag_s=delay, peak_lag_correlation=peak_correlation,
                rms=float(np.sqrt(np.mean(values**2))), peak=float(np.max(np.abs(values))),
                kurtosis=float(np.mean(samples**4) / np.mean(samples**2)**2) if np.std(samples) > 1e-10 else None)


def assemble_library(base, solve=run_vehicle):
    library = {}
    scenarios = {**HYPOTHESES, "compound": HYPOTHESES["suspension"] + HYPOTHESES["track"]}
    for label, faults in scenarios.items():
        try:
            library[label] = solve(replace(base, faults=faults))
        except ValueError:
            continue
    return library


# Research gates for a second check, restricted to ambiguous track/compound pairs.
MIX_LIMITS = {"max_condition": 100., "min_share": .20, "min_lag_score": .50,
              "max_residual": .20, "min_gain": .08}


def _mixed_check(delta, level, signatures, case, rate, best_residual):
    """Approximate additive channel power, with independent time-domain corroboration."""
    spacing = case.get("vehicle", {}).get("bogie_half_spacing_m")
    speed = case.get("speed_m_s")
    if not spacing or not speed or min(spacing, speed) <= 0:
        return {"passed": False, "reason": "缺少有效构架间距或车速。"}
    delay = 2 * spacing / speed
    lag = round(delay * rate)
    if not 0 < lag <= len(delta) // 2:
        return {"passed": False, "reason": "当前窗口不足以复核前后构架时延。"}
    # Use full-record norms to avoid high scores from very short overlapping peaks.
    front, rear = delta[:, 2:4].T
    norm = float(np.linalg.norm(front) * np.linalg.norm(rear))
    score = float(front[:-lag] @ rear[lag:] / norm) if norm > 1e-12 else 0.
    basis = np.column_stack([signatures[k] for k in ("suspension", "track")])
    power = basis**2
    lengths = np.linalg.norm(power, axis=0)
    if min(lengths) <= 1e-12 or np.linalg.cond(power / lengths) > MIX_LIMITS["max_condition"]:
        return {"passed": False, "reason": "悬挂与轨道模板无法独立辨识。"}
    fit = lsq_linear(power, level**2, bounds=(0., 4.**2))
    if not fit.success:
        return {"passed": False, "reason": "双分量拟合未收敛。"}
    components = basis * np.sqrt(fit.x)
    total = max(float(np.linalg.norm(level)), 1e-12)
    residual = float(np.linalg.norm(level - np.linalg.norm(components, axis=1)) / total)
    shares = np.linalg.norm(components, axis=0) / total
    gain = best_residual - residual
    failed = [name for name, ok in (
        ("前后构架时序一致性不足", score >= MIX_LIMITS["min_lag_score"]),
        ("单一分量占主导", min(shares) >= MIX_LIMITS["min_share"]),
        ("拟合残差过大", residual <= MIX_LIMITS["max_residual"]),
        ("相对原模板改善不足", gain >= MIX_LIMITS["min_gain"])) if not ok]
    return {"passed": not failed, "expected_delay_s": delay, "lag_samples": lag,
            "lag_score": score, "relative_residual": residual, "gain": gain,
            "relative_amplitudes": dict(zip(("suspension", "track"), shares.tolist(), strict=True)),
            "reason": "、".join(failed) if failed else "双分量拟合和前后构架时延均支持复合候选。"}


def diagnose(nominal, observed, library, *, acceleration_noise=0., seed=61):
    _, rate = _synchronized(nominal, observed)
    if not np.isfinite(acceleration_noise) or acceleration_noise < 0:
        raise ValueError("加速度噪声标准差须为非负有限数。")
    baseline, target = map(response_channels, (nominal, observed))
    if not (np.isfinite(baseline).all() and np.isfinite(target).all()):
        raise ValueError("名义和观测通道须为有限值。")
    if acceleration_noise:
        target[:, :6] += np.random.default_rng(seed).normal(0, acceleration_noise, target[:, :6].shape)
    # Baseline normalization balances body, bogie, wheel and suspension travel sensors.
    weight = np.maximum(np.std(baseline, axis=0), [.02,.02,.04,.04,.09,.09,.08,.08])
    signature = lambda delta: np.sqrt(np.mean((delta / weight)**2, axis=0))
    observed_level = signature(target - baseline)
    amplitude = float(np.linalg.norm(observed_level))
    hypotheses = []
    signatures = {}
    for name, response in library.items():
        _synchronized(nominal, response)
        shape = signature(response_channels(response) - baseline)
        if not np.isfinite(shape).all():
            continue
        signatures[name] = shape
        energy = shape @ shape
        if energy <= 1e-12:
            continue
        scale = float(np.clip((observed_level @ shape) / energy, 0., 4.))
        residual = np.abs(observed_level - scale * shape)
        relative = residual / max(amplitude, 1e-12)
        hypotheses.append({"class": name, "relative_residual": float(np.linalg.norm(relative)), "scale": scale,
                           "supports": [CHANNELS[i] for i in np.argsort(relative) if shape[i] > .05 and relative[i] < .1][:2],
                           "contradicts": [CHANNELS[i] for i in np.argsort(relative)[-2:][::-1]],
                           "residual_by_channel": dict(zip(CHANNELS, relative.tolist(), strict=True)),
                           "template_evidence": response["evidence_id"]})
    hypotheses.sort(key=lambda row: row["relative_residual"])
    source = {"method": "response-rms-templates.v2", "mixed_limits": MIX_LIMITS, "nominal": nominal["evidence_id"],
              "scenario": observed["evidence_id"], "templates": {key: value["evidence_id"] for key, value in library.items()},
              "limits": LIMITS, "noise_sigma_m_s2": acceleration_noise, "seed": seed}
    floor = max(LIMITS["signal_floor"], 1.1 * float(np.linalg.norm(acceleration_noise / weight[:6])))
    missing = sorted(set(CLASS_NAMES[1:-1]) - {h["class"] for h in hypotheses})
    top = hypotheses[0]["relative_residual"] if hypotheses else None
    margin = hypotheses[1]["relative_residual"] - top if len(hypotheses) >= 2 else None
    review = {"missing_templates": missing, "best_residual": top, "margin": margin}
    best = "uncertain"
    if amplitude <= floor:
        best, reason = "nominal", "未见超过当前实验检出下限的响应变化。"
    elif missing or len(hypotheses) != len(CLASS_NAMES) - 2:
        reason = "候选模板不完整或存在未知类型，请核对模板求解记录。"
    elif top > LIMITS["absolute_residual"]:
        reason = f"最小相对残差 {top:.4f} 超出上限 {LIMITS['absolute_residual']:g}，请核查模板覆盖范围。"
    elif margin < LIMITS["candidate_margin"]:
        reason = f"前两名残差差值 {margin:.4f} 小于 {LIMITS['candidate_margin']:g}，无法可靠区分。"
    else:
        best, reason = hypotheses[0]["class"], "实验模板中该类最接近，仍需独立工况或外部证据复核。"

    review["initial_decision"] = best
    if (best == "uncertain" and not missing and len(hypotheses) == 4
            and top <= LIMITS["absolute_residual"] and margin < LIMITS["candidate_margin"]
            and {h["class"] for h in hypotheses[:2]} == {"track", "compound"}):
        check = _mixed_check(target - baseline, observed_level, signatures, nominal["case"], rate, top)
        review["mixed_check"] = check
        reason = "初筛分差不足。" + check["reason"] if check["passed"] else reason + check["reason"]
        if check["passed"]:
            best = "compound"
    if acceleration_noise and best in ("suspension", "compound"):
        # Only the simulated accelerometers have a known injected noise variance.
        vertical_rms = observed_level[1] * weight[1]
        corrected = float(np.sqrt(max(vertical_rms**2 - acceleration_noise**2, 0.)))
        review["vertical_rms_corrected_m_s2"] = corrected
        if corrected <= acceleration_noise:
            best = "uncertain"
            reason = "扣除已知模拟噪声功率后，车体垂向残差未超过噪声标准差，悬挂证据不足。"
    return {"evidence_id": _id(source), "inputs": source, "decision": best, "reason": reason,
            "signal_level": amplitude, "observability_floor": floor, "candidates": hypotheses,
            "review": review, "severity": "unvalidated"}


def regularized_fit(matrix, observed, strength=.03):
    """Nonnegative bounded coefficients on a small, declared profile basis."""
    scaled = np.linalg.norm(matrix, axis=0)
    if np.min(scaled) < 1e-8 or np.linalg.cond(matrix / scaled) > 100:
        raise ValueError("轨道基底在当前测点下不可辨识。")
    penalty = strength * np.median(scaled)
    rows = np.vstack((matrix, penalty * np.eye(matrix.shape[1])))
    result = lsq_linear(rows, np.r_[observed, np.zeros(matrix.shape[1])], bounds=(0., 3.))
    if not result.success:
        raise ValueError("有界反演未收敛。")
    return result.x


def inversion_study(speed=20., solve=run_vehicle):
    base = WheelRailCase(speed_m_s=speed, duration_s=3.)
    bases = (Fault("vertical_bump", "both", .0006, 9., 4.), Fault("vertical_bump", "left", .0006, 23., 5.))
    truth = (replace(bases[0], magnitude=.00048), replace(bases[1], magnitude=.00078))
    nominal = solve(base)
    truth_solution = solve(replace(base, faults=truth), accuracy="independent")
    response = lambda solution: response_channels(solution)[:, [2, 3, 4, 5]].ravel()
    zero = response(nominal)
    basis_solutions = [solve(replace(base, faults=(fault,))) for fault in bases]
    design = np.column_stack([response(item) - zero for item in basis_solutions])
    target = response(truth_solution) - zero
    controls = []
    x = np.linspace(0., 35., 351)
    # Output both rails. The basis stations are declared a priori.
    def profile(coefficients, reference=bases):
        return np.asarray([[sum(c * track_offsets(fault, s) for c, fault in zip(coefficients, reference, strict=True)
                                if fault.target in (side, "both")) for s in x] for side in ("left", "right")])

    expected = profile([1., 1.], truth)
    rng = np.random.default_rng(884)
    perturbation = rng.normal(size=len(target))
    for noise in (0., .025, .08):
        score = regularized_fit(design, target + noise * perturbation)
        estimate = profile(score)
        controls.append({"noise_m_s2": noise, "amplitudes_mm": (score * .6).tolist(),
                         "profile_rmse_mm": float(1000 * np.sqrt(np.mean((estimate - expected)**2))),
                         "response_rmse_m_s2": float(np.sqrt(np.mean((design @ score - target)**2))),
                         "estimated_mm": (estimate * 1000).tolist()})
    heavy = replace(base, vehicle=replace(base.vehicle, body_mass_kg=base.vehicle.body_mass_kg * 1.10))
    heavier = solve(replace(heavy, faults=truth), accuracy="independent")
    heavier_zero = solve(heavy, accuracy="independent")
    uncertain = regularized_fit(design, response(heavier) - response(heavier_zero))
    source = {"method": "two-spatial-bases-tikhonov.v1", "seed": 884, "nominal": nominal["evidence_id"],
              "truth": truth_solution["evidence_id"], "basis_ids": [entry["evidence_id"] for entry in basis_solutions],
              "increased_mass_truth": heavier["evidence_id"], "increased_mass_baseline": heavier_zero["evidence_id"]}
    return {"evidence_id": _id(source), "inputs": source, "controls": controls, "track_s_m": x.tolist(),
            "truth_mm": (expected * 1000).tolist(), "increased_mass_amplitudes_mm": (uncertain * .6).tolist(),
            "increased_mass_profile_rmse_mm": float(1000 * np.sqrt(np.mean((profile(uncertain) - expected)**2)))}
