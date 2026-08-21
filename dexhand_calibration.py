"""Guarded calibration workflows for DexHand named joints."""

from __future__ import annotations

import csv
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Optional, TYPE_CHECKING

from dexhand_protocol import (
    DEFAULT_MOTOR_CURRENT,
    DEFAULT_MOTOR_SPEED,
    MotorCommandPreview,
    resolve_joint,
)
from dexhand_transport import ZCANException

if TYPE_CHECKING:
    from dexhand_controller import DexHandController

LOGGER = logging.getLogger("dexhand")


@dataclass(frozen=True)
class CalibrationPlan:
    joint_name: str
    hand: str = "left"
    delta_degrees: float = 2.0
    speeds: tuple[int, ...] = (DEFAULT_MOTOR_SPEED,)
    currents: tuple[int, ...] = (DEFAULT_MOTOR_CURRENT,)
    control_mode: str = "impedance_grasp"
    settle_seconds: float = 0.35
    inter_trial_seconds: float = 0.2
    return_to_start: bool = False


@dataclass(frozen=True)
class CalibrationResult:
    timestamp: float
    hand: str
    joint_name: str
    board_id: int
    motor_number: int
    control_mode: str
    speed: int
    current_ma: int
    commanded_delta_deg: float
    target_angle_deg: float
    start_angle_deg: Optional[float]
    end_angle_deg: Optional[float]
    measured_delta_deg: Optional[float]
    start_velocity_rpm: Optional[int]
    end_velocity_rpm: Optional[int]
    start_current_ma: Optional[int]
    end_current_ma: Optional[int]
    can_id: Optional[int]
    payload_hex: str
    elapsed_seconds: float
    error_events: int
    warning_events: int
    status: str
    message: str = ""


def run_joint_step_calibration(
    controller: "DexHandController",
    plan: CalibrationPlan,
    csv_path: Optional[Path | str] = None,
) -> list[CalibrationResult]:
    """Run a conservative speed/current sweep for one named joint.

    The controller must already be connected, feedback must be enabled, and
    background receive must be running. Each trial uses the existing guarded
    named-joint send path, so normal live-feedback/current/delta limits still
    apply.
    """
    _validate_plan(controller, plan)
    results: list[CalibrationResult] = []

    try:
        for speed in plan.speeds:
            for current in plan.currents:
                result = _run_single_trial(controller, plan, speed, current)
                results.append(result)
                if plan.return_to_start and result.start_angle_deg is not None:
                    return_plan = CalibrationPlan(
                        joint_name=plan.joint_name,
                        hand=plan.hand,
                        delta_degrees=0.0,
                        speeds=(speed,),
                        currents=(current,),
                        control_mode=plan.control_mode,
                        settle_seconds=plan.settle_seconds,
                        inter_trial_seconds=plan.inter_trial_seconds,
                        return_to_start=False,
                    )
                    return_result = _send_absolute_target(
                        controller,
                        return_plan,
                        result.start_angle_deg,
                        speed,
                        current,
                    )
                    results.append(return_result)
                time.sleep(plan.inter_trial_seconds)
    except Exception:
        _safe_zero_torque(controller, plan)
        if csv_path is not None and results:
            try:
                write_calibration_csv(csv_path, results)
            except Exception:
                LOGGER.exception("Failed to write partial calibration results")
        raise

    if csv_path is not None:
        try:
            write_calibration_csv(csv_path, results)
        except Exception:
            _safe_zero_torque(controller, plan)
            raise

    return results


def write_calibration_csv(
    path: Path | str,
    results: Iterable[CalibrationResult],
) -> None:
    _append_results(path, results, append=False)


def _validate_plan(controller: "DexHandController", plan: CalibrationPlan) -> None:
    if not controller.is_connected:
        raise ZCANException("Connect before running calibration")
    if not controller.is_receiving:
        raise ZCANException("Start background receive before running calibration")
    resolve_joint(plan.joint_name, plan.hand)
    if abs(plan.delta_degrees) > controller.config.motion_max_angle_delta:
        raise ZCANException(
            "Calibration delta exceeds configured motion safety limit: "
            f"delta={plan.delta_degrees:.2f} deg, "
            f"limit={controller.config.motion_max_angle_delta:.2f} deg"
        )
    if not plan.speeds:
        raise ValueError("CalibrationPlan.speeds cannot be empty")
    if not plan.currents:
        raise ValueError("CalibrationPlan.currents cannot be empty")
    for speed in plan.speeds:
        if not 0 <= speed <= 32767:
            raise ValueError(f"speed must be between 0 and 32767: {speed}")
    for current in plan.currents:
        if current > controller.config.motion_max_current:
            raise ZCANException(
                "Calibration current exceeds configured safety limit: "
                f"current={current}mA, limit={controller.config.motion_max_current}mA"
            )


