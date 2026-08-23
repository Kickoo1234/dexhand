"""Timed trajectory planning and execution for DexHand named joints."""

from __future__ import annotations

import time
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from dexhand_protocol import (
    DEFAULT_MOTOR_CURRENT,
    DEFAULT_MOTOR_SPEED,
    BroadcastCommandPreview,
    MotorCommandPreview,
)

if TYPE_CHECKING:
    from dexhand_controller import DexHandController


InterpolationMode = Literal["linear", "cubic"]


@dataclass(frozen=True)
class TrajectoryWaypoint:
    time_seconds: float
    targets: dict[str, float]


@dataclass(frozen=True)
class TrajectoryPlan:
    waypoints: tuple[TrajectoryWaypoint, ...]
    interpolation: InterpolationMode = "cubic"
    update_hz: float = 50.0
    lookahead_seconds: float = 0.0

    def __post_init__(self) -> None:
        if len(self.waypoints) < 2:
            raise ValueError("TrajectoryPlan requires at least two waypoints")
        if self.interpolation not in ("linear", "cubic"):
            raise ValueError("interpolation must be 'linear' or 'cubic'")
        if self.update_hz <= 0:
            raise ValueError("update_hz must be positive")
        if self.lookahead_seconds < 0:
            raise ValueError("lookahead_seconds cannot be negative")
        previous_time = self.waypoints[0].time_seconds
        if previous_time != 0:
            raise ValueError("first waypoint time_seconds must be 0")
        for waypoint in self.waypoints[1:]:
            if waypoint.time_seconds <= previous_time:
                raise ValueError("waypoint times must be strictly increasing")
            previous_time = waypoint.time_seconds

    @property
    def duration_seconds(self) -> float:
        return self.waypoints[-1].time_seconds


def make_linear_move_plan(
    start_targets: dict[str, float],
    end_targets: dict[str, float],
    duration_seconds: float,
    interpolation: InterpolationMode = "cubic",
    update_hz: float = 50.0,
    lookahead_seconds: float = 0.0,
) -> TrajectoryPlan:
    if duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")
    return TrajectoryPlan(
        waypoints=(
            TrajectoryWaypoint(0.0, dict(start_targets)),
            TrajectoryWaypoint(duration_seconds, dict(end_targets)),
        ),
        interpolation=interpolation,
        update_hz=update_hz,
        lookahead_seconds=lookahead_seconds,
    )


def sample_trajectory(plan: TrajectoryPlan) -> list[tuple[float, dict[str, float]]]:
    samples: list[tuple[float, dict[str, float]]] = []
    step_seconds = 1.0 / plan.update_hz
    t = step_seconds
    while t < plan.duration_seconds:
        samples.append((t, evaluate_trajectory(plan, t + plan.lookahead_seconds)))
        t += step_seconds
    samples.append((plan.duration_seconds, evaluate_trajectory(plan, plan.duration_seconds)))
    return samples


def evaluate_trajectory(plan: TrajectoryPlan, time_seconds: float) -> dict[str, float]:
    if time_seconds <= 0:
        return dict(plan.waypoints[0].targets)
    if time_seconds >= plan.duration_seconds:
        return dict(plan.waypoints[-1].targets)

    previous = plan.waypoints[0]
    for current in plan.waypoints[1:]:
        if time_seconds <= current.time_seconds:
            segment_duration = current.time_seconds - previous.time_seconds
            ratio = (time_seconds - previous.time_seconds) / segment_duration
            if plan.interpolation == "cubic":
                ratio = _smoothstep(ratio)
            return _interpolate_targets(previous.targets, current.targets, ratio)
        previous = current

    return dict(plan.waypoints[-1].targets)


def execute_trajectory(
    controller: "DexHandController",
    plan: TrajectoryPlan,
    hand: str = "left",
    control_mode: str = "impedance_grasp",
    firmware_speed: int = DEFAULT_MOTOR_SPEED,
    current: int = DEFAULT_MOTOR_CURRENT,
    use_broadcast: bool = False,
    cancel_event: threading.Event | None = None,
) -> list[MotorCommandPreview | BroadcastCommandPreview]:
    sent: list[MotorCommandPreview | BroadcastCommandPreview] = []
    started = time.monotonic()

    for sample_time, stage_targets in sample_trajectory(plan):
        if cancel_event is not None and cancel_event.is_set():
            break
        sent.extend(
            controller.send_joint_stage(
                stage_angles=stage_targets,
                hand=hand,
                control_mode=control_mode,
                firmware_speed=firmware_speed,
                current=current,
                use_broadcast=use_broadcast,
            )
        )
        sleep_seconds = started + sample_time - time.monotonic()
        if sleep_seconds > 0:
            if cancel_event is None:
                time.sleep(sleep_seconds)
            elif cancel_event.wait(sleep_seconds):
                break

    return sent


def _smoothstep(ratio: float) -> float:
    ratio = max(0.0, min(1.0, ratio))
    return ratio * ratio * (3.0 - 2.0 * ratio)


def _interpolate_targets(
    start_targets: dict[str, float],
    end_targets: dict[str, float],
    ratio: float,
) -> dict[str, float]:
    joints = set(start_targets) | set(end_targets)
    return {
        joint: start_targets.get(joint, end_targets.get(joint, 0.0))
        + (
            end_targets.get(joint, start_targets.get(joint, 0.0))
            - start_targets.get(joint, end_targets.get(joint, 0.0))
        )
        * ratio
        for joint in joints
    }
