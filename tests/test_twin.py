from dataclasses import replace
import json
from math import isfinite
from threading import Event
from time import monotonic, sleep

import numpy as np
import pytest

from rail_vehicle.coupled_vehicle import playback, simulate, summary
from rail_vehicle.db import get_connection, init_db
from rail_vehicle.twin_data import (check_case, compare, fuse, historic_samples, parse_observations,
                                    playback_observations, quality, synthetic_observations)
from rail_vehicle.twin_identification import coefficients, identify
from rail_vehicle.twin_monitoring import residual_profile, suspension_hypotheses
from rail_vehicle.twin_optimization import OptimizationPlan, optimize, replay_cases
from rail_vehicle.twin_workflow import (DEMO_RECIPE, Request, Research, demo_plan, demonstration, history,
                                        read_research, rerun_request, research_pdf, save_research)


@pytest.fixture(scope="module")
def demo():
    return demonstration()


def test_asynchronous_alignment_preserves_source_lines_and_validates_input(demo):
    case,(train,content,metadata),_,_=demo
    comparison=compare(train,simulate(case))
    series=train.channels["body_y_accel"]
    assert quality(series)["inferred_hz"] == pytest.approx(65)
    row=comparison["channels"]["body_y_accel"]
    assert row["time_s"] == pytest.approx(series.time)
    assert row["csv_lines"] == list(series.lines)
    assert fuse([-1,series.time[10],4],train,["body_y_accel"])["body_y_accel"] == [
        None,{"value":series.values[10],"csv_line":series.lines[10],"observed_time_s":series.time[10]},None]
    with pytest.raises(ValueError,match="激励摘要"):
        compare(train,simulate(replace(case,speed_m_s=22)))
    bad=dict(metadata["channels"]["body_y_accel"],clock_scale=.7)
    with pytest.raises(ValueError,match="时钟"):
        parse_observations(content,{**metadata,"channels":{**metadata["channels"],"body_y_accel":bad}})
    with pytest.raises(ValueError,match="重复"):
        parse_observations(content+content.splitlines()[1]+b"\n",metadata)
    with pytest.raises(ValueError,match="CSV 第"):
        parse_observations(content.replace(b"m/s^2",b"rad",1),metadata)


def test_twin_playback_axes_and_timebase_are_solver_samples(demo):
    case, (train, *_), *_ = demo
    result = simulate(case)
    movie = playback(result, gain=2)
    c = movie["channels"]
    np.testing.assert_allclose(np.arange(len(result["time_s"]))/movie["sample_hz"], result["time_s"])
    for state, column, channel in [
        ("ddq", 0, "body_z_accel_m_s2"), ("ddq", 10, "accel_m_s2"),
        ("dq", 0, "body_z_velocity_m_s"), ("dq", 10, "body_y_velocity_m_s"),
        ("q", 0, "body_z_m"), ("q", 10, "body_y_m"), ("q", 11, "roll_rad"),
        ("secondary_y_m", 0, "secondary_y_m"),
    ]:
        np.testing.assert_array_equal(c[channel], np.asarray(result[state])[:, column])
    assert "body_z_accel_m_s2" not in playback_observations(train, case.duration_s)


def test_twin_playback_preserves_fast_vertical_samples_clock_gaps_and_source_rows(demo):
    case, (_, content, metadata), *_ = demo
    vertical = dict(metadata["channels"]["body_y_accel"], mapping="body.cg.+z.dynamic",
                    offset_s=.125, clock_scale=1, unit="g")
    stamps = [-.1, 0, .0025, .005, .0075, .01, .1, case.duration_s + .01]
    rows = "".join(f"{t-.125},body_z_accel,{i/10},g\n" for i, t in enumerate(stamps))
    data = parse_observations(content + rows.encode(), {
        **metadata, "channels": {**metadata["channels"], "body_z_accel": vertical}})
    points = playback_observations(data, case.duration_s)["body_z_accel_m_s2"]
    assert points["time_s"] == pytest.approx(stamps[1:-1])
    assert points["values"] == pytest.approx(np.arange(1, 7)*.980665)
    assert points["csv_lines"] == list(range(len(content.splitlines())+2, len(content.splitlines())+8))
    assert points["tolerance_s"] == pytest.approx(.51/400)
    assert fuse([.05], data, ["body_z_accel"])["body_z_accel"] == [None]
    paired = compare(data, simulate(case))["channels"]["body_z_accel"]
    assert points["values"] == paired["observed"]
    assert points["csv_lines"] == paired["csv_lines"]


