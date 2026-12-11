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
