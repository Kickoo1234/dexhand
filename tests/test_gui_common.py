import unittest

from dexhand_gui_common import SAFETY_GUARD_PRESETS, SIMPLE_POSES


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


if __name__ == "__main__":
    unittest.main()
