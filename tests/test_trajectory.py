import unittest
import threading
from unittest.mock import patch

from dexhand_trajectory import (
    TrajectoryPlan,
    TrajectoryWaypoint,
    evaluate_trajectory,
    execute_trajectory,
    make_linear_move_plan,
    sample_trajectory,
)


class _FakeTrajectoryController:
    def __init__(self, cancel_event=None) -> None:
        self.stages = []
        self.cancel_event = cancel_event

    def send_joint_stage(self, **kwargs):
        self.stages.append(kwargs)
        if self.cancel_event is not None:
            self.cancel_event.set()
        return [kwargs]


class TrajectoryTests(unittest.TestCase):
    def test_linear_trajectory_evaluates_between_waypoints(self) -> None:
        plan = make_linear_move_plan(
            {"index_mcp": 0.0},
            {"index_mcp": 10.0},
            duration_seconds=1.0,
            interpolation="linear",
            update_hz=10.0,
        )

        self.assertEqual(evaluate_trajectory(plan, 0.5)["index_mcp"], 5.0)

    def test_cubic_trajectory_uses_smoothstep_interpolation(self) -> None:
        plan = make_linear_move_plan(
            {"index_mcp": 0.0},
            {"index_mcp": 10.0},
            duration_seconds=1.0,
            interpolation="cubic",
            update_hz=10.0,
        )

        self.assertAlmostEqual(evaluate_trajectory(plan, 0.25)["index_mcp"], 1.5625)

    def test_timed_waypoint_plan_samples_until_final_waypoint(self) -> None:
        plan = TrajectoryPlan(
            waypoints=(
                TrajectoryWaypoint(0.0, {"index_mcp": 0.0}),
                TrajectoryWaypoint(0.5, {"index_mcp": 10.0}),
                TrajectoryWaypoint(1.0, {"index_mcp": 20.0}),
            ),
            interpolation="linear",
            update_hz=4.0,
        )

        samples = sample_trajectory(plan)

        self.assertEqual(samples[-1], (1.0, {"index_mcp": 20.0}))
        self.assertEqual(len(samples), 4)

    def test_execute_trajectory_calls_controller_stage_sender(self) -> None:
        controller = _FakeTrajectoryController()
        plan = make_linear_move_plan(
            {"index_mcp": 0.0},
            {"index_mcp": 10.0},
            duration_seconds=0.2,
            interpolation="linear",
            update_hz=10.0,
        )

        with patch("dexhand_trajectory.time.sleep"):
            sent = execute_trajectory(controller, plan, hand="left")

        self.assertEqual(len(sent), 2)
        self.assertEqual(controller.stages[-1]["stage_angles"]["index_mcp"], 10.0)

    def test_cancel_event_prevents_subsequent_samples(self) -> None:
        cancel_event = threading.Event()
        controller = _FakeTrajectoryController(cancel_event)
        plan = make_linear_move_plan(
            {"index_mcp": 0.0},
            {"index_mcp": 10.0},
            duration_seconds=1.0,
            interpolation="linear",
            update_hz=50.0,
        )

        sent = execute_trajectory(
            controller,
            plan,
            hand="left",
            use_broadcast=True,
            cancel_event=cancel_event,
        )

        self.assertEqual(len(sent), 1)
        self.assertEqual(len(controller.stages), 1)
        self.assertTrue(controller.stages[0]["use_broadcast"])

    def test_pre_cancelled_trajectory_sends_nothing(self) -> None:
        cancel_event = threading.Event()
        cancel_event.set()
        controller = _FakeTrajectoryController()
        plan = make_linear_move_plan(
            {"index_mcp": 0.0},
            {"index_mcp": 10.0},
            duration_seconds=0.2,
        )

        sent = execute_trajectory(controller, plan, cancel_event=cancel_event)

        self.assertEqual(sent, [])
        self.assertEqual(controller.stages, [])


if __name__ == "__main__":
    unittest.main()
