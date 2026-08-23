import unittest

from dexhand_controller import DexHandConnectionConfig
from dexhand_protocol import ClearErrorResult, FeedbackConfigResult
from dexhand_simulation import SimulatedDexHandController


class SimulationControllerTests(unittest.TestCase):
    def test_simulated_probe_detects_complete_left_hand(self) -> None:
        controller = SimulatedDexHandController()
        controller.connect()

        result = controller.probe_hand()

        self.assertEqual(result.probable_hand, "left")
        self.assertEqual(len(result.firmware_versions["left"]), 6)

    def test_simulated_controller_connects_and_generates_feedback(self) -> None:
        controller = SimulatedDexHandController(DexHandConnectionConfig(motion_max_angle_delta=100.0))
        controller.connect()
        self.assertTrue(controller.is_connected)

        results = controller.enable_feedback(hand="left")
        self.assertTrue(all(isinstance(result, FeedbackConfigResult) for result in results))

        controller.start_background_receive()
        preview = controller.send_named_joint_command("index_mcp", 20.0, hand="left")
        feedback = controller.get_latest_joint_feedback("index_mcp", "left")
        events = controller.drain_events()
        controller.close()

        self.assertEqual(preview.motor2_target_angle, 20.0)
        self.assertIsNotNone(feedback)
        assert feedback is not None
        self.assertEqual(feedback.angle, 20.0)
        self.assertTrue(any(event.kind == "feedback" for event in events))

    def test_simulated_controller_clear_errors_acknowledges_boards(self) -> None:
        controller = SimulatedDexHandController()
        controller.connect()

        results = controller.clear_errors(hand="left")

        self.assertEqual(len(results), 6)
        self.assertTrue(all(isinstance(result, ClearErrorResult) for result in results))

    def test_simulated_broadcast_stage_updates_multiple_boards_once(self) -> None:
        controller = SimulatedDexHandController(
            DexHandConnectionConfig(motion_max_angle_delta=100.0)
        )
        controller.connect()
        controller.start_background_receive()

        previews = controller.send_joint_stage(
            {"index_dip": 15.0, "index_mcp": 18.0, "middle_mcp": 25.0},
            hand="left",
            use_broadcast=True,
        )

        self.assertEqual(len(previews), 1)
        self.assertEqual(
            set(previews[0].enabled_joints),
            {"ff_dip", "ff_mcp", "mf_mcp"},
        )
        self.assertEqual(controller.get_latest_joint_feedback("index_dip").angle, 15.0)
        self.assertEqual(controller.get_latest_joint_feedback("index_mcp").angle, 18.0)
        self.assertEqual(controller.get_latest_joint_feedback("middle_mcp").angle, 25.0)


if __name__ == "__main__":
    unittest.main()
