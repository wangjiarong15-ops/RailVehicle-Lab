from dataclasses import replace
import json

import numpy as np
import pytest

from rail_vehicle.fault_diagnostics import diagnose, features, regularized_fit
from rail_vehicle.fault_injection import Fault, mount_bank_with_faults, temporal_gate, wheel_height
from rail_vehicle.nonlinear_vehicle import DOFS, VehicleSystem, WheelRailCase, case_config, read_case
from rail_vehicle.wheel_track import SpatialTrack, Track


def test_fault_case_round_trip_and_nominal_compatibility():
    base = WheelRailCase()
    faults = (Fault("flat", "1L", .0002, .2, 1.), Fault("damping_loss", "secondary_right", .8, .2, 1.))
    changed = replace(base, faults=faults)
    assert "faults" not in case_config(base)["case"]
    assert read_case(json.dumps(case_config(changed))) == changed
    with pytest.raises(ValueError, match="100 Hz"):
        replace(base, speed_m_s=30., faults=(Fault("polygon", "2R", .0001, .1, 1., 12),))


def test_injection_affects_selected_contacts_and_mounts():
    flat = Fault("flat", "1L", .0002, .1, 1.)
    base = WheelRailCase(route=Track(left_m=0., right_m=0., align_m=0.))
    normal = VehicleSystem(base)
    injected = VehicleSystem(replace(base, faults=(flat,)))
    q, _, _ = normal.equilibrium()
    t = 2 * np.pi * base.contact.radius_m / base.speed_m_s * 3
    assert wheel_height(flat, t, base.speed_m_s / base.contact.radius_m) == pytest.approx(-.0002)
    def loads(model, tm):
        return model.evaluate(tm, q, np.zeros(len(q)), metrics=True)[1]["wheel"]["normal"]
    np.testing.assert_array_equal(loads(normal, 0.), loads(injected, 0.))
    before, after = loads(normal, t), loads(injected, t)
    assert after[0, 0] < before[0, 0]
    np.testing.assert_array_equal(after[1:], before[1:])
    assert after[0, 1] == before[0, 1]
    damper = Fault("damping_loss", "secondary_right", 1., .1, 1.)
    assert temporal_gate(.1, damper) == 0.
    bank = mount_bank_with_faults(normal.mounts, (damper,), .5)
    assert bank[1, 1] == bank[6, 3] == 0.
    np.testing.assert_array_equal(bank[0], normal.mounts[0])
    np.testing.assert_array_equal(bank[:, 4:], normal.mounts[:, 4:])


def test_track_defect_is_spatial_and_keeps_rail_identity():
    track = Track(left_m=0., right_m=0., align_m=0.)
    spatial = SpatialTrack(track, (Fault("vertical_bump", "left", .002, 8., 4.),))
    _, _, _, _, z = spatial.map(np.array([7., 8., 10., 12., 13.]), .75)
    np.testing.assert_allclose(z[:, 0], [0., 0., .002, 0., 0.], atol=1e-15)
    np.testing.assert_array_equal(z[:, 1], 0.)


def synthetic(x, name):
    t = np.arange(len(x)) / 100.
    result = {"ddq": np.zeros((len(x), len(DOFS))), "time_s": t, "mount_z_m": np.zeros((len(x), 12)),
              "evidence_id": name, "case": {"speed_m_s": 2*np.pi*.42*4, "contact": {"radius_m": .42}}}
    result["ddq"][:, DOFS.index("front_bogie_z")] = x
    result["ddq"][:, DOFS.index("rear_bogie_z")] = np.r_[np.zeros(10), x[:-10]]
    return result


def test_frequency_order_and_explicit_abstention():
    t = np.arange(300) / 100.
    tone = np.sin(2 * np.pi * 12 * t)
    nominal, response = synthetic(np.zeros(len(t)), "zero"), synthetic(tone, "tone")
    output = features(nominal, response, "front_bogie_z")
    index = np.argmax(output["fft"])
    assert output["frequency_hz"][index] == pytest.approx(12.)
    assert output["order"][index] == pytest.approx(3.)
    assert output["rms"] == pytest.approx(1/np.sqrt(2))
    assert output["peak_lag_correlation"] == pytest.approx(1.)
    library = {name: synthetic(tone, name) for name in ("suspension", "track", "wheel", "compound")}
    assert diagnose(nominal, response, library)["decision"] == "uncertain"
    assert diagnose(nominal, nominal, library)["decision"] == "nominal"


