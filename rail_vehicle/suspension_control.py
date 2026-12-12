"""Sampled suspension control for a vertical corner and the 31-DOF plant."""

from collections import deque
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from time import perf_counter_ns

import numpy as np
from scipy.linalg import expm, solve_discrete_are

from rail_vehicle.fault_injection import Fault, TRACK
from rail_vehicle.nonlinear_vehicle import WheelRailCase, case_config, performance, read_case, run_vehicle
from rail_vehicle.wheel_rail import G, in_range
from rail_vehicle.wheel_track import SpatialTrack, template


METHODS = ("passive", "skyhook", "pid", "lqr", "mpc")
LEGACY_MODEL = "rail.suspension-control.v1"
MODEL = "rail.suspension-control.v2"
DT = .02
TRAVEL = np.array([[1., -1., 0.], [0., 1., -1.]])
OBS = np.c_[TRAVEL, np.zeros((2, 3))]
MOUNT = {"secondary": slice(0, 4), "primary": slice(4, 12)}


@dataclass(frozen=True)
class Control:
    method: str = "lqr"
    stage: str = "secondary"
    feedback: str = "estimated"
    gain: float = 1.
    force_n: float = 4000.
    slew_n_s: float = 80_000.
    damping_max_ns_m: float = 28_000.
    damping_min_ns_m: float = 0.
    actuator_delay: int = 1
    sensor_delay: int = 0
    sensor_noise_m: float = .00012
    actuator_tau_s: float = .04
    failure_s: float | None = None
    seed: int = 39

    def __post_init__(self):
        limits = ((self.gain,.1,3.), (self.force_n,50.,20_000.), (self.slew_n_s,1_000.,1e6),
                  (self.damping_max_ns_m,0.,90_000.), (self.damping_min_ns_m,0.,self.damping_max_ns_m),
                  (self.sensor_noise_m,0.,.003), (self.actuator_tau_s,0.,.25))
        if (self.method not in METHODS or self.stage not in MOUNT or self.feedback not in ("ideal", "estimated")
                or not all(in_range(*limit) for limit in limits)
                or not all(type(v) is int and 0 <= v <= 10 for v in (self.sensor_delay,self.actuator_delay))
                or self.failure_s is not None and not in_range(self.failure_s,0.,8.)
                or type(self.seed) is not int or not 0 <= self.seed < 2**32):
            raise ValueError("控制器参数、传感器时延或执行器范围无效。")


def _discretize(a, inputs, dt=DT):
    n, m = inputs.shape
    matrix = np.zeros((n+m,n+m))
    matrix[:n,:n], matrix[:n,n:] = a, inputs
    discrete = expm(dt*matrix)
    return discrete[:n,:n], discrete[:n,n:]


def corner(case, stage):
    """One wheel's eighth-body, quarter-bogie and half-wheelset contributions."""
    v = case.vehicle
    mass = np.array([v.body_mass_kg/8, v.bogie_mass_kg/4, v.wheelset_mass_kg/2])
    stiffness = np.array([(case.secondary_left.stiffness_n_m + case.secondary_right.stiffness_n_m)/4,
                          (case.primary_left.stiffness_n_m + case.primary_right.stiffness_n_m)/2])
    damping = np.array([(case.secondary_left.damping_ns_m + case.secondary_right.damping_ns_m)/4,
                        (case.primary_left.damping_ns_m + case.primary_right.damping_ns_m)/2])
    normal = mass.sum()*G
    contact_k = 1.5*case.contact.normal_n_m32**(2/3)*normal**(1/3)
    k = TRAVEL.T @ (stiffness[:,None]*TRAVEL)
    k[2,2] += contact_k
    c = TRAVEL.T @ (damping[:,None]*TRAVEL)
    index = int(stage == "primary")
    force = TRAVEL[index] / mass
    if not index:
        force *= .5
    a = np.block([[np.zeros((3,3)),np.eye(3)],[-k/mass[:,None],-c/mass[:,None]]])
    b = np.r_[np.zeros(3),force]
    e = np.r_[np.zeros(5),contact_k/mass[2]]
    return a, b, e, mass, damping, contact_k


