import hashlib

import numpy as np
import pytest

from rail_vehicle.measurement_lab import analyze_measurement, load_measurement, measurement_evidence, measurement_pdf


def fixture(*, missing=False, discontinuity=False):
    """Synthetic scalar sine wave with independently known amplitude and RMS."""
    stamps = np.arange(1024) / 128
    values = 2 * np.sin(2 * np.pi * 8 * stamps)
    csv = "time_s,y\n" + "".join(
        f"{t if i != 70 or not discontinuity else stamps[69]},{'' if i == 200 and missing else a}\n"
        for i, (t, a) in enumerate(zip(stamps, values, strict=True))
    )
    raw = csv.encode()
    metadata = dict(title="合成解析测试", source="https://example.invalid/synthetic", license="测试夹具",
                    condition="8 Hz 正弦", time_column="time_s", time_base="合成相对时间",
                    source_kind="synthetic", nominal_hz=128, sha256=hashlib.sha256(raw).hexdigest(),
                    channels={"y": {"unit": "m/s^2", "position": "合成参考点", "axis": "lateral"}})
    return raw, metadata, values


def test_spectral_and_report_against_closed_form():
    blob, manifest, values = fixture()
    data = load_measurement(blob, manifest)
    result = analyze_measurement(data, "y", 0, 1024)
    assert result["rms"] == pytest.approx(np.sqrt(2))
    assert abs(result["peak"]) == pytest.approx(2)
    assert result["kurtosis"] == pytest.approx(1.5)
    assert result["dominant_hz"] == pytest.approx(8)
    assert result["fft"][np.argmax(result["fft"])] == pytest.approx(2)
    assert np.sum(result["psd"]) * 0.125 == pytest.approx(2)
    assert result["sf"][np.argmax(result["magnitude"][:, 0])] == pytest.approx(8)
    assert result["settings"]["rows"] == [2, 1025]
    summary = measurement_evidence(result)
    assert summary["source_kind"] == "合成数据"
    assert summary["evidence_id"] == result["evidence_id"]
    assert summary["rows"] == [2, 1025]
    assert summary["welch_peak_hz"] == pytest.approx(8)
    assert {"time", "original", "values"}.isdisjoint(summary)
    filtered = analyze_measurement(data, "y", 0, 1024, band=(4, 16))
    assert filtered["evidence_id"] != result["evidence_id"]
    np.testing.assert_allclose(data["channels"]["y"], values)
    assert measurement_pdf(result).startswith(b"%PDF")


@pytest.mark.parametrize("options", [{"missing": True}, {"discontinuity": True}])
def test_missing_and_duplicate_gate_frequency_without_filling(options):
    blob, manifest, _ = fixture(**options)
    result = analyze_measurement(load_measurement(blob, manifest), "y", 0, 1024)
    assert not result["eligible"]
    assert result["missing"] or result["duplicates"]
    assert "psd" not in result
    assert measurement_pdf(result).startswith(b"%PDF")
    with pytest.raises(ValueError, match="滤波要求"):
        analyze_measurement(load_measurement(blob, manifest), "y", 0, 1024, band=(4, 16))


def test_digest_and_declared_rate_are_enforced():
    blob, manifest, _ = fixture()
    with pytest.raises(ValueError, match="SHA-256"):
        load_measurement(blob + b"\n", manifest)
    mismatched = load_measurement(blob, {**manifest, "nominal_hz": 100})
    assert not analyze_measurement(mismatched, "y", 0, 1024)["eligible"]
    with pytest.raises(ValueError, match="来源类型"):
        load_measurement(blob, {**manifest, "source_kind": ["measurement"]})
