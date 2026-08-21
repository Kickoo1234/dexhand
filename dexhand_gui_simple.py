"""Simple named-joint DexHand021 dashboard."""

from __future__ import annotations

import queue
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, ttk

from dexhand_gui_common import (
    FINGER_JOINTS,
    GuiWorkerMixin,
    SAFETY_GUARD_PRESETS,
    SIMPLE_POSES,
    STRENGTH_PRESETS,
)
from dexhand_wrapper import (
    CONTROL_MODES,
    DexHandConnectionConfig,
    DexHandController,
    DexHandEvent,
    LEFT_HAND_BASE_ID,
    NUM_BOARDS_PER_HAND,
    RIGHT_HAND_BASE_ID,
    ZCANException,
    ZCAN_USBCANFD_200U,
    resolve_joint,
)
from dexhand_simulation import SimulatedDexHandController


class DexHandSimpleDashboard(GuiWorkerMixin, tk.Tk):
    def __init__(self, simulate: bool = False) -> None:
        super().__init__()
        self.simulate = simulate
        self.title("DexHand021 Simple Dashboard" + (" [SIM]" if simulate else ""))
        self.geometry("1040x720")
        self.minsize(900, 620)

        self.controller: DexHandController | None = None
        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.joint_vars: dict[str, tk.DoubleVar] = {}
        self.joint_live_vars: dict[str, tk.StringVar] = {}

        self.dll_var = tk.StringVar(value=str(Path("dep") / "zlgcan.dll"))
        self.device_type_var = tk.StringVar(value=str(ZCAN_USBCANFD_200U))
        self.device_index_var = tk.StringVar(value="0")
        self.channel_var = tk.StringVar(value="1")
        self.hand_var = tk.StringVar(value="left")
        self.status_var = tk.StringVar(value="Disconnected")
        self.strength_var = tk.StringVar(value="gentle")
        self.safety_guard_var = tk.StringVar(value="Trajectory 45 deg")
        self.speed_var = tk.StringVar(value="60")
        self.mode_var = tk.StringVar(value="impedance_grasp")
        self.selected_finger_var = tk.StringVar(value="Index")

        self._build_ui()
        self.after(50, self._poll_controller_events)
        self.after(50, self._poll_ui_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        toolbar = ttk.Frame(self, padding=(10, 8))
        toolbar.grid(row=0, column=0, sticky="ew")
        for column in (1, 3, 5):
            toolbar.columnconfigure(column, weight=1)

        ttk.Label(toolbar, text="Hand").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            toolbar,
            textvariable=self.hand_var,
            values=("left", "right"),
            state="readonly",
            width=8,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 12))

        ttk.Label(toolbar, text="Channel").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(toolbar, from_=0, to=7, textvariable=self.channel_var, width=5).grid(
            row=0, column=3, sticky="w", padx=(6, 12)
        )

        ttk.Label(toolbar, text="Strength").grid(row=0, column=4, sticky="w")
        ttk.Combobox(
            toolbar,
            textvariable=self.strength_var,
            values=tuple(STRENGTH_PRESETS),
            state="readonly",
            width=10,
        ).grid(row=0, column=5, sticky="ew", padx=(6, 12))

        ttk.Button(toolbar, text="Connect", command=self.connect).grid(row=0, column=6, padx=(0, 6))
        ttk.Button(toolbar, text="Reconnect", command=self.reconnect).grid(row=0, column=7, padx=(0, 6))
        ttk.Button(toolbar, text="Disconnect", command=self.disconnect).grid(row=0, column=8)

        settings = ttk.LabelFrame(self, text="Settings", padding=10)
        settings.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(3, weight=1)
        settings.columnconfigure(5, weight=1)
        settings.columnconfigure(7, weight=1)

        ttk.Label(settings, text="DLL").grid(row=0, column=0, sticky="w")
        ttk.Entry(settings, textvariable=self.dll_var).grid(row=0, column=1, sticky="ew", padx=(6, 12))
        ttk.Label(settings, text="Device").grid(row=0, column=2, sticky="w")
        ttk.Entry(settings, textvariable=self.device_type_var, width=8).grid(
            row=0, column=3, sticky="w", padx=(6, 12)
        )
        ttk.Label(settings, text="Index").grid(row=0, column=4, sticky="w")
        ttk.Entry(settings, textvariable=self.device_index_var, width=6).grid(
            row=0, column=5, sticky="w", padx=(6, 12)
        )
        ttk.Label(settings, text="Mode").grid(row=0, column=6, sticky="w")
        ttk.Combobox(
            settings,
            textvariable=self.mode_var,
            values=tuple(CONTROL_MODES),
            state="readonly",
            width=18,
        ).grid(row=0, column=7, sticky="ew", padx=(6, 12))
        ttk.Label(settings, text="Deg/s").grid(row=0, column=8, sticky="w")
        ttk.Entry(settings, textvariable=self.speed_var, width=8).grid(
            row=0, column=9, sticky="w", padx=(6, 0)
        )
        ttk.Label(settings, text="Safety").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Combobox(
            settings,
            textvariable=self.safety_guard_var,
            values=tuple(SAFETY_GUARD_PRESETS),
            state="readonly",
            width=18,
        ).grid(row=1, column=1, sticky="ew", padx=(6, 12), pady=(8, 0))

        main = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 10))

        left = ttk.Frame(main)
        right = ttk.Frame(main)
        main.add(left, weight=3)
        main.add(right, weight=2)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)

        status = ttk.LabelFrame(left, text="Status", padding=10)
        status.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        status.columnconfigure(0, weight=1)
        ttk.Label(status, textvariable=self.status_var).grid(row=0, column=0, sticky="w")
        ttk.Button(status, text="Copy Live Angles", command=self.copy_live_angles).grid(
            row=0, column=1, padx=(10, 6)
        )
        ttk.Button(status, text="Clear Errors", command=self.clear_errors).grid(row=0, column=2, padx=(0, 6))
        ttk.Button(status, text="Relax Hand", command=self.relax_hand).grid(row=0, column=3)

        fingers = ttk.LabelFrame(left, text="Finger Targets", padding=10)
        fingers.grid(row=1, column=0, sticky="nsew")
        fingers.columnconfigure(1, weight=1)
        fingers.columnconfigure(4, weight=1)

        row = 0
        for finger, joints in FINGER_JOINTS.items():
            ttk.Label(fingers, text=finger).grid(row=row, column=0, sticky="w", pady=(6, 2))
            ttk.Button(
                fingers,
                text="Send",
                command=lambda name=finger: self.send_finger(name),
            ).grid(row=row, column=5, sticky="ew", padx=(10, 0), pady=(6, 2))
            row += 1
            for joint in joints:
                label = joint.replace("_", " ").title()
                value_var = tk.DoubleVar(value=0.0)
                live_var = tk.StringVar(value="live n/a")
                self.joint_vars[joint] = value_var
                self.joint_live_vars[joint] = live_var
                ttk.Label(fingers, text=label).grid(row=row, column=0, sticky="w")
                ttk.Scale(
                    fingers,
                    variable=value_var,
                    from_=0.0,
                    to=100.0,
                    orient=tk.HORIZONTAL,
                ).grid(row=row, column=1, columnspan=3, sticky="ew", padx=(8, 8))
                ttk.Label(fingers, textvariable=value_var, width=7).grid(row=row, column=4, sticky="w")
                ttk.Label(fingers, textvariable=live_var, width=18).grid(row=row, column=5, sticky="w")
                row += 1

        presets = ttk.LabelFrame(right, text="Presets", padding=10)
        presets.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        for column in range(2):
            presets.columnconfigure(column, weight=1)
        for index, pose_name in enumerate(SIMPLE_POSES):
            ttk.Button(
                presets,
                text=pose_name,
                command=lambda name=pose_name: self.apply_pose(name),
            ).grid(row=index // 2, column=index % 2, sticky="ew", padx=4, pady=4)
        ttk.Button(presets, text="Send Full Pose", command=self.send_full_pose).grid(
            row=2, column=0, columnspan=2, sticky="ew", padx=4, pady=(10, 4)
        )
        ttk.Button(presets, text="Debug Open", command=self.debug_open_pose).grid(
            row=3, column=0, columnspan=2, sticky="ew", padx=4, pady=(4, 4)
        )

        log_frame = ttk.LabelFrame(right, text="Activity", padding=8)
        log_frame.grid(row=1, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(log_frame, height=18, wrap="word")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)

    def set_status(self, status: str) -> None:
        self.status_var.set(status)

    def connect(self) -> None:
        if self.controller is not None and self.controller.is_connected:
            return
        dll_path = self.dll_var.get()
        device_type = int(self.device_type_var.get(), 0)
        device_index = int(self.device_index_var.get(), 0)
        channel = int(self.channel_var.get(), 0)
        hand = self.hand_var.get()
        safety_guard = self._safety_guard_degrees()

        def work() -> None:
            config = DexHandConnectionConfig(
                dll_path=dll_path,
                device_type=device_type,
                device_index=device_index,
                channel=channel,
                motion_max_current=max(STRENGTH_PRESETS.values()),
                motion_max_angle_delta=safety_guard,
            )
            controller = SimulatedDexHandController(config) if self.simulate else DexHandController(config)
            controller.connect()
            controller.enable_feedback(hand=hand, mode="periodic", period_ms=100)
            controller.start_background_receive()
            self.ui_queue.put(("connected", controller))

        self.run_worker("Connecting...", work)

    def _safety_guard_degrees(self) -> float:
        return SAFETY_GUARD_PRESETS[self.safety_guard_var.get()]

    def reconnect(self) -> None:
        controller = self._require_controller()

        def work() -> None:
            controller.reconnect(attempts=3, delay_seconds=1.0, restart_receive=True)
            self.ui_queue.put(("reconnected", None))

        self.run_worker("Reconnecting...", work)

    def disconnect(self) -> None:
        controller = self.controller
        self.controller = None
        if controller is not None:
            controller.close()
        self.status_var.set("Disconnected")
        self._log("Disconnected")

    def clear_errors(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()

        def work() -> None:
            was_receiving = controller.is_receiving
            if was_receiving:
                controller.stop_background_receive()
            results = controller.clear_errors(hand=hand)
            if was_receiving:
                controller.start_background_receive()
            self.ui_queue.put(("errors_cleared", results))

        self.run_worker("Clearing errors...", work)

    def copy_live_angles(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()
        for joint, var in self.joint_vars.items():
            feedback = controller.get_latest_joint_feedback(joint, hand)
            if feedback is not None:
                var.set(feedback.angle)
        self._log("Copied live joint angles into targets")

    def apply_pose(self, pose_name: str) -> None:
        pose = SIMPLE_POSES[pose_name]
        for joint, angle in pose.items():
            if joint in self.joint_vars:
                self.joint_vars[joint].set(angle)
        self.safety_guard_var.set("Full pose 100 deg")
        self._log(f"Loaded preset: {pose_name}; safety guard set to Full pose 100 deg")

    def send_finger(self, finger: str) -> None:
        joints = FINGER_JOINTS[finger]
        self._send_joint_targets([(joint, self.joint_vars[joint].get()) for joint in joints], f"Sending {finger}")

    def send_full_pose(self) -> None:
        targets = [(joint, var.get()) for joint, var in self.joint_vars.items()]
        self._send_joint_targets(targets, "Sending full pose")

    def debug_open_pose(self) -> None:
        controller = self._require_controller()
        self._apply_safety_guard_to_controller(controller)
        hand = self.hand_var.get()
        mode = self.mode_var.get()
        current = STRENGTH_PRESETS[self.strength_var.get()]
        targets = SIMPLE_POSES["Open"]

        def work() -> None:
            logs: list[str] = ["Debug Open: sending one joint at a time"]
            for joint, target in targets.items():
                address = resolve_joint(joint, hand)
                feedback = controller.get_latest_joint_feedback(joint, hand)
                live = feedback.angle if feedback is not None else None
                preview = controller.preview_named_joint_command(
                    joint_name=joint,
                    angle=target,
                    hand=hand,
                    control_mode=mode,
                    speed=15000,
                    current=current,
                )
                logs.append(
                    f"{joint} board=0x{address.board_id:02X} motor={address.motor_number} "
                    f"live={self._format_optional_float(live)} target={target:.2f} "
                    f"payload={preview.payload.hex(' ')}"
                )
                controller.clear_events()
                try:
                    controller.send_previewed_motor_command(preview)
                except Exception as exc:
                    logs.append(f"  SEND ERROR: {exc}")
                time.sleep(0.25)
                for event in controller.drain_events(max_events=50):
                    if event.kind in ("error", "warning"):
                        logs.append(f"  {event.kind.upper()}: {event.description}")
                after = controller.get_latest_joint_feedback(joint, hand)
                after_angle = after.angle if after is not None else None
                logs.append(f"  after={self._format_optional_float(after_angle)}")
            self.ui_queue.put(("debug_open_done", logs))

        self.run_worker("Debugging Open...", work)

    def relax_hand(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()

        def work() -> None:
            base_id = LEFT_HAND_BASE_ID if hand == "left" else RIGHT_HAND_BASE_ID
            relaxed = 0
            for board_id in range(base_id, base_id + NUM_BOARDS_PER_HAND):
                feedback = controller.get_latest_feedback(board_id)
                if feedback is None:
                    continue
                preview = controller.preview_motor_command(
                    board_id=board_id,
                    control_mode="zero_torque",
                    motor_enable=0x00,
                    motor1_pos=feedback.motor1.position,
                    motor2_pos=feedback.motor2.position,
                    motor1_speed=0,
                    motor2_speed=0,
                    motor1_current=10,
                    motor2_current=10,
                )
                controller.send_previewed_motor_command(preview)
                relaxed += 1
            self.ui_queue.put(("relaxed", relaxed))

        self.run_worker("Relaxing hand...", work)

    def _send_joint_targets(self, targets: list[tuple[str, float]], status: str) -> None:
        controller = self._require_controller()
        self._apply_safety_guard_to_controller(controller)
        hand = self.hand_var.get()
        speed = float(self.speed_var.get())
        current = STRENGTH_PRESETS[self.strength_var.get()]
        mode = self.mode_var.get()

        def work() -> None:
            sent = controller.send_joint_trajectory(
                targets=dict(targets),
                hand=hand,
                control_mode=mode,
                velocity_degrees_per_second=speed,
                update_hz=50.0,
                lookahead_seconds=0.18,
                minimum_lookahead_degrees=3.0,
                firmware_speed=15000,
                current=current,
                use_broadcast=False,
            )
            self.ui_queue.put(("pose_sent", (sent, speed)))

        self.run_worker(status + "...", work)

    def _apply_safety_guard_to_controller(self, controller: DexHandController) -> None:
        selected = self._safety_guard_degrees()
        if controller.config.motion_max_angle_delta != selected:
            controller.config = replace(controller.config, motion_max_angle_delta=selected)
            self._log(f"Applied safety guard: {self.safety_guard_var.get()}")

    def _poll_controller_events(self) -> None:
        controller = self.controller
        if controller is not None:
            for event in controller.drain_events(max_events=100):
                self._handle_event(event)
            if controller.last_receive_error is not None:
                self._log(f"Receive stopped: {controller.last_receive_error}")
                self.status_var.set("Receive error")
        self.after(50, self._poll_controller_events)

    def _poll_ui_queue(self) -> None:
        while True:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_ui_message(kind, payload)
        self.after(50, self._poll_ui_queue)

    def _handle_ui_message(self, kind: str, payload: object) -> None:
        if kind == "connected":
            self.controller = payload  # type: ignore[assignment]
            self.status_var.set("Connected and receiving")
            mode = "SIM" if self.simulate else "hardware"
            self._log(
                f"Connected ({mode}), feedback enabled, background receive started; "
                f"safety guard={self.safety_guard_var.get()}"
            )
        elif kind == "reconnected":
            self.status_var.set("Connected and receiving")
            self._log("Reconnected")
        elif kind == "errors_cleared":
            self.status_var.set("Connected and receiving")
            self._log("Errors cleared")
        elif kind == "pose_sent":
            self.status_var.set("Connected and receiving")
            previews, speed = payload  # type: ignore[misc]
            self._log(f"Sent {len(previews)} trajectory frames at {speed:.1f} deg/s")
        elif kind == "debug_open_done":
            self.status_var.set("Connected and receiving")
            for line in payload:  # type: ignore[union-attr]
                self._log(str(line))
        elif kind == "relaxed":
            self.status_var.set("Connected and receiving")
            self._log(f"Relaxed {payload} boards")
        elif kind == "error":
            self.status_var.set("Error")
            self._log(str(payload))
            messagebox.showerror("DexHand Error", str(payload))

    def _handle_event(self, event: DexHandEvent) -> None:
        if event.kind == "feedback" and event.feedback is not None:
            self._update_live_feedback()
        elif event.kind in ("error", "warning"):
            self._log(event.description)

    def _update_live_feedback(self) -> None:
        controller = self.controller
        if controller is None:
            return
        hand = self.hand_var.get()
        for joint, live_var in self.joint_live_vars.items():
            feedback = controller.get_latest_joint_feedback(joint, hand)
            if feedback is not None:
                live_var.set(f"live {feedback.angle:.2f} deg")

    def _require_controller(self) -> DexHandController:
        if self.controller is None or not self.controller.is_connected:
            raise ZCANException("Connect to DexHand first")
        return self.controller

    def _log(self, text: str) -> None:
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")

    @staticmethod
    def _format_optional_float(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2f}"

    def _on_close(self) -> None:
        try:
            self.disconnect()
        finally:
            self.destroy()


def main() -> None:
    app = DexHandSimpleDashboard()
    app.mainloop()


if __name__ == "__main__":
    main()
