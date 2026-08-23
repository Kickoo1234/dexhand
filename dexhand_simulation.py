"""Software-only DexHand controller for GUI and workflow development."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Optional

from dexhand_controller import DexHandConnectionConfig, MotionCommandRecord
from dexhand_protocol import (
    CONFIG_RESPONSE_BASE,
    DEFAULT_MOTOR_CURRENT,
    DEFAULT_MOTOR_SPEED,
    MOTION_FEEDBACK_BASE,
    BoardFeedback,
    BroadcastCommandPreview,
    CanFdFrame,
    ClearErrorResult,
    DexHandEvent,
    FeedbackConfigResult,
    HandProbeResult,
    MotorCommandPreview,
    MotorFeedback,
    TouchFeedback,
    all_joint_names,
    board_ids_for_hand,
    preview_named_joint_command as build_named_joint_command_preview,
    preview_broadcast_joint_command,
    preview_joint_command,
    preview_motor_command,
    resolve_joint,
)
from dexhand_transport import ZCANException


@dataclass(frozen=True)
class SimulationConfig:
    touch_contact_angle: float = 55.0
    touch_normal_force: float = 1.2
    touch_tangential_force: float = 0.2
    feedback_period_seconds: float = 0.1


class SimulatedDexHandController:
    """Drop-in controller for development without ZLG hardware."""

    def __init__(
        self,
        config: Optional[DexHandConnectionConfig] = None,
        simulation: Optional[SimulationConfig] = None,
    ) -> None:
        self.config = config or DexHandConnectionConfig()
        self.simulation = simulation or SimulationConfig()
        self._connected = False
        self._receiving = False
        self._receive_thread: Optional[threading.Thread] = None
        self._receive_stop = threading.Event()
        self._event_queue: queue.Queue[DexHandEvent] = queue.Queue()
        self._last_receive_error: Optional[Exception] = None
        self._state_lock = threading.Lock()
        self._latest_feedback = {
            board_id: _make_feedback(board_id, 0.0, 0.0)
            for hand in ("left", "right")
            for board_ids in board_ids_for_hand(hand).values()
            for board_id in board_ids
        }
        self._latest_feedback_at: dict[int, float] = {}
        self._last_motion_commands: dict[int, MotionCommandRecord] = {}

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def is_receiving(self) -> bool:
        return self._receiving and self._receive_thread is not None and self._receive_thread.is_alive()

    @property
    def last_receive_error(self) -> Optional[Exception]:
        return self._last_receive_error

    def connect(self) -> None:
        self._connected = True

    def close(self) -> None:
        self.stop_background_receive()
        self._connected = False

    def reconnect(
        self,
        attempts: int = 3,
        delay_seconds: float = 1.0,
        restart_receive: bool = True,
    ) -> None:
        was_receiving = self.is_receiving
        self.close()
        self.connect()
        if restart_receive and was_receiving:
            self.start_background_receive()

    def read_firmware(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.5,
    ) -> dict[str, dict[int, int]]:
        self._require_connected()
        return {
            side: {board_id: 0x62DA for board_id in board_ids}
            for side, board_ids in board_ids_for_hand(hand).items()
        }

    def probe_hand(self, seconds: float = 0.25) -> HandProbeResult:
        self._require_connected()
        versions = self.read_firmware("left")
        return HandProbeResult(
            frames_seen=6,
            unique_can_ids=tuple(CONFIG_RESPONSE_BASE + board_id for board_id in versions["left"]),
            probable_hand="left",
            firmware_versions={"left": versions["left"], "right": {}},
            sampled_frames=(),
        )

    def enable_feedback(
        self,
        hand: str = "left",
        mode: str = "periodic",
        period_ms: int = 100,
        timeout_seconds: float = 0.5,
    ) -> list[FeedbackConfigResult]:
        self._require_connected()
        return [
            FeedbackConfigResult(
                board_id=board_id,
                sent=True,
                acknowledged=True,
                response=CanFdFrame(CONFIG_RESPONSE_BASE + board_id, bytes([0x03, 0x74, 0x01])),
            )
            for board_id in _flatten_board_ids(hand)
        ]

    def disable_feedback(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.5,
    ) -> list[FeedbackConfigResult]:
        self._require_connected()
        return [
            FeedbackConfigResult(board_id=board_id, sent=True, acknowledged=True)
            for board_id in _flatten_board_ids(hand)
        ]

    def clear_errors(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.5,
    ) -> list[ClearErrorResult]:
        self._require_connected()
        return [
            ClearErrorResult(board_id=board_id, sent=True, acknowledged=True)
            for board_id in _flatten_board_ids(hand)
        ]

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
        feedback = self.get_latest_feedback(address.board_id)
        peer_angle = 0.0
        if feedback is not None:
            peer_angle = feedback.motor2.angle if address.motor_number == 1 else feedback.motor1.angle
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
    ):
        address = resolve_joint(joint_name, hand)
        feedback = self.get_latest_feedback(address.board_id)
        if feedback is None:
            raise ZCANException(f"No live feedback available for board 0x{address.board_id:02X}")
        motor1_angle = angle if address.motor_number == 1 else feedback.motor1.angle
        motor2_angle = angle if address.motor_number == 2 else feedback.motor2.angle
        preview = self.preview_joint_command(
            board_id=address.board_id,
            control_mode=control_mode,
            motor_enable=address.motor_enable,
            motor1_angle=motor1_angle,
            motor2_angle=motor2_angle,
            motor1_speed=speed,
            motor2_speed=speed,
            motor1_current=current,
            motor2_current=current,
        )
        self.send_previewed_motor_command(preview)
        return preview

    def send_previewed_motor_command(self, preview: MotorCommandPreview) -> None:
        self._require_motion_ready()
        feedback = self.get_latest_feedback(preview.board_id)
        if feedback is None:
            raise ZCANException(f"No live feedback available for board 0x{preview.board_id:02X}")
        if preview.motor1_current > self.config.motion_max_current or preview.motor2_current > self.config.motion_max_current:
            raise ZCANException("Motion current exceeds configured safety limit")
        motor1_angle = preview.motor1_target_angle if preview.motor1_target_angle is not None else feedback.motor1.angle
        motor2_angle = preview.motor2_target_angle if preview.motor2_target_angle is not None else feedback.motor2.angle
        self._set_board_angles(preview.board_id, motor1_angle, motor2_angle)
        with self._state_lock:
            self._last_motion_commands[preview.board_id] = MotionCommandRecord(
                preview=preview,
                sent_at=time.monotonic(),
            )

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
            self._require_motion_ready()
            if current > self.config.motion_max_current:
                raise ZCANException("Motion current exceeds configured safety limit")
            peer_angles = {
                joint: self.get_latest_joint_feedback(joint, hand).angle  # type: ignore[union-attr]
                for joint in all_joint_names()
            }
            preview = preview_broadcast_joint_command(
                target_angles=stage_angles,
                hand=hand,
                control_mode=control_mode,
                speeds={joint: firmware_speed for joint in stage_angles},
                currents={joint: current for joint in stage_angles},
                peer_angles=peer_angles,
                tx_flags=self.config.tx_flags,
            )
            board_angles: dict[int, list[float]] = {}
            for joint, angle in stage_angles.items():
                address = resolve_joint(joint, hand)
                feedback = self.get_latest_feedback(address.board_id)
                if feedback is None:
                    raise ZCANException(f"No live feedback available for board 0x{address.board_id:02X}")
                angles = board_angles.setdefault(
                    address.board_id,
                    [feedback.motor1.angle, feedback.motor2.angle],
                )
                angles[address.motor_number - 1] = angle
            for board_id, (motor1_angle, motor2_angle) in board_angles.items():
                self._set_board_angles(board_id, motor1_angle, motor2_angle)
                with self._state_lock:
                    self._last_motion_commands[board_id] = MotionCommandRecord(
                        preview=preview,
                        sent_at=time.monotonic(),
                    )
            return [preview]

        previews: list[MotorCommandPreview | BroadcastCommandPreview] = []
        board_targets: dict[int, dict[int, float]] = {}
        for joint, angle in stage_angles.items():
            address = resolve_joint(joint, hand)
            board_targets.setdefault(address.board_id, {})[address.motor_number] = angle
        for board_id, motors in sorted(board_targets.items()):
            feedback = self.get_latest_feedback(board_id)
            if feedback is None:
                raise ZCANException(f"No live feedback available for board 0x{board_id:02X}")
            preview = self.preview_joint_command(
                board_id=board_id,
                control_mode=control_mode,
                motor_enable=(0x01 if 1 in motors else 0) | (0x02 if 2 in motors else 0),
                motor1_angle=motors.get(1, feedback.motor1.angle),
                motor2_angle=motors.get(2, feedback.motor2.angle),
                motor1_speed=firmware_speed,
                motor2_speed=firmware_speed,
                motor1_current=current,
                motor2_current=current,
            )
            self.send_previewed_motor_command(preview)
            previews.append(preview)
        return previews

    def send_joint_trajectory(self, *args, **kwargs):
        from dexhand_trajectory import execute_trajectory, make_linear_move_plan

        targets = dict(kwargs.pop("targets", args[0] if args else {}))
        hand = kwargs.pop("hand", "left")
        velocity = kwargs.pop("velocity_degrees_per_second", 25.0)
        starts = {
            joint: self.get_latest_joint_feedback(joint, hand).angle  # type: ignore[union-attr]
            for joint in targets
        }
        max_delta = max(abs(targets[joint] - starts[joint]) for joint in targets) if targets else 0.0
        if max_delta == 0:
            return []
        plan = make_linear_move_plan(
            starts,
            targets,
            duration_seconds=max_delta / velocity,
            interpolation="cubic",
            update_hz=kwargs.pop("update_hz", 50.0),
        )
        return execute_trajectory(
            self,
            plan,
            hand=hand,
            control_mode=kwargs.pop("control_mode", "impedance_grasp"),
            firmware_speed=kwargs.pop("firmware_speed", DEFAULT_MOTOR_SPEED),
            current=kwargs.pop("current", DEFAULT_MOTOR_CURRENT),
            use_broadcast=kwargs.pop("use_broadcast", False),
            cancel_event=kwargs.pop("cancel_event", None),
        )

    def relax_boards(self, board_ids) -> list[MotorCommandPreview]:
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

    def get_latest_joint_feedback(self, joint_name: str, hand: str = "left") -> Optional[MotorFeedback]:
        address = resolve_joint(joint_name, hand)
        feedback = self.get_latest_feedback(address.board_id)
        if feedback is None:
            return None
        return feedback.motor1 if address.motor_number == 1 else feedback.motor2

    def get_latest_feedback(self, board_id: int) -> Optional[BoardFeedback]:
        with self._state_lock:
            return self._latest_feedback.get(board_id)

    def get_all_latest_feedback(self) -> dict[int, BoardFeedback]:
        with self._state_lock:
            return dict(self._latest_feedback)

    def get_latest_feedback_timestamp(self, board_id: int) -> Optional[float]:
        with self._state_lock:
            return self._latest_feedback_at.get(board_id)

    def get_latest_feedback_frame(self, board_id: int) -> Optional[CanFdFrame]:
        return None

    def get_last_motion_command(self, board_id: int) -> Optional[MotionCommandRecord]:
        with self._state_lock:
            return self._last_motion_commands.get(board_id)

    def start_background_receive(self, timeout_ms: int = 100, max_frames: int = 100, callback=None) -> None:
        self._require_connected()
        if self.is_receiving:
            return
        self._receive_stop.clear()
        self._receiving = True
        self._receive_thread = threading.Thread(target=self._receive_loop, daemon=True)
        self._receive_thread.start()

    def stop_background_receive(self, join_timeout: float = 1.0) -> None:
        self._receive_stop.set()
        self._receiving = False
        if self._receive_thread is not None:
            self._receive_thread.join(join_timeout)
            self._receive_thread = None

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

    def _receive_loop(self) -> None:
        while not self._receive_stop.is_set():
            for feedback in self.get_all_latest_feedback().values():
                self._queue_feedback_event(feedback)
            time.sleep(self.simulation.feedback_period_seconds)

    def _set_board_angles(self, board_id: int, motor1_angle: float, motor2_angle: float) -> None:
        feedback = _make_feedback(
            board_id,
            motor1_angle,
            motor2_angle,
            self._touch_for_angles(motor1_angle, motor2_angle),
        )
        with self._state_lock:
            self._latest_feedback[board_id] = feedback
            self._latest_feedback_at[board_id] = time.monotonic()
        self._queue_feedback_event(feedback)

    def _touch_for_angles(self, motor1_angle: float, motor2_angle: float) -> Optional[TouchFeedback]:
        if max(abs(motor1_angle), abs(motor2_angle)) < self.simulation.touch_contact_angle:
            return None
        return TouchFeedback(
            normal_force=self.simulation.touch_normal_force,
            tangential_force=self.simulation.touch_tangential_force,
            direction=0,
            proximity=100,
            temperature=25,
        )

    def _queue_feedback_event(self, feedback: BoardFeedback) -> None:
        with self._state_lock:
            self._latest_feedback_at[feedback.board_id] = time.monotonic()
        self._event_queue.put(
            DexHandEvent(
                frame=CanFdFrame(MOTION_FEEDBACK_BASE + feedback.board_id, b""),
                description=f"SIM feedback board=0x{feedback.board_id:02X}",
                received_at=time.time(),
                board_id=feedback.board_id,
                kind="feedback",
                feedback=feedback,
            )
        )

    def _require_connected(self) -> None:
        if not self.is_connected:
            raise ZCANException("SimulatedDexHandController is not connected")

    def _require_motion_ready(self) -> None:
        self._require_connected()
        if not self.is_receiving:
            raise ZCANException("Start background receive before sending motion commands")


def _make_feedback(
    board_id: int,
    motor1_angle: float,
    motor2_angle: float,
    touch: Optional[TouchFeedback] = None,
) -> BoardFeedback:
    return BoardFeedback(
        board_id=board_id,
        motor1=MotorFeedback(
            current=0,
            velocity=0,
            position=int(motor1_angle * 100),
            angle=motor1_angle,
        ),
        motor2=MotorFeedback(
            current=0,
            velocity=0,
            position=int(motor2_angle * 100),
            angle=motor2_angle,
        ),
        touch=touch,
    )


def _flatten_board_ids(hand: str) -> list[int]:
    return [
        board_id
        for board_ids in board_ids_for_hand(hand).values()
        for board_id in board_ids
    ]
