"""DexHand021 CAN-FD protocol constants, data models, and frame codecs."""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from typing import Iterable, Optional

# CAN-FD mode and ZLG channel defaults used by the transport.
TYPE_CAN = 0
TYPE_CANFD = 1
CANFD_BRS = 0x01
CANFD_ABIT_1M = "1000000"
CANFD_DBIT_5M = "5000000"
CANFD_STANDARD_ISO = "0"
RECV_MERGE_ENABLED = "0"
INTERNAL_RESISTANCE_ENABLED = "1"

# DexHand CAN-FD protocol constants. Confirmed by DexRobot/pyzlg_dexhand and
# the DexHand021 SDK guide supplied with this project.
COMMAND_READ = 0x01
COMMAND_WRITE = 0x02
CONFIG_COMMAND_BASE = 0x00
CONFIG_RESPONSE_BASE = 0x80
MOTION_COMMAND_BASE = 0x100
MOTION_FEEDBACK_BASE = 0x180
ERROR_MESSAGE_BASE = 0x600
BROADCAST_FRAME_ID = 0x100
LEFT_HAND_BASE_ID = 0x01
RIGHT_HAND_BASE_ID = 0x07
NUM_BOARDS_PER_HAND = 6
MEMORY_ADDRESS_FIRMWARE_VERSION = 0x02
FEEDBACK_CONFIG_PREFIX = 0x03
FEEDBACK_CONFIG_COMMAND = 0x74
CLEAR_ERROR_COMMAND = 0xA4
CONTROL_MODE_ZERO_TORQUE = 0x00
CONTROL_MODE_CURRENT = 0x11
CONTROL_MODE_SPEED = 0x22
CONTROL_MODE_HALL_POSITION = 0x33
CONTROL_MODE_CASCADED_PID = 0x44
CONTROL_MODE_PROTECT_HALL_POSITION = 0x55
CONTROL_MODE_MIT_TORQUE = 0x66
CONTROL_MODE_IMPEDANCE_GRASP = 0x77
CONTROL_MODES = {
    "zero_torque": CONTROL_MODE_ZERO_TORQUE,
    "current": CONTROL_MODE_CURRENT,
    "speed": CONTROL_MODE_SPEED,
    "hall_position": CONTROL_MODE_HALL_POSITION,
    "cascaded_pid": CONTROL_MODE_CASCADED_PID,
    "protect_hall_position": CONTROL_MODE_PROTECT_HALL_POSITION,
    "mit_torque": CONTROL_MODE_MIT_TORQUE,
    "impedance_grasp": CONTROL_MODE_IMPEDANCE_GRASP,
}
FEEDBACK_MODES = {
    "periodic": 0x01,
    "query": 0x02,
    "on-change": 0x03,
}
DEFAULT_MOTOR_SPEED = 15000
DEFAULT_MOTOR_CURRENT = 20
FEEDBACK_BASIC_LENGTH = 16
FEEDBACK_TOUCH_LENGTH = 42
FEEDBACK_ENCODER1_SLICE = slice(42, 44)
FEEDBACK_ENCODER2_SLICE = slice(44, 46)
FEEDBACK_MOTOR1_ERROR_INDEX = 46
FEEDBACK_MOTOR2_ERROR_INDEX = 47
FEEDBACK_CURRENT1_SLICE = slice(0, 2)
FEEDBACK_VELOCITY1_SLICE = slice(2, 4)
FEEDBACK_POSITION1_SLICE = slice(4, 6)
FEEDBACK_CURRENT2_SLICE = slice(6, 8)
FEEDBACK_VELOCITY2_SLICE = slice(8, 10)
FEEDBACK_POSITION2_SLICE = slice(10, 12)
FEEDBACK_ANGLE1_SLICE = slice(12, 14)
FEEDBACK_ANGLE2_SLICE = slice(14, 16)
TOUCH_NORMAL_FORCE_SLICE = slice(16, 20)
TOUCH_TANGENTIAL_FORCE_SLICE = slice(24, 28)
TOUCH_DIRECTION_SLICE = slice(32, 34)
TOUCH_PROXIMITY_SLICE = slice(34, 38)
TOUCH_TEMPERATURE_SLICE = slice(38, 42)
JOINTS_BY_BOARD_OFFSET = (
    ("th_dip", "th_mcp"),
    ("th_rot", "ff_spr"),
    ("ff_dip", "ff_mcp"),
    ("mf_dip", "mf_mcp"),
    ("rf_dip", "rf_mcp"),
    ("lf_dip", "lf_mcp"),
)
JOINT_DISPLAY_NAMES = {
    "th_dip": "Thumb DIP",
    "th_mcp": "Thumb MCP",
    "th_rot": "Thumb rotation",
    "ff_spr": "Finger spread",
    "ff_dip": "Index DIP",
    "ff_mcp": "Index MCP",
    "mf_dip": "Middle DIP",
    "mf_mcp": "Middle MCP",
    "rf_dip": "Ring DIP",
    "rf_mcp": "Ring MCP",
    "lf_dip": "Little DIP",
    "lf_mcp": "Little MCP",
}
JOINT_ALIASES = {
    "thumb_dip": "th_dip",
    "thumb_mcp": "th_mcp",
    "thumb_rotation": "th_rot",
    "thumb_rot": "th_rot",
    "finger_spread": "ff_spr",
    "spread": "ff_spr",
    "index_dip": "ff_dip",
    "index_mcp": "ff_mcp",
    "middle_dip": "mf_dip",
    "middle_mcp": "mf_mcp",
    "ring_dip": "rf_dip",
    "ring_mcp": "rf_mcp",
    "little_dip": "lf_dip",
    "little_mcp": "lf_mcp",
    "pinky_dip": "lf_dip",
    "pinky_mcp": "lf_mcp",
}
HALL_SCALE = (2.1, 2.1, 1.8, 4.0, 2.2, 1.6, 2.2, 1.6, 2.2, 1.6, 2.2, 1.6)
HARDWARE_COUNTS_PER_REV = 6
GEAR_RATIO = 25
RESOLUTION_FACTOR = 2**4
DEG_PER_REV = 360.0
CASCADE_PID_SCALE = 100
HALL_POSITION_SCALE_FACTOR = HARDWARE_COUNTS_PER_REV * GEAR_RATIO * RESOLUTION_FACTOR / DEG_PER_REV



