import threading
import time
import unittest

from dexhand_actions import (
    DashboardMotionGate,
    MotionBusyError,
    OneStepAction,
    StagedActionCoordinator,
    StagedRunSettings,
    execute_one_step_action,
    preflight_one_step_action,
)
from dexhand_controller import DexHandConnectionConfig
from dexhand_protocol import BoardFeedback, MotorFeedback, resolve_joint


class OneStepActionTests(unittest.TestCase):
    def test_aliases_update_one_canonical_joint_without_duplicates(self) -> None:
        action = OneStepAction()
        action.upsert("index_dip", 20.0, "left")
        action.upsert("ff_dip", 25.0, "left")

        snapshot = action.snapshot()

        self.assertEqual(len(action), 1)
        self.assertEqual(snapshot.targets, (("ff_dip", 25.0),))

    def test_snapshot_is_ordered_and_immutable_from_later_edits(self) -> None:
        action = OneStepAction()
        action.upsert("ring_mcp", 40.0, "left")
        action.upsert("thumb_dip", 10.0, "left")
        snapshot = action.snapshot()

        action.upsert("thumb_dip", 15.0, "left")

        self.assertEqual(snapshot.targets, (("th_dip", 10.0), ("rf_mcp", 40.0)))
        self.assertEqual(action.snapshot().as_dict()["th_dip"], 15.0)

    def test_remove_clear_and_hand_change(self) -> None:
        action = OneStepAction()
        action.upsert("middle_mcp", 30.0, "left")
        self.assertTrue(action.remove("mf_mcp"))
        action.upsert("middle_mcp", 30.0, "left")

        self.assertTrue(action.bind_hand("right"))
        self.assertEqual(len(action), 0)
        action.upsert("middle_mcp", 35.0, "right")
        action.clear()
        self.assertEqual(len(action), 0)

    def test_rejects_unknown_nonfinite_and_out_of_range_targets(self) -> None:
        action = OneStepAction()
        with self.assertRaisesRegex(ValueError, "Unknown"):
            action.upsert("not_a_joint", 10.0, "left")
        with self.assertRaisesRegex(ValueError, "finite"):
            action.upsert("index_dip", float("nan"), "left")
        with self.assertRaisesRegex(ValueError, "between 0 and 100"):
            action.upsert("index_dip", 101.0, "left")


class DashboardMotionGateTests(unittest.TestCase):
    def test_single_owner_and_cancellation(self) -> None:
        gate = DashboardMotionGate()
        lease = gate.begin("Staged action", cancellable=True)

        with self.assertRaisesRegex(MotionBusyError, "Staged action"):
            gate.begin("Finger")
        self.assertTrue(gate.cancel_active("user_stop"))
        self.assertTrue(lease.cancel_event.is_set())
        self.assertEqual(lease.cancel_reason, "user_stop")

        gate.end(lease)
        self.assertFalse(gate.is_busy)

    def test_safety_cancellation_overrides_user_stop(self) -> None:
        gate = DashboardMotionGate()
        lease = gate.begin("Staged action", cancellable=True)
        lease.request_cancel("user_stop")

        lease.request_cancel("motor_fault")

        self.assertEqual(lease.cancel_reason, "motor_fault")


class _CoordinatorController:
    is_connected = True
    is_receiving = True

    def __init__(self) -> None:
        self.config = DexHandConnectionConfig(motion_max_angle_delta=45.0, motion_max_current=50)
        self.feedback = BoardFeedback(
            0x03,
            MotorFeedback(0, 0, 0, 10.0),
            MotorFeedback(0, 0, 0, 0.0),
        )
        self.feedback_at = time.monotonic()
        self.started = threading.Event()
        self.relaxed = []

    def get_latest_feedback(self, board_id):
        return self.feedback if board_id == 0x03 else None

    def get_latest_feedback_timestamp(self, board_id):
        return self.feedback_at if board_id == 0x03 else None

    def get_latest_joint_feedback(self, joint, hand):
        return self.feedback.motor1

    def send_joint_trajectory(self, **kwargs):
        self.started.set()
        kwargs["cancel_event"].wait(1.0)
        return []

    def relax_boards(self, board_ids):
        self.relaxed.extend(board_ids)
        return [type("Preview", (), {"board_id": board_id})() for board_id in board_ids]


