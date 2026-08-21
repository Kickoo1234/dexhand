"""Reactive grasp helpers using decoded DexHand touch feedback."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dexhand_protocol import (
    DEFAULT_MOTOR_CURRENT,
    DEFAULT_MOTOR_SPEED,
    BroadcastCommandPreview,
    MotorCommandPreview,
    resolve_joint,
)
from dexhand_transport import ZCANException

if TYPE_CHECKING:
    from dexhand_controller import DexHandController


@dataclass(frozen=True)
class ReactiveGraspPlan:
    targets: dict[str, float]
    hand: str = "left"
    control_mode: str = "impedance_grasp"
    close_step_degrees: float = 2.0
    update_hz: float = 20.0
    firmware_speed: int = DEFAULT_MOTOR_SPEED
    approach_current_ma: int = DEFAULT_MOTOR_CURRENT
    hold_current_ma: int = 10
    normal_force_threshold: float = 0.8
    tangential_force_threshold: float = 0.8
    proximity_threshold: int | None = None
    settle_seconds: float = 0.2
    use_broadcast: bool = False


@dataclass(frozen=True)
class ReactiveGraspResult:
    sent_frames: int
    contacted_boards: tuple[int, ...]
    stopped_joints: tuple[str, ...]
    final_targets: dict[str, float]
    reason: str


def run_reactive_grasp(
    controller: "DexHandController",
    plan: ReactiveGraspPlan,
) -> ReactiveGraspResult:
    _validate_plan(controller, plan)
    current_targets = _read_current_joint_angles(controller, plan.targets, plan.hand)
    final_targets = {joint: float(angle) for joint, angle in plan.targets.items()}
    active_joints = set(final_targets)
    contacted_boards: set[int] = set()
    sent: list[MotorCommandPreview | BroadcastCommandPreview] = []
    step_seconds = 1.0 / plan.update_hz
    next_send = time.monotonic()

    while active_joints:
        for joint in list(active_joints):
            address = resolve_joint(joint, plan.hand)
            feedback = controller.get_latest_feedback(address.board_id)
            if _touch_contact_detected(feedback, plan):
                contacted_boards.add(address.board_id)
                _stop_board_joints(active_joints, current_targets, plan, address.board_id)

        if not active_joints:
            break

        stage_targets: dict[str, float] = {}
        for joint in list(active_joints):
            current = current_targets[joint]
            target = final_targets[joint]
            delta = target - current
            if abs(delta) <= plan.close_step_degrees:
                current_targets[joint] = target
                stage_targets[joint] = target
                active_joints.remove(joint)
            else:
                current_targets[joint] = current + _sign(delta) * plan.close_step_degrees
                stage_targets[joint] = current_targets[joint]

        if stage_targets:
            sent.extend(
                controller.send_joint_stage(
                    stage_angles=stage_targets,
                    hand=plan.hand,
                    control_mode=plan.control_mode,
                    firmware_speed=plan.firmware_speed,
                    current=plan.approach_current_ma,
                    use_broadcast=plan.use_broadcast,
                )
            )

        next_send += step_seconds
        sleep_seconds = next_send - time.monotonic()
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    if contacted_boards:
        _send_hold_current(controller, plan, contacted_boards, current_targets)
        reason = "contact"
    else:
        reason = "target_reached"

    if plan.settle_seconds > 0:
        time.sleep(plan.settle_seconds)

    stopped_joints = tuple(
        joint for joint in final_targets if current_targets.get(joint) != final_targets[joint]
    )
    return ReactiveGraspResult(
        sent_frames=len(sent),
        contacted_boards=tuple(sorted(contacted_boards)),
        stopped_joints=stopped_joints,
        final_targets=dict(current_targets),
        reason=reason,
    )


def _validate_plan(controller: "DexHandController", plan: ReactiveGraspPlan) -> None:
    if not plan.targets:
        raise ValueError("ReactiveGraspPlan.targets cannot be empty")
    if plan.close_step_degrees <= 0:
        raise ValueError("close_step_degrees must be positive")
    if plan.update_hz <= 0:
        raise ValueError("update_hz must be positive")
    if plan.approach_current_ma > controller.config.motion_max_current:
        raise ZCANException(
            "Reactive grasp approach current exceeds configured safety limit: "
            f"current={plan.approach_current_ma}mA, "
            f"limit={controller.config.motion_max_current}mA"
        )
    if plan.hold_current_ma > controller.config.motion_max_current:
        raise ZCANException(
            "Reactive grasp hold current exceeds configured safety limit: "
            f"current={plan.hold_current_ma}mA, "
            f"limit={controller.config.motion_max_current}mA"
        )


def _read_current_joint_angles(
    controller: "DexHandController",
    targets: dict[str, float],
    hand: str,
) -> dict[str, float]:
    current_targets: dict[str, float] = {}
    for joint in targets:
        feedback = controller.get_latest_joint_feedback(joint, hand)
        if feedback is None:
            raise ZCANException(f"No live feedback available for {hand} {joint}")
        current_targets[joint] = feedback.angle
    return current_targets


def _touch_contact_detected(feedback, plan: ReactiveGraspPlan) -> bool:
    if feedback is None or feedback.touch is None:
        return False
    touch = feedback.touch
    if abs(touch.normal_force) >= plan.normal_force_threshold:
        return True
    if abs(touch.tangential_force) >= plan.tangential_force_threshold:
        return True
    if plan.proximity_threshold is not None and touch.proximity >= plan.proximity_threshold:
        return True
    return False


def _stop_board_joints(
    active_joints: set[str],
    current_targets: dict[str, float],
    plan: ReactiveGraspPlan,
    board_id: int,
) -> None:
    for joint in list(active_joints):
        address = resolve_joint(joint, plan.hand)
        if address.board_id == board_id:
            active_joints.remove(joint)


def _send_hold_current(
    controller: "DexHandController",
    plan: ReactiveGraspPlan,
    contacted_boards: set[int],
    current_targets: dict[str, float],
) -> None:
    hold_targets = {
        joint: angle
        for joint, angle in current_targets.items()
        if resolve_joint(joint, plan.hand).board_id in contacted_boards
    }
    if not hold_targets:
        return
    controller.send_joint_stage(
        stage_angles=hold_targets,
        hand=plan.hand,
        control_mode=plan.control_mode,
        firmware_speed=plan.firmware_speed,
        current=plan.hold_current_ma,
        use_broadcast=plan.use_broadcast,
    )


def _sign(value: float) -> float:
    return 1.0 if value >= 0 else -1.0
