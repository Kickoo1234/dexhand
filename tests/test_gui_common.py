import unittest
from pathlib import Path

from dexhand_gui_common import SAFETY_GUARD_PRESETS, SIMPLE_POSES, choose_detected_hand
from dexhand_protocol import HandProbeResult


class SimplePoseTests(unittest.TestCase):
    def test_fist_preset_uses_fuller_closure_targets(self) -> None:
        fist = SIMPLE_POSES["Fist"]

        self.assertLessEqual(fist["thumb_mcp"], 40.0)
        self.assertLessEqual(fist["thumb_rotation"], 15.0)
        self.assertGreaterEqual(fist["index_mcp"], 80.0)
        self.assertGreaterEqual(fist["middle_mcp"], 80.0)
        self.assertGreaterEqual(fist["ring_mcp"], 75.0)
        self.assertGreaterEqual(fist["little_mcp"], 70.0)

    def test_simple_presets_include_palm_and_thumb_spread_joints(self) -> None:
        for pose in SIMPLE_POSES.values():
            self.assertIn("thumb_rotation", pose)
            self.assertIn("finger_spread", pose)
        self.assertEqual(SIMPLE_POSES["Open"]["finger_spread"], 0.0)
        self.assertGreater(SIMPLE_POSES["Pinch"]["thumb_rotation"], 0.0)

    def test_open_preset_extends_instead_of_spreading(self) -> None:
        open_pose = SIMPLE_POSES["Open"]

        self.assertEqual(open_pose["finger_spread"], 0.0)
        self.assertEqual(open_pose["thumb_mcp"], 0.0)
        self.assertEqual(open_pose["thumb_rotation"], 0.0)
        self.assertEqual(open_pose["middle_mcp"], 0.0)
        self.assertEqual(open_pose["ring_mcp"], 0.0)
        self.assertEqual(open_pose["little_mcp"], 0.0)

    def test_safety_guard_presets_make_large_moves_explicit(self) -> None:
        self.assertEqual(SAFETY_GUARD_PRESETS["Conservative 10 deg"], 10.0)
        self.assertEqual(SAFETY_GUARD_PRESETS["Trajectory 45 deg"], 45.0)
        self.assertEqual(SAFETY_GUARD_PRESETS["Full pose 100 deg"], 100.0)


class HandDetectionTests(unittest.TestCase):
    @staticmethod
    def _result(left: int, right: int, probable: str | None = None) -> HandProbeResult:
        return HandProbeResult(
            frames_seen=left + right,
            unique_can_ids=(),
            probable_hand=probable,
            firmware_versions={
                "left": {board_id: 1 for board_id in range(0x01, 0x01 + left)},
                "right": {board_id: 1 for board_id in range(0x07, 0x07 + right)},
            },
            sampled_frames=(),
        )

    def test_selects_only_responding_hand(self) -> None:
        self.assertEqual(choose_detected_hand(self._result(0, 6)), "right")

    def test_selects_side_with_more_responding_boards(self) -> None:
        self.assertEqual(choose_detected_hand(self._result(2, 5), preferred="left"), "right")

    def test_uses_preference_only_for_tie(self) -> None:
        self.assertEqual(choose_detected_hand(self._result(6, 6), preferred="right"), "right")

    def test_rejects_absent_hand(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "No DexHand boards responded"):
            choose_detected_hand(self._result(0, 0))


class SimpleDashboardStagingAssetTests(unittest.TestCase):
    def test_simple_dashboard_exposes_one_step_builder_and_keeps_viewer_rpc_unchanged(self) -> None:
        root = Path(__file__).resolve().parents[1]
        source = (root / "dexhand_gui_simple.py").read_text(encoding="utf-8")
        interaction = (root / "dexhand_visualizer" / "web" / "interaction-controller.js").read_text(
            encoding="utf-8"
        )

        for label in ("Staged Action", "Run Step", "Stop", "Add", "Remove", "Clear"):
            self.assertIn(label, source)
        self.assertIn("synchronized 50 Hz setpoints", source)
        self.assertIn("Restarting the existing 3D viewer session", source)
        self.assertIn("finally:\n                # A timeout or malformed clear-error response", source)
        self.assertIn('cancel_event=lease.cancel_event', source)
        self.assertIn('work, cancellable=True', source)
        self.assertNotIn("staged_action", interaction)


if __name__ == "__main__":
    unittest.main()