@dataclass(frozen=True)
class CanFdFrame:
    can_id: int
    data: bytes
    flags: int = CANFD_BRS
    timestamp: Optional[int] = None

    def __post_init__(self) -> None:
        if len(self.data) > 64:
            raise ValueError("CAN-FD data cannot exceed 64 bytes")


@dataclass(frozen=True)
class HandProbeResult:
    frames_seen: int
    unique_can_ids: tuple[int, ...]
    probable_hand: Optional[str]
    firmware_versions: dict[str, dict[int, int]]
    sampled_frames: tuple[CanFdFrame, ...]

    @property
    def hand_available(self) -> bool:
        return bool(self.firmware_versions["left"] or self.firmware_versions["right"])


@dataclass(frozen=True)
class FeedbackConfigResult:
    board_id: int
    sent: bool
    acknowledged: bool
    response: Optional[CanFdFrame] = None


@dataclass(frozen=True)
class ClearErrorResult:
    board_id: int
    sent: bool
    acknowledged: bool
    response: Optional[CanFdFrame] = None


@dataclass(frozen=True)
class MotorFeedback:
    current: int
    velocity: int
    position: int
    angle: float
    encoder_value: Optional[int] = None
    error_code: Optional[int] = None


@dataclass(frozen=True)
class TouchFeedback:
    normal_force: float
    tangential_force: float
    direction: int
    proximity: int
    temperature: int


@dataclass(frozen=True)
class BoardFeedback:
    board_id: int
    motor1: MotorFeedback
    motor2: MotorFeedback
    touch: Optional[TouchFeedback] = None


@dataclass(frozen=True)
class DexHandEvent:
    frame: CanFdFrame
    description: str
    received_at: float
    board_id: Optional[int] = None
    kind: str = "unknown"
    feedback: Optional[BoardFeedback] = None


@dataclass(frozen=True)
class MotorCommandPreview:
    board_id: int
    can_id: int
    control_mode: str
    motor_enable: int
    motor1_pos: int
    motor2_pos: int
    motor1_speed: int
    motor2_speed: int
    motor1_current: int
    motor2_current: int
    payload: bytes
    frame: CanFdFrame
    description: str
    motor1_target_angle: Optional[float] = None
    motor2_target_angle: Optional[float] = None


@dataclass(frozen=True)
class BroadcastCommandPreview:
    can_id: int
    control_mode: str
    hand: str
    enabled_joints: tuple[str, ...]
    target_angles: dict[str, float]
    speeds: dict[str, int]
    currents: dict[str, int]
    payload: bytes
    frame: CanFdFrame
    description: str


@dataclass(frozen=True)
class JointAddress:
    hand: str
    joint_name: str
    board_id: int
    motor_number: int

    @property
    def motor_enable(self) -> int:
        return 0x01 if self.motor_number == 1 else 0x02



