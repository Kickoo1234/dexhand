"""High-level guarded DexHand controller API."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from dexhand_protocol import (
    CANFD_BRS,
    DEFAULT_MOTOR_CURRENT,
    DEFAULT_MOTOR_SPEED,
    BoardFeedback,
    BroadcastCommandPreview,
    CanFdFrame,
    ClearErrorResult,
    DexHandEvent,
    FeedbackConfigResult,
    HandProbeResult,
    MotorFeedback,
    MotorCommandPreview,
    all_joint_names,
    build_event,
    describe_frame,
    preview_named_joint_command as build_named_joint_command_preview,
    preview_broadcast_joint_command,
    preview_joint_command,
    normalize_joint_name,
    preview_motor_command,
    resolve_joint,
)
from dexhand_transport import (
    DexHandCanFd,
    ZCANException,
    ZCAN_USBCANFD_200U,
    RECV_MERGE_ENABLED,
    default_dll_path,
)

LOGGER = logging.getLogger("dexhand")

FrameCallback = Callable[[CanFdFrame, str], None]
EventCallback = Callable[[DexHandEvent], None]


@dataclass(frozen=True)
class MotionCommandRecord:
    """The last command successfully transmitted for a physical board."""

    preview: MotorCommandPreview | BroadcastCommandPreview
    sent_at: float


@dataclass(frozen=True)
class DexHandConnectionConfig:
    dll_path: Path | str = field(default_factory=default_dll_path)
    device_type: int = ZCAN_USBCANFD_200U
    device_index: int = 0
    channel: int = 1
    tx_flags: int = CANFD_BRS
    transmit_type: int = 0
    tx_timeout_ms: Optional[int] = None
    recv_merge: str = RECV_MERGE_ENABLED
    motion_max_position_delta: int = 200
    motion_max_angle_delta: float = 10.0
    motion_max_current: int = 100


class DexHandController:
    """High-level safe API intended for GUI and application code.

    This wrapper intentionally exposes read/config/listen operations only. Motion
    commands should be added later behind explicit safety checks.
    """

    def __init__(self, config: DexHandConnectionConfig) -> None:
        self.config = config
        self._can: Optional[DexHandCanFd] = None
        self._receive_thread: Optional[threading.Thread] = None
        self._receive_stop = threading.Event()
        self._event_queue: queue.Queue[DexHandEvent] = queue.Queue()
        self._last_receive_error: Optional[Exception] = None
        self._state_lock = threading.Lock()
        self._latest_feedback: dict[int, BoardFeedback] = {}
        self._latest_feedback_at: dict[int, float] = {}
        self._latest_feedback_frames: dict[int, CanFdFrame] = {}
        self._last_motion_commands: dict[int, MotionCommandRecord] = {}

    @property
    def is_connected(self) -> bool:
        return self._can is not None and self._can.channel_handle is not None

    @property
    def is_receiving(self) -> bool:
        return self._receive_thread is not None and self._receive_thread.is_alive()

    @property
    def last_receive_error(self) -> Optional[Exception]:
        return self._last_receive_error

    def connect(self) -> None:
        if self.is_connected:
            return

        can = DexHandCanFd(
            dll_path=self.config.dll_path,
            device_type=self.config.device_type,
            device_index=self.config.device_index,
            channel_index=self.config.channel,
            tx_flags=self.config.tx_flags,
            transmit_type=self.config.transmit_type,
            tx_timeout_ms=self.config.tx_timeout_ms,
            recv_merge=self.config.recv_merge,
        )
        try:
            can.open()
        except Exception:
            can.close()
            raise
        self._can = can

    def close(self) -> None:
        self.stop_background_receive()
        if self._can is not None:
            self._can.close()
            self._can = None

    def reconnect(
        self,
        attempts: int = 3,
        delay_seconds: float = 1.0,
        restart_receive: bool = True,
    ) -> None:
        if attempts <= 0:
            raise ValueError("attempts must be positive")

        was_receiving = self.is_receiving
        last_error: Optional[Exception] = None
        self.close()
        for attempt in range(1, attempts + 1):
            try:
                self.connect()
                if restart_receive and was_receiving:
                    self.start_background_receive()
                return
            except Exception as exc:
                last_error = exc
                LOGGER.warning("Reconnect attempt %s/%s failed: %s", attempt, attempts, exc)
                self.close()
                if attempt < attempts:
                    time.sleep(delay_seconds)
        raise ZCANException(f"Reconnect failed after {attempts} attempts: {last_error}")

    def __enter__(self) -> "DexHandController":
        self.connect()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def read_firmware(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.5,
    ) -> dict[str, dict[int, int]]:
        self._require_no_background_receive("read_firmware")
        can = self._require_connection()
        versions, _frames = can.read_firmware_versions(
            hand=hand,
            timeout_seconds=timeout_seconds,
        )
        return versions

    def probe_hand(self, seconds: float = 0.25) -> HandProbeResult:
        """Safely identify responding left/right boards before feedback starts."""
        self._require_no_background_receive("probe_hand")
        return self._require_connection().probe_hand(seconds=seconds)

    def enable_feedback(
        self,
        hand: str = "left",
        mode: str = "periodic",
        period_ms: int = 100,
        timeout_seconds: float = 0.5,
    ) -> list[FeedbackConfigResult]:
        self._require_no_background_receive("enable_feedback")
        can = self._require_connection()
        return can.set_feedback_mode(
            hand=hand,
            mode=mode,
            period_ms=period_ms,
            enable=True,
            timeout_seconds=timeout_seconds,
        )

    def disable_feedback(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.5,
    ) -> list[FeedbackConfigResult]:
        self._require_no_background_receive("disable_feedback")
        can = self._require_connection()
        return can.set_feedback_mode(
            hand=hand,
            enable=False,
            timeout_seconds=timeout_seconds,
        )

    def clear_errors(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.5,
    ) -> list[ClearErrorResult]:
        self._require_no_background_receive("clear_errors")
        return self._require_connection().clear_errors(
            hand=hand,
            timeout_seconds=timeout_seconds,
        )

    def receive_frames(
        self,
        max_frames: int = 100,
        timeout_ms: int = 100,
    ) -> list[CanFdFrame]:
        self._require_no_background_receive("receive_frames")
        return self._require_connection().receive(
            max_frames=max_frames,
            timeout_ms=timeout_ms,
        )

    def listen_feedback(
        self,
        seconds: float,
        callback: FrameCallback,
        timeout_ms: int = 100,
    ) -> None:
        self._require_no_background_receive("listen_feedback")
        can = self._require_connection()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for frame in can.receive(max_frames=100, timeout_ms=timeout_ms):
                callback(frame, describe_frame(frame))

    def preview_motor_command(
        self,
        board_id: int,
        control_mode: str,
        motor_enable: int,
        motor1_pos: int,
        motor2_pos: int,
        motor1_speed: int,
        motor2_speed: int,
        motor1_current: int,
        motor2_current: int,
    ) -> MotorCommandPreview:
        return preview_motor_command(
            board_id=board_id,
            control_mode=control_mode,
            motor_enable=motor_enable,
            motor1_pos=motor1_pos,
            motor2_pos=motor2_pos,
            motor1_speed=motor1_speed,
            motor2_speed=motor2_speed,
            motor1_current=motor1_current,
            motor2_current=motor2_current,
            tx_flags=self.config.tx_flags,
        )

    def preview_joint_command(
        self,
        board_id: int,
        control_mode: str,
        motor_enable: int,
        motor1_angle: float,
        motor2_angle: float,
        motor1_speed: int,
        motor2_speed: int,
        motor1_current: int,
        motor2_current: int,
    ) -> MotorCommandPreview:
        return preview_joint_command(
            board_id=board_id,
            control_mode=control_mode,
            motor_enable=motor_enable,
            motor1_angle=motor1_angle,
            motor2_angle=motor2_angle,
            motor1_speed=motor1_speed,
            motor2_speed=motor2_speed,
            motor1_current=motor1_current,
            motor2_current=motor2_current,
            tx_flags=self.config.tx_flags,
        )

    def preview_named_joint_command(
        self,
        joint_name: str,
        angle: float,
        hand: str = "left",
        control_mode: str = "impedance_grasp",
        speed: int = DEFAULT_MOTOR_SPEED,
        current: int = DEFAULT_MOTOR_CURRENT,
    ) -> MotorCommandPreview:
        address = resolve_joint(joint_name, hand)
        peer_angle = 0.0
        feedback = self.get_latest_feedback(address.board_id)
        if feedback is not None:
            peer_angle = (
                feedback.motor2.angle
                if address.motor_number == 1
                else feedback.motor1.angle
            )
        return build_named_joint_command_preview(
            joint_name=joint_name,
            angle=angle,
            hand=hand,
            control_mode=control_mode,
            speed=speed,
            current=current,
            peer_angle=peer_angle,
            tx_flags=self.config.tx_flags,
        )

    def send_named_joint_command(
        self,
        joint_name: str,
        angle: float,
        hand: str = "left",
        control_mode: str = "impedance_grasp",
        speed: int = DEFAULT_MOTOR_SPEED,
        current: int = DEFAULT_MOTOR_CURRENT,
    ) -> MotorCommandPreview:
        preview = self.preview_named_joint_command(
            joint_name=joint_name,
            angle=angle,
            hand=hand,
            control_mode=control_mode,
            speed=speed,
            current=current,
        )
        self.send_previewed_motor_command(preview)
        return preview

    def send_joint_trajectory(
        self,
        targets: dict[str, float],
        hand: str = "left",
        control_mode: str = "impedance_grasp",
        velocity_degrees_per_second: float = 25.0,
        update_hz: float = 50.0,
        lookahead_seconds: float = 0.18,
        minimum_lookahead_degrees: float = 3.0,
        firmware_speed: int = DEFAULT_MOTOR_SPEED,
        current: int = DEFAULT_MOTOR_CURRENT,
        use_broadcast: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> list[MotorCommandPreview | BroadcastCommandPreview]:
        """Stream a named-joint trajectory using wrapper-level velocity control.

        The DexHand firmware speed field has not behaved like a reliable motion
        velocity in testing, so this method controls perceived speed by sending
        synchronized angle targets at a fixed update rate. The commanded target
        is kept slightly ahead of the virtual trajectory so the firmware does
        not settle at every tiny interpolation point.
        """
        if not targets:
            return []
        if velocity_degrees_per_second <= 0:
            raise ValueError("velocity_degrees_per_second must be positive")

        start_angles: dict[str, float] = {}
        for joint in targets:
            feedback = self.get_latest_joint_feedback(joint, hand)
            if feedback is None:
                raise ZCANException(f"No live feedback available for {hand} {joint}")
            start_angles[joint] = feedback.angle

        max_delta = max(abs(targets[joint] - start_angles[joint]) for joint in targets)
        if max_delta == 0:
            return []

        duration_seconds = max_delta / velocity_degrees_per_second
        lookahead_degrees = max(
            velocity_degrees_per_second * lookahead_seconds,
            min(minimum_lookahead_degrees, max_delta),
        )
        lookahead_seconds = lookahead_degrees / velocity_degrees_per_second

        from dexhand_trajectory import execute_trajectory, make_linear_move_plan

        plan = make_linear_move_plan(
            start_targets=start_angles,
            end_targets=dict(targets),
            duration_seconds=duration_seconds,
            interpolation="cubic",
            update_hz=update_hz,
            lookahead_seconds=lookahead_seconds,
        )
        return execute_trajectory(
            controller=self,
            plan=plan,
            hand=hand,
            control_mode=control_mode,
            firmware_speed=firmware_speed,
            current=current,
            use_broadcast=use_broadcast,
            cancel_event=cancel_event,
        )

    def relax_boards(self, board_ids: Iterable[int]) -> list[MotorCommandPreview]:
        """Apply the dashboard's proven board-level zero-torque command."""
        previews: list[MotorCommandPreview] = []
        for board_id in sorted(set(board_ids)):
            feedback = self.get_latest_feedback(board_id)
            if feedback is None:
                raise ZCANException(f"No live feedback available for board 0x{board_id:02X}")
            preview = self.preview_motor_command(
                board_id=board_id,
                control_mode="zero_torque",
                motor_enable=0x00,
                motor1_pos=feedback.motor1.position,
                motor2_pos=feedback.motor2.position,
                motor1_speed=0,
                motor2_speed=0,
                motor1_current=10,
                motor2_current=10,
            )
            self.send_previewed_motor_command(preview)
            previews.append(preview)
        return previews

    def get_latest_joint_feedback(
        self,
        joint_name: str,
        hand: str = "left",
    ) -> Optional[MotorFeedback]:
        address = resolve_joint(joint_name, hand)
        feedback = self.get_latest_feedback(address.board_id)
        if feedback is None:
            return None
        return feedback.motor1 if address.motor_number == 1 else feedback.motor2

    def run_joint_calibration(self, plan, csv_path=None):
        from dexhand_calibration import run_joint_step_calibration

        return run_joint_step_calibration(self, plan, csv_path=csv_path)

    def _send_joint_stage(
        self,
        stage_angles: dict[str, float],
        hand: str,
        control_mode: str,
        firmware_speed: int,
        current: int,
    ) -> list[MotorCommandPreview]:
        board_targets: dict[int, dict[str, object]] = {}
        for joint, angle in stage_angles.items():
            address = resolve_joint(joint, hand)
            board_target = board_targets.setdefault(
                address.board_id,
                {"motor1": None, "motor2": None, "enable": 0},
            )
            if address.motor_number == 1:
                board_target["motor1"] = angle
                board_target["enable"] = int(board_target["enable"]) | 0x01
            else:
                board_target["motor2"] = angle
                board_target["enable"] = int(board_target["enable"]) | 0x02

        previews: list[MotorCommandPreview] = []
        for board_id in sorted(board_targets):
            board_target = board_targets[board_id]
            feedback = self.get_latest_feedback(board_id)
            if feedback is None:
                raise ZCANException(f"No live feedback available for board 0x{board_id:02X}")
            motor1_enabled = board_target["motor1"] is not None
            motor2_enabled = board_target["motor2"] is not None
            motor1_angle = float(board_target["motor1"]) if motor1_enabled else 0.0
            motor2_angle = float(board_target["motor2"]) if motor2_enabled else 0.0
            preview = self.preview_joint_command(
                board_id=board_id,
                control_mode=control_mode,
                motor_enable=int(board_target["enable"]),
                motor1_angle=motor1_angle,
                motor2_angle=motor2_angle,
                motor1_speed=firmware_speed if motor1_enabled else 0,
                motor2_speed=firmware_speed if motor2_enabled else 0,
                motor1_current=current if motor1_enabled else 10,
                motor2_current=current if motor2_enabled else 10,
            )
            self.send_previewed_motor_command(preview)
            previews.append(preview)
        return previews

    def send_joint_stage(
        self,
        stage_angles: dict[str, float],
        hand: str = "left",
        control_mode: str = "impedance_grasp",
        firmware_speed: int = DEFAULT_MOTOR_SPEED,
        current: int = DEFAULT_MOTOR_CURRENT,
        use_broadcast: bool = False,
    ) -> list[MotorCommandPreview | BroadcastCommandPreview]:
        if use_broadcast:
            return [
                self._send_broadcast_joint_stage(
                    stage_angles=stage_angles,
                    hand=hand,
                    control_mode=control_mode,
                    firmware_speed=firmware_speed,
                    current=current,
                )
            ]
        return self._send_joint_stage(
            stage_angles=stage_angles,
            hand=hand,
            control_mode=control_mode,
            firmware_speed=firmware_speed,
            current=current,
        )

    def _send_broadcast_joint_stage(
        self,
        stage_angles: dict[str, float],
        hand: str,
        control_mode: str,
        firmware_speed: int,
        current: int,
    ) -> BroadcastCommandPreview:
        can = self._require_connection()
        if not self.is_receiving:
            raise ZCANException("Start background receive before sending motion commands")
        if current > self.config.motion_max_current:
            raise ZCANException(
                "Motion current exceeds configured safety limit: "
                f"current={current}mA, limit={self.config.motion_max_current}mA"
            )

        normalized_stage_angles = {
            normalize_joint_name(joint): angle for joint, angle in stage_angles.items()
        }
        peer_angles: dict[str, float] = {}
        for joint, target_angle in normalized_stage_angles.items():
            address = resolve_joint(joint, hand)
            feedback = self.get_latest_feedback(address.board_id)
            if feedback is None:
                raise ZCANException(f"No live feedback available for board 0x{address.board_id:02X}")
            motor_feedback = feedback.motor1 if address.motor_number == 1 else feedback.motor2
            delta = abs(target_angle - motor_feedback.angle)
            if delta > self.config.motion_max_angle_delta:
                raise ZCANException(
                    "Motion target too far from live feedback: "
                    f"{joint} angle_delta={delta:.2f}, "
                    f"limit={self.config.motion_max_angle_delta:.2f} deg"
                )

        # Fill all peers from live feedback so disabled motors are not assigned
        # zero positions in the broadcast payload.
        for joint_name in all_joint_names():
            address = resolve_joint(joint_name, hand)
            feedback = self.get_latest_feedback(address.board_id)
            if feedback is None:
                continue
            peer_angles[joint_name] = (
                feedback.motor1.angle if address.motor_number == 1 else feedback.motor2.angle
            )

        speed_map = {joint: firmware_speed for joint in normalized_stage_angles}
        current_map = {joint: current for joint in normalized_stage_angles}
        preview = preview_broadcast_joint_command(
            target_angles=normalized_stage_angles,
            hand=hand,
            control_mode=control_mode,
            speeds=speed_map,
            currents=current_map,
            peer_angles=peer_angles,
            tx_flags=self.config.tx_flags,
        )
        can.transmit(preview.frame)
        self._record_motion_command(preview)
        return preview

    def send_previewed_motor_command(self, preview: MotorCommandPreview) -> None:
        can = self._require_connection()
        if not self.is_receiving:
            raise ZCANException("Start background receive before sending motion commands")
        feedback = self.get_latest_feedback(preview.board_id)
        if feedback is None:
            raise ZCANException(
                f"No live feedback available for board 0x{preview.board_id:02X}; "
                "refusing to send motion command"
            )
        if preview.motor1_target_angle is not None or preview.motor2_target_angle is not None:
            delta1 = (
                abs(preview.motor1_target_angle - feedback.motor1.angle)
                if preview.motor1_target_angle is not None
                else 0.0
            )
            delta2 = (
                abs(preview.motor2_target_angle - feedback.motor2.angle)
                if preview.motor2_target_angle is not None
                else 0.0
            )
            if delta1 > self.config.motion_max_angle_delta or delta2 > self.config.motion_max_angle_delta:
                raise ZCANException(
                    "Motion target too far from live feedback: "
                    f"angle_delta1={delta1:.2f}, angle_delta2={delta2:.2f}, "
                    f"limit={self.config.motion_max_angle_delta:.2f} deg"
                )
        else:
            delta1 = abs(preview.motor1_pos - feedback.motor1.position)
            delta2 = abs(preview.motor2_pos - feedback.motor2.position)
            if delta1 > self.config.motion_max_position_delta or delta2 > self.config.motion_max_position_delta:
                raise ZCANException(
                    "Motion target too far from live feedback: "
                    f"delta1={delta1}, delta2={delta2}, "
                    f"limit={self.config.motion_max_position_delta}"
                )
        if (
            preview.motor1_current > self.config.motion_max_current
            or preview.motor2_current > self.config.motion_max_current
        ):
            raise ZCANException(
                "Motion current exceeds configured safety limit: "
                f"m1={preview.motor1_current}mA, m2={preview.motor2_current}mA, "
                f"limit={self.config.motion_max_current}mA"
            )
        can.transmit(preview.frame)
        self._record_motion_command(preview)

    def start_background_receive(
        self,
        timeout_ms: int = 100,
        max_frames: int = 100,
        callback: Optional[EventCallback] = None,
    ) -> None:
        self._require_connection()
        if self.is_receiving:
            return

        self._last_receive_error = None
        self._receive_stop.clear()
        self._receive_thread = threading.Thread(
            target=self._receive_loop,
            args=(timeout_ms, max_frames, callback),
            name="DexHandReceiveThread",
            daemon=True,
        )
        self._receive_thread.start()

    def stop_background_receive(self, join_timeout: float = 1.0) -> None:
        if self._receive_thread is None:
            return
        self._receive_stop.set()
        self._receive_thread.join(join_timeout)
        if not self._receive_thread.is_alive():
            self._receive_thread = None

    def get_event(self, timeout: Optional[float] = None) -> Optional[DexHandEvent]:
        try:
            return self._event_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain_events(self, max_events: Optional[int] = None) -> list[DexHandEvent]:
        events: list[DexHandEvent] = []
        while max_events is None or len(events) < max_events:
            try:
                events.append(self._event_queue.get_nowait())
            except queue.Empty:
                break
        return events

    def clear_events(self) -> None:
        self.drain_events()

    def get_latest_feedback(self, board_id: int) -> Optional[BoardFeedback]:
        with self._state_lock:
            return self._latest_feedback.get(board_id)

    def get_all_latest_feedback(self) -> dict[int, BoardFeedback]:
        with self._state_lock:
            return dict(self._latest_feedback)

    def get_latest_feedback_timestamp(self, board_id: int) -> Optional[float]:
        """Return the monotonic receipt time for a board's newest feedback."""
        with self._state_lock:
            return self._latest_feedback_at.get(board_id)

    def get_latest_feedback_frame(self, board_id: int) -> Optional[CanFdFrame]:
        """Return the raw CAN-FD frame backing a board's newest feedback."""
        with self._state_lock:
            return self._latest_feedback_frames.get(board_id)

    def get_last_motion_command(self, board_id: int) -> Optional[MotionCommandRecord]:
        """Return the newest command actually transmitted for ``board_id``."""
        with self._state_lock:
            return self._last_motion_commands.get(board_id)

    def _record_motion_command(
        self,
        preview: MotorCommandPreview | BroadcastCommandPreview,
    ) -> None:
        record = MotionCommandRecord(preview=preview, sent_at=time.monotonic())
        if isinstance(preview, MotorCommandPreview):
            board_ids = (preview.board_id,)
        else:
            board_ids = tuple(
                {
                    resolve_joint(joint, preview.hand).board_id
                    for joint in preview.enabled_joints
                }
            )
        with self._state_lock:
            for board_id in board_ids:
                self._last_motion_commands[board_id] = record

    def _receive_loop(
        self,
        timeout_ms: int,
        max_frames: int,
        callback: Optional[EventCallback],
    ) -> None:
        try:
            while not self._receive_stop.is_set():
                can = self._require_connection()
                for frame in can.receive(max_frames=max_frames, timeout_ms=timeout_ms):
                    event = build_event(frame)
                    if event.feedback is not None and event.board_id is not None:
                        with self._state_lock:
                            self._latest_feedback[event.board_id] = event.feedback
                            self._latest_feedback_at[event.board_id] = time.monotonic()
                            self._latest_feedback_frames[event.board_id] = frame
                    self._event_queue.put(event)
                    if callback is not None:
                        callback(event)
        except Exception as exc:
            self._last_receive_error = exc
            LOGGER.exception("Background receive loop stopped after error")
            self._receive_stop.set()

    def _require_connection(self) -> DexHandCanFd:
        if self._can is None or not self.is_connected:
            raise ZCANException("DexHandController is not connected")
        return self._can

    def _require_no_background_receive(self, operation: str) -> None:
        if self.is_receiving:
            raise ZCANException(
                f"Stop background receive before calling {operation}; "
                "otherwise command responses can be consumed by the receive thread."
            )


