import unittest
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
    def __init__(self) -> None:
        self.stages = []

    def send_joint_stage(self, **kwargs):
        self.stages.append(kwargs)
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


if __name__ == "__main__":
    unittest.main()