def format_frame(frame: CanFdFrame) -> str:
    return (
        f"id=0x{frame.can_id:08X} len={len(frame.data):02d} "
        f"flags=0x{frame.flags:02X} data={frame.data.hex(' ')} ts={frame.timestamp}"
    )


def board_offset_for_board_id(board_id: int) -> Optional[int]:
    if LEFT_HAND_BASE_ID <= board_id < LEFT_HAND_BASE_ID + NUM_BOARDS_PER_HAND:
        return board_id - LEFT_HAND_BASE_ID
    if RIGHT_HAND_BASE_ID <= board_id < RIGHT_HAND_BASE_ID + NUM_BOARDS_PER_HAND:
        return board_id - RIGHT_HAND_BASE_ID
    return None


def motor_index_for_board_motor(board_id: int, motor_number: int) -> int:
    if motor_number not in (1, 2):
        raise ValueError("motor_number must be 1 or 2")
    board_offset = board_offset_for_board_id(board_id)
    if board_offset is None:
        raise ValueError(f"Unknown DexHand board id: 0x{board_id:02X}")
    return board_offset * 2 + (motor_number - 1)


def joint_names_for_board(board_id: int) -> tuple[str, str]:
    board_offset = board_offset_for_board_id(board_id)
    if board_offset is None:
        return ("motor1", "motor2")
    return JOINTS_BY_BOARD_OFFSET[board_offset]


def joint_display_name(joint_name: str) -> str:
    return JOINT_DISPLAY_NAMES.get(joint_name, joint_name)


def normalize_joint_name(joint_name: str) -> str:
    normalized = joint_name.strip().lower().replace("-", "_").replace(" ", "_")
    return JOINT_ALIASES.get(normalized, normalized)


def all_joint_names() -> tuple[str, ...]:
    return tuple(joint for board_joints in JOINTS_BY_BOARD_OFFSET for joint in board_joints)


def resolve_joint(joint_name: str, hand: str = "left") -> JointAddress:
    if hand not in ("left", "right"):
        raise ValueError("hand must be 'left' or 'right' for named joint commands")
    normalized = normalize_joint_name(joint_name)
    for board_offset, board_joints in enumerate(JOINTS_BY_BOARD_OFFSET):
        for motor_offset, candidate in enumerate(board_joints):
            if candidate == normalized:
                base_id = LEFT_HAND_BASE_ID if hand == "left" else RIGHT_HAND_BASE_ID
                return JointAddress(
                    hand=hand,
                    joint_name=normalized,
                    board_id=base_id + board_offset,
                    motor_number=motor_offset + 1,
                )
    valid = ", ".join(all_joint_names())
    raise ValueError(f"Unknown joint name: {joint_name!r}. Valid names: {valid}")


def joint_addresses_for_hand(hand: str = "left") -> dict[str, JointAddress]:
    return {joint_name: resolve_joint(joint_name, hand) for joint_name in all_joint_names()}


def joint_display_names_for_board(board_id: int) -> tuple[str, str]:
    joint1, joint2 = joint_names_for_board(board_id)
    return (joint_display_name(joint1), joint_display_name(joint2))


def describe_board_joints(board_id: int) -> str:
    joint1, joint2 = joint_names_for_board(board_id)
    return f"{joint_display_name(joint1)} ({joint1}) / {joint_display_name(joint2)} ({joint2})"


def scale_joint_angle(board_id: int, motor_number: int, angle_degrees: float, control_mode: str) -> int:
    motor_index = motor_index_for_board_motor(board_id, motor_number)
    if control_mode in ("hall_position", "protect_hall_position"):
        return int(angle_degrees * HALL_SCALE[motor_index] * HALL_POSITION_SCALE_FACTOR)
    return int(angle_degrees * CASCADE_PID_SCALE)


