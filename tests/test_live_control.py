import threading
import time
import unittest
from dataclasses import dataclass

from dexhand_actions import DashboardMotionGate, StagedActionCoordinator, StagedRunSettings
from dexhand_live_control import ViewerControlService, ViewerMotionSettings
from dexhand_simulation import SimulatedDexHandController
from dexhand_protocol import all_joint_names, resolve_joint
from dexhand_transport import ZCANException


@dataclass(frozen=True)
class _Feedback:
    angle: float


@dataclass(frozen=True)
class _Config:
    motion_max_angle_delta: float = 10.0


class _FakeController:
    def __init__(self, move_immediately: bool = True) -> None:
        self.is_connected = True
        self.is_receiving = True
        self.config = _Config()
        self.move_immediately = move_immediately
        self.angles = {joint: 0.0 for joint in all_joint_names()}
        self.timestamps = {
            board_id: time.monotonic()
            for hand in ("left", "right")
            for joint in all_joint_names()
            for board_id in (resolve_joint(joint, hand).board_id,)
        }
        self.commands = []
        self.command_event = threading.Event()

    def get_latest_joint_feedback(self, joint_name, hand="left"):
        canonical = resolve_joint(joint_name, hand).joint_name
        return _Feedback(self.angles[canonical])

    def get_latest_feedback_timestamp(self, board_id):
        return self.timestamps.get(board_id)

    def send_named_joint_command(self, joint_name, angle, hand="left", **kwargs):
        canonical = resolve_joint(joint_name, hand).joint_name
        self.commands.append((canonical, angle, kwargs))
        if self.move_immediately:
            self.angles[canonical] = angle
            self.timestamps[resolve_joint(canonical, hand).board_id] = time.monotonic()
        self.command_event.set()


class ViewerControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = _FakeController()
        self.service = ViewerControlService(
            self.controller,
            "left",
            ("index_mcp", "finger_spread"),
        )
        self.service.set_settings(
            ViewerMotionSettings(
                velocity_degrees_per_second=20.0,
                current=20,
                safety_guard_degrees=10.0,
            )
        )

    def tearDown(self) -> None:
        self.service.close("test complete")

    def test_state_contains_measured_angles(self) -> None:
        state = self.service.get_state()
        self.assertTrue(state["connected"])
        self.assertEqual(state["joints"]["index_mcp"]["measured_deg"], 0.0)

    def test_drag_is_velocity_limited_and_reaches_released_target(self) -> None:
        self.service.motion.begin_drag("index_mcp", 1)
        self.service.motion.update_drag("index_mcp", 5.0, 2)
        self.assertTrue(self.controller.command_event.wait(0.5))
        first_angle = self.controller.commands[0][1]
        self.assertLessEqual(first_angle, 1.0)
        self.service.motion.end_drag("index_mcp", 5.0, 3)
        self.service.motion.wait_for_idle(timeout=1.0)
        self.assertLessEqual(abs(self.controller.angles["ff_mcp"] - 5.0), 1.0)

    def test_target_is_clamped_to_slider_limits(self) -> None:
        self.service.motion.begin_drag("index_mcp", 1)
        status = self.service.motion.update_drag("index_mcp", 150.0, 2)
        self.assertEqual(status["target_deg"], 100.0)

    def test_dashboard_motion_excludes_drag(self) -> None:
        owner = self.service.motion.begin_dashboard_motion("pose")
        try:
            with self.assertRaisesRegex(ZCANException, "busy"):
                self.service.motion.begin_drag("index_mcp", 1)
        finally:
            self.service.motion.end_dashboard_motion(owner)

    def test_stale_sequences_are_rejected(self) -> None:
        self.service.motion.begin_drag("index_mcp", 2)
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.service.motion.update_drag("index_mcp", 5.0, 2)

    def test_stale_feedback_stops_motion(self) -> None:
        address = resolve_joint("index_mcp", "left")
        self.controller.timestamps[address.board_id] = time.monotonic() - 10.0
        with self.assertRaisesRegex(ZCANException, "stale"):
            self.service.motion.begin_drag("index_mcp", 1)

    def test_abandoned_viewer_drag_releases_motion_owner(self) -> None:
        self.service.set_settings(
            ViewerMotionSettings(
                velocity_degrees_per_second=20.0,
                current=20,
                safety_guard_degrees=10.0,
                command_lease_seconds=0.15,
            )
        )
        self.service.motion.begin_drag("index_mcp", 1)
        self.service.motion.update_drag("index_mcp", 1.0, 2)
        self.service.motion.wait_for_idle(timeout=0.75)
        self.assertIsNone(self.service.motion.active_owner)
        owner = self.service.motion.begin_dashboard_motion("pose")
        self.service.motion.end_dashboard_motion(owner)

    def test_cancel_all_releases_drag_for_recovery_operation(self) -> None:
        self.service.motion.begin_drag("index_mcp", 1)
        self.service.motion.update_drag("index_mcp", 5.0, 2)

        self.service.motion.cancel_all("Clearing motor errors")
        self.service.motion.wait_for_idle(timeout=1.0)

        self.assertIsNone(self.service.motion.active_owner)
        owner = self.service.motion.begin_dashboard_motion("clear errors")
        self.service.motion.end_dashboard_motion(owner)

    def test_staged_target_rpc_updates_shared_action_without_live_command(self) -> None:
        staged = StagedActionCoordinator(DashboardMotionGate())
        staged.set_settings(StagedRunSettings("impedance_grasp", 20.0, 20, 45.0))
        service = ViewerControlService(
            self.controller,
            "left",
            ("index_mcp",),
            staged_actions=staged,
        )

        response = service.dispatch(
            {"method": "stage_target", "params": {"joint": "index_mcp", "target_deg": 35.0}}
        )

        self.assertEqual(response["staged_action"]["targets"][0]["joint"], "index_mcp")
        self.assertEqual(response["staged_action"]["targets"][0]["target_deg"], 35.0)
        self.assertEqual(self.controller.commands, [])

        polled = service.get_state()["staged_action"]
        self.assertEqual(polled["targets"][0]["joint"], "index_mcp")
        self.assertEqual(staged.snapshot("left").targets[0][0], "ff_mcp")


class SimulatedViewerIntegrationTests(unittest.TestCase):
    def test_simulated_controller_feedback_and_drag_flow_through_service(self) -> None:
        controller = SimulatedDexHandController()
        controller.connect()
        controller.enable_feedback("left", period_ms=100)
        controller.start_background_receive()
        service = ViewerControlService(controller, "left", ("index_mcp",))
        try:
            time.sleep(0.12)
            state = service.get_state()
            self.assertTrue(state["receiving"])
            self.assertIsNotNone(state["feedback_timestamp"])
            service.motion.begin_drag("index_mcp", 1)
            service.motion.end_drag("index_mcp", 4.0, 2)
            service.motion.wait_for_idle(timeout=1.0)
            feedback = controller.get_latest_joint_feedback("index_mcp", "left")
            self.assertIsNotNone(feedback)
            self.assertGreaterEqual(feedback.angle, 3.0)
        finally:
            service.close("test complete")
            controller.close()


if __name__ == "__main__":
    unittest.main()
