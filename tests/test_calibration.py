import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from dexhand_calibration import CalibrationPlan, run_joint_step_calibration
from dexhand_protocol import BoardFeedback, MotorFeedback, preview_named_joint_command


class _FakeCalibrationController:
    is_connected = True
    is_receiving = True
    config = SimpleNamespace(motion_max_angle_delta=10.0, motion_max_current=100)

    def __init__(self) -> None:
        self.angle = 10.0
        self.sent = []
        self.events = []

    def get_latest_joint_feedback(self, joint_name: str, hand: str):
        return MotorFeedback(current=10, velocity=0, position=1000, angle=self.angle)

    def send_named_joint_command(self, **kwargs):
        preview = preview_named_joint_command(**kwargs)
        target = preview.motor1_target_angle or preview.motor2_target_angle
        if target is not None:
            self.angle = target
        self.sent.append(preview)
        return preview

    def clear_events(self) -> None:
        self.events.clear()

    def drain_events(self):
        return list(self.events)


class CalibrationWorkflowTests(unittest.TestCase):
    def test_joint_step_calibration_collects_results_and_writes_csv(self) -> None:
        controller = _FakeCalibrationController()
        plan = CalibrationPlan(
            joint_name="index_mcp",
            hand="left",
            delta_degrees=2.0,
            speeds=(1000, 2000),
            currents=(20,),
            settle_seconds=0.0,
            inter_trial_seconds=0.0,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "calibration.csv"
            results = run_joint_step_calibration(controller, plan, csv_path=csv_path)

            self.assertEqual(len(results), 2)
            self.assertEqual(len(controller.sent), 2)
            self.assertTrue(csv_path.exists())
            self.assertIn("joint_name", csv_path.read_text(encoding="utf-8"))
            self.assertIn("ff_mcp", csv_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
