import struct
import unittest

from dexhand_protocol import (
    BROADCAST_FRAME_ID,
    CANFD_BRS,
    CanFdFrame,
    ERROR_MESSAGE_BASE,
    build_event,
    decode_motion_feedback_data,
    encode_broadcast_command_payload,
    encode_motor_command_payload,
    preview_broadcast_joint_command,
    preview_named_joint_command,
    resolve_joint,
    scale_joint_angle,
)
from dexhand_cli import parse_canfd_frame


class ProtocolTests(unittest.TestCase):
    def test_encode_motor_command_payload(self) -> None:
        payload = encode_motor_command_payload(
            control_mode="impedance_grasp",
            motor_enable=0x01,
            motor1_pos=0,
            motor2_pos=-100,
            motor1_speed=15000,
            motor2_speed=10000,
            motor1_current=20,
            motor2_current=30,
        )
        self.assertEqual(
            payload,
            bytes.fromhex("77 01 00 00 9c ff 98 3a 10 27 14 1e"),
        )

    def test_scale_joint_angle(self) -> None:
        self.assertEqual(scale_joint_angle(0x03, 2, 45.0, "impedance_grasp"), 4500)
        self.assertNotEqual(scale_joint_angle(0x03, 2, 45.0, "hall_position"), 4500)

    def test_decode_motion_feedback_basic(self) -> None:
        data = bytearray(48)
        struct.pack_into("<h", data, 0, 100)
        struct.pack_into("<h", data, 2, 200)
        struct.pack_into("<h", data, 4, 300)
        struct.pack_into("<h", data, 6, -100)
        struct.pack_into("<h", data, 8, -200)
        struct.pack_into("<h", data, 10, -300)
        struct.pack_into("<h", data, 12, 1234)
        struct.pack_into("<h", data, 14, -567)
        struct.pack_into("<f", data, 16, 1.5)
        struct.pack_into("<f", data, 24, 0.25)
        struct.pack_into("<H", data, 32, 90)
        struct.pack_into("<I", data, 34, 123)
        struct.pack_into("<I", data, 38, 26)
        struct.pack_into("<H", data, 42, 1111)
        struct.pack_into("<H", data, 44, 2222)
        data[46] = 1
        data[47] = 2

        feedback = decode_motion_feedback_data(0x03, bytes(data))
        self.assertIsNotNone(feedback)
        assert feedback is not None
        self.assertEqual(feedback.motor1.current, 100)
        self.assertEqual(feedback.motor1.velocity, 200)
        self.assertEqual(feedback.motor1.position, 300)
        self.assertAlmostEqual(feedback.motor1.angle, 12.34)
        self.assertEqual(feedback.motor1.encoder_value, 1111)
        self.assertEqual(feedback.motor1.error_code, 1)
        self.assertEqual(feedback.motor2.current, -100)
        self.assertAlmostEqual(feedback.motor2.angle, -5.67)
        self.assertIsNotNone(feedback.touch)
        assert feedback.touch is not None
        self.assertAlmostEqual(feedback.touch.normal_force, 1.5)
        self.assertEqual(feedback.touch.direction, 90)

    def test_named_joint_resolution_and_preview(self) -> None:
        address = resolve_joint("index_mcp", "left")
        self.assertEqual(address.board_id, 0x03)
        self.assertEqual(address.motor_number, 2)

        preview = preview_named_joint_command("index_mcp", 5.0, hand="left")
        self.assertEqual(preview.can_id, 0x103)
        self.assertEqual(preview.motor_enable, 0x02)
        self.assertIsNone(preview.motor1_target_angle)
        self.assertEqual(preview.motor2_target_angle, 5.0)

    def test_named_joint_preview_zeroes_disabled_peer_fields(self) -> None:
        preview = preview_named_joint_command("thumb_dip", 5.0, hand="left")
        self.assertEqual(preview.motor_enable, 0x01)
        self.assertEqual(preview.motor2_pos, 0)
        self.assertEqual(preview.motor2_speed, 0)
        self.assertEqual(preview.motor2_current, 10)

    def test_parse_canfd_frame(self) -> None:
        frame = parse_canfd_frame("0x123:01 02-03_04")
        self.assertEqual(frame, CanFdFrame(0x123, bytes.fromhex("01 02 03 04"), CANFD_BRS))

    def test_warning_frame_event_kind(self) -> None:
        event = build_event(CanFdFrame(ERROR_MESSAGE_BASE + 0x01, bytes.fromhex("ef 02 01")))
        self.assertEqual(event.kind, "warning")
        self.assertIn("warning", event.description)

    def test_broadcast_joint_command_payload_shape(self) -> None:
        preview = preview_broadcast_joint_command(
            {"index_mcp": 30.0, "middle_mcp": 35.0},
            hand="left",
            speeds={"ff_mcp": 1234, "mf_mcp": 1234},
            currents={"ff_mcp": 25, "mf_mcp": 25},
        )

        self.assertEqual(preview.can_id, BROADCAST_FRAME_ID)
        self.assertEqual(len(preview.payload), 64)
        self.assertEqual(preview.payload[0], 0x77)
        self.assertEqual(preview.payload[1], 0x05)
        self.assertEqual(preview.payload[2], 0x00)
        self.assertEqual(preview.payload[3], 0x00)

        payload = encode_broadcast_command_payload(
            control_mode="impedance_grasp",
            hand="right",
            enabled_joints=("ring_mcp",),
            positions={"rf_mcp": 4500},
            speeds={"rf_mcp": 15000},
            currents={"rf_mcp": 20},
        )
        self.assertEqual(len(payload), 64)
        self.assertEqual(payload[2], 0x40)
        self.assertEqual(payload[3], 0x01)


if __name__ == "__main__":
    unittest.main()