def test_identification_recovers_known_parameters_under_noise(demo):
    pytest.importorskip("scipy.optimize")
    case,(train,*_),held,(validation,*_)=demo
    plan=demo_plan(case)
    fit=identify(case,train,held,validation,plan.bounds)
    assert fit["flags"] == []
    assert fit["rank"] == 3 and fit["evaluations"] <= fit["budget"]
    assert fit["validation_normalized_rmse"] < .045
    assert fit["validation_normalized_rmse"] < .25*fit["baseline_normalized_rmse"]
    for key,true in {"secondary_y_k_n_m":142000,"secondary_y_c_ns_m":21000,"antiroll_k_nm_rad":250000}.items():
        assert fit["identified"][key] == pytest.approx(true,rel=.04)
        assert fit["conditional_95_interval"][key][0] < true < fit["conditional_95_interval"][key][1]
    nominal=coefficients(case,fit["identified"])
    # Full 19-DOF results agree with the reduced solve at the same refined time grid.
    full=compare(validation,simulate(coefficients(held,fit["identified"]),substeps=10))
    assert full["channels"]["body_y_accel"]["metrics"]["rmse"] == pytest.approx(
        fit["validation_fitted"]["body_y_accel"]["rmse"],rel=2e-8)
    assert nominal.vehicle == case.vehicle


def test_identification_rejects_nonindependence_unexcited_and_missing_directions(demo):
    pytest.importorskip("scipy.optimize")
    case,(train,*_),held,(validation,*_)=demo
    plan=demo_plan(case)
    with pytest.raises(ValueError,match="不同记录"):
        identify(case,train,case,train,plan.bounds)
    with pytest.raises(ValueError,match="同车"):
        identify(case,train,held,replace(validation,vehicle_ref="另一个车辆"),plan.bounds)
    channels={k:v for k,v in validation.channels.items() if k!="body_roll"}
    with pytest.raises(ValueError,match="侧滚角"):
        identify(case,train,held,replace(validation,channels=channels),plan.bounds)
    stagnant=replace(train.channels["body_y_accel"],values=(0.,)*len(train.channels["body_y_accel"].values))
    with pytest.raises(ValueError,match="足够变化"):
        identify(case,replace(train,channels={**train.channels,"body_y_accel":stagnant}),held,validation,plan.bounds)
    bad=replace(case,speed_m_s=70.,length_m=2.,vertical_m=.012)
    energetic,*_=synthetic_observations(bad,rate=60,seed=81)
    with pytest.raises(ValueError,match="非正线性接触"):
        identify(bad,energetic,held,validation,plan.bounds)


def test_identification_rejects_reencoded_copy_before_simulation(demo):
    case,(train,raw,metadata),_,_=demo
    duplicate=parse_observations(raw.replace(b"\r\n",b"\n"),dict(metadata,record="另存副本"))
    assert train.csv_sha256!=duplicate.csv_sha256
    with pytest.raises(ValueError,match="配对响应重复"):
        identify(case,train,case,duplicate,demo_plan(case).bounds,
                 checkpoint=lambda: pytest.fail("应在积分前拒绝重复记录"))