class _ViewerMotion:
    def __init__(self) -> None:
        self.ended = []

    def begin_dashboard_motion(self, label):
        return f"dashboard:{label}"

    def end_dashboard_motion(self, owner):
        self.ended.append(owner)


class StagedActionCoordinatorTests(unittest.TestCase):
    def test_preflight_failure_is_exposed_without_locking_the_editor(self) -> None:
        coordinator = StagedActionCoordinator(DashboardMotionGate())
        coordinator.set_settings(StagedRunSettings("impedance_grasp", 20.0, 20, 45.0))
        controller = _CoordinatorController()

        with self.assertRaisesRegex(ValueError, "Stage at least one joint"):
            coordinator.start(controller, "left", initiator="viewer")

        state = coordinator.state(controller, "left")
        self.assertEqual(state["phase"], "error")
        self.assertIn("Stage at least one joint", state["error"])
        self.assertTrue(state["editable"])

    def test_shared_run_locks_edits_and_user_stop_relaxes(self) -> None:
        gate = DashboardMotionGate()
        events = []
        coordinator = StagedActionCoordinator(gate, lambda event, payload: events.append(event))
        coordinator.set_settings(StagedRunSettings("impedance_grasp", 20.0, 20, 45.0))
        coordinator.upsert("index_dip", 20.0, "left", "viewer")
        controller = _CoordinatorController()
        viewer_motion = _ViewerMotion()

        coordinator.start(
            controller,
            "left",
            initiator="viewer",
            viewer_motion=viewer_motion,
        )
        self.assertTrue(controller.started.wait(0.5))
        state = coordinator.state(controller, "left")
        self.assertFalse(state["editable"])
        self.assertEqual(state["initiator"], "viewer")
        with self.assertRaisesRegex(MotionBusyError, "locked"):
            coordinator.upsert("index_dip", 25.0, "left", "dashboard")

        self.assertTrue(coordinator.stop_viewer_run())
        deadline = time.monotonic() + 1.0
        while coordinator.is_running and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(coordinator.is_running)
        self.assertEqual(controller.relaxed, [0x03])
        self.assertIn("started", events)
        self.assertIn("finished", events)
        self.assertEqual(viewer_motion.ended, ["dashboard:Staged action"])


class _RunController:
    is_connected = True
    is_receiving = True

    def __init__(self, lease, cancel_reason: str | None, motion_after: float = 0.0) -> None:
        self.lease = lease
        self.cancel_reason = cancel_reason
        self.trajectory_kwargs = None
        self.relaxed = []
        self.motion_after = motion_after
        self.trajectory_sent = False

    def get_latest_joint_feedback(self, joint, hand):
        angle = self.motion_after if self.trajectory_sent else 0.0
        return type("Feedback", (), {"angle": angle})()

    def send_joint_trajectory(self, **kwargs):
        self.trajectory_kwargs = kwargs
        self.trajectory_sent = True
        if self.cancel_reason is not None:
            self.lease.request_cancel(self.cancel_reason)
        return [object(), object()]

    def relax_boards(self, board_ids):
        self.relaxed.extend(board_ids)
        return [type("Preview", (), {"board_id": board_id})() for board_id in board_ids]


