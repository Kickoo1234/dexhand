"""Session-only one-step actions and dashboard motion ownership."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Any, Optional

from dexhand_protocol import all_joint_names, normalize_joint_name, resolve_joint


JOINT_MIN_DEGREES = 0.0
JOINT_MAX_DEGREES = 100.0
STAGED_FEEDBACK_MAX_AGE_SECONDS = 0.5
POSITION_CONTROL_MODES = frozenset(
    {
        "hall_position",
        "cascaded_pid",
        "protect_hall_position",
        "impedance_grasp",
    }
)


@dataclass(frozen=True)
class OneStepActionSnapshot:
    hand: str
    targets: tuple[tuple[str, float], ...]

    def as_dict(self) -> dict[str, float]:
        return dict(self.targets)

    @property
    def joints(self) -> tuple[str, ...]:
        return tuple(joint for joint, _target in self.targets)


@dataclass(frozen=True)
class StagedRunSettings:
    control_mode: str
    velocity_degrees_per_second: float
    current: int
    safety_guard_degrees: float
    update_hz: float = 50.0
    lookahead_seconds: float = 0.18
    minimum_lookahead_degrees: float = 3.0
    firmware_speed: int = 15000


@dataclass(frozen=True)
class StagedRunResult:
    sent_frames: int
    completed_samples: int
    cancel_reason: Optional[str]
    relaxed_boards: tuple[int, ...]
    motion_observed: Optional[bool]
    max_measured_movement_degrees: Optional[float]


class OneStepAction:
    """Mutable editor state with immutable, canonically ordered snapshots."""

    def __init__(self) -> None:
        self._hand: Optional[str] = None
        self._targets: dict[str, float] = {}

    @property
    def hand(self) -> Optional[str]:
        return self._hand

    def __len__(self) -> int:
        return len(self._targets)

    def bind_hand(self, hand: str) -> bool:
        if hand not in ("left", "right"):
            raise ValueError("hand must be 'left' or 'right'")
        cleared = self._hand is not None and self._hand != hand and bool(self._targets)
        if self._hand != hand:
            self._targets.clear()
        self._hand = hand
        return cleared

    def upsert(self, joint: str, target_degrees: float, hand: str) -> None:
        self.bind_hand(hand)
        canonical = normalize_joint_name(joint)
        if canonical not in all_joint_names():
            raise ValueError(f"Unknown DexHand joint: {joint}")
        target = float(target_degrees)
        if not math.isfinite(target):
            raise ValueError("Target angle must be finite")
        if not JOINT_MIN_DEGREES <= target <= JOINT_MAX_DEGREES:
            raise ValueError("Target angle must be between 0 and 100 degrees")
        self._targets[canonical] = target

    def remove(self, joint: str) -> bool:
        return self._targets.pop(normalize_joint_name(joint), None) is not None

    def clear(self) -> None:
        self._targets.clear()

    def get(self, joint: str) -> Optional[float]:
        return self._targets.get(normalize_joint_name(joint))

    def snapshot(self, hand: Optional[str] = None) -> OneStepActionSnapshot:
        selected_hand = hand or self._hand
        if selected_hand not in ("left", "right"):
            raise ValueError("Bind the staged action to a hand before taking a snapshot")
        if self._hand is not None and selected_hand != self._hand and self._targets:
            raise ValueError("Staged action belongs to a different hand")
        ordered = tuple(
            (joint, self._targets[joint])
            for joint in all_joint_names()
            if joint in self._targets
        )
        return OneStepActionSnapshot(selected_hand, ordered)


class MotionBusyError(RuntimeError):
    pass


class DashboardMotionLease:
    def __init__(self, token: int, label: str, cancellable: bool) -> None:
        self.token = token
        self.label = label
        self.cancellable = cancellable
        self.cancel_event = threading.Event()
        self._cancel_reason: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def cancel_reason(self) -> Optional[str]:
        with self._lock:
            return self._cancel_reason

    def request_cancel(self, reason: str) -> bool:
        if not self.cancellable:
            return False
        with self._lock:
            if self._cancel_reason is None or (
                self._cancel_reason == "user_stop" and reason != "user_stop"
            ):
                self._cancel_reason = reason
            self.cancel_event.set()
        return True


class DashboardMotionGate:
    """Thread-safe single-owner gate for every Simple Dashboard motion."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: Optional[DashboardMotionLease] = None
        self._next_token = 1

    @property
    def active(self) -> Optional[DashboardMotionLease]:
        with self._lock:
            return self._active

    @property
    def is_busy(self) -> bool:
        return self.active is not None

    def begin(self, label: str, cancellable: bool = False) -> DashboardMotionLease:
        with self._lock:
            if self._active is not None:
                raise MotionBusyError(f"Motion is busy: {self._active.label}")
            lease = DashboardMotionLease(self._next_token, label, cancellable)
            self._next_token += 1
            self._active = lease
            return lease

    def end(self, lease: DashboardMotionLease) -> None:
        with self._lock:
            if self._active is lease:
                self._active = None

    def cancel_active(self, reason: str) -> bool:
        lease = self.active
        return lease.request_cancel(reason) if lease is not None else False