def test_identification_checks_clock_inside_paired_window_only(demo):
    case,(train,*_),held,(validation,*_)=demo
    slow,raw,metadata=synthetic_observations(case,rate=17,seed=5)
    padding="".join(f"{i/100},body_y_accel,0,m/s^2\n" for i in range(301,2001)).encode()
    masked=parse_observations(raw+padding,metadata)
    assert quality(slow.channels["body_y_accel"])["inferred_hz"] == pytest.approx(17)
    assert quality(masked.channels["body_y_accel"])["inferred_hz"] == pytest.approx(100)
    with pytest.raises(ValueError,match="body_y_accel 在配对时窗内需要至少 20 Hz"):
        identify(case,masked,held,validation,demo_plan(case).bounds)
    # The speed series can bracket the simulation without recording anything within it.
    missing=replace(train.channels["speed"],time=(-5.,-1.,3.1,7.),values=(20.,)*4,lines=(2,3,4,5))
    with pytest.raises(ValueError,match="速度通道"):
        check_case(replace(train,channels={**train.channels,"speed":missing}),case)
    result=simulate(case)
    result["time_s"][1]=result["time_s"][0]
    with pytest.raises(ValueError,match="模型时间轴"):
        compare(train,result)
    constant=replace(validation.channels["body_y_accel"],values=(0.,)*len(validation.channels["body_y_accel"].values))
    with pytest.raises(ValueError,match="足够变化"):
        identify(case,train,held,replace(validation,channels={**validation.channels,"body_y_accel":constant}),
                 demo_plan(case).bounds)


def test_spectral_fit_accepts_exact_threshold_and_discloses_actual_band(demo):
    case,(train,*_),held,_=demo
    target=coefficients(held,{"secondary_y_k_n_m":142000.,"secondary_y_c_ns_m":21000.,"antiroll_k_nm_rad":250000.})
    valid,*_=synthetic_observations(target,rate=20,seed=7)
    fit=identify(case,train,held,valid,demo_plan(case).bounds,spectral_weight=.5)
    info=fit["paired_quality"]["validation"]["body_y_accel"]
    assert info["inferred_hz"] == pytest.approx(20)
    assert info["samples"] == fit["validation_fitted"]["body_y_accel"]["samples"] == 61
    assert 7.5 < info["fft_range_hz"][1] < 8.1 and info["fft_bins"]>1
    assert "body_y_accel" in fit["spectral"]["fitted_rmse_si"]
    signal=valid.channels["body_y_accel"]
    brief=replace(signal,time=tuple(i/10000 for i in range(len(signal.time))))
    with pytest.raises(ValueError,match="没有频点"):
        identify(case,train,held,replace(valid,channels={**valid.channels,"body_y_accel":brief}),
                 demo_plan(case).bounds,spectral_weight=.5)


def test_history_orders_absolute_instants_before_6000_sample_limit(tmp_path):
    from rail_vehicle.run_data import import_run_data, list_batch_samples, validate_run_csv
    from rail_vehicle.vehicle_data import add_vehicle

    db=tmp_path/"history.db"
    init_db(db)
    vehicle_id=add_vehicle(dict(vehicle_code="SYN",vehicle_type="虚构",vehicle_length_m=20,mass_kg=40000,
                                axle_count=4,bogie_count=2,max_speed_kmh=120,notes=""),db)
    times=["2026-01-01T08:00:00+08:00","2026-01-01T00:00:00.000001Z","2026-01-01T00:00:00.000001",
           "2026-01-01T01:00:00+01:00"] + ["2026-01-01T02:00:00Z"]*6000
    raw="timestamp,vehicle_id,speed_kmh,lateral_accel,vertical_accel\n"+"".join(
        f"{stamp},SYN,80,.01,.2\n" for stamp in times)
    check=validate_run_csv(raw,[{"id":vehicle_id,"vehicle_code":"SYN"}])
    batch=import_run_data("synthetic.csv",check,db)
    result=historic_samples(vehicle_id,batch,db)
    assert result["truncated"] and len(result["samples"]) == 6000
    assert result["clock_origin_utc"] == "2026-01-01T00:00:00+00:00"
    assert result["time_s"][:5] == (0.,0.,.000001,.000001,7200.)
    assert result["duplicate_timestamps"] == 5997
    assert [row["csv_line"] for row in result["samples"]] == [
        row["csv_line"] for row in list_batch_samples(vehicle_id,batch,db)[:6000]]