class Regulator:
    def __init__(self, case, control):
        self.spec = control
        self.a,self.b,self.e,self.mass,self.damping,self.contact_k = corner(case,control.stage)
        self.ad, self.bd_all = _discretize(self.a, np.column_stack((self.b,self.e)))
        self.bd = self.bd_all[:,[0]]
        self.index = int(control.stage == "primary")
        self.observed = np.zeros(6)
        self.measurements = deque(maxlen=control.sensor_delay+1)
        self.observer_noise = np.random.default_rng(control.seed)
        self.delayed = deque([0.]*control.actuator_delay)
        self.inputs = deque()
        self.previous = self.actual = self.integral = 0.
        self.timings = []
        acceleration_weight = 100.
        az, bf = self.a[3], self.b[3]
        weights = np.diag([70.,20.,30.,20.,4.,.5])+acceleration_weight*np.outer(az,az)
        r = np.array([[2e-5/control.gain+acceleration_weight*bf**2]])
        cross = (acceleration_weight*az*bf)[:,None]
        terminal = solve_discrete_are(self.ad,self.bd,weights,r,s=cross)
        self.gain = np.linalg.solve(r+self.bd.T@terminal@self.bd,self.bd.T@terminal@self.ad+cross.T)
        covariance = solve_discrete_are(self.ad.T,OBS.T,np.diag([1e-9]*3+[2e-4]*3),
                                         np.eye(2)*max(control.sensor_noise_m,3e-5)**2)
        self.observer_gain = np.linalg.solve(OBS@covariance@OBS.T+np.eye(2)*max(control.sensor_noise_m,3e-5)**2,
                                            OBS@covariance).T
        self.observer_transition = self.ad@(np.eye(6)-self.observer_gain@OBS)
        if control.method == "mpc":
            horizon = 12
            powers = [np.linalg.matrix_power(self.ad,i) for i in range(horizon+1)]
            free = np.vstack(powers)
            free_terminal = powers[-1]
            free = free[:-6]
            effect = np.zeros((horizon*6,horizon))
            cost = np.kron(np.eye(horizon),weights)
            cross_cost = np.kron(np.eye(horizon),cross)
            for i in range(horizon):
                for j in range(i):
                    effect[i*6:(i+1)*6,j] = (powers[i-j-1]@self.bd)[:,0]
            end = np.column_stack([(powers[horizon-j-1]@self.bd)[:,0] for j in range(horizon)])
            coupled = effect.T@cross_cost
            hessian = effect.T@cost@effect+coupled+coupled.T+r[0,0]*np.eye(horizon)+end.T@terminal@end
            self.mpc_step = 1/float(np.max(np.linalg.eigvalsh(hessian)))
            self.mpc_hessian = hessian
            self.mpc_linear = (effect.T@cost+cross_cost.T)@free+end.T@terminal@free_terminal

    def _estimate(self, measurement):
        self.measurements.append(measurement)
        if len(self.measurements) <= self.spec.sensor_delay:
            return np.zeros(6)
        self.observed += self.observer_gain@(self.measurements[0]-OBS@self.observed)
        prediction = self.observed.copy()
        for actuation in self.inputs:
            prediction = self.ad@prediction+self.bd[:,0]*actuation
        return prediction

    def _request(self, x):
        spec = self.spec
        if spec.method == "skyhook":
            rel = float(TRAVEL[self.index]@x[3:])
            desired = 12_000.*spec.gain*x[3+self.index]
            if abs(rel) < 1e-8:
                return spec.damping_min_ns_m
            return float(np.clip(desired/rel,spec.damping_min_ns_m,spec.damping_max_ns_m))
        if spec.method == "pid":
            position, rate = x[self.index], x[3+self.index]
            proposed = float(np.clip(self.integral+DT*position,-.05,.05))
            output = -spec.gain*(18_000*position+4800*rate+3500*proposed)
            if abs(output) < spec.force_n:
                self.integral = proposed
            return output
        if spec.method == "lqr":
            return float(-(self.gain@x)[0])
        if spec.method == "mpc":
            u = np.zeros(len(self.mpc_linear))
            linear = self.mpc_linear@x
            for _ in range(30):
                u = np.clip(u-self.mpc_step*(self.mpc_hessian@u+linear), -spec.force_n, spec.force_n)
            return float(u[0])
        return 0.

    def tick(self, t, true_state):
        start = perf_counter_ns()
        spec = self.spec
        measurement = OBS@true_state + self.observer_noise.normal(0,spec.sensor_noise_m,2)
        estimated = self._estimate(measurement) if spec.feedback == "estimated" else None
        x = true_state if spec.feedback == "ideal" else estimated
        target = self._request(x)
        self.delayed.append(target)
        target = self.delayed.popleft()
        if spec.failure_s is not None and t >= spec.failure_s:
            target = 0.
        factor = -np.expm1(-DT/spec.actuator_tau_s) if spec.actuator_tau_s else 1.
        delta = (target-self.actual)*factor
        if spec.method != "skyhook":
            self.actual += np.clip(np.clip(target,-spec.force_n,spec.force_n)-self.actual,
                                   -spec.slew_n_s*DT/factor,spec.slew_n_s*DT/factor)*factor
        else:
            self.actual += delta
        effective = -self.actual*float(TRAVEL[self.index]@x[3:]) if spec.method == "skyhook" else self.actual
        if spec.feedback == "estimated":
            # After assimilating y[k-d], propagate its posterior once to the next
            # prior. Retain only u[k-d+1:k+1] for the next d-step prediction.
            self.inputs.append(float(np.clip(effective,-spec.force_n,spec.force_n)))
            if len(self.inputs) > spec.sensor_delay:
                self.observed = self.ad@self.observed+self.bd[:,0]*self.inputs.popleft()
        self.timings.append((perf_counter_ns()-start)/1e6)
        return float(self.actual)

    def force(self, effort, velocity):
        if self.spec.method == "skyhook":
            return np.clip(-effort*velocity,-self.spec.force_n,self.spec.force_n)
        return np.full_like(velocity, effort, dtype=float)

    def command(self,t,q,dq):
        corner_state = np.array([[v[1], np.mean(v[[6,11]]), np.mean(v[[16,20,24,28]])] for v in (q,dq)]).ravel()
        effort = self.tick(t,corner_state)
        def apply(speeds):
            forces = np.zeros_like(speeds)
            stage = MOUNT[self.spec.stage]
            forces[stage] = self.force(effort,speeds[stage])
            return forces
        return apply

    def config(self):
        return {"model":MODEL,"sample_s":DT,**asdict(self.spec)}

    def diagnostics(self):
        observability = np.vstack([OBS @ np.linalg.matrix_power(self.ad,i) for i in range(6)])
        nominal = self.ad-self.bd@self.gain if self.spec.method in ("lqr","mpc") else self.ad
        return {"observability_rank":int(np.linalg.matrix_rank(observability)),
                "observer_spectral_radius":float(np.max(abs(np.linalg.eigvals(self.observer_transition)))),
                "nominal_spectral_radius":float(np.max(abs(np.linalg.eigvals(nominal)))),
                "nominal_pole_scope":"unconstrained zero-lag LQR; MPC terminal gain" if self.spec.method in ("lqr","mpc")
                    else "passive plant",
                "controller_p95_ms":float(np.percentile(self.timings,95)) if self.timings else None}


