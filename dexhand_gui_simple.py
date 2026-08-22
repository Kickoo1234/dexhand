"""Simple named-joint DexHand021 dashboard."""

from __future__ import annotations

import queue
import time
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox, ttk

from dexhand_gui_common import (
    FINGER_JOINTS,
    GuiWorkerMixin,
    SAFETY_GUARD_PRESETS,
    SIMPLE_POSES,
    STRENGTH_PRESETS,
    choose_detected_hand,
)
from dexhand_diagnostics import build_diagnostic_report, fault_action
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
from dexhand_live_control import ViewerControlService, ViewerMotionSettings
from dexhand_visualizer.bridge import ViewerBridgeServer
from dexhand_visualizer.launcher import ViewerProcessManager
from dexhand_visualizer.metadata import build_joint_metadata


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
        self._finger_canvas: tk.Canvas | None = None
        self._fault_advice_active = False
        self._temperature_advice_active = False
        self._last_fault_event: DexHandEvent | None = None
        self._recent_fault_events: list[DexHandEvent] = []
        self._activity_entries: list[tuple[str, bool]] = []
        self._viewer_process = ViewerProcessManager()
        self._viewer_bridge: ViewerBridgeServer | None = None
        self._viewer_control: ViewerControlService | None = None
        self._viewer_button: ttk.Button | None = None
        self._connect_button: ttk.Button | None = None
        self._connecting = False
        self._connect_attempt_id = 0

        self.dll_var = tk.StringVar(value=str(DexHandConnectionConfig().dll_path))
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
        self.activity_filter_var = tk.StringVar(value="All activity")

        self._build_ui()
        self.after(50, self._poll_controller_events)
        self.after(50, self._poll_ui_queue)
        self.after(500, self._poll_visualizer_process)
        self.after(250, lambda: self.connect(automatic=True))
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

        self._connect_button = ttk.Button(toolbar, text="Connect", command=self.connect)
        self._connect_button.grid(row=0, column=6, padx=(0, 6))
        ttk.Button(toolbar, text="Disconnect", command=self.disconnect).grid(row=0, column=7)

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
        ttk.Button(status, text="Relax Hand", command=self.relax_hand).grid(row=0, column=3, padx=(0, 6))
        self._viewer_button = ttk.Button(
            status,
            text="3D Hand",
            command=self.open_3d_viewer,
            state="disabled",
        )
        self._viewer_button.grid(row=0, column=4)

        finger_panel = ttk.LabelFrame(left, text="Finger Targets", padding=(10, 6))
        finger_panel.grid(row=1, column=0, sticky="nsew")
        finger_panel.columnconfigure(0, weight=1)
        finger_panel.rowconfigure(0, weight=1)

        finger_canvas = tk.Canvas(finger_panel, highlightthickness=0, borderwidth=0)
        finger_scrollbar = ttk.Scrollbar(
            finger_panel,
            orient=tk.VERTICAL,
            command=finger_canvas.yview,
        )
        finger_canvas.configure(yscrollcommand=finger_scrollbar.set)
        finger_canvas.grid(row=0, column=0, sticky="nsew")
        finger_scrollbar.grid(row=0, column=1, sticky="ns")

        fingers = ttk.Frame(finger_canvas, padding=(0, 4, 4, 8))
        finger_window = finger_canvas.create_window((0, 0), window=fingers, anchor="nw")
        fingers.bind(
            "<Configure>",
            lambda _event: finger_canvas.configure(scrollregion=finger_canvas.bbox("all")),
        )
        finger_canvas.bind(
            "<Configure>",
            lambda event: finger_canvas.itemconfigure(finger_window, width=event.width),
        )
        self._finger_canvas = finger_canvas
        self.bind_all("<MouseWheel>", self._on_finger_mousewheel, add="+")
        self.bind_all("<Button-4>", self._on_finger_mousewheel, add="+")
        self.bind_all("<Button-5>", self._on_finger_mousewheel, add="+")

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
        ttk.Button(presets, text="Open Assist", command=self.open_assist).grid(
            row=4, column=0, columnspan=2, sticky="ew", padx=4, pady=(4, 4)
        )

        log_frame = ttk.LabelFrame(right, text="Activity", padding=8)
        log_frame.grid(row=1, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(1, weight=1)

        activity_controls = ttk.Frame(log_frame)
        activity_controls.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        activity_controls.columnconfigure(1, weight=1)
        ttk.Label(activity_controls, text="Show").grid(row=0, column=0, sticky="w", padx=(0, 6))
        activity_filter = ttk.Combobox(
            activity_controls,
            textvariable=self.activity_filter_var,
            values=("All activity", "Warnings/errors only"),
            state="readonly",
            width=22,
        )
        activity_filter.grid(row=0, column=1, sticky="w")
        activity_filter.bind("<<ComboboxSelected>>", self._render_activity_log)
        ttk.Button(
            activity_controls,
            text="Copy Diagnostics",
            command=self.copy_diagnostics,
        ).grid(row=0, column=2, sticky="e", padx=(8, 0))

        self.log_text = tk.Text(log_frame, height=18, wrap="word")
        self.log_text.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)

    def _on_finger_mousewheel(self, event: tk.Event) -> str | None:
        canvas = self._finger_canvas
        if canvas is None:
            return None
        pointer_x = self.winfo_pointerx()
        pointer_y = self.winfo_pointery()
        left = canvas.winfo_rootx()
        top = canvas.winfo_rooty()
        if not (left <= pointer_x < left + canvas.winfo_width() and top <= pointer_y < top + canvas.winfo_height()):
            return None

        if getattr(event, "num", None) == 4:
            units = -1
        elif getattr(event, "num", None) == 5:
            units = 1
        else:
            delta = int(getattr(event, "delta", 0))
            if delta == 0:
                return None
            units = -1 if delta > 0 else 1
        canvas.yview_scroll(units, "units")
        return "break"

    def set_status(self, status: str) -> None:
        self.status_var.set(status)

    def connect(self, automatic: bool = False) -> None:
        if self._connecting or (self.controller is not None and self.controller.is_connected):
            return
        self._connecting = True
        self._connect_attempt_id += 1
        attempt_id = self._connect_attempt_id
        if self._connect_button is not None:
            self._connect_button.configure(state="disabled")
        dll_path = self.dll_var.get()
        device_type = int(self.device_type_var.get(), 0)
        device_index = int(self.device_index_var.get(), 0)
        channel = int(self.channel_var.get(), 0)
        hand = self.hand_var.get()
        safety_guard = self._safety_guard_degrees()

        def work() -> None:
            controller = None
            try:
                config = DexHandConnectionConfig(
                    dll_path=dll_path,
                    device_type=device_type,
                    device_index=device_index,
                    channel=channel,
                    motion_max_current=max(STRENGTH_PRESETS.values()),
                    motion_max_angle_delta=safety_guard,
                )
                controller = (
                    SimulatedDexHandController(config)
                    if self.simulate
                    else DexHandController(config)
                )
                controller.connect()
                probe = controller.probe_hand(seconds=0.25)
                if attempt_id != self._connect_attempt_id:
                    controller.close()
                    return
                detected_hand = choose_detected_hand(probe, preferred=hand)
                feedback_results = controller.enable_feedback(
                    hand=detected_hand,
                    mode="periodic",
                    period_ms=100,
                )
                controller.start_background_receive()
                self.ui_queue.put(
                    ("connected", (attempt_id, controller, detected_hand, probe, feedback_results))
                )
            except Exception as exc:
                if controller is not None:
                    controller.close()
                self.ui_queue.put(("connect_failed", (attempt_id, exc, automatic)))

        self.run_worker("Detecting DexHand...", work)

    def _safety_guard_degrees(self) -> float:
        return SAFETY_GUARD_PRESETS[self.safety_guard_var.get()]

    def disconnect(self) -> None:
        self._connect_attempt_id += 1
        self._connecting = False
        self._shutdown_viewer_session()
        controller = self.controller
        self.controller = None
        if controller is not None:
            controller.close()
        if self._viewer_button is not None:
            self._viewer_button.configure(state="disabled")
        if self._connect_button is not None:
            self._connect_button.configure(state="normal")
        self.status_var.set("Disconnected")
        self._log("Disconnected")

    def open_3d_viewer(self) -> None:
        controller = self._require_controller()
        if not controller.is_receiving:
            raise ZCANException("Start live feedback before opening the 3D viewer")
        hand = self.hand_var.get()
        if self._viewer_process.is_running:
            self._log("3D viewer is already open")
            return
        joints = tuple(marker.joint for marker in build_joint_metadata(hand))
        control = ViewerControlService(
            controller,
            hand,
            joints,
            target_callback=lambda joint, target: self.ui_queue.put(
                ("viewer_target", (joint, target))
            ),
        )
        control.set_settings(self._current_viewer_motion_settings())
        bridge = ViewerBridgeServer(control.dispatch)
        try:
            bridge.start()
            launched = self._viewer_process.launch(
                hand,
                bridge.host,
                bridge.port,
                bridge.token,
            )
        except Exception as exc:
            control.close("3D viewer failed to launch")
            bridge.close()
            self._log(f"Could not launch 3D viewer: {exc}", major=True)
            messagebox.showerror("DexHand 3D Viewer", str(exc))
            return
        if launched:
            self._viewer_control = control
            self._viewer_bridge = bridge
            self._log(f"Opening live 3D viewer for {hand} hand")
        else:
            control.close()
            bridge.close()
            self._log("3D viewer is already open")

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

        self._run_motion_worker("Clearing errors...", work)

    def copy_live_angles(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()
        for joint, var in self.joint_vars.items():
            feedback = controller.get_latest_joint_feedback(joint, hand)
            if feedback is not None:
                var.set(feedback.angle)
        self._log("Copied live joint angles into targets")

    def copy_diagnostics(self) -> None:
        if self.controller is None:
            self._log("No controller session is available to diagnose", major=True)
            return
        report = self._build_diagnostic_report(self._last_fault_event, all_boards=True)
        self.clipboard_clear()
        self.clipboard_append(report)
        self.update_idletasks()
        self._log("Copied comprehensive diagnostics to the clipboard")

    def _build_diagnostic_report(
        self,
        event: DexHandEvent | None = None,
        *,
        all_boards: bool,
    ) -> str:
        controller = self.controller
        if controller is None:
            return "DEXHAND021 DIAGNOSTIC SNAPSHOT\ncontroller=unavailable"
        motion_state = (
            self._viewer_control.motion.snapshot()
            if self._viewer_control is not None
            else {"busy": False, "owner": None, "joint": None, "target_deg": None, "error": None}
        )
        return build_diagnostic_report(
            controller,
            self.hand_var.get(),
            event=event,
            motion_state=motion_state,
            ui_state={
                "mode": self.mode_var.get(),
                "strength": self.strength_var.get(),
                "configured_current_mA": STRENGTH_PRESETS[self.strength_var.get()],
                "velocity_deg_s": self.speed_var.get(),
                "safety_guard": self.safety_guard_var.get(),
                "simulation": self.simulate,
            },
            recent_events=self._recent_fault_events if all_boards else None,
            all_boards=all_boards,
        )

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

    def open_assist(self) -> None:
        controller = self._require_controller()
        self.safety_guard_var.set("Full pose 100 deg")
        self._apply_safety_guard_to_controller(controller)
        hand = self.hand_var.get()
        targets = SIMPLE_POSES["Open"]
        mcp_joints = ("thumb_mcp", "index_mcp", "middle_mcp", "ring_mcp", "little_mcp")

        def work() -> None:
            before = {
                joint: controller.get_latest_joint_feedback(joint, hand)
                for joint in mcp_joints
            }
            controller.clear_events()
            sent = controller.send_joint_trajectory(
                targets=dict(targets),
                hand=hand,
                control_mode="cascaded_pid",
                velocity_degrees_per_second=60.0,
                update_hz=50.0,
                lookahead_seconds=0.18,
                minimum_lookahead_degrees=3.0,
                firmware_speed=15000,
                current=max(STRENGTH_PRESETS.values()),
                use_broadcast=False,
            )
            time.sleep(0.5)
            after = {
                joint: controller.get_latest_joint_feedback(joint, hand)
                for joint in mcp_joints
            }
            events = [
                event.description
                for event in controller.drain_events(max_events=100)
                if event.kind in ("error", "warning")
            ]
            self.ui_queue.put(("open_assist_done", (sent, before, after, events)))

        self._run_motion_worker("Opening with assist...", work)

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

        self._run_motion_worker("Debugging Open...", work)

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

        self._run_motion_worker("Relaxing hand...", work)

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

        self._run_motion_worker(status + "...", work)

    def _run_motion_worker(self, status: str, func) -> None:
        def exclusive_work() -> None:
            control = self._viewer_control
            owner: str | None = None
            if control is not None:
                owner = control.motion.begin_dashboard_motion(status.rstrip("."))
            try:
                func()
            finally:
                if control is not None and owner is not None:
                    control.motion.end_dashboard_motion(owner)

        self.run_worker(status, exclusive_work)

    def _current_viewer_motion_settings(self) -> ViewerMotionSettings:
        return ViewerMotionSettings(
            velocity_degrees_per_second=float(self.speed_var.get()),
            control_mode=self.mode_var.get(),
            current=STRENGTH_PRESETS[self.strength_var.get()],
            safety_guard_degrees=self._safety_guard_degrees(),
        )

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
                self._log(f"Receive stopped: {controller.last_receive_error}", major=True)
                self.status_var.set("Receive error")
                if self._viewer_control is not None:
                    self._viewer_control.motion.cancel_all("Background feedback receive stopped")
        self.after(50, self._poll_controller_events)

    def _poll_ui_queue(self) -> None:
        while True:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_ui_message(kind, payload)
        self.after(50, self._poll_ui_queue)

    def _poll_visualizer_process(self) -> None:
        control = self._viewer_control
        if control is not None:
            if self.hand_var.get() != control.hand:
                self._log("Hand selection changed; closing the 3D viewer")
                self._shutdown_viewer_session()
                self.after(500, self._poll_visualizer_process)
                return
            try:
                control.set_settings(self._current_viewer_motion_settings())
            except Exception as exc:
                self._log(f"3D viewer settings error: {exc}", major=True)
        error = self._viewer_process.consume_exit_error()
        if error == "":
            self._shutdown_viewer_session(close_process=False)
            self._log("3D viewer closed")
        elif error:
            self._shutdown_viewer_session(close_process=False)
            self._log(error, major=True)
            messagebox.showerror("DexHand 3D Viewer", error)
        self.after(500, self._poll_visualizer_process)

    def _shutdown_viewer_session(self, close_process: bool = True) -> None:
        control = self._viewer_control
        bridge = self._viewer_bridge
        self._viewer_control = None
        self._viewer_bridge = None
        if control is not None:
            control.close()
        if close_process:
            self._viewer_process.close()
        if bridge is not None:
            bridge.close()

    def _handle_ui_message(self, kind: str, payload: object) -> None:
        if kind == "connected":
            attempt_id, controller, detected_hand, probe, feedback_results = payload  # type: ignore[misc]
            if attempt_id != self._connect_attempt_id:
                controller.close()
                return
            self.controller = controller
            self.hand_var.set(detected_hand)
            self._connecting = False
            if self._connect_button is not None:
                self._connect_button.configure(state="disabled")
            if self._viewer_button is not None:
                self._viewer_button.configure(state="normal")
            self._fault_advice_active = False
            self._temperature_advice_active = False
            detected_boards = probe.firmware_versions[detected_hand]
            board_count = len(detected_boards)
            acknowledged = sum(result.acknowledged for result in feedback_results)
            self.status_var.set(
                f"Connected: {detected_hand.title()} hand ({board_count}/6 boards)"
            )
            mode = "SIM" if self.simulate else "hardware"
            self._log(
                f"Auto-detected {detected_hand} hand ({mode}): {board_count}/6 boards "
                f"responded, feedback acknowledged by {acknowledged}/6; "
                f"safety guard={self.safety_guard_var.get()}"
            )
            if board_count < 6 or acknowledged < 6:
                responding = ", ".join(f"0x{board_id:02X}" for board_id in detected_boards)
                self._log(
                    f"WARNING: Partial hand detection. Responding boards: {responding or 'none'}; "
                    "check power, CAN wiring, and board connections before commanding motion.",
                    major=True,
                )
            other_hand = "right" if detected_hand == "left" else "left"
            if probe.firmware_versions[other_hand]:
                self._log(
                    f"Both hands were detected; selected {detected_hand} because it had the "
                    "stronger response or matched the current preference.",
                    major=True,
                )
        elif kind == "connect_failed":
            attempt_id, error, automatic = payload  # type: ignore[misc]
            if attempt_id != self._connect_attempt_id:
                return
            self._connecting = False
            if self._connect_button is not None:
                self._connect_button.configure(state="normal")
            self.status_var.set("No hand detected - Connect to retry")
            label = "Automatic hand detection" if automatic else "Hand detection"
            self._log(f"{label} failed: {error}", major=True)
            if not automatic:
                messagebox.showerror("DexHand Connection", str(error))
        elif kind == "errors_cleared":
            self._fault_advice_active = False
            self.status_var.set("Connected and receiving")
            self._log("Errors cleared; motion commands can be tried again")
        elif kind == "pose_sent":
            self.status_var.set("Connected and receiving")
            previews, speed = payload  # type: ignore[misc]
            self._log(f"Sent {len(previews)} trajectory frames at {speed:.1f} deg/s")
        elif kind == "debug_open_done":
            self.status_var.set("Connected and receiving")
            for line in payload:  # type: ignore[union-attr]
                self._log(str(line))
        elif kind == "open_assist_done":
            self.status_var.set("Connected and receiving")
            sent, before, after, events = payload  # type: ignore[misc]
            self._log(f"Open Assist sent {len(sent)} frames using cascaded_pid at firm current")
            for joint in ("thumb_mcp", "index_mcp", "middle_mcp", "ring_mcp", "little_mcp"):
                before_angle = before[joint].angle if before[joint] is not None else None
                after_angle = after[joint].angle if after[joint] is not None else None
                self._log(
                    f"  {joint}: {self._format_optional_float(before_angle)}"
                    f" -> {self._format_optional_float(after_angle)}"
                )
            for event in events:
                self._log(f"  EVENT: {event}", major=True)
        elif kind == "relaxed":
            self.status_var.set("Connected and receiving")
            self._log(f"Relaxed {payload} boards")
        elif kind == "viewer_target":
            joint, target = payload  # type: ignore[misc]
            if joint in self.joint_vars:
                self.joint_vars[joint].set(float(target))
        elif kind == "error":
            self.status_var.set("Error")
            self._log(str(payload), major=True)
            messagebox.showerror("DexHand Error", str(payload))

    def _handle_event(self, event: DexHandEvent) -> None:
        if event.kind == "feedback" and event.feedback is not None:
            self._update_live_feedback()
        elif event.kind == "error":
            self._log(event.description, major=True)
            self._last_fault_event = event
            self._recent_fault_events.append(event)
            del self._recent_fault_events[:-20]
            if self._viewer_control is not None:
                self._viewer_control.motion.cancel_all("Motor fault reported by DexHand")
            self._log(
                self._build_diagnostic_report(event, all_boards=False),
                major=True,
            )
            if not self._fault_advice_active:
                self._fault_advice_active = True
                self.status_var.set("Motor fault - clear errors")
            self._log(f"ACTION: {fault_action(event)}", major=True)
        elif event.kind == "warning":
            self._log(event.description, major=True)
            self._last_fault_event = event
            self._recent_fault_events.append(event)
            del self._recent_fault_events[:-20]
            self._log(
                self._build_diagnostic_report(event, all_boards=False),
                major=True,
            )
            if "motor_temperature_high" in event.description and not self._temperature_advice_active:
                if self._viewer_control is not None:
                    self._viewer_control.motion.cancel_all("Motor temperature warning")
                self._temperature_advice_active = True
                self.status_var.set("Motor temperature warning")
                self._log(
                    "ACTION: A motor is too warm. Stop commanding it and allow it to cool; "
                    "use Clear Errors only after the load and temperature are safe.",
                    major=True,
                )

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

    def _log(self, text: str, major: bool = False) -> None:
        self._activity_entries.append((text, major))
        if len(self._activity_entries) > 2000:
            del self._activity_entries[:-2000]
            self._render_activity_log()
            return
        if self.activity_filter_var.get() == "All activity" or major:
            self.log_text.insert("end", text + "\n")
            self.log_text.see("end")

    def _render_activity_log(self, _event: tk.Event | None = None) -> None:
        major_only = self.activity_filter_var.get() == "Warnings/errors only"
        self.log_text.delete("1.0", "end")
        for text, major in self._activity_entries:
            if not major_only or major:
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
