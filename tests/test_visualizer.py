import subprocess
import unittest
from pathlib import Path

from dexhand_visualizer.bridge import ViewerBridgeClient, ViewerBridgeError, ViewerBridgeServer
from dexhand_visualizer.launcher import ViewerProcessManager, build_viewer_command
from dexhand_visualizer.metadata import build_joint_metadata


class _FakeProcess:
    def __init__(self, returncode=None, stderr_text="") -> None:
        self.returncode = returncode
        self.stderr = _FakeStream(stderr_text)
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class _FakeStream:
    def __init__(self, text: str) -> None:
        self.text = text

    def read(self) -> str:
        return self.text


class VisualizerMetadataTests(unittest.TestCase):
    def test_left_hand_contains_six_complete_boards(self) -> None:
        markers = build_joint_metadata("left")
        self.assertEqual(len(markers), 12)
        self.assertEqual(
            {(marker.board_id, marker.motor) for marker in markers},
            {(board_id, motor) for board_id in range(0x01, 0x07) for motor in (1, 2)},
        )
        self.assertEqual(len({marker.joint for marker in markers}), 12)

    def test_right_hand_mirrors_positions_and_board_ids(self) -> None:
        left = build_joint_metadata("left")
        right = build_joint_metadata("right")
        for left_marker, right_marker in zip(left, right):
            self.assertEqual(right_marker.board_id, left_marker.board_id + 6)
            self.assertEqual(right_marker.motor, left_marker.motor)
            self.assertEqual(right_marker.position[0], -left_marker.position[0])
            self.assertEqual(right_marker.position[1:], left_marker.position[1:])

    def test_finger_spread_is_board_two_motor_two(self) -> None:
        spread = next(marker for marker in build_joint_metadata("left") if marker.joint == "finger_spread")
        self.assertEqual((spread.board_id, spread.motor, spread.kind), (0x02, 2, "spread"))
        self.assertGreater(spread.position[1], 12.0)
        self.assertEqual(spread.limits, (0.0, 100.0))
        self.assertEqual(spread.drag_axis, "horizontal")
        self.assertEqual(
            dict(spread.couplings),
            {"index": 0.45, "middle": 0.15, "ring": -0.15, "little": -0.45},
        )

    def test_every_joint_has_configurable_kinematics_and_limits(self) -> None:
        for marker in build_joint_metadata("left"):
            self.assertEqual(len(marker.pivot), 3)
            self.assertEqual(len(marker.axis), 3)
            self.assertNotEqual(marker.axis, (0.0, 0.0, 0.0))
            self.assertEqual(marker.limits, (0.0, 100.0))
            self.assertGreater(marker.drag_degrees_per_pixel, 0.0)

    def test_joint_marker_centers_leave_room_for_larger_hitboxes(self) -> None:
        markers = [marker for marker in build_joint_metadata("left") if marker.kind == "joint"]
        minimum_distance = min(
            sum((first.position[index] - second.position[index]) ** 2 for index in range(2)) ** 0.5
            for marker_index, first in enumerate(markers)
            for second in markers[marker_index + 1 :]
        )
        self.assertGreater(minimum_distance, 1.4)

    def test_visualizer_package_does_not_import_controller(self) -> None:
        package_root = Path(__file__).resolve().parents[1] / "dexhand_visualizer"
        source = "\n".join(path.read_text(encoding="utf-8") for path in package_root.glob("*.py"))
        self.assertNotIn("dexhand_controller", source)
        self.assertNotIn("DexHandController", source)

    def test_viewer_ui_defaults_to_hidden_labels_and_exposes_compatibility_api(self) -> None:
        web_root = Path(__file__).resolve().parents[1] / "dexhand_visualizer" / "web"
        markup = (web_root / "index.html").read_text(encoding="utf-8")
        main_source = (web_root / "main.js").read_text(encoding="utf-8")
        self.assertIn('id="toggle-labels"', markup)
        self.assertIn('aria-pressed="false"', markup)
        self.assertIn('id="board-labels"', markup)
        self.assertIn('hidden></div>', markup)
        for name in (
            "resetView", "fitView", "selectJoint", "setMeasuredAngles",
            "jointSnapshot", "cameraSnapshot", "setInteractionMode",
            "stagedActionSnapshot",
        ):
            self.assertIn(name, main_source)

    def test_web_modules_keep_live_rpcs_and_add_staged_action_surface(self) -> None:
        web_root = Path(__file__).resolve().parents[1] / "dexhand_visualizer" / "web"
        command_source = (web_root / "motion-command.js").read_text(encoding="utf-8")
        bridge_source = (web_root / "bridge-adapter.js").read_text(encoding="utf-8")
        combined = command_source + bridge_source
        for method in (
            "get_state", "begin_drag", "update_drag", "end_drag", "cancel_drag",
            "stage_target", "remove_staged_target", "clear_staged_action",
            "run_staged_action", "stop_staged_action",
        ):
            self.assertIn(method, combined)

    def test_camera_and_motor_gestures_use_distinct_hit_roles(self) -> None:
        web_root = Path(__file__).resolve().parents[1] / "dexhand_visualizer" / "web"
        renderer_source = (web_root / "hand-renderer.js").read_text(encoding="utf-8")
        interaction_source = (web_root / "interaction-controller.js").read_text(encoding="utf-8")
        self.assertIn('hit.userData.role = "marker"', renderer_source)
        self.assertIn('userData.role = "gizmo"', renderer_source)
        self.assertIn('"navigate-camera"', interaction_source)
        self.assertIn('"command-joint"', interaction_source)
        self.assertIn('{ capture: true }', interaction_source)
        self.assertIn("selected gizmo is authoritative", renderer_source)
        self.assertIn("intersectObject(selectedGizmo", renderer_source)