def _weighted(acceleration, hz):
    from scipy.signal import butter, sosfiltfilt

    weights = butter(2,(.5,10),btype="bandpass",fs=hz,output="sos")
    return float(np.sqrt(np.mean(sosfiltfilt(weights,acceleration)**2)))


def _energy(force, velocity, time):
    power = force*velocity
    dt = np.diff(time)[:,None]
    return {"force_peak_n":float(abs(force).max()),"positive_work_j":float(np.sum(np.maximum(power[:-1],0)*dt)),
            "absorbed_work_j":float(np.sum(np.maximum(-power[:-1],0)*dt)),
            "peak_mechanical_power_w":float(np.maximum(power,0).sum(axis=1).max())}


def reduced(case, control):
    reg = Regulator(case,control)
    step, stride = .002, 10
    time = np.arange(round(case.duration_s/step)+1)*step
    road = SpatialTrack(case.route,tuple(fault for fault in case.faults if fault.kind in TRACK))
    _,_,_,_,z = road.map(case.speed_m_s*time,case.contact.half_gauge_m)
    road_z = z[:,0]
    x = np.zeros(6)
    effort = 0.
    force_row = TRAVEL[reg.index]
    states, forces, acceleration = [], [], []
    def evaluate(state, road_height):
        velocity = force_row@state[3:]
        u = float(np.clip(-effort*velocity,-control.force_n,control.force_n)) if control.method == "skyhook" else effort
        return reg.a@state+reg.b*u+reg.e*road_height,u

    for i,(t,y) in enumerate(zip(time,road_z,strict=True)):
        if i%stride == 0 and control.method != "passive":
            effort = reg.tick(t,x)
        k1,u = evaluate(x,y)
        states.append(x.copy())
        forces.append(u)
        acceleration.append(k1[3])
        if i < len(time)-1:
            mid = .5*(y+road_z[i+1])
            k2,_ = evaluate(x+.5*step*k1,mid)
            k3,_ = evaluate(x+.5*step*k2,mid)
            k4,_ = evaluate(x+step*k3,road_z[i+1])
            x += step/6*(k1+2*k2+2*k3+k4)
    states = np.asarray(states)
    velocity = states[:,3:]@TRAVEL[reg.index]
    travel = states[:,:3]@TRAVEL.T
    load = reg.contact_k*(road_z-states[:,2])
    metrics = {"weighted_z_rms_m_s2":_weighted(acceleration,1/step),
               "wheel_unloading":float(max(0.,-load.min()/(G*reg.mass.sum()))),
               "travel_peak_mm":float(1000*abs(travel).max()),
               **_energy(np.asarray(forces)[:,None],velocity[:,None],time)}
    return {"metrics":metrics,"diagnostics":reg.diagnostics(),"configuration":reg.config()}


