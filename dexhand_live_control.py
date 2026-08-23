"""Serialized, feedback-led motion support for the interactive 3D viewer."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from typing import Any, Callable

from dexhand_actions import StagedActionCoordinator
from dexhand_protocol import normalize_joint_name, resolve_joint
from dexhand_transport import ZCANException


JOINT_MIN_DEGREES = 0.0
JOINT_MAX_DEGREES = 100.0
INTERACTIVE_UPDATE_HZ = 20.0
TARGET_TOLERANCE_DEGREES = 1.0
RELEASE_TIMEOUT_SECONDS = 5.0
FEEDBACK_STALE_SECONDS = 0.75
VIEWER_COMMAND_LEASE_SECONDS = 3.0


@dataclass(frozen=True)
class ViewerMotionSettings:
    velocity_degrees_per_second: float = 60.0
    control_mode: str = "impedance_grasp"
    current: int = 20
    safety_guard_degrees: float = 10.0
    command_lease_seconds: float = VIEWER_COMMAND_LEASE_SECONDS


class ViewerMotionCoordinator:
    """Owns one dashboard or viewer motion operation at a time."""

    def __init__(
        self,
        controller: Any,
        hand: str,
        target_callback: Callable[[str, float], None] | None = None,
    ) -> None:
        self.controller = controller
        self.hand = hand
        self._target_callback = target_callback
        self._condition = threading.Condition()
        self._owner: str | None = None
        self._joint: str | None = None
        self._target: float | None = None
        self._last_sequence = -1
        self._released = False
        self._cancelled = False
        self._release_started_at: float | None = None
        self._last_activity_at: float | None = None
        self._error: str | None = None
        self._settings = ViewerMotionSettings()
        self._thread: threading.Thread | None = None

    @property
    def active_owner(self) -> str | None:
        with self._condition:
            return self._owner

    @property
    def active_target(self) -> tuple[str, float] | None:
        with self._condition:
            if self._joint is None or self._target is None:
                return None
            return self._joint, self._target

    @property
    def error(self) -> str | None:
        with self._condition:
            return self._error

    def set_settings(self, settings: ViewerMotionSettings) -> None:
        if settings.velocity_degrees_per_second <= 0:
            raise ValueError("Viewer motion velocity must be positive")
        if settings.command_lease_seconds <= 0:
            raise ValueError("Viewer command lease must be positive")
        with self._condition:
            self._settings = settings

    def begin_dashboard_motion(self, label: str) -> str:
        owner = f"dashboard:{label}"
        with self._condition:
            self._reap_finished_viewer_locked()
            if self._owner is not None:
                raise ZCANException(f"Motion is busy: {self._owner}")
            self._owner = owner
            self._error = None
        return owner

    def end_dashboard_motion(self, owner: str) -> None:
        with self._condition:
            if self._owner == owner:
                self._owner = None
                self._condition.notify_all()

    def begin_drag(self, joint: str, sequence: int) -> dict[str, Any]:
        canonical = normalize_joint_name(joint)
        resolve_joint(canonical, self.hand)
        feedback = self.controller.get_latest_joint_feedback(canonical, self.hand)
        if feedback is None:
            raise ZCANException(f"No live feedback available for {self.hand} {joint}")
        if not self.controller.is_connected or not self.controller.is_receiving:
            raise ZCANException("Connect and start feedback before dragging a joint")
        self._require_fresh_feedback(canonical)

        with self._condition:
            self._reap_finished_viewer_locked()
            if sequence <= self._last_sequence:
                raise ValueError("Stale viewer drag sequence")
            if self._owner is not None:
                raise ZCANException(f"Motion is busy: {self._owner}")
            self._owner = f"viewer:{canonical}"
            self._joint = canonical
            self._target = self._clamp_angle(feedback.angle)
            self._last_sequence = sequence
            self._released = False
            self._cancelled = False
            self._release_started_at = None
            self._last_activity_at = time.monotonic()
            self._error = None
            settings = self._settings
            self._apply_guard(settings)
            self._thread = threading.Thread(
                target=self._run_drag,
                args=(canonical, settings),
                name=f"DexHandViewerDrag-{canonical}",
                daemon=True,
            )
            try:
                self._thread.start()
            except Exception:
                self._clear_viewer_owner_locked()
                raise
            return self._status_locked()

    def update_drag(self, joint: str, target_deg: float, sequence: int) -> dict[str, Any]:
        return self._set_drag_target(joint, target_deg, sequence, released=False)

    def end_drag(self, joint: str, target_deg: float, sequence: int) -> dict[str, Any]:
        return self._set_drag_target(joint, target_deg, sequence, released=True)

    def cancel_drag(self, joint: str, sequence: int) -> dict[str, Any]:
        canonical = normalize_joint_name(joint)
        with self._condition:
            self._validate_active_drag(canonical, sequence)
            self._last_sequence = sequence
            self._cancelled = True
            self._last_activity_at = time.monotonic()
            self._condition.notify_all()
            return self._status_locked()

    def cancel_all(self, reason: str | None = None) -> None:
        with self._condition:
            if self._owner is not None and self._owner.startswith("viewer:"):
                self._cancelled = True
                if reason:
                    self._error = reason
                self._condition.notify_all()

    def wait_for_idle(self, timeout: float = 1.0) -> None:
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return self._status_locked()

    def _set_drag_target(
        self,
        joint: str,
        target_deg: float,
        sequence: int,
        released: bool,
    ) -> dict[str, Any]:
        canonical = normalize_joint_name(joint)
        target = self._clamp_angle(float(target_deg))
        with self._condition:
            self._validate_active_drag(canonical, sequence)
            self._last_sequence = sequence
            self._target = target
            self._last_activity_at = time.monotonic()
            if released:
                self._released = True
                self._release_started_at = time.monotonic()
            self._condition.notify_all()
            status = self._status_locked()
        if self._target_callback is not None:
            self._target_callback(joint, target)
        return status

    def _validate_active_drag(self, canonical: str, sequence: int) -> None:
        if sequence <= self._last_sequence:
            raise ValueError("Stale viewer drag sequence")
        if self._owner != f"viewer:{canonical}" or self._joint != canonical:
            raise ZCANException("No matching viewer drag is active")

    def _run_drag(self, joint: str, settings: ViewerMotionSettings) -> None:
        interval = 1.0 / INTERACTIVE_UPDATE_HZ
        feedback = self.controller.get_latest_joint_feedback(joint, self.hand)
        last_command = feedback.angle if feedback is not None else 0.0
        try:
            while True:
                iteration_started = time.monotonic()
                with self._condition:
                    if self._cancelled:
                        return
                    desired = float(self._target if self._target is not None else last_command)
                    released = self._released
                    release_started_at = self._release_started_at
                    last_activity_at = self._last_activity_at

                if (
                    not released
                    and last_activity_at is not None
                    and time.monotonic() - last_activity_at > settings.command_lease_seconds
                ):
                    return

                if not self.controller.is_connected or not self.controller.is_receiving:
                    raise ZCANException("DexHand disconnected during viewer drag")
                feedback = self.controller.get_latest_joint_feedback(joint, self.hand)
                if feedback is None:
                    raise ZCANException(f"Live feedback was lost for {self.hand} {joint}")
                self._require_fresh_feedback(joint)

                if released and abs(feedback.angle - desired) <= TARGET_TOLERANCE_DEGREES:
                    return
                if (
                    released
                    and release_started_at is not None
                    and time.monotonic() - release_started_at > RELEASE_TIMEOUT_SECONDS
                ):
                    raise ZCANException(
                        f"Timed out waiting for {joint} to reach {desired:.2f} degrees"
                    )

                max_step = settings.velocity_degrees_per_second / INTERACTIVE_UPDATE_HZ
                candidate = _move_toward(last_command, desired, max_step)
                lookahead = min(
                    settings.safety_guard_degrees,
                    max(3.0, settings.velocity_degrees_per_second * 0.18),
                )
                candidate = max(
                    feedback.angle - lookahead,
                    min(feedback.angle + lookahead, candidate),
                )
                candidate = self._clamp_angle(candidate)
                if abs(candidate - last_command) >= 0.05:
                    self.controller.send_named_joint_command(
                        joint_name=joint,
                        angle=candidate,
                        hand=self.hand,
                        control_mode=settings.control_mode,
                        speed=15000,
                        current=settings.current,
                    )
                    last_command = candidate

                elapsed = time.monotonic() - iteration_started
                with self._condition:
                    self._condition.wait(timeout=max(0.0, interval - elapsed))
        except Exception as exc:
            with self._condition:
                self._error = str(exc)
        finally:
            with self._condition:
                if self._owner == f"viewer:{joint}":
                    self._clear_viewer_owner_locked()
                    self._condition.notify_all()

    def _require_fresh_feedback(self, joint: str) -> None:
        timestamp_getter = getattr(self.controller, "get_latest_feedback_timestamp", None)
        if timestamp_getter is None:
            return
        address = resolve_joint(joint, self.hand)
        received_at = timestamp_getter(address.board_id)
        if received_at is None or time.monotonic() - received_at > FEEDBACK_STALE_SECONDS:
            raise ZCANException(f"Live feedback is stale for {self.hand} {joint}")

    def _apply_guard(self, settings: ViewerMotionSettings) -> None:
        if self.controller.config.motion_max_angle_delta != settings.safety_guard_degrees:
            self.controller.config = replace(
                self.controller.config,
                motion_max_angle_delta=settings.safety_guard_degrees,
            )

    def _status_locked(self) -> dict[str, Any]:
        self._reap_finished_viewer_locked()
        return {
            "busy": self._owner is not None,
            "owner": self._owner,
            "joint": self._joint,
            "target_deg": self._target,
            "error": self._error,
        }

    def _reap_finished_viewer_locked(self) -> None:
        if (
            self._owner is not None
            and self._owner.startswith("viewer:")
            and (self._thread is None or not self._thread.is_alive())
        ):
            self._clear_viewer_owner_locked()

    def _clear_viewer_owner_locked(self) -> None:
        self._owner = None
        self._joint = None
        self._target = None
        self._released = False
        self._cancelled = False
        self._release_started_at = None
        self._last_activity_at = None
        self._thread = None

    @staticmethod
    def _clamp_angle(value: float) -> float:
        return max(JOINT_MIN_DEGREES, min(JOINT_MAX_DEGREES, value))


class ViewerControlService:
    """Turns bridge requests into controller state reads and coordinated motion."""

    def __init__(
        self,
        controller: Any,
        hand: str,
        joints: tuple[str, ...],
        target_callback: Callable[[str, float], None] | None = None,
        staged_actions: StagedActionCoordinator | None = None,
    ) -> None:
        self.controller = controller
        self.hand = hand
        self.joints = joints
        self._viewer_joint_by_canonical = {
            normalize_joint_name(joint): joint for joint in joints
        }
        self.motion = ViewerMotionCoordinator(controller, hand, target_callback)
        self.staged_actions = staged_actions

    def set_settings(self, settings: ViewerMotionSettings) -> None:
        self.motion.set_settings(settings)

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        method = str(request.get("method", ""))
        params = request.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("Viewer bridge params must be an object")
        if method == "get_state":
            return self.get_state()
        if method == "begin_drag":
            return self.motion.begin_drag(str(params["joint"]), int(params["sequence"]))
        if method == "update_drag":
            return self.motion.update_drag(
                str(params["joint"]), float(params["target_deg"]), int(params["sequence"])
            )
        if method == "end_drag":
            return self.motion.end_drag(
                str(params["joint"]), float(params["target_deg"]), int(params["sequence"])
            )
        if method == "cancel_drag":
            return self.motion.cancel_drag(str(params["joint"]), int(params["sequence"]))
        if method == "stage_target":
            return self._stage_result(
                self._require_staged_actions().upsert(
                    str(params["joint"]), float(params["target_deg"]), self.hand, "viewer"
                )
            )
        if method == "remove_staged_target":
            self._require_staged_actions().remove(str(params["joint"]), "viewer")
            return self._stage_result()
        if method == "clear_staged_action":
            self._require_staged_actions().clear("viewer")
            return self._stage_result()
        if method == "run_staged_action":
            staged = self._require_staged_actions()
            staged.start(
                self.controller,
                self.hand,
                initiator="viewer",
                viewer_motion=self.motion,
            )
            return self._stage_result()
        if method == "stop_staged_action":
            self._require_staged_actions().stop("user_stop")
            return self._stage_result()
        raise ValueError(f"Unknown viewer bridge method: {method}")

    def get_state(self) -> dict[str, Any]:
        motion = self.motion.snapshot()
        active_joint = motion["joint"]
        joints: dict[str, dict[str, Any]] = {}
        newest_timestamp: float | None = None
        timestamp_getter = getattr(self.controller, "get_latest_feedback_timestamp", None)
        for joint in self.joints:
            feedback = self.controller.get_latest_joint_feedback(joint, self.hand)
            address = resolve_joint(joint, self.hand)
            received_at = timestamp_getter(address.board_id) if timestamp_getter else None
            if received_at is not None:
                newest_timestamp = max(newest_timestamp or received_at, received_at)
            joints[joint] = {
                "measured_deg": feedback.angle if feedback is not None else None,
                "target_deg": motion["target_deg"] if normalize_joint_name(joint) == active_joint else None,
                "status": "moving" if normalize_joint_name(joint) == active_joint else "measured",
            }
        return {
            "hand": self.hand,
            "connected": bool(self.controller.is_connected),
            "receiving": bool(self.controller.is_receiving),
            "feedback_timestamp": newest_timestamp,
            "busy": motion["busy"],
            "owner": motion["owner"],
            "error": motion["error"],
            "joints": joints,
            "staged_action": (
                self._viewer_staged_state()
                if self.staged_actions is not None
                else None
            ),
        }

    def close(self, reason: str = "3D viewer closed") -> None:
        if self.staged_actions is not None:
            self.staged_actions.stop_viewer_run()
        self.motion.cancel_all(reason)
        self.motion.wait_for_idle()

    def _require_staged_actions(self) -> StagedActionCoordinator:
        if self.staged_actions is None:
            raise ZCANException("Staged actions are unavailable in this viewer session")
        return self.staged_actions

    def _stage_result(self, _ignored: Any = None) -> dict[str, Any]:
        self._require_staged_actions()
        return {"staged_action": self._viewer_staged_state()}

    def _viewer_staged_state(self) -> dict[str, Any]:
        staged = self._require_staged_actions().state(self.controller, self.hand)
        return {
            **staged,
            "targets": [
                {
                    **entry,
                    "joint": self._viewer_joint_by_canonical.get(
                        normalize_joint_name(entry["joint"]), entry["joint"]
                    ),
                }
                for entry in staged["targets"]
            ],
        }


def _move_toward(current: float, target: float, maximum_delta: float) -> float:
    delta = target - current
    if abs(delta) <= maximum_delta:
        return target
    return current + maximum_delta * (1.0 if delta > 0 else -1.0)
