import time
import unittest

from dexhand_controller import DexHandConnectionConfig, DexHandController, MotionCommandRecord
from dexhand_diagnostics import build_diagnostic_report, fault_action
from dexhand_protocol import (
    ERROR_MESSAGE_BASE,
    BoardFeedback,
    CanFdFrame,
    MotorFeedback,
    TouchFeedback,
    build_event,
    preview_joint_command,
)


class DiagnosticReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = DexHandController(DexHandConnectionConfig())
        feedback = BoardFeedback(
            board_id=0x05,
            motor1=MotorFeedback(12, 3, 140, 14.5, 1234, 0),
            motor2=MotorFeedback(34, -2, 510, 51.0, 2345, 4),
            touch=TouchFeedback(1.25, 0.2, 90, 123, 27),
        )
        preview = preview_joint_command(
            board_id=0x05,
            control_mode="impedance_grasp",
            motor_enable=0x02,
            motor1_angle=0.0,
            motor2_angle=52.0,
            motor1_speed=0,
            motor2_speed=15000,
            motor1_current=10,
            motor2_current=20,
        )
        now = time.monotonic()
        with self.controller._state_lock:
            self.controller._latest_feedback[0x05] = feedback
            self.controller._latest_feedback_at[0x05] = now - 0.25
            self.controller._last_motion_commands[0x05] = MotionCommandRecord(preview, now - 0.1)
        self.now = now

    def test_fault_snapshot_correlates_feedback_and_last_command(self) -> None:
        event = build_event(
            CanFdFrame(ERROR_MESSAGE_BASE + 0x05, bytes.fromhex("ee 02 00 04"))
        )

        report = build_diagnostic_report(
            self.controller,
            "left",
            event=event,
            motion_state={"busy": False, "owner": None},
            all_boards=False,
            now_monotonic=self.now,
        )

        self.assertIn("BOARD 0x05 (Ring DIP / Ring MCP)", report)
        self.assertIn("feedback_age=0.250s", report)
        self.assertIn("M2 Ring MCP=angle:51.00deg", report)
        self.assertIn("error:0x04/param_error", report)
        self.assertIn("last_command_age=0.100s", report)
        self.assertIn("enable:0x02", report)
        self.assertIn("targets_deg:disabled/52.00", report)
        self.assertIn("command_feedback_delta=M1:disabled M2:+1.00deg", report)
        self.assertIn("touch=normal:1.250N", report)
        self.assertIn("raw=id=0x00000605", report)

    def test_fault_actions_are_specific(self) -> None:
        param = build_event(CanFdFrame(ERROR_MESSAGE_BASE + 0x05, bytes.fromhex("ee 02 00 04")))
        hall = build_event(CanFdFrame(ERROR_MESSAGE_BASE + 0x05, bytes.fromhex("ee 02 02 00")))

        self.assertIn("rejected a command parameter", fault_action(param))
        self.assertIn("sensing failed", fault_action(hall))


if __name__ == "__main__":
    unittest.main()