def preview_motor_command(
    board_id: int,
    control_mode: str,
    motor_enable: int,
    motor1_pos: int,
    motor2_pos: int,
    motor1_speed: int,
    motor2_speed: int,
    motor1_current: int,
    motor2_current: int,
    tx_flags: int = CANFD_BRS,
) -> MotorCommandPreview:
    payload = encode_motor_command_payload(
        control_mode=control_mode,
        motor_enable=motor_enable,
        motor1_pos=motor1_pos,
        motor2_pos=motor2_pos,
        motor1_speed=motor1_speed,
        motor2_speed=motor2_speed,
        motor1_current=motor1_current,
        motor2_current=motor2_current,
    )
    can_id = MOTION_COMMAND_BASE + board_id
    frame = CanFdFrame(can_id=can_id, data=payload, flags=tx_flags)
    description = (
        f"DRY RUN motor_command board=0x{board_id:02X} can_id=0x{can_id:03X} "
        f"mode={control_mode} enable=0x{motor_enable:02X} "
        f"m1(pos={motor1_pos} speed={motor1_speed} current={motor1_current}mA) "
        f"m2(pos={motor2_pos} speed={motor2_speed} current={motor2_current}mA) "
        f"payload={payload.hex(' ')}"
    )
    return MotorCommandPreview(
        board_id=board_id,
        can_id=can_id,
        control_mode=control_mode,
        motor_enable=motor_enable,
        motor1_pos=motor1_pos,
        motor2_pos=motor2_pos,
        motor1_speed=motor1_speed,
        motor2_speed=motor2_speed,
        motor1_current=motor1_current,
        motor2_current=motor2_current,
        payload=payload,
        frame=frame,
        description=description,
    )


def preview_joint_command(
    board_id: int,
    control_mode: str,
    motor_enable: int,
    motor1_angle: float,
    motor2_angle: float,
    motor1_speed: int,
    motor2_speed: int,
    motor1_current: int,
    motor2_current: int,
    tx_flags: int = CANFD_BRS,
) -> MotorCommandPreview:
    motor1_pos = scale_joint_angle(board_id, 1, motor1_angle, control_mode)
    motor2_pos = scale_joint_angle(board_id, 2, motor2_angle, control_mode)
    preview = preview_motor_command(
        board_id=board_id,
        control_mode=control_mode,
        motor_enable=motor_enable,
        motor1_pos=motor1_pos,
        motor2_pos=motor2_pos,
        motor1_speed=motor1_speed,
        motor2_speed=motor2_speed,
        motor1_current=motor1_current,
        motor2_current=motor2_current,
        tx_flags=tx_flags,
    )
    joint1, joint2 = joint_names_for_board(board_id)
    description = (
        f"DRY RUN joint_command board=0x{board_id:02X} "
        f"{joint1}={motor1_angle:.2f}deg->{motor1_pos} "
        f"{joint2}={motor2_angle:.2f}deg->{motor2_pos} | "
        f"{preview.description}"
    )
    return MotorCommandPreview(
        board_id=preview.board_id,
        can_id=preview.can_id,
        control_mode=preview.control_mode,
        motor_enable=preview.motor_enable,
        motor1_pos=preview.motor1_pos,
        motor2_pos=preview.motor2_pos,
        motor1_speed=preview.motor1_speed,
        motor2_speed=preview.motor2_speed,
        motor1_current=preview.motor1_current,
        motor2_current=preview.motor2_current,
        payload=preview.payload,
        frame=preview.frame,
        description=description,
        motor1_target_angle=motor1_angle if motor_enable & 0x01 else None,
        motor2_target_angle=motor2_angle if motor_enable & 0x02 else None,
    )


def preview_named_joint_command(
    joint_name: str,
    angle: float,
    hand: str = "left",
    control_mode: str = "impedance_grasp",
    speed: int = DEFAULT_MOTOR_SPEED,
    current: int = DEFAULT_MOTOR_CURRENT,
    peer_angle: float = 0.0,
    tx_flags: int = CANFD_BRS,
) -> MotorCommandPreview:
    address = resolve_joint(joint_name, hand)
    if address.motor_number == 1:
        motor1_angle = angle
        motor2_angle = 0.0
        motor1_target_angle = angle
        motor2_target_angle = None
        motor1_speed = speed
        motor2_speed = 0
        motor1_current = current
        motor2_current = 10
    else:
        motor1_angle = 0.0
        motor2_angle = angle
        motor1_target_angle = None
        motor2_target_angle = angle
        motor1_speed = 0
        motor2_speed = speed
        motor1_current = 10
        motor2_current = current

    preview = preview_joint_command(
        board_id=address.board_id,
        control_mode=control_mode,
        motor_enable=address.motor_enable,
        motor1_angle=motor1_angle,
        motor2_angle=motor2_angle,
        motor1_speed=motor1_speed,
        motor2_speed=motor2_speed,
        motor1_current=motor1_current,
        motor2_current=motor2_current,
        tx_flags=tx_flags,
    )
    description = (
        f"DRY RUN named_joint hand={hand} joint={address.joint_name} "
        f"target={angle:.2f}deg | {preview.description}"
    )
    return MotorCommandPreview(
        board_id=preview.board_id,
        can_id=preview.can_id,
        control_mode=preview.control_mode,
        motor_enable=preview.motor_enable,
        motor1_pos=preview.motor1_pos,
        motor2_pos=preview.motor2_pos,
        motor1_speed=preview.motor1_speed,
        motor2_speed=preview.motor2_speed,
        motor1_current=preview.motor1_current,
        motor2_current=preview.motor2_current,
        payload=preview.payload,
        frame=preview.frame,
        description=description,
        motor1_target_angle=motor1_target_angle,
        motor2_target_angle=motor2_target_angle,
    )


