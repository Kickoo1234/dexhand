"""Human-readable diagnostic snapshots for DexHand support and debugging."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from dexhand_protocol import (
    BroadcastCommandPreview,
    DexHandEvent,
    MotorCommandPreview,
    decode_frame,
    decode_motor_error_code,
    flatten_board_ids,
    format_frame,
    joint_display_name,
    joint_names_for_board,
)


def fault_action(event: DexHandEvent) -> str:
    """Return fault-specific next-step guidance instead of generic load advice."""
    description = event.description
    if "param_error" in description:
        return (
            "Firmware rejected a command parameter. Inspect LAST COMMAND below for mode, "
            "enable mask, target, speed, and current; then clear errors before retrying."
        )
    if "hall_error" in description:
        return (
            "Hall/position sensing failed. Stop motion and inspect the affected motor's "
            "sensor, wiring, connector, and encoder feedback before clearing errors."
        )
    if "current_overload" in description or "stall_error" in description:
        return (
            "Motor protection detected excess load or a stall. Remove obstruction/load, "
            "let the mechanism settle, then clear errors before retrying."
        )
    if "overheat_error" in description:
        return "Stop motion and allow the hand to cool before clearing errors."
    if "motor_temperature_high" in description:
        return "Stop commanding the affected motor and allow it to cool before continuing."
    return "Motion was stopped for safety. Review the snapshot, then clear errors before retrying."


def build_diagnostic_report(
    controller: Any,
    hand: str,
    *,
    event: Optional[DexHandEvent] = None,
    motion_state: Optional[Mapping[str, Any]] = None,
    ui_state: Optional[Mapping[str, Any]] = None,
    recent_events: Optional[Iterable[DexHandEvent]] = None,
    all_boards: bool = True,
    now_monotonic: Optional[float] = None,
) -> str:
    """Build a copyable, read-only snapshot without issuing any CAN requests."""
    now = time.monotonic() if now_monotonic is None else now_monotonic
    lines = [
        "DEXHAND021 DIAGNOSTIC SNAPSHOT",
        f"captured_utc={datetime.now(timezone.utc).isoformat(timespec='milliseconds')}",
        f"hand={hand} connected={bool(controller.is_connected)} receiving={bool(controller.is_receiving)}",
        f"receive_error={controller.last_receive_error or 'none'}",
    ]

    config = controller.config
    lines.append(
        "safety_limits="
        f"angle_delta:{config.motion_max_angle_delta:.2f}deg "
        f"position_delta:{config.motion_max_position_delta} "
        f"current:{config.motion_max_current}mA"
    )
    lines.append(
        "transport="
        f"device_type:{config.device_type} device_index:{config.device_index} "
        f"channel:{config.channel} tx_flags:0x{config.tx_flags:02X} recv_merge:{config.recv_merge}"
    )
    if ui_state:
        lines.append("ui=" + _format_mapping(ui_state))
    if motion_state:
        lines.append("motion=" + _format_mapping(motion_state))

    if event is not None:
        lines.extend(
            (
                "",
                "FAULT EVENT",
                f"kind={event.kind} board={_format_board(event.board_id)} received_at={event.received_at:.6f}",
                f"decoded={decode_frame(event.frame) or event.description}",
                f"raw={format_frame(event.frame)}",
                f"recommended_action={fault_action(event)}",
            )
        )

    history = list(recent_events or ())
    if history:
        lines.extend(("", "RECENT FAULT/WARNING HISTORY"))
        for historical in history[-20:]:
            lines.append(
                f"received_at={historical.received_at:.6f} kind={historical.kind} "
                f"board={_format_board(historical.board_id)} "
                f"decoded={decode_frame(historical.frame) or historical.description} "
                f"raw_data={historical.frame.data.hex(' ')}"
            )

    board_ids = flatten_board_ids(hand) if all_boards else []
    if event is not None and event.board_id is not None:
        board_ids = [event.board_id] + [board for board in board_ids if board != event.board_id]
    if not board_ids and event is not None and event.board_id is not None:
        board_ids = [event.board_id]

    for board_id in board_ids:
        lines.extend(_format_board_state(controller, board_id, now))
    return "\n".join(lines)


def _format_board_state(controller: Any, board_id: int, now: float) -> list[str]:
    joint1, joint2 = joint_names_for_board(board_id)
    lines = ["", f"BOARD 0x{board_id:02X} ({joint_display_name(joint1)} / {joint_display_name(joint2)})"]
    feedback = controller.get_latest_feedback(board_id)
    feedback_at = controller.get_latest_feedback_timestamp(board_id)
    if feedback is None:
        lines.append("feedback=unavailable")
    else:
        lines.append(f"feedback_age={_format_age(now, feedback_at)}")
        lines.append(_format_motor("M1", joint1, feedback.motor1))
        lines.append(_format_motor("M2", joint2, feedback.motor2))
        if feedback.touch is not None:
            touch = feedback.touch
            lines.append(
                "touch="
                f"normal:{touch.normal_force:.3f}N tangential:{touch.tangential_force:.3f}N "
                f"direction:{touch.direction}deg proximity:{touch.proximity} temperature:{touch.temperature}C"
            )
        raw_getter = getattr(controller, "get_latest_feedback_frame", None)
        raw_frame = raw_getter(board_id) if raw_getter is not None else None
        if raw_frame is not None:
            lines.append(f"feedback_raw={format_frame(raw_frame)}")

    command_getter = getattr(controller, "get_last_motion_command", None)
    command = command_getter(board_id) if command_getter is not None else None
    if command is None:
        lines.append("last_command=none recorded")
    else:
        lines.append(f"last_command_age={_format_age(now, command.sent_at)}")
        lines.extend(_format_command(command.preview))
        lines.append(_format_command_delta(command.preview, joint1, joint2, feedback))
    return lines


def _format_motor(label: str, joint: str, motor: Any) -> str:
    error = "n/a" if motor.error_code is None else f"0x{motor.error_code:02X}/{decode_motor_error_code(motor.error_code)}"
    encoder = "n/a" if motor.encoder_value is None else str(motor.encoder_value)
    return (
        f"{label} {joint_display_name(joint)}="
        f"angle:{motor.angle:.2f}deg position:{motor.position} velocity:{motor.velocity}rpm "
        f"current:{motor.current}mA encoder:{encoder} error:{error}"
    )


def _format_command(preview: MotorCommandPreview | BroadcastCommandPreview) -> list[str]:
    if isinstance(preview, MotorCommandPreview):
        return [
            "last_command="
            f"direct can_id:0x{preview.can_id:03X} mode:{preview.control_mode} "
            f"enable:0x{preview.motor_enable:02X} "
            f"targets_deg:{_optional(preview.motor1_target_angle)}/{_optional(preview.motor2_target_angle)} "
            f"raw_pos:{preview.motor1_pos}/{preview.motor2_pos} "
            f"speed:{preview.motor1_speed}/{preview.motor2_speed} "
            f"current:{preview.motor1_current}/{preview.motor2_current}mA",
            f"command_payload={preview.payload.hex(' ')}",
        ]
    targets = ",".join(f"{joint}:{angle:.2f}" for joint, angle in sorted(preview.target_angles.items()))
    return [
        "last_command="
        f"broadcast can_id:0x{preview.can_id:03X} mode:{preview.control_mode} "
        f"enabled:{','.join(preview.enabled_joints)} targets_deg:{targets}",
        f"command_payload={preview.payload.hex(' ')}",
    ]


def _format_command_delta(
    preview: MotorCommandPreview | BroadcastCommandPreview,
    joint1: str,
    joint2: str,
    feedback: Any,
) -> str:
    if feedback is None:
        return "command_feedback_delta=unavailable"
    if isinstance(preview, MotorCommandPreview):
        target1 = preview.motor1_target_angle
        target2 = preview.motor2_target_angle
    else:
        target1 = preview.target_angles.get(joint1)
        target2 = preview.target_angles.get(joint2)
    delta1 = "disabled" if target1 is None else f"{target1 - feedback.motor1.angle:+.2f}deg"
    delta2 = "disabled" if target2 is None else f"{target2 - feedback.motor2.angle:+.2f}deg"
    return f"command_feedback_delta=M1:{delta1} M2:{delta2}"


def _format_mapping(values: Mapping[str, Any]) -> str:
    return " ".join(f"{key}:{value if value is not None else 'none'}" for key, value in values.items())


def _format_age(now: float, timestamp: Optional[float]) -> str:
    return "unknown" if timestamp is None else f"{max(0.0, now - timestamp):.3f}s"


def _format_board(board_id: Optional[int]) -> str:
    return "unknown" if board_id is None else f"0x{board_id:02X}"


def _optional(value: Optional[float]) -> str:
    return "disabled" if value is None else f"{value:.2f}"