def preflight_one_step_action(
    controller: Any,
    snapshot: OneStepActionSnapshot,
    *,
    control_mode: str,
    velocity_degrees_per_second: float,
    current: int,
    safety_guard_degrees: float,
    now_monotonic: float,
    feedback_max_age_seconds: float = STAGED_FEEDBACK_MAX_AGE_SECONDS,
) -> tuple[int, ...]:
    """Validate an entire staged action before any frame is transmitted."""
    if not snapshot.targets:
        raise ValueError("Stage at least one joint before running the action")
    if not controller.is_connected or not controller.is_receiving:
        raise ValueError("DexHand must be connected and receiving live feedback")
    if control_mode not in POSITION_CONTROL_MODES:
        raise ValueError(f"Control mode {control_mode!r} does not accept staged angle targets")
    if not math.isfinite(velocity_degrees_per_second) or velocity_degrees_per_second <= 0:
        raise ValueError("Velocity must be a positive finite number")
    if not isinstance(current, int) or current < 10:
        raise ValueError("Current must be an integer of at least 10mA")
    if current > controller.config.motion_max_current:
        raise ValueError(
            f"Current {current}mA exceeds the configured {controller.config.motion_max_current}mA limit"
        )
    if not math.isfinite(safety_guard_degrees) or safety_guard_degrees <= 0:
        raise ValueError("Safety guard must be a positive finite number")

    board_ids: set[int] = set()
    for joint, target in snapshot.targets:
        if not math.isfinite(target) or not JOINT_MIN_DEGREES <= target <= JOINT_MAX_DEGREES:
            raise ValueError(f"Target for {joint} must be finite and between 0 and 100 degrees")
        address = resolve_joint(joint, snapshot.hand)
        board_ids.add(address.board_id)
        feedback = controller.get_latest_feedback(address.board_id)
        feedback_at = controller.get_latest_feedback_timestamp(address.board_id)
        if feedback is None or feedback_at is None:
            raise ValueError(f"No live feedback is available for {joint}")
        age = now_monotonic - feedback_at
        if age < 0 or age > feedback_max_age_seconds:
            raise ValueError(f"Live feedback is stale for {joint} ({max(0.0, age):.3f}s old)")
        motor = feedback.motor1 if address.motor_number == 1 else feedback.motor2
        if not math.isfinite(motor.angle):
            raise ValueError(f"Measured angle is unavailable for {joint}")
        if motor.error_code not in (None, 0):
            raise ValueError(f"Motor feedback reports error 0x{motor.error_code:02X} for {joint}")
        delta = abs(target - motor.angle)
        if delta > safety_guard_degrees:
            raise ValueError(
                f"{joint} target is {delta:.2f}deg from feedback; "
                f"safety guard is {safety_guard_degrees:.2f}deg"
            )
    return tuple(sorted(board_ids))


def execute_one_step_action(
    controller: Any,
    snapshot: OneStepActionSnapshot,
    settings: StagedRunSettings,
    board_ids: tuple[int, ...],
    lease: DashboardMotionLease,
) -> StagedRunResult:
    """Run a preflighted snapshot and apply board relax only for a user Stop."""
    starting_angles: dict[str, float] = {}
    for joint, _target in snapshot.targets:
        feedback = controller.get_latest_joint_feedback(joint, snapshot.hand)
        if feedback is not None and math.isfinite(feedback.angle):
            starting_angles[joint] = float(feedback.angle)

    # The current DexHand021 firmware accepts broadcast CAN-FD transmissions
    # without applying their motor targets.  Keep the joints synchronized at
    # the trajectory/sample level, but use the proven per-board command path
    # so the physical hand actually moves.
    sent = controller.send_joint_trajectory(
        targets=snapshot.as_dict(),
        hand=snapshot.hand,
        control_mode=settings.control_mode,
        velocity_degrees_per_second=settings.velocity_degrees_per_second,
        update_hz=settings.update_hz,
        lookahead_seconds=settings.lookahead_seconds,
        minimum_lookahead_degrees=settings.minimum_lookahead_degrees,
        firmware_speed=settings.firmware_speed,
        current=settings.current,
        use_broadcast=False,
        cancel_event=lease.cancel_event,
    )
    reason = lease.cancel_reason
    relaxed = []
    if reason == "user_stop" and controller.is_connected and controller.is_receiving:
        relaxed = controller.relax_boards(board_ids)
    measured_movements: list[float] = []
    intended_movements: list[float] = []
    if reason is None:
        for joint, target in snapshot.targets:
            start = starting_angles.get(joint)
            feedback = controller.get_latest_joint_feedback(joint, snapshot.hand)
            if start is None or feedback is None or not math.isfinite(feedback.angle):
                continue
            measured_movements.append(abs(float(feedback.angle) - start))
            intended_movements.append(abs(target - start))
    max_measured = max(measured_movements) if measured_movements else None
    requires_motion = bool(intended_movements) and max(intended_movements) >= 1.0
    motion_observed = (
        max_measured >= 0.25
        if reason is None and requires_motion and max_measured is not None
        else None
    )

    return StagedRunResult(
        sent_frames=len(sent),
        completed_samples=len(sent) // len(board_ids) if board_ids else 0,
        cancel_reason=reason,
        relaxed_boards=tuple(preview.board_id for preview in relaxed),
        motion_observed=motion_observed,
        max_measured_movement_degrees=max_measured,
    )