def encode_broadcast_command_payload(
    control_mode: str,
    hand: str,
    enabled_joints: Iterable[str],
    positions: dict[str, int],
    speeds: dict[str, int],
    currents: dict[str, int],
    clear_error: bool = False,
    request_feedback: bool = False,
) -> bytes:
    if control_mode not in CONTROL_MODES:
        raise ValueError(f"Invalid control mode: {control_mode}")
    if hand not in ("left", "right"):
        raise ValueError("hand must be 'left' or 'right'")

    joint_order = all_joint_names()
    enabled = {normalize_joint_name(joint) for joint in enabled_joints}
    unknown = enabled.difference(joint_order)
    if unknown:
        raise ValueError(f"Unknown broadcast joints: {', '.join(sorted(unknown))}")

    byte1 = 0
    byte2 = 0
    for index, joint in enumerate(joint_order):
        if joint not in enabled:
            continue
        if index < 8:
            byte1 |= 1 << (7 - index)
        else:
            byte2 |= 1 << (15 - index)

    byte3 = 0x01 if hand == "right" else 0x00
    byte3 |= 0x04 if clear_error else 0x00
    byte3 |= 0x02 if request_feedback else 0x00

    payload = bytearray([CONTROL_MODES[control_mode], byte1, byte2, byte3])
    for board_joints in JOINTS_BY_BOARD_OFFSET:
        joint1, joint2 = board_joints
        pos1 = positions.get(joint1, 0)
        pos2 = positions.get(joint2, 0)
        speed1 = speeds.get(joint1, DEFAULT_MOTOR_SPEED)
        speed2 = speeds.get(joint2, DEFAULT_MOTOR_SPEED)
        current1 = currents.get(joint1, DEFAULT_MOTOR_CURRENT)
        current2 = currents.get(joint2, DEFAULT_MOTOR_CURRENT)
        for name, value in ((f"{joint1} position", pos1), (f"{joint2} position", pos2)):
            if not -32768 <= value <= 32767:
                raise ValueError(f"{name} must be between -32768 and 32767")
        for name, value in ((f"{joint1} speed", speed1), (f"{joint2} speed", speed2)):
            if not 0 <= value <= 32767:
                raise ValueError(f"{name} must be between 0 and 32767")
        for name, value in ((f"{joint1} current", current1), (f"{joint2} current", current2)):
            if not 10 <= value <= 599:
                raise ValueError(f"{name} must be between 10 and 599 mA")
        payload.extend(int(pos1).to_bytes(2, "little", signed=True))
        payload.extend(int(pos2).to_bytes(2, "little", signed=True))
        payload.extend(int(speed1).to_bytes(2, "little", signed=False))
        payload.extend(int(speed2).to_bytes(2, "little", signed=False))
        payload.append(int(current1) & 0xFF)
        payload.append(int(current2) & 0xFF)

    return bytes(payload)


def preview_broadcast_joint_command(
    target_angles: dict[str, float],
    hand: str = "left",
    control_mode: str = "impedance_grasp",
    speeds: Optional[dict[str, int]] = None,
    currents: Optional[dict[str, int]] = None,
    peer_angles: Optional[dict[str, float]] = None,
    tx_flags: int = CANFD_BRS,
) -> BroadcastCommandPreview:
    speeds = speeds or {}
    currents = currents or {}
    peer_angles = peer_angles or {}
    normalized_targets = {
        normalize_joint_name(joint): angle for joint, angle in target_angles.items()
    }
    positions: dict[str, int] = {}
    all_speeds: dict[str, int] = {}
    all_currents: dict[str, int] = {}
    for joint in all_joint_names():
        address = resolve_joint(joint, hand)
        angle = normalized_targets.get(joint, peer_angles.get(joint, 0.0))
        positions[joint] = scale_joint_angle(
            address.board_id,
            address.motor_number,
            angle,
            control_mode,
        )
        all_speeds[joint] = speeds.get(joint, DEFAULT_MOTOR_SPEED)
        all_currents[joint] = currents.get(joint, DEFAULT_MOTOR_CURRENT)

    payload = encode_broadcast_command_payload(
        control_mode=control_mode,
        hand=hand,
        enabled_joints=normalized_targets,
        positions=positions,
        speeds=all_speeds,
        currents=all_currents,
    )
    frame = CanFdFrame(can_id=BROADCAST_FRAME_ID, data=payload, flags=tx_flags)
    description = (
        f"DRY RUN broadcast_joint_command hand={hand} "
        f"mode={control_mode} enabled={','.join(sorted(normalized_targets))} "
        f"payload={payload.hex(' ')}"
    )
    return BroadcastCommandPreview(
        can_id=BROADCAST_FRAME_ID,
        control_mode=control_mode,
        hand=hand,
        enabled_joints=tuple(sorted(normalized_targets)),
        target_angles=dict(normalized_targets),
        speeds={joint: all_speeds[joint] for joint in normalized_targets},
        currents={joint: all_currents[joint] for joint in normalized_targets},
        payload=payload,
        frame=frame,
        description=description,
    )


