"""Virtual rail sensors and causal, bounded-lateness state estimation."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import isfinite
from time import perf_counter_ns

import numpy as np

from rail_vehicle.nonlinear_vehicle import VEHICLE_SAMPLE_HZ


HZ = VEHICLE_SAMPLE_HZ
MAX_TICK = 800
DEFAULT_LAG = 12
SCHEMA = "rail.virtual-sensor.v1"
ESTIMATOR = "rail.kinematic-virtual-sensor-filter.v1"
# Output states use positions in m/rad and contact forces in N.
GROUPS = {
    "body_y": (3, .012, .9, .65),
    "body_roll": (2, .015, .15, .22),
    "wheel_y": (2, .008, .35, .29),
    "primary_z": (2, .006, .20, .18),
    "secondary_z": (2, .012, .20, .18),
    "normal_force": (1, 16000., 18000., .13),
    "lateral_force": (1, 4000., 9000., .13),
}
# mount, SI unit, nominal sigma, state association, derivative index
SENSORS = {
    "body_accel_x": ("车体", "m/s²", .028, None, 0),
    "body_accel_y": ("车体", "m/s²", .028, "body_y", 2),
    "body_accel_z": ("车体", "m/s²", .028, None, 0),
    "body_gyro_x": ("车体", "rad/s", .002, "body_roll", 1),
    "body_gyro_y": ("车体", "rad/s", .002, None, 0),
    "body_gyro_z": ("车体", "rad/s", .002, None, 0),
    "body_lateral": ("车体", "m", .0008, "body_y", 0),
    "body_inclinometer": ("车体", "rad", .00055, "body_roll", 0),
    "wheel_lateral": ("第一轮对", "m", .00035, "wheel_y", 0),
    "primary_travel": ("前构架左一系", "m", .00035, "primary_z", 0),
    "secondary_travel": ("前构架左二系", "m", .00055, "secondary_z", 0),
    "speed": ("前轮对轴端", "m/s", .02, None, 0),
    "station": ("首轴", "m", .02, None, 0),
    "vertical_force": ("第一轮对左侧等效接触点", "N", 350., "normal_force", 0),
    "lateral_force": ("第一轮对左侧等效接触点", "N", 110., "lateral_force", 0),
}
INERTIAL = tuple(name for name in SENSORS if "_accel_" in name or "_gyro_" in name)
POSE = INERTIAL + ("body_lateral", "body_inclinometer", "wheel_lateral")
LAYOUTS = {"inertial": INERTIAL, "pose": POSE, "full": tuple(SENSORS),
           "lean": ("body_accel_y", "body_gyro_x", "body_lateral", "body_inclinometer", "wheel_lateral",
                    "primary_travel", "secondary_travel", "vertical_force", "lateral_force")}
TEACHING_RMSE_LIMITS = {"body_y": .003, "body_roll": .004, "wheel_y": .0015, "primary_z": .002,
                        "secondary_z": .003, "normal_force": 1200., "lateral_force": 650.}


@dataclass(frozen=True)
class Sensor:
    name: str
    sample_hz: int = 50
    noise_scale: float = 1.
    drift_sigma_per_s: float = 0.
    delay_ticks: int = 0
    failure_tick: int | None = None
    dropout: float = 0.

    def __post_init__(self):
        if (self.name not in SENSORS or type(self.sample_hz) is not int or self.sample_hz not in (20, 25, 50, 100)
                or type(self.noise_scale) not in (float, int) or not .05 <= self.noise_scale <= 20
                or type(self.drift_sigma_per_s) not in (float, int) or not 0 <= self.drift_sigma_per_s <= 20
                or type(self.delay_ticks) is not int or not 0 <= self.delay_ticks <= 50
                or self.failure_tick is not None and (type(self.failure_tick) is not int or not 0 <= self.failure_tick <= MAX_TICK)
                or type(self.dropout) not in (float, int) or not 0 <= self.dropout <= .95):
            raise ValueError("传感器登记、采样率、噪声、零漂、延迟或失效范围无效。")

    @property
    def sigma(self):
        return self.noise_scale * SENSORS[self.name][2]


@dataclass(frozen=True)
class Packet:
    name: str
    sample_tick: int
    arrival_tick: int
    value: float

    def __post_init__(self):
        if (self.name not in SENSORS or type(self.sample_tick) is not int or type(self.arrival_tick) is not int
                or not 0 <= self.sample_tick <= MAX_TICK or not self.sample_tick <= self.arrival_tick <= MAX_TICK + 50
                or type(self.value) not in (int, float) or not isfinite(self.value) or abs(self.value) > 1e7):
            raise ValueError("传感器包的通道、采样时刻、到达时刻或量值无效。")


def digest(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return "virtual-sensor." + sha256(data.encode("utf-8")).hexdigest()


def reference_values(solution):
    """Read truth only at the simulation boundary, to synthesize sensors and score afterwards."""
    q, dq, ddq = (np.asarray(solution[key]) for key in ("q", "dq", "ddq"))
    travel = np.asarray(solution["mount_z_m"])
    return {
        "body_accel_x": np.zeros(len(q)), "body_accel_y": ddq[:, 0], "body_accel_z": ddq[:, 1],
        "body_gyro_x": dq[:, 2], "body_gyro_y": dq[:, 3], "body_gyro_z": dq[:, 4],
        "body_lateral": q[:, 0], "body_inclinometer": q[:, 2], "wheel_lateral": q[:, 15],
        "primary_travel": travel[:, 4] - travel[0, 4], "secondary_travel": travel[:, 0] - travel[0, 0],
        "speed": np.full(len(q), solution["case"]["speed_m_s"]), "station": np.asarray(solution["station_m"])[:, 3],
        "vertical_force": np.asarray(solution["contact"]["normal"])[:, 0, 0],
        "lateral_force": np.asarray(solution["contact"]["fy"])[:, 0, 0],
    }


def virtual_packets(truth, sensors, seed, *, add_noise=True):
    streams = np.random.SeedSequence(seed).spawn(len(SENSORS))
    packets = []
    for spec in sensors:
        rng = np.random.default_rng(streams[tuple(SENSORS).index(spec.name)])
        trace = truth[spec.name]
        missing = rng.random(len(trace))
        noise = rng.normal(0, spec.sigma, len(trace)) if add_noise else np.zeros(len(trace))
        for tick in range(0, len(trace), HZ // spec.sample_hz):
            if spec.failure_tick is not None and tick >= spec.failure_tick:
                break
            if missing[tick] < spec.dropout:
                continue
            value = trace[tick] + noise[tick] + spec.drift_sigma_per_s * spec.sigma * tick / HZ
            packets.append(Packet(spec.name, tick, tick + spec.delay_ticks, float(value)))
    return sorted(packets, key=lambda packet: (packet.arrival_tick, packet.sample_tick, packet.name))


def _transition(dimension):
    step = 1 / HZ
    a = np.eye(dimension)
    for i in range(dimension - 1):
        a[i, i + 1] = step
    if dimension == 3:
        a[0, 2] = .5 * step**2
    return a


def observability(sensors):
    report = {}
    for group, (dimension, _, _, _) in GROUPS.items():
        indices = {entry[4] for spec in sensors if (entry := SENSORS[spec.name])[3] == group}
        h = np.eye(dimension)[sorted(indices)]
        a = _transition(dimension)
        matrix = np.vstack([h @ np.linalg.matrix_power(a, HZ//10 * k) for k in range(dimension)])
        rank = int(np.linalg.matrix_rank(matrix)) if matrix.size else 0
        with_output = np.vstack((matrix, np.eye(dimension)[0]))
        report[group] = {"rank": rank, "dimension": dimension,
                         "position_observable": rank == int(np.linalg.matrix_rank(with_output))}
    return report


class Filter:
    """Update from packets alone. A bounded watermark yields a fixed live display lag."""

    def __init__(self, sensors, lag=DEFAULT_LAG):
        self.sensors = {spec.name: spec for spec in sensors}
        if len(self.sensors) != len(sensors) or not sensors or type(lag) is not int or not 0 <= lag <= 50:
            raise ValueError("滤波需要唯一传感器及合法重排延迟。")
        self.lag = lag
        self.arrival = self.last_processed = -1
        self.pending = {}
        self.states, self.covariances, self.models = {}, {}, {}
        for group, (dimension, initial, variability, _) in GROUPS.items():
            self.states[group] = np.zeros(dimension)
            self.covariances[group] = np.diag([initial**2, *([variability**2] * (dimension - 1))])
            q = np.eye(dimension) * variability**2 / HZ
            if dimension > 1:
                q[:-1, :-1] *= .01
            self.models[group] = (_transition(dimension), q)
        self.last_anchor, self.events, self.rows, self.timings = {}, [], [], []
        self.event_count = 0
        self.expired, self.innovation_rejected = set(), Counter()

    def _event(self, kind, name, tick):
        self.event_count += 1
        if len(self.events) < 2000:
            self.events.append({"kind": kind, "channel": name, "tick": tick})

    def ingest(self, arrival, packets, *, end_tick):
        if (type(arrival) is not int or arrival < self.arrival or type(end_tick) is not int
                or not 0 <= end_tick <= MAX_TICK or end_tick < self.last_processed):
            raise ValueError("接收时钟必须单调，记录长度须在模型时限内。")
        packets = tuple(packets)
        if any(not isinstance(p, Packet) or p.name not in self.sensors
               or p.arrival_tick > arrival or p.sample_tick > end_tick for p in packets):
            raise ValueError("观测通道未登记、超出记录范围或在当前时刻尚未到达。")
        self.arrival = arrival
        for packet in packets:
            if packet.sample_tick <= self.last_processed or packet.arrival_tick - packet.sample_tick > self.lag:
                self._event("late", packet.name, packet.sample_tick)
                continue
            slot = self.pending.setdefault(packet.sample_tick, {})
            if packet.name in slot:
                self._event("duplicate", packet.name, packet.sample_tick)
                continue
            slot[packet.name] = packet.value
        while self.last_processed < min(end_tick, arrival - self.lag):
            self.last_processed += 1
            self._step(self.last_processed, self.pending.pop(self.last_processed, {}))

    def _step(self, tick, values):
        start = perf_counter_ns()
        rejected = []
        for group, (a, q) in self.models.items():
            if tick:
                self.states[group] = a @ self.states[group]
                cov = a @ self.covariances[group] @ a.T + q
                self.covariances[group] = cov
        for name, value in values.items():
            _, _, _, group, index = SENSORS[name]
            if group is None:
                continue
            state, cov = self.states[group], self.covariances[group]
            var = self.sensors[name].sigma**2
            residual = value - state[index]
            innovation = cov[index, index] + var
            first_anchor = index == 0 and group not in self.last_anchor
            if not first_anchor and residual**2 > 36 * innovation:
                rejected.append(name)
                self.innovation_rejected[name] += 1
                self._event("innovation", name, tick)
                continue
            gain = cov[:, index] / innovation
            self.states[group] = state + gain * residual
            correction = np.eye(len(state))
            correction[:, index] -= gain
            self.covariances[group] = correction @ cov @ correction.T + var * np.outer(gain, gain)
            if index == 0:
                self.last_anchor[group] = tick
        estimates = {}
        for group, (_, _, _, max_gap) in GROUPS.items():
            when = self.last_anchor.get(group)
            if when is None:
                estimates[group] = {"status": "unobservable", "value": None, "sigma": None}
            elif tick - when > round(HZ * max_gap):
                if group not in self.expired:
                    self._event("stale", group, tick)
                    self.expired.add(group)
                estimates[group] = {"status": "stale", "value": None, "sigma": None}
            else:
                if group in self.expired:
                    self._event("restored", group, tick)
                    self.expired.remove(group)
                estimates[group] = {"status": "updated" if when == tick else "predicted",
                                    "value": float(self.states[group][0]),
                                    "sigma": float(np.sqrt(max(0., self.covariances[group][0,0])))}
        self.rows.append({"tick": tick, "observations": values, "estimates": estimates, "rejected": rejected})
        self.timings.append((perf_counter_ns() - start) / 1e6)


class Replay:
    def __init__(self, sensors, packets, end_tick, source, lag=DEFAULT_LAG):
        self.packets = sorted(packets, key=lambda packet: packet.arrival_tick)
        self.end_tick = end_tick
        self.source = source
        self.filter = Filter(sensors, lag)
        self.cursor, self.clock = 0, -1

    @property
    def done(self):
        return self.filter.last_processed == self.end_tick

    def poll(self, ticks):
        if type(ticks) is not int or ticks < 0:
            raise ValueError("回放步进须为非负整数。")
        self.clock = min(self.clock + ticks, self.end_tick + self.filter.lag)
        end = self.cursor
        while end < len(self.packets) and self.packets[end].arrival_tick <= self.clock:
            end += 1
        self.filter.ingest(self.clock, self.packets[self.cursor:end], end_tick=self.end_tick)
        self.cursor = end
        # Record remaining packets beyond the reorder horizon as unconsumed, never retro-update.
        if self.done and self.cursor < len(self.packets):
            for packet in self.packets[self.cursor:]:
                self.filter._event("late", packet.name, packet.sample_tick)
            self.cursor = len(self.packets)


def recording(sensors, packets, end_tick, source):
    header = {"schema": SCHEMA, "estimator": ESTIMATOR, "source": source, "hz": HZ, "end_tick": end_tick,
              "sensors": [asdict(spec) for spec in sensors]}
    return "\n".join(json.dumps(item, ensure_ascii=False, allow_nan=False) for item in (header, *map(asdict, packets))) + "\n"


def read_recording(content):
    """Read only the packet schema. Additional state/truth fields are rejected."""
    if not isinstance(content, bytes) or len(content) > 2_000_000:
        raise ValueError("数据流 JSONL 需小于 2 MB。")
    try:
        lines = iter(content.decode("utf-8-sig").splitlines())
        header = json.loads(next(lines))
        if (not isinstance(header, dict) or set(header) - {"schema","estimator","source","hz","end_tick","sensors"}
                or header["schema"] != SCHEMA or header.get("estimator", ESTIMATOR) != ESTIMATOR or header["hz"] != HZ
                or header["source"] not in ("simulated", "declared_field", "declared_test", "unknown")
                or type(header["end_tick"]) is not int or not 1 <= header["end_tick"] <= MAX_TICK):
            raise ValueError
        sensors = tuple(Sensor(**item) for item in header["sensors"])
        if not 1 <= len(sensors) == len({spec.name for spec in sensors}) <= len(SENSORS):
            raise ValueError
        names = {spec.name for spec in sensors}
        packets = []
        for line in lines:
            item = Packet(**json.loads(line))
            if item.sample_tick > header["end_tick"] or item.name not in names or len(packets) >= 16_000:
                raise ValueError
            packets.append(item)
    except (ValueError, TypeError, KeyError, AttributeError, StopIteration, RecursionError, OverflowError):
        raise ValueError("JSONL 声明或数据包不符合传感器协议。") from None
    return sensors, packets, header["end_tick"], header["source"]


def score(rows, truth):
    results = {}
    for name, fields in SENSORS.items():
        group, index = fields[3:]
        if group is None or index != 0:
            continue
        values = [(row["tick"], row["estimates"][group]) for row in rows if row["estimates"][group]["value"] is not None]
        if not values:
            results[group] = {"samples": 0, "availability": 0.}
            continue
        error = np.asarray([estimate["value"] - truth[name][tick] for tick, estimate in values])
        bands = np.asarray([1.96 * estimate["sigma"] for _, estimate in values])
        results[group] = {"samples": len(values), "availability": len(values) / len(rows),
                          "rmse": float(np.sqrt(np.mean(error**2))), "mae": float(np.mean(np.abs(error))),
                          "bias": float(np.mean(error)), "coverage95": float(np.mean(np.abs(error) <= bands))}
    return results


def assess_layouts(truth, end_tick, settings, seed, *, failures=None, add_noise=True):
    failures = {} if failures is None else failures
    results = []
    for label, names in LAYOUTS.items():
        for rate in (25, 50):
            specs = tuple(replace(settings, name=name, sample_hz=rate, failure_tick=failures.get(name)) for name in names)
            packets = virtual_packets(truth, specs, seed, add_noise=add_noise)
            replay = Replay(specs, packets, end_tick, "simulated")
            replay.poll(end_tick + DEFAULT_LAG + 1)
            results.append({"layout": label, "sample_hz": rate, "channels": len(specs), "values_per_s": rate * len(specs),
                            "observability": observability(specs), "errors": score(replay.filter.rows, truth),
                            "filter_p95_ms": float(np.percentile(replay.filter.timings, 95))})
    return results


def cheapest_teaching_layout(results):
    feasible = [row for row in results if all(
        row["observability"][name]["position_observable"] and row["errors"][name]["availability"] >= .95
        and row["errors"][name].get("rmse", float("inf")) <= limit for name, limit in TEACHING_RMSE_LIMITS.items()
    )]
    return min(feasible, key=lambda row: row["values_per_s"], default=None)