def test_inversion_exact_solution_and_rank_gate():
    design = np.array([[1., 0.], [0., 1.], [1., 1.]])
    truth = np.array([.8, 1.3])
    np.testing.assert_allclose(regularized_fit(design, design @ truth, strength=0), truth)
    with pytest.raises(ValueError, match="不可辨识"):
        regularized_fit(np.ones((5, 2)), np.ones(5))


@pytest.mark.parametrize("count", [64, 200])
def test_periodic_correlation_does_not_imply_a_unique_delay(count):
    nominal = synthetic(np.zeros(count), "baseline")
    pair = synthetic(np.sin(2*np.pi*10*np.arange(count)/100), "periodic")
    pair["ddq"][:, 11] = pair["ddq"][:, 6]
    result = features(nominal, pair, "body_z")
    assert result["rear_lag_s"] is None
    assert {-.1, 0., .1}.issubset(result["lag_candidates_s"])
    assert result["peak_lag_correlation"] == pytest.approx(1.)
    if count == 64:
        assert not result["coherence"].size
    else:
        assert result["coherence"].size and np.allclose(result["coherence"], 1.)


def test_delay_sign_and_channel_evidence_require_actual_disagreement():
    baseline = synthetic(np.zeros(200), "baseline")
    observed = synthetic(np.random.default_rng(43).normal(size=200), "delayed")
    assert features(baseline, observed, "body_z")["rear_lag_s"] == pytest.approx(.1)
    library = {"track": observed}
    exact = diagnose(baseline, observed, library)
    assert exact["decision"] == "uncertain"  # incomplete library
    assert set(exact["candidates"][0]["supports"]) == {"front_bogie_z", "rear_bogie_z"}
    assert not exact["candidates"][0]["contradicts"]
    silent = diagnose(baseline, baseline, library)["candidates"][0]
    assert not silent["supports"] and not silent["contradicts"]
    changed = synthetic(np.zeros(200), "different")
    changed["ddq"][:, 0] = .4
    conflict = diagnose(baseline, changed, library)["candidates"][0]
    assert conflict["contradicts"] == ["body_y"] and not conflict["supports"]


def test_reject_unmatched_conditions_shapes_and_nonfinite_responses():
    baseline = synthetic(np.zeros(100), "baseline")
    other = dict(baseline, case=dict(baseline["case"], speed_m_s=22.))
    with pytest.raises(ValueError, match="须匹配"):
        diagnose(baseline, baseline, {"track": other})
    with pytest.raises(ValueError, match="须匹配"):
        features(baseline, other, "body_z")
    for corrupt in (dict(baseline, ddq=np.zeros((1, 31))), dict(baseline, dofs=DOFS[::-1]),
                    dict(baseline, mount_z_m=np.full((100, 12), np.nan))):
        with pytest.raises(ValueError, match="响应"):
            diagnose(baseline, corrupt, {})
    for sigma in (-.1, np.nan, True):
        with pytest.raises(ValueError, match="噪声"):
            diagnose(baseline, baseline, {}, acceleration_noise=sigma)


def test_power_correction_uses_only_injected_acceleration_variance():
    baseline = synthetic(np.zeros(200), "baseline")
    measured = synthetic(np.zeros(200), "test")
    measured["ddq"][:, 0] = .01
    measured["mount_z_m"][1:, 0] = .0003
    sigma = .002
    report = diagnose(baseline, measured, {}, acceleration_noise=sigma, seed=35)
    noise = np.random.default_rng(35).normal(0, sigma, (200, 6))
    noise[:, 0] += .01
    power = np.mean(noise**2, axis=0)
    weights = np.array([.02, .02, .04, .04, .09, .09])
    projected = np.maximum(power-sigma**2, 0.) / weights**2
    assert report["noise_corrected_level"]**2 == pytest.approx(projected.sum() + 199/200*(.3/.08)**2)
    assert report["signal_level"] > report["noise_corrected_level"]
    assert measured["ddq"][0, 0] == .01