def encode_motor_command_payload(
    control_mode: str,
    motor_enable: int,
    motor1_pos: int,
    motor2_pos: int,
    motor1_speed: int,
    motor2_speed: int,
    motor1_current: int,
    motor2_current: int,
) -> bytes:
    if control_mode not in CONTROL_MODES:
        raise ValueError(f"Invalid control mode: {control_mode}")
    if not 0 <= motor_enable <= 0x03:
        raise ValueError("motor_enable must be between 0x00 and 0x03")
    for name, value in (
        ("motor1_pos", motor1_pos),
        ("motor2_pos", motor2_pos),
    ):
        if not -32768 <= value <= 32767:
            raise ValueError(f"{name} must be between -32768 and 32767")
    for name, value in (
        ("motor1_speed", motor1_speed),
        ("motor2_speed", motor2_speed),
    ):
        if not 0 <= value <= 32767:
            raise ValueError(f"{name} must be between 0 and 32767")
    for name, value in (
        ("motor1_current", motor1_current),
        ("motor2_current", motor2_current),
    ):
        if not 10 <= value <= 599:
            raise ValueError(f"{name} must be between 10 and 599 mA")

    return bytes(
        [
            CONTROL_MODES[control_mode] & 0xFF,
            motor_enable & 0xFF,
            motor1_pos & 0xFF,
            (motor1_pos >> 8) & 0xFF,
            motor2_pos & 0xFF,
            (motor2_pos >> 8) & 0xFF,
            motor1_speed & 0xFF,
            (motor1_speed >> 8) & 0xFF,
            motor2_speed & 0xFF,
            (motor2_speed >> 8) & 0xFF,
            motor1_current & 0xFF,
            motor2_current & 0xFF,
        ]
    )


def describe_frame(frame: CanFdFrame) -> str:
    decoded = decode_frame(frame)
    if decoded:
        return f"{format_frame(frame)} | {decoded}"
    return format_frame(frame)


def build_event(frame: CanFdFrame) -> DexHandEvent:
    board_id = frame.can_id & 0x7F
    message_base = frame.can_id & 0xF80
    kind = "unknown"
    feedback = None

    if message_base == CONFIG_RESPONSE_BASE:
        kind = "config"
    elif message_base == MOTION_FEEDBACK_BASE:
        kind = "feedback"
        feedback = decode_motion_feedback_data(board_id, frame.data)
    elif message_base == ERROR_MESSAGE_BASE:
        kind = "warning" if frame.data[:1] == b"\xEF" else "error"

    return DexHandEvent(
        frame=frame,
        description=describe_frame(frame),
        received_at=time.time(),
        board_id=board_id if kind != "unknown" else None,
        kind=kind,
        feedback=feedback,
    )


def decode_frame(frame: CanFdFrame) -> str:
    message_base = frame.can_id & 0xF80
    board_id = frame.can_id & 0x7F

    if message_base == CONFIG_RESPONSE_BASE:
        return decode_config_response(board_id, frame.data)
    if message_base == MOTION_FEEDBACK_BASE:
        return decode_motion_feedback(board_id, frame.data)
    if message_base == ERROR_MESSAGE_BASE:
        return decode_error_message(board_id, frame.data)
    return ""


def decode_config_response(board_id: int, data: bytes) -> str:
    if len(data) >= 4 and data[0] == COMMAND_READ:
        value = int.from_bytes(data[2:4], "little")
        return f"config_response board=0x{board_id:02X} read_addr=0x{data[1]:02X} value={value}(0x{value:04X})"
    if len(data) >= 3 and data[0] == FEEDBACK_CONFIG_PREFIX and data[1] == FEEDBACK_CONFIG_COMMAND:
        return f"feedback_config_ack board=0x{board_id:02X} status=0x{data[2]:02X}"
    return f"config_response board=0x{board_id:02X}"


