from contextlib import nullcontext
from dataclasses import asdict
import json
from types import SimpleNamespace
import zlib

import pytest

from rail_vehicle.contact_calibration import patch_shape_check
from rail_vehicle.db import get_connection, init_db
from rail_vehicle.engineering_project import create_project
from rail_vehicle.knowledge_library import import_document, passages, resolve_citation
from rail_vehicle.workbench_planning import local_proposal
from rail_vehicle.workbench_queue import validate


def test_pressure_integral_uses_normal_force_and_skips_multiple_patches():
    row = dict(case=1,side="left",shift_mm=0.,vertical_force_n=1500.,patch_normal_n=1000.,
               peak_pressure_mpa=300.,grid_area_mm2=5.,patches=1)
    result = patch_shape_check([row,{**row,"patches":2}])
    assert result["skipped_multiple_patches"] == 1
    check, = result["rows"]
    assert check["force_error_fraction"] == 0
    assert check["mean_to_peak"] == pytest.approx(2/3)
    with pytest.raises(ValueError):
        patch_shape_check([{**row,"grid_area_mm2":float("nan")}])


def test_adaptive_round_reacts_to_metrics_and_keeps_track_and_constraints():
    previous = local_proposal("曲线工况优化")
    compare = next(s for s in previous if s["tool"]=="pareto31")
    left,right = compare["depends"]
    solves = [s for s in previous if s["tool"]=="solve31"]
    assert all(s["args"]["track"]=="curve" for s in solves)
    def output(key):
        rows = {s["id"]:{"metrics":{"wheel_unloading":.12,"secondary_travel_peak_mm":10.,
                                    "body_y_rms_m_s2":.2 if key==s["id"] else .4}} for s in solves}
        return {**{s["id"]:{"status":"done"} for s in solves},
                compare["id"]:{"status":"done","output":{"rows":rows,"pareto":[key]}}}
    choices = []
    for key in (left,right):
        observed = output(key)
        trial,front,report = validate(local_proposal("细化试验",previous,observed),previous)
        assert trial["args"]["track"] == "curve" and .75<trial["args"]["secondary_k"]<1
        assert trial["args"]["accuracy"]=="standard" and front["args"]==compare["args"]
        choices.append(trial["args"])
        independent,check,_ = local_proposal("复核候选",previous,observed)
        assert independent["depends"] == [key] and check["tool"]=="verify_solve"
        observed[compare["id"]]["output"]["pareto"] = []
        assert all(s["tool"]!="solve31" for s in local_proposal("复核候选",previous,observed))
    assert choices[0]!=choices[1]


def test_knowledge_citation_verifies_revision_scope_and_original_content(tmp_path):
    db=tmp_path/"library.sqlite"
    init_db(db)
    project=create_project("合成参考资料",db)
    other=create_project("独立工程",db)
    raw="# 轮轨\n接触区域\n## 测试弹簧\nF=kx\n|刚度|单位|\n|2|N/m|".encode()
    doc,version=import_document(project,"fiction.md","虚构测试授权",raw,db)
    selected=passages(project,"刚度 公式 表格",db)[0]
    assert "行 3–6" in selected.source and "测试弹簧" in selected.source
    assert "表格" in selected.source and "公式" in selected.source
    assert resolve_citation(project,selected.id,db)[0]==selected
    with pytest.raises(ValueError):
        resolve_citation(other,selected.id,db)
    import_document(project,"fiction.md","虚构测试授权",b"Updated",db)
    assert resolve_citation(project,selected.id,db)[0]==selected
    corrupted=[{},dict(asdict(selected),text="引用已损坏")]
    with get_connection(db) as con:
        con.execute("UPDATE engineering_library SET passages=? WHERE document_id=? AND revision=?",
                    (json.dumps(corrupted),doc,version))
    with pytest.raises(ValueError,match="原文不一致"):
        resolve_citation(project,selected.id,db)


def test_research_fleet_reuses_per_vehicle_statistics_and_rejects_same_vehicle():
    from scripts.check_evolution_xi_research import datasets
    from rail_vehicle.workbench_tools import invoke

    work = datasets()
    step, _ = local_proposal("多车辆运行质量比较")
    def compare():
        return invoke(step["tool"], step["args"], work, {}, lambda: None)["output"]
    rows = compare()["rows"]
    for source, row in zip((work.data, work.other), rows):
        measured = [item["lateral_accel"] for item in source.rows]
        assert row["横向 RMS (m/s²)"] == pytest.approx((sum(v*v for v in measured)/len(measured))**.5)
        assert row["车辆"] == source.vehicle["vehicle_code"]
        assert "dataset." + source.identity in compare()["references"]
    work.other = work.data
    with pytest.raises(ValueError, match="重复"):
        compare()


def test_pair_requires_identical_sample_times_and_fixed_route():
    from rail_vehicle.nonlinear_vehicle import WheelRailCase, run_vehicle
    from rail_vehicle.wheelrail_playback import playback
    from rail_vehicle.workbench_tools import invoke

    response = run_vehicle(WheelRailCase(duration_s=1.))
    deps = {k:{"response":response} for k in ("base","candidate")}
    result = invoke("paired_view", {"focus":"front_primary"}, type("Work",(),{})(), deps, lambda:None)["output"]
    assert result["paired_view"]=={"steps":["base","candidate"],"focus":"front_primary"}
    assert result["metrics"]["frames"]==len(response["time_s"])
    shifted = list(response["time_s"])
    shifted[1] += 1e-6
    with pytest.raises(ValueError,match="时刻"):
        playback(response, {**response,"time_s":shifted})


