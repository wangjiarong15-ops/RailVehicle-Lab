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
LIMITS = {"absolute_residual": .45, "candidate_margin": .08, "signal_floor": .035,
          "channel_residual": .1, "channel_response": .05}


def _id(content):
    encoded = json.dumps(content, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return "coupled-fault." + sha256(encoded).hexdigest()


def response_channels(solution):
    acceleration = np.asarray(solution["ddq"], dtype=float)
    travel = np.asarray(solution["mount_z_m"], dtype=float)
    count = len(solution["time_s"])
    if (acceleration.shape != (count, len(DOFS)) or travel.shape != (count, 12)
            or not np.isfinite(acceleration).all() or not np.isfinite(travel).all()
            or tuple(solution.get("dofs", DOFS)) != DOFS):
        raise ValueError("响应与时钟、自由度或安装点不匹配，或响应含非有限值。")
    return np.column_stack((acceleration[:, [DOFS.index(channel) for channel in CHANNELS[:6]]],
                            (travel[:, [0, 2]] - travel[0, [0, 2]]) * 1000))


def _synchronized(nominal, observed):
    t = np.asarray(nominal["time_s"], dtype=float)
    if t.ndim != 1 or not np.array_equal(t, observed["time_s"]) or len(t) < 64 or not np.isfinite(t).all():
        raise ValueError("特征对照至少需要 64 个同步样点。")

    def context(result):
        return (result.get("model"), result.get("control"),
                {k: v for k, v in result["case"].items() if k != "faults"})

    if context(nominal) != context(observed):
        raise ValueError("仅允许改变故障注入项，速度、车辆、线路和控制器须匹配。")
    dt = np.diff(t)
    if np.min(dt) <= 0 or not np.allclose(dt, dt[0], rtol=.001):
        raise ValueError("频域与时延分析要求等间隔采样。")
    return t, 1 / dt[0]


def features(nominal, observed, channel):
    """Analyze scenario minus the matched nominal response, in the channel's SI scale."""
    t, rate = _synchronized(nominal, observed)
    if rate <= 70:
        raise ValueError("5–35 Hz 包络带通分析要求采样频率高于 70 Hz。")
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
    lag_candidates = []
    if min(np.std(front), np.std(rear)) > 1e-10:
        # A single Welch segment gives unit coherence wherever both spectra are nonzero.
        if len(t) >= 48 + 24:
            with np.errstate(invalid="ignore", divide="ignore"):
                fc, coherence = signal.coherence(front, rear, fs=rate, nperseg=48, noverlap=24)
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
            peak = max(abs(value) for _, value in candidates)
            tied = [(lag, c) for lag, c in candidates if abs(abs(c)-peak) <= 1e-12 + 1e-9*peak]
            lag_candidates = [lag for lag, _ in tied]
            if len(tied) == 1:
                delay, peak_correlation = tied[0]
            else:
                # Magnitude is identifiable even if delay and polarity are not.
                peak_correlation = peak
    speed = observed["case"]["speed_m_s"]
    radius = observed["case"]["contact"]["radius_m"]
    return dict(time_s=t, response=values, frequency_hz=f, fft=amplitude, envelope=envelope_amplitude,
                envelope_band_hz=[5., 35.], stft_hz=sf, stft_s=st+t[0], stft=np.abs(z),
                order=f * (2 * np.pi * radius / speed), coherence_hz=fc, coherence=coherence,
                zero_lag_correlation=correlation, rear_lag_s=delay, peak_lag_correlation=peak_correlation,
                lag_candidates_s=lag_candidates,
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


def diagnose(nominal, observed, library, *, acceleration_noise=0., seed=61):
    _synchronized(nominal, observed)
    if (type(acceleration_noise) not in (int, float) or not np.isfinite(acceleration_noise)
            or acceleration_noise < 0 or type(seed) is not int or seed < 0):
        raise ValueError("噪声须为非负有限标准差，种子须为非负整数。")
    if not set(library).issubset(CLASS_NAMES[1:-1]):
        raise ValueError("诊断模板类别未登记。")
    baseline, target = map(response_channels, (nominal, observed))
    if acceleration_noise:
        target[:, :6] += np.random.default_rng(seed).normal(0, acceleration_noise, target[:, :6].shape)
    # Baseline normalization balances body, bogie, wheel and suspension travel sensors.
    weight = np.maximum(np.std(baseline, axis=0), [.02,.02,.04,.04,.09,.09,.08,.08])
    signature = lambda delta: np.sqrt(np.mean((delta / weight)**2, axis=0))
    raw_level = signature(target - baseline)
    amplitude = float(np.linalg.norm(raw_level))
    floor = max(LIMITS["signal_floor"], 1.1 * float(np.linalg.norm(acceleration_noise / weight[:6])))
    # The simulator injects independent, zero-mean noise into acceleration only.
    # Compare estimated signal power to noise-free templates. Retain the original
    # raw-power detection gate and never infer a field noise variance from labels.
    observed_level = raw_level.copy()
    if acceleration_noise:
        observed_level[:6] = np.sqrt(np.maximum(0., raw_level[:6]**2 - (acceleration_noise / weight[:6])**2))
    signal_norm = float(np.linalg.norm(observed_level))
    hypotheses = []
    for name, response in library.items():
        _synchronized(nominal, response)
        shape = signature(response_channels(response) - baseline)
        energy = shape @ shape
        if energy <= 1e-12:
            continue
        scale = float(np.clip((observed_level @ shape) / energy, 0., 4.))
        residual = np.abs(observed_level - scale * shape)
        relative = residual / max(signal_norm, 1e-12)
        hypotheses.append({"class": name, "relative_residual": float(np.linalg.norm(relative)), "scale": scale,
                           "supports": [CHANNELS[i] for i in np.argsort(relative)
                                        if amplitude > floor and scale*shape[i] > LIMITS["channel_response"]
                                        and relative[i] < LIMITS["channel_residual"]][:2],
                           "contradicts": [CHANNELS[i] for i in np.argsort(relative)[::-1]
                                           if amplitude > floor and relative[i] >= LIMITS["channel_residual"]][:2],
                           "residual_by_channel": dict(zip(CHANNELS, relative.tolist(), strict=True)),
                           "template_evidence": response["evidence_id"]})
    hypotheses.sort(key=lambda row: row["relative_residual"])
    source = {"method": "response-rms-templates.v2", "nominal": nominal["evidence_id"],
              "scenario": observed["evidence_id"], "templates": {key: value["evidence_id"] for key, value in library.items()},
              "limits": LIMITS.copy(), "noise_sigma_m_s2": acceleration_noise, "seed": seed}
    best = "uncertain"
    reason = "候选误差过高、分差不足或模板库不完整。建议复核速度、轨道输入和独立测点。"
    if amplitude <= floor:
        best, reason = "nominal", "未见超过当前实验检出下限的响应变化。"
    elif (len(hypotheses) == len(CLASS_NAMES) - 2 and hypotheses[0]["relative_residual"] <= LIMITS["absolute_residual"]
            and hypotheses[1]["relative_residual"] - hypotheses[0]["relative_residual"] >= LIMITS["candidate_margin"]):
        best, reason = hypotheses[0]["class"], "实验模板中该类最接近，仍需独立工况或外部证据复核。"
    return {"evidence_id": _id(source), "inputs": source, "decision": best, "reason": reason,
            "signal_level": amplitude, "noise_corrected_level": signal_norm,
            "observability_floor": floor, "candidates": hypotheses,
            "severity": "unvalidated"}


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