def decode_motion_feedback(board_id: int, data: bytes) -> str:
    feedback = decode_motion_feedback_data(board_id, data)
    if feedback is None:
        return f"motion_feedback board=0x{board_id:02X} invalid_len={len(data)}"

    parts = [
        f"motion_feedback board=0x{board_id:02X}",
        f"m1(current={feedback.motor1.current}mA velocity={feedback.motor1.velocity}rpm "
        f"position={feedback.motor1.position} angle={feedback.motor1.angle:.2f}deg)",
        f"m2(current={feedback.motor2.current}mA velocity={feedback.motor2.velocity}rpm "
        f"position={feedback.motor2.position} angle={feedback.motor2.angle:.2f}deg)",
    ]

    if feedback.touch is not None:
        parts.append(
            "touch("
            f"normal={feedback.touch.normal_force:.3f}N "
            f"tangential={feedback.touch.tangential_force:.3f}N "
            f"direction={feedback.touch.direction}deg "
            f"proximity={feedback.touch.proximity} temp={feedback.touch.temperature}C)"
        )

    if feedback.motor1.encoder_value is not None or feedback.motor2.encoder_value is not None:
        parts.append(
            f"extended(encoder1={feedback.motor1.encoder_value} "
            f"encoder2={feedback.motor2.encoder_value} "
            f"err1={format_optional_error(feedback.motor1.error_code)} "
            f"err2={format_optional_error(feedback.motor2.error_code)})"
        )

    return " ".join(parts)


def decode_motion_feedback_data(board_id: int, data: bytes) -> Optional[BoardFeedback]:
    if len(data) < FEEDBACK_BASIC_LENGTH:
        return None

    current1 = int.from_bytes(data[FEEDBACK_CURRENT1_SLICE], "little", signed=True)
    velocity1 = int.from_bytes(data[FEEDBACK_VELOCITY1_SLICE], "little", signed=True)
    position1 = int.from_bytes(data[FEEDBACK_POSITION1_SLICE], "little", signed=True)
    current2 = int.from_bytes(data[FEEDBACK_CURRENT2_SLICE], "little", signed=True)
    velocity2 = int.from_bytes(data[FEEDBACK_VELOCITY2_SLICE], "little", signed=True)
    position2 = int.from_bytes(data[FEEDBACK_POSITION2_SLICE], "little", signed=True)
    angle1 = int.from_bytes(data[FEEDBACK_ANGLE1_SLICE], "little", signed=True) / 100.0
    angle2 = int.from_bytes(data[FEEDBACK_ANGLE2_SLICE], "little", signed=True) / 100.0

    encoder1 = (
        int.from_bytes(data[FEEDBACK_ENCODER1_SLICE], "little")
        if len(data) >= FEEDBACK_ENCODER1_SLICE.stop
        else None
    )
    encoder2 = (
        int.from_bytes(data[FEEDBACK_ENCODER2_SLICE], "little")
        if len(data) >= FEEDBACK_ENCODER2_SLICE.stop
        else None
    )
    error1 = data[FEEDBACK_MOTOR1_ERROR_INDEX] if len(data) > FEEDBACK_MOTOR1_ERROR_INDEX else None
    error2 = data[FEEDBACK_MOTOR2_ERROR_INDEX] if len(data) > FEEDBACK_MOTOR2_ERROR_INDEX else None
    motor1 = MotorFeedback(current1, velocity1, position1, angle1, encoder1, error1)
    motor2 = MotorFeedback(current2, velocity2, position2, angle2, encoder2, error2)

    touch = None
    if len(data) >= FEEDBACK_TOUCH_LENGTH:
        try:
            touch = TouchFeedback(
                normal_force=struct.unpack("<f", data[TOUCH_NORMAL_FORCE_SLICE])[0],
                tangential_force=struct.unpack("<f", data[TOUCH_TANGENTIAL_FORCE_SLICE])[0],
                direction=int.from_bytes(data[TOUCH_DIRECTION_SLICE], "little"),
                proximity=int.from_bytes(data[TOUCH_PROXIMITY_SLICE], "little"),
                temperature=int.from_bytes(data[TOUCH_TEMPERATURE_SLICE], "little"),
            )
        except struct.error:
            touch = None

    return BoardFeedback(board_id=board_id, motor1=motor1, motor2=motor2, touch=touch)


def format_optional_error(code: Optional[int]) -> str:
    if code is None:
        return "n/a"
    return f"0x{code:02X}"


