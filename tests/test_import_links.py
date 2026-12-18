import sqlite3

import pytest

from rail_vehicle.db import init_db, get_connection
from rail_vehicle.demo_data import demo_csv_content
from rail_vehicle.run_data import validate_run_csv, import_run_data
from rail_vehicle.vehicle_data import list_vehicles


def test_import_missing_and_alias(tmp_path):
    path = tmp_path / "lab.db"
    init_db(path)
    source = demo_csv_content(0)
    check = validate_run_csv(source, [])
    assert check.unknown_codes == {"DEMO-001": 120} and len(check.errors) == 1
    check = validate_run_csv(source, [], resolutions={"DEMO-001": "DEMO-001"})
    assert check.is_valid and not list_vehicles(path)
    import_run_data("demo.csv", check, path)
    fleet = list_vehicles(path)
    assert fleet[0]["vehicle_type"] == "待完善"
    assert all(fleet[0][k] is None for k in ("mass_kg","axle_count","vehicle_length_m","bogie_count","max_speed_kmh"))
    mixed = source.replace("DEMO-001","TEST001",60)
    result = validate_run_csv(mixed, fleet, resolutions={"TEST001":"DEMO-001"})
    assert result.is_valid and result.distinct_vehicle_count == 1
    assert result.sampling_by_vehicle["DEMO-001"]["sample_count"] == 120
    batch = import_run_data("second.csv", result, path)
    with get_connection(path) as db:
        assert tuple(db.execute("select csv_code,target_code from batch_vehicle_links where batch_id=?", (batch,)).fetchone()) == ("TEST001","DEMO-001")
        assert db.execute("select count(*) from run_samples where vehicle_id=?", (fleet[0]["id"],)).fetchone()[0] == 240
    assert len(list_vehicles(path)) == 1


def test_unknown_after_error_cap_and_atomicity(tmp_path):
    path = tmp_path / "lab.db"
    init_db(path)
    source = demo_csv_content(0).replace("DEMO-001","TEST001",75)
    invalid = source.replace("2026-", "bad-")
    assert validate_run_csv(invalid, []).unknown_codes == {"TEST001":75, "DEMO-001":45}
    mapping = {"TEST001":"TEST001","DEMO-001":"DEMO-001"}
    assert not validate_run_csv(invalid, [], resolutions=mapping).is_valid
    assert not validate_run_csv(source, [], resolutions={"TEST001":"missing"}).is_valid
    check = validate_run_csv(source, [], resolutions=mapping)
    assert check.is_valid
    with get_connection(path) as db:
        db.execute("CREATE TRIGGER stop_insert BEFORE INSERT ON run_samples WHEN NEW.csv_line=50 BEGIN SELECT RAISE(ABORT,'stop'); END")
    with pytest.raises(ValueError, match="回滚"):
        import_run_data("rollback.csv", check, path)
    with get_connection(path) as db:
        for table in ("vehicles", "run_samples","import_batches","batch_vehicle_links"):
            assert not db.execute(f"select 1 from {table}").fetchone()
