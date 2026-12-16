"""Preserve the solver's seven station clocks and rail coordinates in the viewer."""

import numpy as np

from rail_vehicle.bogie_model_spec import DIMENSIONS
from rail_vehicle.fault_injection import TRACK
from rail_vehicle.nonlinear_vehicle import DOFS, MODEL, VEHICLE_SAMPLE_HZ, read_case, station_offsets
from rail_vehicle.virtual_trials import json_text
from rail_vehicle.wheel_track import SpatialTrack


def _spectrum(series, hz):
    """Single-sided Hann amplitudes at native frequency bins, DC excluded."""
    x = np.asarray(series, dtype=float)
    window = np.hanning(x.size)
    weights = np.abs(np.fft.rfft((x-x.mean())*window))*2/window.sum()
    if not x.size % 2:
        weights[-1] /= 2
    weights[0] = 0
    if np.ptp(x) < 1e-12:
        return {"peak_hz": None, "shape": []}
    return {"peak_hz": float(weights.argmax()*hz/x.size),
            "shape": (weights/weights.max()).round(4).tolist()}


def _payload(result):
    if result.get("model")!=MODEL:
        raise ValueError("高级三维回放需要轮轨模型的计算响应。")
    case=read_case(json_text({key:result[key] for key in ("schema","model","source","case")}))
    frames = round(case.duration_s*VEHICLE_SAMPLE_HZ) + 1
    if (tuple(result["dofs"]) != DOFS or result["solver"]["sample_hz"] != VEHICLE_SAMPLE_HZ
            or not np.array_equal(result["time_s"], np.arange(frames)/VEHICLE_SAMPLE_HZ)):
        raise ValueError("轮轨回放的自由度顺序或采样时刻与求解器不符。")

    def checked(values, shape):
        data = np.asarray(values, dtype=float)
        if data.shape != shape or not np.isfinite(data).all():
            raise ValueError("轮轨回放含缺帧、非有限值或不匹配的通道。")
        return data

    q, velocity, a = (checked(result[k], (frames,len(DOFS))) for k in ("q","dq","ddq"))
    station = checked(result["station_m"], (frames,7))
    expected = case.speed_m_s * np.asarray(result["time_s"])[:, None] - station_offsets(case.vehicle)
    if not np.allclose(station, expected, rtol=0., atol=1e-8):
        raise ValueError("七个刚体的里程与速度、时钟或装配定距不匹配。")
    mount = checked(result["mount_z_m"], (frames,12))
    static = checked(result["static_q"], (len(DOFS),))
    for key in ("normal","fx","fy"):
        checked(result["contact"][key], (frames,4,2))
    track_faults=tuple(fault for fault in case.faults if fault.kind in TRACK)
    track=SpatialTrack(case.route,track_faults)
    half=case.contact.half_gauge_m
    line=track.scene(np.arange(np.floor(station.min())-8,np.ceil(station.max())+12,.20),half)
    if track_faults:
        coordinates=np.asarray(line["center_xy"])
        line["fault_markers"]=[
            [float(np.interp(fault.start+fault.length/2,line["station_m"],coordinates[:,i])) for i in range(2)]
            for fault in track_faults
            if line["station_m"][0] <= fault.start+fault.length/2 <= line["station_m"][-1]
        ]
    heading=track.bearing(station)
    _,_,bank,rail_shift,rail_z=track.map(station,half)
    starts=np.array([0,5,10,15,19,23,27])
    x0=np.interp(station,line["station_m"],np.asarray(line["center_xy"])[:,0])
    y0=np.interp(station,line["station_m"],np.asarray(line["center_xy"])[:,1])
    heights=np.array([2.45,.95,.95,*([case.contact.radius_m]*4)])
    def world_pose(state):
        z=state[:,starts+1]+heights
        lateral=state[:,starts]*np.cos(bank)-z*np.sin(bank)
        return np.stack((x0-lateral*np.sin(heading),y0+lateral*np.cos(heading),
                         state[:,starts]*np.sin(bank)+z*np.cos(bank),
                         state[:,starts+2]+bank,
                         np.column_stack((state[:,[3,8,13]],np.zeros((len(q),4)))),
                         state[:,[4,9,14,18,22,26,30]]+heading),axis=-1)

    pose=world_pose(q)
    reference=world_pose(np.broadcast_to(static,q.shape))
    outputs=result["contact"]
    wheels_heading,theta=heading[:,3:],bank[:,3:]
    signed=np.array([1.,-1.])
    contact_y=(rail_shift[:,3:,None]+half*signed)*np.cos(theta[...,None])-rail_z[:,3:]*np.sin(theta[...,None])
    contact_z=(rail_shift[:,3:,None]+half*signed)*np.sin(theta[...,None])+rail_z[:,3:]*np.cos(theta[...,None])
    contact_positions=np.stack((x0[:,3:,None]-contact_y*np.sin(wheels_heading[...,None]),
                               y0[:,3:,None]+contact_y*np.cos(wheels_heading[...,None]),contact_z),axis=-1)
    travel=mount-mount[0]
    initial_normal=checked(result["static_wheel_n"], (4,2))
    if np.any(initial_normal <= 0):
        raise ValueError("静态轮重必须为正，无法计算相对减载。")
    normal=np.asarray(outputs["normal"])
    channels={"travel_m":travel[:,0].tolist(),"support_side_l_m":travel[:,0].tolist(),
              "front_primary_m":travel[:,4].tolist(),
              "front_left_normal_kn":(normal[:,0,0]/1000).tolist(),
              "front_left_lateral_kn":(np.asarray(outputs["fy"])[:,0,0]/1000).tolist(),
              "support_side_r_m":travel[:,1].tolist(),"roll_rad":q[:,2].tolist(),"accel_m_s2":a[:,0].tolist(),
              "body_z_accel_m_s2":a[:,1].tolist(),"body_y_m":q[:,0].tolist(),"body_z_m":q[:,1].tolist(),
              "contact_q_min_kn":(np.min(normal,axis=(1,2))/1000).tolist(),
              "wheel_unloading_percent":(100*np.maximum(0,np.max(1-normal/initial_normal,axis=(1,2)))).tolist(),
              "front_wheel_y_m":q[:,15].tolist(),"front_frame_yaw_rad":q[:,9].tolist(),
              "body_y_velocity_m_s":velocity[:,0].tolist(),
              "body_z_velocity_m_s":velocity[:,1].tolist(),
              "wheel_rad":(np.asarray(result["time_s"])*case.speed_m_s/case.contact.radius_m).tolist()}
    channels.update(frame_y_accel_m_s2=a[:,5].tolist(), frame_z_accel_m_s2=a[:,6].tolist(),
                    body_roll_rate_rad_s=velocity[:,2].tolist())
    spectra = {key: _spectrum(data, VEHICLE_SAMPLE_HZ) for key, data in channels.items()
               if key not in ("travel_m", "wheel_rad")}
    if "actuator_force_n" in result:
        channels["actuator_peak_n"]=np.max(abs(checked(result["actuator_force_n"], (frames,12))),axis=1).tolist()
    return case,{"vehicle_model":MODEL,"sample_hz":VEHICLE_SAMPLE_HZ,
                 "parameters":{"id":result["evidence_id"]},"channels":channels,
                 "advanced":{"track":line,"spectra":spectra,"speed_m_s":case.speed_m_s,"pose":pose.tolist(),"reference_pose":reference.tolist(),
                             "reference_heading":heading.tolist(),"reference_bank":bank.tolist(),
                             "station":station.tolist(),"contact":contact_positions.tolist(),
                             "body_state_si":q[:,:5].tolist(),"front_frame_state_si":q[:,5:10].tolist(),
                             "tread_normal_n":outputs["normal"],"tread_longitudinal_n":outputs["fx"],
                             "tread_lateral_n":outputs["fy"],"contact_heading":wheels_heading.tolist(),
                             "contact_bank":theta.tolist(),"mount_travel":travel.tolist(),
                             **({"actuator_force_n":result["actuator_force_n"]} if "actuator_force_n" in result else {}),
                             "static_normal_n":initial_normal.tolist(),"body_y_accel_m_s2":a[:,0].tolist(),
                             "geometry":{"half_gauge":half,"radius":case.contact.radius_m,
                                         "half_wheelbase":DIMENSIONS["wheelbase"]/2,
                                         "bogie_half_spacing":case.vehicle.bogie_half_spacing_m}}}


def playback(result,alternative=None,*,initial_focus="vehicle"):
    case,primary=_payload(result)
    if initial_focus not in ("vehicle","front_frame","rear_frame","front_wheel","front_primary","front_secondary"):
        raise ValueError("轮轨观察位置无效。")
    primary["advanced"]["initial_focus"]=initial_focus
    if alternative is not None:
        if not np.array_equal(result["time_s"], alternative["time_s"]):
            raise ValueError("两次求解的实际采样时刻不同，无法同步播放。")
        other,alternate=_payload(alternative)
        if (case.route,case.speed_m_s,case.duration_s,case.vehicle,case.contact)!=(
                other.route,other.speed_m_s,other.duration_s,other.vehicle,other.contact):
            raise ValueError("双视窗要求同线路、同速度、同车体几何及同时间网格。")
        primary["parameters"]["alternative"]=alternative["evidence_id"]
        if alternate["advanced"]["track"] == primary["advanced"]["track"]:
            alternate["advanced"].pop("track")
        primary["alternative"]=alternate
    return primary