def scenario(speed=20., radius=450., excitation="rough", seed=42, degradation=0., stage="secondary", duration=2.):
    if excitation not in ("rough","random","impact") or stage not in MOUNT or not in_range(degradation,0.,.6):
        raise ValueError("工况激励、安装位置或退化比例无效。")
    route = template("straight" if radius == 0 else "curve",radius_m=radius)
    faults = ()
    if excitation == "random":
        rng = np.random.default_rng(seed)
        angles = rng.uniform(0,2*np.pi,(2,4))
        stations = np.arange(0.,np.ceil(speed*duration)+4.,1.4)
        basis = 2*np.pi*stations[:,None]/np.array([4.5,7.,11.,16.])
        envelope = np.minimum(np.clip(stations/4,0,1),np.clip((stations[-1]-stations)/4,0,1))
        rough = .0005*np.sin(basis[:,None,:]+angles).sum(axis=-1)*envelope[:,None]
        route = replace(route,profile=tuple((float(s),0.,*map(float,v)) for s,v in zip(stations,rough,strict=True)))
    elif excitation == "impact":
        faults = (Fault("vertical_bump","both",.0015,6.,2.),)
    case = WheelRailCase(route=route,speed_m_s=speed,duration_s=duration,faults=faults)
    change = {name:replace(getattr(case,name),damping_ns_m=getattr(case,name).damping_ns_m*(1-degradation))
              for name in (stage+"_left",stage+"_right")}
    return replace(case,**change)


def trajectory(case, control, accuracy):
    return run_vehicle(case, accuracy=accuracy, control=Regulator(case, control) if control else None)


def compare(case, control, accuracy="standard", *, solve=trajectory):
    baseline = solve(case,None,accuracy)
    active = baseline if control.method == "passive" else solve(case,control,accuracy)
    def summarize(result):
        time = np.asarray(result["time_s"])
        force = np.asarray(result.get("actuator_force_n",np.zeros((len(time),12))))
        velocity = np.asarray(result.get("actuator_speed_m_s",np.zeros_like(force)))
        return {**performance(result),
                "weighted_z_rms_m_s2":_weighted(np.asarray(result["ddq"])[:,1],result["solver"]["sample_hz"]),
                "weighted_y_rms_m_s2":_weighted(np.asarray(result["ddq"])[:,0],result["solver"]["sample_hz"]),
                **_energy(force,velocity,time),**result.get("control_diagnostics",{})}
    inputs = {"case":case_config(case),"accuracy":accuracy,"control":asdict(control),"model":MODEL,
              "solver":baseline["solver"]}
    report = {"inputs":inputs,"baseline":summarize(baseline),"candidate":summarize(active),
              "baseline_id":baseline["evidence_id"],"candidate_id":active["evidence_id"]}
    report["evidence_id"] = "control."+sha256(json.dumps(inputs,sort_keys=True,allow_nan=False).encode()).hexdigest()
    return baseline,active,report


def optimize(case, control, max_stroke_mm=15., max_unloading=.4):
    if control.method == "passive" or not in_range(max_stroke_mm,.1,100.) or not in_range(max_unloading,.01,1.):
        raise ValueError("寻优需要受控悬挂及有效行程、减载约束。")
    objectives = ("weighted_z_rms_m_s2","wheel_unloading","travel_peak_mm","positive_work_j")
    trials = []
    gains = dict.fromkeys(float(np.clip(scale*control.gain,.1,3.)) for scale in (.35,.6,.85,1.,1.25,1.6))
    for gain in gains:
        candidate = replace(control,gain=gain)
        row = reduced(case,candidate)["metrics"]
        trials.append({"gain":candidate.gain,**row,"feasible":row["travel_peak_mm"]<=max_stroke_mm
                       and row["wheel_unloading"]<=max_unloading})
    for row in trials:
        row["pareto"] = row["feasible"] and not any(other["feasible"]
            and all(other[k]<=row[k] for k in objectives) and any(other[k]<row[k] for k in objectives)
            for other in trials)
    return trials


def plan_json(case,control):
    return json.dumps({"schema":MODEL,"case":case_config(case),"control":asdict(control)},ensure_ascii=False)


def read_plan(content):
    try:
        if len(content)>64_000:
            raise ValueError
        plan = json.loads(content)
        if set(plan) != {"schema","case","control"} or plan["schema"] not in (LEGACY_MODEL,MODEL):
            raise ValueError
        return read_case(json.dumps(plan["case"])), Control(**plan["control"])
    except (ValueError,TypeError,KeyError,RecursionError):
        raise ValueError("无法读取悬挂控制试验配置。") from None


def default_plan():
    return WheelRailCase(), Control()
