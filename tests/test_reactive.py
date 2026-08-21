import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dexhand_protocol import BoardFeedback, MotorFeedback, TouchFeedback
from dexhand_reactive import ReactiveGraspPlan, run_reactive_grasp
from dexhand_transport import ZCANException


class _FakeReactiveController:
    is_connected = True
    is_receiving = True
    config = SimpleNamespace(motion_max_current=50)

    def __init__(self, contact_after_stages: int | None = None) -> None:
        self.angle = 0.0
        self.stages = []
        self.contact_after_stages = contact_after_stages

    def get_latest_joint_feedback(self, joint_name: str, hand: str):
        return MotorFeedback(current=0, velocity=0, position=0, angle=self.angle)

    def get_latest_feedback(self, board_id: int):
        touch = None
        if self.contact_after_stages is not None and len(self.stages) >= self.contact_after_stages:
            touch = TouchFeedback(
                normal_force=1.5,
                tangential_force=0.0,
                direction=0,
                proximity=0,
                temperature=25,
            )
        return BoardFeedback(
            board_id=board_id,
            motor1=MotorFeedback(current=0, velocity=0, position=0, angle=self.angle),
            motor2=MotorFeedback(current=0, velocity=0, position=0, angle=self.angle),
            touch=touch,
        )

    def send_joint_stage(self, **kwargs):
        self.stages.append(kwargs)
        if kwargs["stage_angles"]:
            self.angle = next(iter(kwargs["stage_angles"].values()))
        return [kwargs]


class ReactiveGraspTests(unittest.TestCase):
    def test_reactive_grasp_stops_when_touch_contact_is_detected(self) -> None:
        controller = _FakeReactiveController(contact_after_stages=1)
        plan = ReactiveGraspPlan(
            targets={"index_mcp": 20.0},
            close_step_degrees=5.0,
            update_hz=20.0,
            approach_current_ma=20,
            hold_current_ma=10,
            normal_force_threshold=0.8,
            settle_seconds=0.0,
        )

        with patch("dexhand_reactive.time.sleep"):
            result = run_reactive_grasp(controller, plan)

        self.assertEqual(result.reason, "contact")
        self.assertEqual(result.contacted_boards, (0x03,))
        self.assertEqual(result.stopped_joints, ("index_mcp",))
        self.assertLess(result.final_targets["index_mcp"], 20.0)
        self.assertEqual(controller.stages[-1]["current"], 10)

    def test_reactive_grasp_reaches_target_without_contact(self) -> None:
        controller = _FakeReactiveController()
        plan = ReactiveGraspPlan(
            targets={"index_mcp": 10.0},
            close_step_degrees=5.0,
            update_hz=20.0,
            approach_current_ma=20,
            settle_seconds=0.0,
        )

        with patch("dexhand_reactive.time.sleep"):
            result = run_reactive_grasp(controller, plan)

        self.assertEqual(result.reason, "target_reached")
        self.assertEqual(result.contacted_boards, ())
        self.assertEqual(result.final_targets["index_mcp"], 10.0)

    def test_reactive_grasp_rejects_current_above_controller_limit(self) -> None:
        controller = _FakeReactiveController()
        plan = ReactiveGraspPlan(
            targets={"index_mcp": 10.0},
            approach_current_ma=80,
        )

        with self.assertRaisesRegex(ZCANException, "approach current"):
            run_reactive_grasp(controller, plan)


if __name__ == "__main__":
    unittest.main()