def test_partial_or_oversize_archives_do_not_load(tmp_path, monkeypatch):
    from rail_vehicle import workbench_queue as queue
    from rail_vehicle.copilot.tools import Work

    db = tmp_path / "history.db"
    init_db(db)
    identifier = queue.create("虚构归档", Work(None), db_path=db)
    monkeypatch.setattr(queue, "MAX_STEP_BYTES", 128)
    for stored in (zlib.compress(b"x"*129), zlib.compress(b"{}")[:-1], zlib.compress(b"{}") + b"tail"):
        with get_connection(db) as con:
            con.execute("INSERT OR REPLACE INTO workbench_results VALUES (?,?,?,?)",
                        (identifier, "test", stored, "test"))
        with pytest.raises(ValueError, match="归档"):
            queue.results(identifier,db)


def _slow_worker(db):
    from time import sleep
    from rail_vehicle import workbench_queue as queue

    def wait_for_termination(*args):
        sleep(60)
    queue.invoke = wait_for_termination
    queue.run_queue(db)


def test_worker_exit_keeps_already_consumed_budget_on_disk(tmp_path):
    from multiprocessing import get_context
    from time import monotonic, sleep, time
    from rail_vehicle import workbench_queue as queue
    from rail_vehicle.copilot.tools import Work

    db = tmp_path / "terminated.db"
    init_db(db)
    identifier = queue.create("虚构资料检索", Work(None), db_path=db)
    queue.record_round(identifier,local_proposal("查询资料"),"local",db)
    worker = get_context("spawn").Process(target=_slow_worker,args=(db,))
    worker.start()
    try:
        deadline = monotonic()+35
        while monotonic()<deadline and worker.is_alive():
            consumed = queue.job(identifier,db)["spent"]
            if consumed >= 2.5:
                break
            sleep(.15)
        else:
            pytest.fail("worker did not checkpoint consumed time")
    finally:
        if worker.is_alive():
            worker.terminate()
        worker.join(8)
    assert not worker.is_alive()
    # Advance this isolated fixture past the existing lease expiration period.
    with get_connection(db) as con:
        con.execute("UPDATE workbench_jobs SET heartbeat=? WHERE id=?", (time()-queue.LEASE-1,identifier))
    queue.recover(db)
    assert queue.job(identifier,db)["spent"] >= consumed + queue.LEASE - .1
    queue.run_queue(db)
    assert queue.job(identifier,db)["status"] == "review"
    assert all(v["status"]=="done" for v in queue.results(identifier,db).values())


def test_mock_cloud_replans_after_verification_and_rejects_duplicate_keys():
    from rail_vehicle.workbench_planning import cloud_proposal
    row = {"id":"check","tool":"verify_solve","args":{},"depends":[]}
    record = {"steps":[row],"context":{"data":None,"other":None},"limits":{"cost":20,"steps":18}}
    proof = {"check":{"status":"done","output":{"source":"simulation_comparison",
                    "metrics":{"passed":False,"private_test_value":12345}}}}
    def client(payload):
        def create(**kwargs):
            outbound = json.loads(kwargs["messages"][1]["content"])
            assert outbound["steps"][0]["within_numerical_tolerances"] is False
            assert "private_test_value" not in str(outbound)
            choice = SimpleNamespace(finish_reason="stop",delta=SimpleNamespace(content=payload))
            return nullcontext([SimpleNamespace(choices=[choice])])
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    plan = json.dumps({"steps":[{"id":"report","tool":"evidence_report","args":{},"depends":["check"]}]})
    assert cloud_proposal(client(plan),"deepseek","fixture","核查误差",record,proof)[0]["tool"]=="evidence_report"
    with pytest.raises(ValueError,match="未通过"):
        cloud_proposal(client(plan.replace('"steps":','"steps":[], "steps":')),"deepseek","fixture","核查误差",record,proof)


def test_static_diagnostic_separates_force_moment_and_counted_vehicle_mass():
    from rail_vehicle.nonlinear_vehicle import VehicleSystem, WheelRailCase, case_config, equilibrium_diagnostics
    from rail_vehicle.wheel_rail import G

    case = WheelRailCase()
    q, _, _ = VehicleSystem(case).equilibrium()
    inp = {**case_config(case), "static_q": q.tolist()}
    result = equilibrium_diagnostics(inp)
    v = case.vehicle
    assert result["weight_n"] == pytest.approx((v.body_mass_kg+2*v.bogie_mass_kg+4*v.wheelset_mass_kg)*G)
    assert abs(result["load_closure_n"]) < .02
    assert result["max_force_residual_n"] < .02 and result["max_moment_residual_nm"] < .02
    q[2] += .01
    assert equilibrium_diagnostics({**inp,"static_q":q})["max_moment_residual_nm"] > 50


def test_full_vehicle_passive_release_obeys_energy_balance_during_recontact():
    from scripts.check_vertical_energy import audit

    sustained, lifted = audit()["results"]
    for record in (sustained, lifted):
        assert record["max_body_position_difference_m"] < 1e-8
        for row in record["runs"]:
            assert row["released_j"] > 30
            assert row["closure_j"] < 1e-6 * row["released_j"]
            assert row["front_in_contact_at_end"]
    for row in lifted["runs"]:
        assert 0 < row["front_separated_samples"] < row["samples"]
        assert row["closure_j"] < row["quadrature_coarse_closure_j"]
    assert all(row["front_separated_samples"] == 0 for row in sustained["runs"])
