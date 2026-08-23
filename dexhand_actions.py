"""Session-only one-step actions and dashboard motion ownership."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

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


class StagedActionCoordinator:
    """Thread-safe owner for the staged editor and its asynchronous run."""

    def __init__(
        self,
        motion_gate: DashboardMotionGate,
        event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.motion_gate = motion_gate
        self._event_callback = event_callback
        self._action = OneStepAction()
        self._lock = threading.RLock()
        self._phase = "idle"
        self._initiator: Optional[str] = None
        self._lease: Optional[DashboardMotionLease] = None
        self._settings: Optional[StagedRunSettings] = None
        self._result: Optional[StagedRunResult] = None
        self._error: Optional[str] = None
        self._blocked_reason: Optional[str] = None
        self._run_id = 0
        self._starting = False

    def set_event_callback(
        self, callback: Callable[[str, dict[str, Any]], None] | None
    ) -> None:
        with self._lock:
            self._event_callback = callback

    def set_settings(self, settings: StagedRunSettings) -> None:
        with self._lock:
            self._settings = settings
        self._notify("settings")

    def set_blocked_reason(self, reason: Optional[str]) -> None:
        with self._lock:
            self._blocked_reason = reason
        self._notify("availability")

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._starting or self._lease is not None

    @property
    def initiator(self) -> Optional[str]:
        with self._lock:
            return self._initiator

    def bind_hand(self, hand: str) -> bool:
        with self._lock:
            if self._lease is not None:
                self._lease.request_cancel("hand_changed")
            cleared = self._action.bind_hand(hand)
        self._notify("edited", {"source": "dashboard", "operation": "bind_hand"})
        return cleared

    def __len__(self) -> int:
        with self._lock:
            return len(self._action)

    def get(self, joint: str) -> Optional[float]:
        with self._lock:
            return self._action.get(joint)

    def snapshot(self, hand: Optional[str] = None) -> OneStepActionSnapshot:
        with self._lock:
            return self._action.snapshot(hand)

    def upsert(self, joint: str, target_degrees: float, hand: str, source: str) -> float:
        with self._lock:
            self._require_editable_locked()
            self._action.upsert(joint, target_degrees, hand)
            target = self._action.get(joint)
            assert target is not None
        self._notify(
            "edited",
            {"source": source, "operation": "upsert", "joint": normalize_joint_name(joint), "target_deg": target},
        )
        return target

    def remove(self, joint: str, source: str) -> bool:
        with self._lock:
            self._require_editable_locked()
            removed = self._action.remove(joint)
        if removed:
            self._notify(
                "edited",
                {"source": source, "operation": "remove", "joint": normalize_joint_name(joint)},
            )
        return removed

    def clear(self, source: str) -> bool:
        with self._lock:
            self._require_editable_locked()
            changed = len(self._action) > 0
            self._action.clear()
        if changed:
            self._notify("edited", {"source": source, "operation": "clear"})
        return changed

    def start(
        self,
        controller: Any,
        hand: str,
        *,
        initiator: str,
        viewer_motion: Any | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._blocked_reason:
                raise ValueError(self._blocked_reason)
            if self._starting or self._lease is not None:
                raise MotionBusyError("Motion is busy: Staged action")
            settings = self._settings
            if settings is None:
                raise ValueError("Staged motion settings are unavailable")
            snapshot = self._action.snapshot(hand)
            self._starting = True
            self._phase = "starting"
            self._result = None
            self._error = None

        try:
            board_ids = preflight_one_step_action(
                controller,
                snapshot,
                control_mode=settings.control_mode,
                velocity_degrees_per_second=settings.velocity_degrees_per_second,
                current=settings.current,
                safety_guard_degrees=settings.safety_guard_degrees,
                now_monotonic=time.monotonic(),
            )
            with self._lock:
                if self._blocked_reason:
                    raise ValueError(self._blocked_reason)
                if self._action.hand != snapshot.hand:
                    raise ValueError("Selected hand changed during staged-action preflight")
            lease = self.motion_gate.begin("Staged action", cancellable=True)
        except Exception as exc:
            with self._lock:
                self._starting = False
                self._phase = "error"
                self._error = str(exc)
            self._notify("availability")
            raise
        viewer_owner: Optional[str] = None
        try:
            if viewer_motion is not None:
                viewer_owner = viewer_motion.begin_dashboard_motion("Staged action")
        except Exception as exc:
            self.motion_gate.end(lease)
            with self._lock:
                self._starting = False
                self._phase = "error"
                self._error = str(exc)
            self._notify("availability")
            raise

        with self._lock:
            self._run_id += 1
            run_id = self._run_id
            self._lease = lease
            self._starting = False
            self._phase = "running"
            self._initiator = initiator
            self._result = None
            self._error = None

        self._notify(
            "started",
            {
                "run_id": run_id,
                "initiator": initiator,
                "targets": dict(snapshot.targets),
                "settings": self._settings_dict(settings),
            },
        )

        def worker() -> None:
            result: Optional[StagedRunResult] = None
            error: Optional[str] = None
            try:
                result = execute_one_step_action(
                    controller, snapshot, settings, board_ids, lease
                )
            except Exception as exc:
                error = str(exc)
            finally:
                if viewer_motion is not None and viewer_owner is not None:
                    viewer_motion.end_dashboard_motion(viewer_owner)
                self.motion_gate.end(lease)
                with self._lock:
                    if self._lease is lease:
                        self._lease = None
                        self._result = result
                        self._error = error
                        self._phase = (
                            "error"
                            if error
                            else "cancelled"
                            if result is not None and result.cancel_reason is not None
                            else "completed"
                        )
                self._notify(
                    "finished",
                    {
                        "run_id": run_id,
                        "initiator": initiator,
                        "result": self._result_dict(result),
                        "error": error,
                    },
                )

        threading.Thread(
            target=worker,
            name=f"DexHandStagedAction-{run_id}",
            daemon=True,
        ).start()
        return self.state(controller, hand)

    def stop(self, reason: str = "user_stop") -> bool:
        with self._lock:
            lease = self._lease
            if lease is None:
                return False
            accepted = lease.request_cancel(reason)
            if accepted:
                self._phase = "stopping"
        if accepted:
            self._notify("stopping", {"reason": reason})
        return accepted

    def stop_viewer_run(self) -> bool:
        with self._lock:
            if self._initiator != "viewer" or self._lease is None:
                return False
        return self.stop("user_stop")

    def state(self, controller: Any | None, hand: str) -> dict[str, Any]:
        with self._lock:
            snapshot = self._action.snapshot(hand)
            settings = self._settings
            phase = self._phase
            initiator = self._initiator
            result = self._result
            error = self._error
            blocked = self._blocked_reason
            running = self._starting or self._lease is not None
            run_id = self._run_id
        entries = []
        for joint, target in snapshot.targets:
            measured = None
            if controller is not None:
                feedback = controller.get_latest_joint_feedback(joint, hand)
                if feedback is not None and math.isfinite(feedback.angle):
                    measured = float(feedback.angle)
            entries.append(
                {
                    "joint": joint,
                    "target_deg": target,
                    "measured_deg": measured,
                    "delta_deg": target - measured if measured is not None else None,
                }
            )
        connected = bool(controller is not None and controller.is_connected)
        receiving = bool(controller is not None and controller.is_receiving)
        active = self.motion_gate.active
        disabled_reason = blocked
        if disabled_reason is None and not entries:
            disabled_reason = "Stage at least one joint"
        if disabled_reason is None and (not connected or not receiving):
            disabled_reason = "Live feedback required"
        if disabled_reason is None and active is not None and active is not self._lease:
            disabled_reason = f"Motion is busy: {active.label}"
        return {
            "hand": hand,
            "targets": entries,
            "phase": phase,
            "run_id": run_id,
            "initiator": initiator,
            "editable": not running,
            "can_run": disabled_reason is None and not running,
            "can_stop": running and phase != "stopping",
            "disabled_reason": disabled_reason,
            "settings": self._settings_dict(settings) if settings is not None else None,
            "result": self._result_dict(result),
            "error": error,
        }

    def _require_editable_locked(self) -> None:
        if self._starting or self._lease is not None:
            raise MotionBusyError("The staged action is locked while it is running")

    def _notify(self, event: str, payload: Optional[dict[str, Any]] = None) -> None:
        with self._lock:
            callback = self._event_callback
        if callback is not None:
            callback(event, payload or {})

    @staticmethod
    def _settings_dict(settings: StagedRunSettings) -> dict[str, Any]:
        return {
            "control_mode": settings.control_mode,
            "velocity_degrees_per_second": settings.velocity_degrees_per_second,
            "current": settings.current,
            "safety_guard_degrees": settings.safety_guard_degrees,
        }

    @staticmethod
    def _result_dict(result: Optional[StagedRunResult]) -> Optional[dict[str, Any]]:
        if result is None:
            return None
        return {
            "sent_frames": result.sent_frames,
            "completed_samples": result.completed_samples,
            "cancel_reason": result.cancel_reason,
            "relaxed_boards": list(result.relaxed_boards),
            "motion_observed": result.motion_observed,
            "max_measured_movement_degrees": result.max_measured_movement_degrees,
        }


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