@pytest.mark.parametrize("strategy",("grid","local","global","hybrid"))
def test_budget_frontier_and_independent_recalculation(demo,strategy):
    case,*_=demo
    plan=replace(demo_plan(case),strategy=strategy,budget=15,tracks=("bump",))
    result=optimize(case,plan)
    assert 3 <= result["evaluations"] <= 15
    assert result["pareto"]
    for i,row in enumerate(result["pareto"]):
        assert row["substeps"]==10 and not row["violations"]
        assert row["worst"]["roll_peak_mrad"] <= plan.max_roll_mrad
        assert row["worst"]["secondary_y_peak_mm"] <= plan.max_travel_mm
        before,after=replay_cases(case,result,candidate=i)
        check=simulate(after,substeps=10)
        assert summary(check)==row["conditions"][0]["metrics"]
        assert simulate(before,substeps=10)["configuration_sha256"]==result["baseline"]["conditions"][0]["sha256"]
    assert all(isfinite(v) for v in result["first_choice"]["worst"].values())


def test_optimizer_rejects_incomplete_axle_run_and_returns_infeasible(demo):
    case,*_=demo
    plan=demo_plan(case)
    with pytest.raises(ValueError,match="尾轴"):
        optimize(case,replace(plan,speeds=(2.,)))
    report=optimize(case,replace(plan,tracks=("bump",),budget=12,max_roll_mrad=.01,max_travel_mm=.01))
    assert not report["pareto"] and report["first_choice"] is None
    assert all(row["violations"] for row in report["coarse"])


def _finish(task):
    deadline=monotonic()+40
    while task.state()[0] in ("running","paused","cancelling") and monotonic()<deadline:
        sleep(.02)
    return task.state()


def test_approved_workflow_links_reports_and_replays_archive(tmp_path,demo):
    pytest.importorskip("scipy.optimize")
    case,(train,*_),held,(validation,*_)=demo
    plan=replace(demo_plan(case),tracks=("bump",),budget=13)
    task=Research(Request(case,train,held,validation,plan,recipe=DEMO_RECIPE))
    assert task.state()==("draft",0,None,None)
    task.start()
    status,stage,error,report=_finish(task)
    assert status=="complete",error
    assert report["identification"]["identified"]
    assert report["optimization"]["first_choice"]
    assert report["optimization"]["case"]["case"]["transverse"]["secondary_y_k_n_m"]==report["identification"]["identified"]["secondary_y_k_n_m"]
    assert research_pdf(report).startswith(b"%PDF-")
    db=tmp_path/"test.db"
    init_db(db)
    save_research(report,db)
    save_research(report,db)
    evidence=history(db)[0][0]
    assert len(history(db))==1
    loaded=read_research(evidence,db)
    rerun=Research(rerun_request(loaded))
    rerun.start()
    assert _finish(rerun)[3]["evidence_id"]==evidence
    with get_connection(db) as connection:
        connection.execute("UPDATE twin_research_history SET report_json=?",(json.dumps({**report,"source":"changed"}),))
    with pytest.raises(ValueError,match="摘要"):
        read_research(evidence,db)


def test_pause_resume_and_cancel_are_enforced(demo,monkeypatch):
    case,(train,*_),held,(validation,*_)=demo
    entered,go=Event(),Event()
    def stall(case,data):
        entered.set()
        assert go.wait(4)
    monkeypatch.setattr("rail_vehicle.twin_workflow.check_case",stall)
    task=Research(Request(case,train,held,validation,demo_plan(case)))
    task.start()
    try:
        assert entered.wait(3)
        task.pause()
        go.set()
        assert task.state()[:2]==("paused",0)
        task.start()
        assert task.state()[0]=="running"
        task.cancel()
        assert _finish(task)[0]=="cancelled"
    finally:
        go.set()


def test_residual_screening_retains_peak_line_and_refuses_irregular_fft(demo):
    case,(train,*_),*_=demo
    pair=compare(train,simulate(case))["channels"]["body_y_accel"]
    review=residual_profile(pair,.01)
    assert len(review["windows"])==4
    assert sum(w["flagged"] for w in review["windows"])==len(review["flagged_csv_lines"])
    assert review["peak"]["csv_line"] in pair["csv_lines"]
    assert review["spectrum"] is None and review["spectrum_exclusion"]
    candidates=suspension_hypotheses(case,train,"body_y_accel")
    assert candidates["claim_scope"]=="teaching_hypotheses_only"
    assert len({k["evidence_id"] for k in candidates["scenarios"]})==3