def _run_single_trial(
    controller: "DexHandController",
    plan: CalibrationPlan,
    speed: int,
    current: int,
) -> CalibrationResult:
    before = controller.get_latest_joint_feedback(plan.joint_name, plan.hand)
    if before is None:
        raise ZCANException(
            f"No live feedback available for {plan.hand} {plan.joint_name}"
        )

    target_angle = before.angle + plan.delta_degrees
    return _send_absolute_target(controller, plan, target_angle, speed, current)


def _send_absolute_target(
    controller: "DexHandController",
    plan: CalibrationPlan,
    target_angle: float,
    speed: int,
    current: int,
) -> CalibrationResult:
    address = resolve_joint(plan.joint_name, plan.hand)
    before = controller.get_latest_joint_feedback(plan.joint_name, plan.hand)
    if before is None:
        raise ZCANException(
            f"No live feedback available for {plan.hand} {plan.joint_name}"
        )

    controller.clear_events()
    started = time.monotonic()
    timestamp = time.time()
    preview: Optional[MotorCommandPreview] = None
    status = "sent"
    message = ""

    try:
        preview = controller.send_named_joint_command(
            joint_name=plan.joint_name,
            angle=target_angle,
            hand=plan.hand,
            control_mode=plan.control_mode,
            speed=speed,
            current=current,
        )
    except Exception as exc:
        status = "error"
        message = str(exc)

    time.sleep(plan.settle_seconds)
    elapsed = time.monotonic() - started
    after = controller.get_latest_joint_feedback(plan.joint_name, plan.hand)
    events = controller.drain_events()
    error_events = sum(1 for event in events if event.kind == "error")
    warning_events = sum(1 for event in events if event.kind == "warning")

    measured_delta = None
    if after is not None:
        measured_delta = after.angle - before.angle

    return CalibrationResult(
        timestamp=timestamp,
        hand=plan.hand,
        joint_name=resolve_joint(plan.joint_name, plan.hand).joint_name,
        board_id=address.board_id,
        motor_number=address.motor_number,
        control_mode=plan.control_mode,
        speed=speed,
        current_ma=current,
        commanded_delta_deg=target_angle - before.angle,
        target_angle_deg=target_angle,
        start_angle_deg=before.angle,
        end_angle_deg=after.angle if after is not None else None,
        measured_delta_deg=measured_delta,
        start_velocity_rpm=before.velocity,
        end_velocity_rpm=after.velocity if after is not None else None,
        start_current_ma=before.current,
        end_current_ma=after.current if after is not None else None,
        can_id=preview.can_id if preview is not None else None,
        payload_hex=preview.payload.hex(" ") if preview is not None else "",
        elapsed_seconds=elapsed,
        error_events=error_events,
        warning_events=warning_events,
        status=status,
        message=message,
    )


def _append_results(
    path: Optional[Path | str],
    results: Iterable[CalibrationResult],
    append: bool = True,
) -> None:
    if path is None:
        return
    rows = list(results)
    if not rows:
        return

    csv_path = Path(path)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    exists = csv_path.exists()
    mode = "a" if append else "w"
    with csv_path.open(mode, newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(asdict(rows[0]).keys()))
        if not append or not exists:
            writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))


def _safe_zero_torque(controller: "DexHandController", plan: CalibrationPlan) -> None:
    try:
        address = resolve_joint(plan.joint_name, plan.hand)
        feedback = controller.get_latest_feedback(address.board_id)
        if feedback is None:
            return
        preview = controller.preview_motor_command(
            board_id=address.board_id,
            control_mode="zero_torque",
            motor_enable=0x00,
            motor1_pos=feedback.motor1.position,
            motor2_pos=feedback.motor2.position,
            motor1_speed=0,
            motor2_speed=0,
            motor1_current=10,
            motor2_current=10,
        )
        controller.send_previewed_motor_command(preview)
    except Exception:
        LOGGER.exception("Failed to send zero-torque command after calibration error")
