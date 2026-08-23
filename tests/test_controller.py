import unittest
import threading
from unittest.mock import patch

from dexhand_controller import DexHandConnectionConfig, DexHandController
from dexhand_protocol import (
    BROADCAST_FRAME_ID,
    BoardFeedback,
    HandProbeResult,
    MotorFeedback,
    preview_joint_command,
)
from dexhand_transport import ZCANException


class _AliveThread:
    def is_alive(self) -> bool:
        return True


class _FakeCan:
    channel_handle = object()

    def __init__(self) -> None:
        self.transmitted = []

    def transmit(self, frame) -> None:
        self.transmitted.append(frame)

    def probe_hand(self, seconds: float = 0.25) -> HandProbeResult:
        return HandProbeResult(
            frames_seen=6,
            unique_can_ids=(),
            probable_hand="left",
            firmware_versions={"left": {board_id: 1 for board_id in range(1, 7)}, "right": {}},
            sampled_frames=(),
        )


def _feedback(board_id: int = 0x03) -> BoardFeedback:
    return BoardFeedback(
        board_id=board_id,
        motor1=MotorFeedback(current=0, velocity=0, position=1000, angle=10.0),
        motor2=MotorFeedback(current=0, velocity=0, position=2000, angle=20.0),
    )


class ControllerSafetyGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = DexHandController(
            DexHandConnectionConfig(motion_max_angle_delta=10.0, motion_max_current=50)
        )
        self.fake_can = _FakeCan()
        self.controller._can = self.fake_can
        self.controller._receive_thread = _AliveThread()
        with self.controller._state_lock:
            self.controller._latest_feedback[0x03] = _feedback()

    def _preview(self, angle1: float = 12.0, angle2: float = 22.0, current: int = 20):
        return preview_joint_command(
            board_id=0x03,
            control_mode="impedance_grasp",
            motor_enable=0x03,
            motor1_angle=angle1,
            motor2_angle=angle2,
            motor1_speed=15000,
            motor2_speed=15000,
            motor1_current=current,
            motor2_current=current,
        )

    def test_successful_preview_transmits_frame(self) -> None:
        preview = self._preview()

        self.controller.send_previewed_motor_command(preview)

        self.assertEqual(self.fake_can.transmitted, [preview.frame])
        record = self.controller.get_last_motion_command(0x03)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.preview, preview)

    def test_probe_hand_requires_idle_receive_and_delegates_to_transport(self) -> None:
        self.controller._receive_thread = None

        result = self.controller.probe_hand(seconds=0.1)

        self.assertEqual(result.probable_hand, "left")
        self.assertEqual(len(result.firmware_versions["left"]), 6)

    def test_rejected_preview_does_not_replace_last_command(self) -> None:
        accepted = self._preview()
        self.controller.send_previewed_motor_command(accepted)

        with self.assertRaisesRegex(ZCANException, "current exceeds"):
            self.controller.send_previewed_motor_command(self._preview(current=60))

        record = self.controller.get_last_motion_command(0x03)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.preview, accepted)

    def test_requires_background_receive(self) -> None:
        self.controller._receive_thread = None

        with self.assertRaisesRegex(ZCANException, "Start background receive"):
            self.controller.send_previewed_motor_command(self._preview())
        self.assertEqual(self.fake_can.transmitted, [])

    def test_requires_live_feedback(self) -> None:
        with self.controller._state_lock:
            self.controller._latest_feedback.clear()

        with self.assertRaisesRegex(ZCANException, "No live feedback"):
            self.controller.send_previewed_motor_command(self._preview())
        self.assertEqual(self.fake_can.transmitted, [])

    def test_rejects_large_angle_delta(self) -> None:
        with self.assertRaisesRegex(ZCANException, "too far from live feedback"):
            self.controller.send_previewed_motor_command(self._preview(angle1=25.0))
        self.assertEqual(self.fake_can.transmitted, [])

    def test_rejects_current_above_limit(self) -> None:
        with self.assertRaisesRegex(ZCANException, "current exceeds"):
            self.controller.send_previewed_motor_command(self._preview(current=60))
        self.assertEqual(self.fake_can.transmitted, [])

    def test_joint_stage_zeroes_disabled_peer_fields(self) -> None:
        previews = self.controller.send_joint_stage(
            {"index_dip": 0.0},
            hand="left",
            current=20,
        )

        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0].motor_enable, 0x01)
        self.assertEqual(previews[0].motor2_pos, 0)
        self.assertEqual(previews[0].motor2_speed, 0)
        self.assertEqual(previews[0].motor2_current, 10)

    def test_relax_boards_deduplicates_and_does_not_touch_other_boards(self) -> None:
        previews = self.controller.relax_boards([0x03, 0x03])

        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0].board_id, 0x03)
        self.assertEqual(previews[0].control_mode, "zero_torque")
        self.assertEqual(previews[0].motor_enable, 0x00)
        self.assertEqual(previews[0].motor1_pos, 1000)
        self.assertEqual(previews[0].motor2_pos, 2000)

    def test_joint_trajectory_streams_frames_by_degrees_per_second(self) -> None:
        self.controller.config = DexHandConnectionConfig(
            motion_max_angle_delta=100.0,
            motion_max_current=50,
        )

        with patch("dexhand_controller.time.sleep"):
            previews = self.controller.send_joint_trajectory(
                {"index_mcp": 40.0},
                hand="left",
                velocity_degrees_per_second=10.0,
                update_hz=10.0,
                lookahead_seconds=0.2,
                minimum_lookahead_degrees=3.0,
                firmware_speed=15000,
                current=20,
            )

        self.assertEqual(len(previews), 20)
        self.assertEqual(len(self.fake_can.transmitted), 20)
        self.assertGreater(previews[0].motor2_target_angle, 21.0)
        self.assertEqual(previews[-1].motor2_target_angle, 40.0)

    def test_joint_trajectory_rejects_invalid_velocity(self) -> None:
        with self.assertRaisesRegex(ValueError, "velocity_degrees_per_second"):
            self.controller.send_joint_trajectory(
                {"index_mcp": 40.0},
                velocity_degrees_per_second=0,
            )

    def test_joint_trajectory_can_use_broadcast_frames(self) -> None:
        self.controller.config = DexHandConnectionConfig(
            motion_max_angle_delta=100.0,
            motion_max_current=50,
        )

        with patch("dexhand_controller.time.sleep"):
            previews = self.controller.send_joint_trajectory(
                {"index_mcp": 40.0},
                hand="left",
                velocity_degrees_per_second=10.0,
                update_hz=10.0,
                firmware_speed=15000,
                current=30,
                use_broadcast=True,
            )

        self.assertEqual(len(previews), 20)
        self.assertEqual(len(self.fake_can.transmitted), 20)
        self.assertTrue(all(frame.can_id == BROADCAST_FRAME_ID for frame in self.fake_can.transmitted))
        self.assertEqual(previews[-1].target_angles["ff_mcp"], 40.0)
        self.assertEqual(previews[-1].currents["ff_mcp"], 30)

    def test_multi_board_trajectory_uses_one_broadcast_per_sample(self) -> None:
        self.controller.config = DexHandConnectionConfig(
            motion_max_angle_delta=100.0,
            motion_max_current=50,
        )
        with self.controller._state_lock:
            self.controller._latest_feedback[0x04] = _feedback(0x04)

        with patch("dexhand_controller.time.sleep"):
            previews = self.controller.send_joint_trajectory(
                {"index_dip": 12.0, "middle_mcp": 22.0},
                hand="left",
                velocity_degrees_per_second=10.0,
                update_hz=10.0,
                current=20,
                use_broadcast=True,
            )

        self.assertEqual(len(previews), 2)
        self.assertEqual(len(self.fake_can.transmitted), 2)
        self.assertTrue(
            all(set(preview.enabled_joints) == {"ff_dip", "mf_mcp"} for preview in previews)
        )

    def test_pre_cancelled_controller_trajectory_sends_no_frames(self) -> None:
        cancel_event = threading.Event()
        cancel_event.set()

        previews = self.controller.send_joint_trajectory(
            {"index_mcp": 22.0},
            hand="left",
            cancel_event=cancel_event,
            use_broadcast=True,
        )

        self.assertEqual(previews, [])
        self.assertEqual(self.fake_can.transmitted, [])


if __name__ == "__main__":
    unittest.main()