class OneStepExecutionTests(unittest.TestCase):
    def _run(self, cancel_reason: str | None, motion_after: float = 0.0):
        action = OneStepAction()
        action.upsert("index_dip", 20.0, "left")
        gate = DashboardMotionGate()
        lease = gate.begin("Staged action", cancellable=True)
        controller = _RunController(lease, cancel_reason, motion_after)
        result = execute_one_step_action(
            controller,
            action.snapshot(),
            StagedRunSettings("impedance_grasp", 20.0, 20, 45.0),
            (0x03,),
            lease,
        )
        return controller, result

    def test_uses_hardware_compatible_board_commands_and_relaxes_on_user_stop(self) -> None:
        controller, result = self._run("user_stop")

        self.assertFalse(controller.trajectory_kwargs["use_broadcast"])
        self.assertEqual(controller.relaxed, [0x03])
        self.assertEqual(result.relaxed_boards, (0x03,))
        self.assertEqual(result.completed_samples, 2)

    def test_reports_when_transmission_produced_no_measured_motion(self) -> None:
        _controller, result = self._run(None)

        self.assertFalse(result.motion_observed)
        self.assertEqual(result.max_measured_movement_degrees, 0.0)

    def test_reports_measured_motion(self) -> None:
        _controller, result = self._run(None, motion_after=3.0)

        self.assertTrue(result.motion_observed)
        self.assertEqual(result.max_measured_movement_degrees, 3.0)

    def test_fault_cancellation_does_not_send_relax(self) -> None:
        controller, result = self._run("motor_fault")

        self.assertEqual(controller.relaxed, [])
        self.assertEqual(result.cancel_reason, "motor_fault")


class _PreflightController:
    is_connected = True
    is_receiving = True

    def __init__(self) -> None:
        self.config = DexHandConnectionConfig(motion_max_current=50)
        now = time.monotonic()
        self.now = now
        self.feedback = {}
        self.feedback_at = {}
        for joint, angle in (("index_dip", 10.0), ("middle_mcp", 20.0)):
            address = resolve_joint(joint, "left")
            board = self.feedback.get(address.board_id)
            if board is None:
                board = BoardFeedback(
                    address.board_id,
                    MotorFeedback(0, 0, 0, 0.0),
                    MotorFeedback(0, 0, 0, 0.0),
                )
            motor1 = board.motor1
            motor2 = board.motor2
            if address.motor_number == 1:
                motor1 = MotorFeedback(0, 0, 0, angle)
            else:
                motor2 = MotorFeedback(0, 0, 0, angle)
            self.feedback[address.board_id] = BoardFeedback(address.board_id, motor1, motor2)
            self.feedback_at[address.board_id] = now - 0.1

    def get_latest_feedback(self, board_id):
        return self.feedback.get(board_id)

    def get_latest_feedback_timestamp(self, board_id):
        return self.feedback_at.get(board_id)


class OneStepPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = _PreflightController()
        action = OneStepAction()
        action.upsert("index_dip", 15.0, "left")
        action.upsert("middle_mcp", 25.0, "left")
        self.snapshot = action.snapshot()

    def _preflight(self, **overrides):
        kwargs = {
            "control_mode": "impedance_grasp",
            "velocity_degrees_per_second": 20.0,
            "current": 20,
            "safety_guard_degrees": 10.0,
            "now_monotonic": self.controller.now,
        }
        kwargs.update(overrides)
        return preflight_one_step_action(self.controller, self.snapshot, **kwargs)

    def test_validates_all_joints_and_returns_unique_boards(self) -> None:
        self.assertEqual(self._preflight(), (0x03, 0x04))

    def test_rejects_stale_feedback_without_sending(self) -> None:
        self.controller.feedback_at[0x03] = self.controller.now - 1.0
        with self.assertRaisesRegex(ValueError, "stale"):
            self._preflight()

    def test_rejects_unsupported_mode_current_and_guard(self) -> None:
        with self.assertRaisesRegex(ValueError, "does not accept"):
            self._preflight(control_mode="speed")
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self._preflight(current=60)
        with self.assertRaisesRegex(ValueError, "safety guard"):
            self._preflight(safety_guard_degrees=2.0)

    def test_rejects_feedback_motor_error(self) -> None:
        board = self.controller.feedback[0x03]
        self.controller.feedback[0x03] = BoardFeedback(
            0x03,
            MotorFeedback(0, 0, 0, board.motor1.angle, error_code=4),
            board.motor2,
        )
        with self.assertRaisesRegex(ValueError, "error 0x04"):
            self._preflight()


if __name__ == "__main__":
    unittest.main()