def decode_error_message(board_id: int, data: bytes) -> str:
    if not data:
        return f"error_message board=0x{board_id:02X} empty"
    if data[0] == 0xEE and len(data) >= 3:
        err_type = data[1]
        err1 = data[2] if len(data) >= 3 else 0
        err2 = data[3] if len(data) >= 4 else 0
        return (
            f"motor_error board=0x{board_id:02X} type=0x{err_type:02X} "
            f"motor1={decode_motor_error_code(err1)} motor2={decode_motor_error_code(err2)}"
        )
    if data[0] == 0xEF and len(data) >= 3:
        target = decode_board_error_target(data[1])
        warning = decode_warning_code(data[2])
        return (
            f"warning board=0x{board_id:02X} target={target} "
            f"type=0x{data[1]:02X} code=0x{data[2]:02X} {warning}"
        )
    if data[0] == 0xFF and len(data) >= 6 and all(value == 0xFF for value in data[:6]):
        return f"overheat_error board=0x{board_id:02X}"
    return f"error_message board=0x{board_id:02X} type=0x{data[0]:02X}"


def decode_board_error_target(code: int) -> str:
    names = {
        0x01: "motor1",
        0x02: "motor2",
        0x03: "both_motors",
    }
    return names.get(code, f"unknown_0x{code:02X}")


def decode_warning_code(code: int) -> str:
    names = {
        0x01: "motor_temperature_high",
    }
    return names.get(code, f"unknown_warning_0x{code:02X}")


def decode_motor_error_code(code: int) -> str:
    names = {
        0x00: "none",
        0x01: "current_overload",
        0x02: "hall_error",
        0x03: "stall_error",
        0x04: "param_error",
    }
    return names.get(code, f"unknown_0x{code:02X}")



def infer_hand_side(can_ids: Iterable[int]) -> Optional[str]:
    """Best-effort side hint from observed IDs.

    The original executable has HandID_2HandName and HandName_2HandID, but the
    numeric mapping is not visible from strings alone. Keep this conservative:
    only return a side when a future confirmed mapping is added here.
    """
    ids = set(can_ids)
    left_ids = {
        CONFIG_RESPONSE_BASE + LEFT_HAND_BASE_ID + offset
        for offset in range(NUM_BOARDS_PER_HAND)
    } | {
        MOTION_FEEDBACK_BASE + LEFT_HAND_BASE_ID + offset
        for offset in range(NUM_BOARDS_PER_HAND)
    } | {
        ERROR_MESSAGE_BASE + LEFT_HAND_BASE_ID + offset
        for offset in range(NUM_BOARDS_PER_HAND)
    }
    right_ids = {
        CONFIG_RESPONSE_BASE + RIGHT_HAND_BASE_ID + offset
        for offset in range(NUM_BOARDS_PER_HAND)
    } | {
        MOTION_FEEDBACK_BASE + RIGHT_HAND_BASE_ID + offset
        for offset in range(NUM_BOARDS_PER_HAND)
    } | {
        ERROR_MESSAGE_BASE + RIGHT_HAND_BASE_ID + offset
        for offset in range(NUM_BOARDS_PER_HAND)
    }
    has_left = bool(ids & left_ids)
    has_right = bool(ids & right_ids)
    if has_left and has_right:
        return "both"
    if has_left:
        return "left"
    if has_right:
        return "right"
    return None


def board_ids_for_hand(hand: str) -> dict[str, list[int]]:
    if hand == "left":
        return {"left": list(range(LEFT_HAND_BASE_ID, LEFT_HAND_BASE_ID + NUM_BOARDS_PER_HAND))}
    if hand == "right":
        return {"right": list(range(RIGHT_HAND_BASE_ID, RIGHT_HAND_BASE_ID + NUM_BOARDS_PER_HAND))}
    if hand == "both":
        return {
            "left": list(range(LEFT_HAND_BASE_ID, LEFT_HAND_BASE_ID + NUM_BOARDS_PER_HAND)),
            "right": list(range(RIGHT_HAND_BASE_ID, RIGHT_HAND_BASE_ID + NUM_BOARDS_PER_HAND)),
        }
    raise ValueError(f"Invalid hand: {hand}")


def flatten_board_ids(hand: str) -> list[int]:
    return [
        board_id
        for board_ids in board_ids_for_hand(hand).values()
        for board_id in board_ids
    ]


def print_firmware_versions(versions: dict[str, dict[int, int]]) -> None:
    for side in ("left", "right"):
        formatted = ",".join(
            f"0x{board_id:02X}:{format_firmware_version(version)}"
            for board_id, version in sorted(versions.get(side, {}).items())
        )
        print(f"{side}_firmware_versions={formatted}")


def format_firmware_version(version: int) -> str:
    return f"{version}(0x{version:04X})"