class VisualizerProcessTests(unittest.TestCase):
    def test_build_command_uses_selected_hand(self) -> None:
        self.assertEqual(
            build_viewer_command("right", "127.0.0.1", 4567, "secret", executable="python-test"),
            [
                "python-test", "-m", "dexhand_visualizer", "--hand", "right",
                "--bridge-host", "127.0.0.1", "--bridge-port", "4567",
                "--bridge-token", "secret",
            ],
        )

    def test_launch_prevents_duplicate_and_close_terminates_child(self) -> None:
        calls = []
        process = _FakeProcess()

        def fake_popen(command, **kwargs):
            calls.append((command, kwargs))
            return process

        manager = ViewerProcessManager(popen_factory=fake_popen)
        self.assertTrue(manager.launch("left", "127.0.0.1", 4567, "secret", executable="python-test"))
        self.assertFalse(manager.launch("right", "127.0.0.1", 4567, "secret", executable="python-test"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][4], "left")
        self.assertIn("--bridge-token", calls[0][0])

        manager.close()
        self.assertTrue(process.terminated)

    def test_consume_exit_error_returns_stderr(self) -> None:
        process = _FakeProcess(returncode=1, stderr_text="WebView2 missing")
        manager = ViewerProcessManager(popen_factory=lambda *args, **kwargs: process)
        manager.launch("left", "127.0.0.1", 4567, "secret", executable="python-test")
        self.assertEqual(manager.consume_exit_error(), "WebView2 missing")
        self.assertIsNone(manager.consume_exit_error())

    def test_close_kills_child_that_will_not_terminate(self) -> None:
        process = _FakeProcess()

        def wait(timeout=None):
            if not process.killed:
                raise subprocess.TimeoutExpired("viewer", timeout)
            return process.returncode

        process.wait = wait
        manager = ViewerProcessManager(popen_factory=lambda *args, **kwargs: process)
        manager.launch("left", "127.0.0.1", 4567, "secret", executable="python-test")
        manager.close()
        self.assertTrue(process.terminated)
        self.assertTrue(process.killed)


class ViewerBridgeTests(unittest.TestCase):
    def test_authenticated_round_trip(self) -> None:
        server = ViewerBridgeServer(lambda request: {"method": request["method"]})
        server.start()
        try:
            client = ViewerBridgeClient(server.host, server.port, server.token)
            self.assertEqual(client.call("get_state"), {"method": "get_state"})
        finally:
            server.close()

    def test_wrong_token_is_rejected(self) -> None:
        server = ViewerBridgeServer(lambda request: {})
        server.start()
        try:
            client = ViewerBridgeClient(server.host, server.port, "wrong")
            with self.assertRaisesRegex(ViewerBridgeError, "authentication"):
                client.call("get_state")
        finally:
            server.close()


if __name__ == "__main__":
    unittest.main()
