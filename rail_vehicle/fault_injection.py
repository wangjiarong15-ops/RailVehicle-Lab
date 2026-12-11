"""Smooth teaching perturbations for the existing mount and contact equations."""

from dataclasses import dataclass
import math

import numpy as np

from rail_vehicle.wheel_rail import in_range


MOUNTS = ("secondary_left", "secondary_right", "primary_left", "primary_right")
WHEELS = tuple(f"{axle}{side}" for axle in range(1, 5) for side in "LR")
SUSPENSION = ("stiffness_loss", "damping_loss")
WHEEL = ("flat", "polygon")
TRACK = ("vertical_bump", "alignment_bump", "vertical_wave")
KINDS = SUSPENSION + WHEEL + TRACK


@dataclass(frozen=True)
class Fault:
    kind: str
    target: str
    magnitude: float
    start: float
    length: float
    order: int = 3

    def __post_init__(self):
        if self.kind in SUSPENSION:
            valid = (self.target in MOUNTS and in_range(self.magnitude, 0.01, 1 if self.kind == "damping_loss" else .30)
                     and in_range(self.start, 0, 8) and in_range(self.length, .15, 8))
        elif self.kind in WHEEL:
            valid = (self.target in WHEELS and in_range(self.magnitude, .00001, .001)
                     and in_range(self.start, 0, 8) and in_range(self.length, .15, 8))
        elif self.kind in TRACK:
            targets = ("center",) if self.kind == "alignment_bump" else ("left", "right", "both")
            valid = (self.target in targets and in_range(self.magnitude, .00001, .008)
                     and in_range(self.start, 0, 400) and in_range(self.length, .6, 80))
        else:
            valid = False
        if not valid or type(self.order) is not int or not 2 <= self.order <= 12:
            raise ValueError("注入类型、部位、幅值、时间或里程超出教学模型范围。")


def temporal_gate(t, fault):
    """Raised-cosine ramp on both ends of a finite actuation interval."""
    elapsed = t - fault.start
    if not 0 < elapsed < fault.length:
        return 0.
    ramp = min(.08, fault.length / 3)
    return .5 - .5 * math.cos(math.pi * min(elapsed / ramp, (fault.length - elapsed) / ramp, 1.))


def mount_bank_with_faults(bank, faults, time):
    factors = None
    for fault in faults:
        weight = temporal_gate(time, fault)
        if not weight:
            continue
        if factors is None:
            factors = bank.copy()
        stage, side = fault.target.split("_")
        indices = slice((0 if side == "left" else 1) + (0 if stage == "secondary" else 4),
                        4 if stage == "secondary" else 12, 2)
        row = 0 if fault.kind == "stiffness_loss" else 1
        factors[row, indices] *= 1 - fault.magnitude * weight
        if row == 1:
            factors[6, indices] *= 1 - fault.magnitude * weight
    return bank if factors is None else factors


def wheel_height(fault, t, spin):
    gate = temporal_gate(t, fault)
    # An angular radial deviation enters the normal approach only. Spin is prescribed.
    theta = (t * spin + math.pi) % (2 * math.pi) - math.pi
    if fault.kind == "flat":
        width = .42
        return -fault.magnitude * gate * (.5 + .5 * math.cos(math.pi * theta / width)) if abs(theta) < width else 0.
    return fault.magnitude * gate * math.cos(fault.order * theta)


def track_offsets(fault, station):
    phase = (station - fault.start) / fault.length
    inside = (phase >= 0) & (phase <= 1)
    shape = np.where(inside, np.sin(np.pi * np.clip(phase, 0, 1))**2, 0.)
    if fault.kind == "vertical_wave":
        shape *= np.sin(2 * np.pi * fault.order * phase)
    return fault.magnitude * shape
