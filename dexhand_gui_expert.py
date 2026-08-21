"""Minimal DexHand021 safe dashboard.

This GUI intentionally exposes only connect, firmware read, feedback
configuration, background receive, and decoded frame viewing. It does not send
motion commands unless the operator arms and sends a live-feedback-checked
one-shot command.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from dexhand_wrapper import (
    BoardFeedback,
    CalibrationPlan,
    DexHandConnectionConfig,
    DexHandController,
    DexHandEvent,
    MotorCommandPreview,
    ReactiveGraspPlan,
    LEFT_HAND_BASE_ID,
    NUM_BOARDS_PER_HAND,
    RIGHT_HAND_BASE_ID,
    ZCANException,
    ZCAN_USBCANFD_200U,
    CONTROL_MODES,
    all_joint_names,
    describe_board_joints,
    format_firmware_version,
    joint_display_names_for_board,
    joint_names_for_board,
    preview_joint_command,
    preview_motor_command,
    run_reactive_grasp,
)
from dexhand_gui_common import SAFETY_GUARD_PRESETS, parse_int_list
from dexhand_simulation import SimulatedDexHandController


class DexHandDashboard(tk.Tk):
    def __init__(self, simulate: bool = False) -> None:
        super().__init__()
        self.simulate = simulate
        self.title("DexHand021 Expert Dashboard" + (" [SIM]" if simulate else ""))
        self.geometry("1180x760")
        self.minsize(980, 620)

        self.controller: DexHandController | None = None
        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.board_rows: dict[int, str] = {}
        self.last_motion_preview: MotorCommandPreview | None = None

        self.dll_var = tk.StringVar(value=str(Path("dep") / "zlgcan.dll"))
        self.device_type_var = tk.StringVar(value=str(ZCAN_USBCANFD_200U))
        self.device_index_var = tk.StringVar(value="0")
        self.channel_var = tk.StringVar(value="1")
        self.hand_var = tk.StringVar(value="left")
        self.feedback_mode_var = tk.StringVar(value="periodic")
        self.period_var = tk.StringVar(value="100")
        self.status_var = tk.StringVar(value="Disconnected")
        self.motion_board_var = tk.StringVar(value="0x01")
        self.motion_mode_var = tk.StringVar(value="impedance_grasp")
        self.motion_enable_var = tk.StringVar(value="0x01")
        self.motion_m1_pos_var = tk.StringVar(value="0.0")
        self.motion_m2_pos_var = tk.StringVar(value="0.0")
        self.motion_m1_speed_var = tk.StringVar(value="15000")
        self.motion_m2_speed_var = tk.StringVar(value="15000")
        self.motion_m1_current_var = tk.StringVar(value="20")
        self.motion_m2_current_var = tk.StringVar(value="20")
        self.motion_jog_degrees_var = tk.StringVar(value="5")
        self.motion_trajectory_speed_var = tk.StringVar(value="60")
        self.reactive_normal_threshold_var = tk.StringVar(value="0.8")
        self.reactive_tangential_threshold_var = tk.StringVar(value="0.8")
        self.reactive_step_var = tk.StringVar(value="2.0")
        self.reactive_hold_current_var = tk.StringVar(value="10")
        self.motion_max_angle_delta_var = tk.StringVar(value="10")
        self.motion_guard_preset_var = tk.StringVar(value="Conservative 10 deg")
        self.motion_m1_label_var = tk.StringVar(value="Motor 1 angle")
        self.motion_m2_label_var = tk.StringVar(value="Motor 2 angle")
        self.motion_joints_var = tk.StringVar(value="")
        self.motion_preview_var = tk.StringVar(value="No motion command previewed")
        self.motion_live_var = tk.StringVar(value="No live feedback for selected board")
        self.arm_var = tk.StringVar(value="Disarmed")
        self.armed = False
        self.cal_joint_var = tk.StringVar(value="index_mcp")
        self.cal_mode_var = tk.StringVar(value="impedance_grasp")
        self.cal_delta_var = tk.StringVar(value="2.0")
        self.cal_speeds_var = tk.StringVar(value="1000,3000,5000,10000,15000")
        self.cal_currents_var = tk.StringVar(value="20")
        self.cal_settle_var = tk.StringVar(value="0.35")
        self.cal_gap_var = tk.StringVar(value="0.20")
        self.cal_csv_var = tk.StringVar(
            value=str(Path("calibration_logs") / "joint_calibration.csv")
        )
        self.cal_return_var = tk.BooleanVar(value=False)

        self._build_ui()
        self._seed_board_table()
        self.motion_board_var.trace_add("write", lambda *_: self._update_motion_joint_labels())
        self._update_motion_joint_labels()
        self.after(50, self._poll_controller_events)
        self.after(50, self._poll_ui_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(self, padding=(10, 8))
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(1, weight=1)

        ttk.Label(toolbar, text="DLL").grid(row=0, column=0, sticky="w")
        ttk.Entry(toolbar, textvariable=self.dll_var).grid(row=0, column=1, sticky="ew", padx=(6, 12))

        ttk.Label(toolbar, text="Device").grid(row=0, column=2, sticky="w")
        ttk.Entry(toolbar, textvariable=self.device_type_var, width=7).grid(row=0, column=3, padx=(6, 12))

        ttk.Label(toolbar, text="Index").grid(row=0, column=4, sticky="w")
        ttk.Entry(toolbar, textvariable=self.device_index_var, width=5).grid(row=0, column=5, padx=(6, 12))

        ttk.Label(toolbar, text="Channel").grid(row=0, column=6, sticky="w")
        ttk.Spinbox(toolbar, from_=0, to=7, textvariable=self.channel_var, width=5).grid(
            row=0, column=7, padx=(6, 12)
        )

        ttk.Button(toolbar, text="Connect", command=self.connect).grid(row=0, column=8, padx=(0, 6))
        ttk.Button(toolbar, text="Disconnect", command=self.disconnect).grid(row=0, column=9)

        main = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        left = ttk.Frame(main)
        right = ttk.Frame(main)
        main.add(left, weight=2)
        main.add(right, weight=3)

        left.columnconfigure(0, weight=1)
        left.rowconfigure(4, weight=1)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)

        controls = ttk.LabelFrame(left, text="Safe Controls", padding=10)
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        for column in range(6):
            controls.columnconfigure(column, weight=1)

        ttk.Label(controls, text="Hand").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            controls,
            textvariable=self.hand_var,
            values=("left", "right", "both"),
            state="readonly",
            width=8,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 10))

        ttk.Button(controls, text="Read Firmware", command=self.read_firmware).grid(
            row=0, column=2, sticky="ew", padx=(0, 6)
        )
        ttk.Button(controls, text="Start RX", command=self.start_receive).grid(
            row=0, column=3, sticky="ew", padx=(0, 6)
        )
        ttk.Button(controls, text="Stop RX", command=self.stop_receive).grid(
            row=0, column=4, sticky="ew", padx=(0, 6)
        )

        ttk.Label(controls, text="Mode").grid(row=1, column=0, sticky="w", pady=(10, 0))
        ttk.Combobox(
            controls,
            textvariable=self.feedback_mode_var,
            values=("periodic", "query", "on-change"),
            state="readonly",
            width=10,
        ).grid(row=1, column=1, sticky="ew", padx=(6, 10), pady=(10, 0))

        ttk.Label(controls, text="Period ms").grid(row=1, column=2, sticky="w", pady=(10, 0))
        ttk.Entry(controls, textvariable=self.period_var, width=8).grid(
            row=1, column=3, sticky="ew", padx=(6, 6), pady=(10, 0)
        )
        ttk.Button(controls, text="Enable Feedback", command=self.enable_feedback).grid(
            row=1, column=4, sticky="ew", padx=(0, 6), pady=(10, 0)
        )
        ttk.Button(controls, text="Disable Feedback", command=self.disable_feedback).grid(
            row=1, column=5, sticky="ew", pady=(10, 0)
        )
        ttk.Button(controls, text="Clear Errors", command=self.clear_errors).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0), padx=(0, 10)
        )
        status = ttk.LabelFrame(left, text="Status", padding=10)
        status.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        status.columnconfigure(0, weight=1)
        ttk.Label(status, textvariable=self.status_var).grid(row=0, column=0, sticky="w")
        ttk.Label(status, text="Max move deg").grid(row=0, column=1, sticky="e", padx=(10, 6))
        ttk.Entry(status, textvariable=self.motion_max_angle_delta_var, width=8).grid(
            row=0, column=2, sticky="e"
        )
        ttk.Combobox(
            status,
            textvariable=self.motion_guard_preset_var,
            values=tuple(SAFETY_GUARD_PRESETS),
            state="readonly",
            width=18,
        ).grid(row=1, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(status, text="Apply Guard Preset", command=self.apply_guard_preset).grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=(8, 0)
        )

        motion = ttk.LabelFrame(left, text="Joint Motion - Armed One Shot", padding=10)
        motion.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        for column in range(6):
            motion.columnconfigure(column, weight=1)

        ttk.Label(motion, text="Board").grid(row=0, column=0, sticky="w")
        ttk.Entry(motion, textvariable=self.motion_board_var, width=8).grid(
            row=0, column=1, sticky="ew", padx=(6, 10)
        )
        ttk.Label(motion, text="Mode").grid(row=0, column=2, sticky="w")
        ttk.Combobox(
            motion,
            textvariable=self.motion_mode_var,
            values=tuple(CONTROL_MODES),
            state="readonly",
            width=20,
        ).grid(row=0, column=3, columnspan=2, sticky="ew", padx=(6, 10))
        ttk.Button(motion, text="Preview", command=self.preview_motion).grid(
            row=0, column=5, sticky="ew"
        )

        ttk.Label(motion, textvariable=self.motion_joints_var).grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(8, 0)
        )

        ttk.Label(motion, text="Enable").grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_enable_var, width=8).grid(
            row=2, column=1, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(motion, textvariable=self.motion_m1_label_var).grid(
            row=2, column=2, sticky="w", pady=(8, 0)
        )
        ttk.Entry(motion, textvariable=self.motion_m1_pos_var, width=8).grid(
            row=2, column=3, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(motion, textvariable=self.motion_m2_label_var).grid(
            row=2, column=4, sticky="w", pady=(8, 0)
        )
        ttk.Entry(motion, textvariable=self.motion_m2_pos_var, width=8).grid(
            row=2, column=5, sticky="ew", pady=(8, 0)
        )

        ttk.Label(motion, text="Joint 1 Speed").grid(row=3, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_m1_speed_var, width=8).grid(
            row=3, column=1, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(motion, text="Joint 2 Speed").grid(row=3, column=2, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_m2_speed_var, width=8).grid(
            row=3, column=3, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(motion, text="Joint 1 mA").grid(row=3, column=4, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_m1_current_var, width=8).grid(
            row=3, column=5, sticky="ew", pady=(8, 0)
        )

        ttk.Label(motion, text="Joint 2 mA").grid(row=4, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_m2_current_var, width=8).grid(
            row=4, column=1, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(motion, textvariable=self.motion_preview_var).grid(
            row=4, column=2, columnspan=4, sticky="w", pady=(8, 0)
        )
        ttk.Button(motion, text="Copy Live Angles", command=self.copy_live_positions).grid(
            row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0), padx=(0, 10)
        )
        ttk.Button(motion, text="Arm / Disarm", command=self.toggle_arm).grid(
            row=5, column=2, sticky="ew", pady=(8, 0), padx=(0, 10)
        )
        ttk.Label(motion, textvariable=self.arm_var).grid(
            row=5, column=3, sticky="w", pady=(8, 0)
        )
        ttk.Button(motion, text="Send Armed", command=self.send_armed_motion).grid(
            row=5, column=4, sticky="ew", pady=(8, 0), padx=(0, 10)
        )
        ttk.Button(motion, text="Zero Torque", command=self.send_zero_torque).grid(
            row=5, column=5, sticky="ew", pady=(8, 0)
        )
        ttk.Label(motion, text="Jog deg").grid(row=6, column=4, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_jog_degrees_var, width=8).grid(
            row=6, column=5, sticky="ew", pady=(8, 0)
        )
        ttk.Button(motion, text="Joint 1 -", command=lambda: self.jog_joint(1, -self._jog_degrees())).grid(
            row=6, column=0, sticky="ew", pady=(8, 0), padx=(0, 6)
        )
        ttk.Button(motion, text="Joint 1 +", command=lambda: self.jog_joint(1, self._jog_degrees())).grid(
            row=6, column=1, sticky="ew", pady=(8, 0), padx=(0, 10)
        )
        ttk.Button(motion, text="Joint 2 -", command=lambda: self.jog_joint(2, -self._jog_degrees())).grid(
            row=6, column=2, sticky="ew", pady=(8, 0), padx=(0, 6)
        )
        ttk.Button(motion, text="Joint 2 +", command=lambda: self.jog_joint(2, self._jog_degrees())).grid(
            row=6, column=3, sticky="ew", pady=(8, 0), padx=(0, 10)
        )
        ttk.Label(motion, text="Traj deg/s").grid(row=7, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(motion, textvariable=self.motion_trajectory_speed_var, width=8).grid(
            row=7, column=1, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Button(motion, text="Send Trajectory", command=self.send_trajectory_motion).grid(
            row=7, column=2, columnspan=2, sticky="ew", pady=(8, 0), padx=(0, 10)
        )
        ttk.Label(motion, textvariable=self.motion_live_var).grid(
            row=8, column=0, columnspan=6, sticky="w", pady=(8, 0)
        )

        calibration = ttk.LabelFrame(left, text="Calibration - Named Joint Sweep", padding=10)
        calibration.grid(row=3, column=0, sticky="ew", pady=(0, 10))
        for column in range(6):
            calibration.columnconfigure(column, weight=1)

        ttk.Label(calibration, text="Joint").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            calibration,
            textvariable=self.cal_joint_var,
            values=tuple(all_joint_names()),
            state="readonly",
            width=14,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 10))
        ttk.Label(calibration, text="Mode").grid(row=0, column=2, sticky="w")
        ttk.Combobox(
            calibration,
            textvariable=self.cal_mode_var,
            values=tuple(CONTROL_MODES),
            state="readonly",
            width=18,
        ).grid(row=0, column=3, sticky="ew", padx=(6, 10))
        ttk.Label(calibration, text="Delta deg").grid(row=0, column=4, sticky="w")
        ttk.Entry(calibration, textvariable=self.cal_delta_var, width=8).grid(
            row=0, column=5, sticky="ew", padx=(6, 0)
        )

        ttk.Label(calibration, text="Speeds").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(calibration, textvariable=self.cal_speeds_var).grid(
            row=1, column=1, columnspan=2, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(calibration, text="Currents mA").grid(row=1, column=3, sticky="w", pady=(8, 0))
        ttk.Entry(calibration, textvariable=self.cal_currents_var).grid(
            row=1, column=4, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Checkbutton(
            calibration,
            text="Return",
            variable=self.cal_return_var,
        ).grid(row=1, column=5, sticky="w", pady=(8, 0))

        ttk.Label(calibration, text="Settle s").grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(calibration, textvariable=self.cal_settle_var, width=8).grid(
            row=2, column=1, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Label(calibration, text="Gap s").grid(row=2, column=2, sticky="w", pady=(8, 0))
        ttk.Entry(calibration, textvariable=self.cal_gap_var, width=8).grid(
            row=2, column=3, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Button(calibration, text="Run Calibration", command=self.run_calibration).grid(
            row=2, column=4, columnspan=2, sticky="ew", pady=(8, 0)
        )

        ttk.Label(calibration, text="CSV").grid(row=3, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(calibration, textvariable=self.cal_csv_var).grid(
            row=3, column=1, columnspan=4, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Button(calibration, text="Browse", command=self.choose_calibration_csv).grid(
            row=3, column=5, sticky="ew", pady=(8, 0)
        )

        reactive = ttk.LabelFrame(left, text="Reactive Grasp - Touch Stop", padding=10)
        reactive.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        for column in range(6):
            reactive.columnconfigure(column, weight=1)
        ttk.Label(reactive, text="Normal N").grid(row=0, column=0, sticky="w")
        ttk.Entry(reactive, textvariable=self.reactive_normal_threshold_var, width=8).grid(
            row=0, column=1, sticky="ew", padx=(6, 10)
        )
        ttk.Label(reactive, text="Tangential N").grid(row=0, column=2, sticky="w")
        ttk.Entry(reactive, textvariable=self.reactive_tangential_threshold_var, width=8).grid(
            row=0, column=3, sticky="ew", padx=(6, 10)
        )
        ttk.Label(reactive, text="Step deg").grid(row=0, column=4, sticky="w")
        ttk.Entry(reactive, textvariable=self.reactive_step_var, width=8).grid(
            row=0, column=5, sticky="ew", padx=(6, 0)
        )
        ttk.Label(reactive, text="Hold mA").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(reactive, textvariable=self.reactive_hold_current_var, width=8).grid(
            row=1, column=1, sticky="ew", padx=(6, 10), pady=(8, 0)
        )
        ttk.Button(reactive, text="Run Reactive Grasp", command=self.run_reactive_grasp).grid(
            row=1, column=2, columnspan=4, sticky="ew", pady=(8, 0)
        )

        boards = ttk.LabelFrame(left, text="Boards", padding=8)
        boards.grid(row=5, column=0, sticky="nsew")
        boards.columnconfigure(0, weight=1)
        boards.rowconfigure(0, weight=1)

        columns = ("board", "side", "firmware", "last", "summary")
        self.board_table = ttk.Treeview(boards, columns=columns, show="headings", height=12)
        for column, heading, width in (
            ("board", "Board", 70),
            ("side", "Side", 70),
            ("firmware", "Firmware", 120),
            ("last", "Last", 90),
            ("summary", "Summary", 360),
        ):
            self.board_table.heading(column, text=heading)
            self.board_table.column(column, width=width, anchor="w")
        self.board_table.grid(row=0, column=0, sticky="nsew")

        log_frame = ttk.LabelFrame(right, text="Frame Log", padding=8)
        log_frame.grid(row=0, column=0, sticky="nsew", pady=(0, 10))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(log_frame, height=16, wrap="none")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        error_frame = ttk.LabelFrame(right, text="Errors / Warnings", padding=8)
        error_frame.grid(row=1, column=0, sticky="nsew")
        error_frame.columnconfigure(0, weight=1)
        error_frame.rowconfigure(0, weight=1)
        self.error_text = tk.Text(error_frame, height=8, wrap="word")
        self.error_text.grid(row=0, column=0, sticky="nsew")
        error_scroll = ttk.Scrollbar(error_frame, command=self.error_text.yview)
        error_scroll.grid(row=0, column=1, sticky="ns")
        self.error_text.configure(yscrollcommand=error_scroll.set)

    def _seed_board_table(self) -> None:
        for board_id in range(LEFT_HAND_BASE_ID, LEFT_HAND_BASE_ID + NUM_BOARDS_PER_HAND):
            self._add_board_row(board_id, "left")
        for board_id in range(RIGHT_HAND_BASE_ID, RIGHT_HAND_BASE_ID + NUM_BOARDS_PER_HAND):
            self._add_board_row(board_id, "right")

    def _add_board_row(self, board_id: int, side: str) -> None:
        item_id = f"board-{board_id:02X}"
        self.board_rows[board_id] = item_id
        self.board_table.insert(
            "",
            "end",
            iid=item_id,
            values=(f"0x{board_id:02X}", side, "", "", describe_board_joints(board_id)),
        )

    def connect(self) -> None:
        if self.controller and self.controller.is_connected:
            return
        dll_path = self.dll_var.get()
        device_type = int(self.device_type_var.get(), 0)
        device_index = int(self.device_index_var.get(), 0)
        channel = int(self.channel_var.get(), 0)
        motion_max_angle_delta = float(self.motion_max_angle_delta_var.get())

        def work() -> None:
            config = DexHandConnectionConfig(
                dll_path=dll_path,
                device_type=device_type,
                device_index=device_index,
                channel=channel,
                motion_max_angle_delta=motion_max_angle_delta,
            )
            controller = SimulatedDexHandController(config) if self.simulate else DexHandController(config)
            controller.connect()
            self.ui_queue.put(("connected", controller))

        self._run_worker("Connecting...", work)

    def apply_guard_preset(self) -> None:
        value = SAFETY_GUARD_PRESETS[self.motion_guard_preset_var.get()]
        self.motion_max_angle_delta_var.set(f"{value:g}")
        self._log(f"Motion guard preset selected: {self.motion_guard_preset_var.get()}")

    def disconnect(self) -> None:
        controller = self.controller
        self.controller = None
        if controller is not None:
            controller.close()
        self.status_var.set("Disconnected")
        self._set_armed(False)
        self._log("Disconnected")

    def read_firmware(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()

        def work() -> None:
            versions = controller.read_firmware(hand=hand)
            self.ui_queue.put(("firmware", versions))

        self._run_worker("Reading firmware...", work)

    def enable_feedback(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()
        mode = self.feedback_mode_var.get()
        period_ms = int(self.period_var.get(), 0)

        def work() -> None:
            if controller.is_receiving:
                controller.stop_background_receive()
            results = controller.enable_feedback(hand=hand, mode=mode, period_ms=period_ms)
            controller.start_background_receive()
            self.ui_queue.put(("feedback_enabled", results))

        self._run_worker("Enabling feedback...", work)

    def disable_feedback(self) -> None:
        controller = self._require_controller()
        hand = self.hand_var.get()

        def work() -> None:
            if controller.is_receiving:
                controller.stop_background_receive()
            results = controller.disable_feedback(hand=hand)
            self.ui_queue.put(("feedback_disabled", results))

        self._run_worker("Disabling feedback...", work)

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

        self._run_worker("Clearing board errors...", work)

    def choose_calibration_csv(self) -> None:
        filename = filedialog.asksaveasfilename(
            title="Save calibration CSV",
            defaultextension=".csv",
            filetypes=(("CSV files", "*.csv"), ("All files", "*.*")),
            initialfile=Path(self.cal_csv_var.get()).name,
        )
        if filename:
            self.cal_csv_var.set(filename)

    def run_calibration(self) -> None:
        try:
            controller = self._require_controller()
            plan = CalibrationPlan(
                joint_name=self.cal_joint_var.get(),
                hand=self.hand_var.get(),
                delta_degrees=float(self.cal_delta_var.get()),
                speeds=parse_int_list(self.cal_speeds_var.get(), "speeds"),
                currents=parse_int_list(self.cal_currents_var.get(), "currents"),
                control_mode=self.cal_mode_var.get(),
                settle_seconds=float(self.cal_settle_var.get()),
                inter_trial_seconds=float(self.cal_gap_var.get()),
                return_to_start=self.cal_return_var.get(),
            )
            csv_path = self.cal_csv_var.get().strip() or None

            def work() -> None:
                results = controller.run_joint_calibration(plan, csv_path=csv_path)
                self.ui_queue.put(("calibration_done", (plan, csv_path, results)))

            self._run_worker("Running calibration...", work)
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Calibration Error", str(exc))

    def run_reactive_grasp(self) -> None:
        try:
            controller = self._require_controller()
            board_id = int(self.motion_board_var.get(), 0)
            hand = "left" if LEFT_HAND_BASE_ID <= board_id < LEFT_HAND_BASE_ID + NUM_BOARDS_PER_HAND else "right"
            enable = int(self.motion_enable_var.get(), 0)
            if enable & ~0x03 or enable == 0:
                raise ValueError("Enable must include joint 1 and/or joint 2 only")
            joint1, joint2 = joint_names_for_board(board_id)
            targets: dict[str, float] = {}
            if enable & 0x01:
                targets[joint1] = float(self.motion_m1_pos_var.get())
            if enable & 0x02:
                targets[joint2] = float(self.motion_m2_pos_var.get())

            plan = ReactiveGraspPlan(
                targets=targets,
                hand=hand,
                control_mode=self.motion_mode_var.get(),
                close_step_degrees=float(self.reactive_step_var.get()),
                update_hz=20.0,
                firmware_speed=max(
                    int(self.motion_m1_speed_var.get(), 0),
                    int(self.motion_m2_speed_var.get(), 0),
                ),
                approach_current_ma=max(
                    int(self.motion_m1_current_var.get(), 0),
                    int(self.motion_m2_current_var.get(), 0),
                ),
                hold_current_ma=int(self.reactive_hold_current_var.get(), 0),
                normal_force_threshold=float(self.reactive_normal_threshold_var.get()),
                tangential_force_threshold=float(self.reactive_tangential_threshold_var.get()),
                settle_seconds=0.2,
                use_broadcast=False,
            )

            def work() -> None:
                result = run_reactive_grasp(controller, plan)
                self.ui_queue.put(("reactive_grasp_done", result))

            self._run_worker("Running reactive grasp...", work)
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Reactive Grasp Error", str(exc))

    def preview_motion(self) -> None:
        try:
            board_id = int(self.motion_board_var.get(), 0)
            mode = self.motion_mode_var.get()
            motor_enable = int(self.motion_enable_var.get(), 0)
            motor1_angle = float(self.motion_m1_pos_var.get())
            motor2_angle = float(self.motion_m2_pos_var.get())
            motor1_speed = int(self.motion_m1_speed_var.get(), 0)
            motor2_speed = int(self.motion_m2_speed_var.get(), 0)
            motor1_current = int(self.motion_m1_current_var.get(), 0)
            motor2_current = int(self.motion_m2_current_var.get(), 0)

            if self.controller is not None:
                preview = self.controller.preview_joint_command(
                    board_id=board_id,
                    control_mode=mode,
                    motor_enable=motor_enable,
                    motor1_angle=motor1_angle,
                    motor2_angle=motor2_angle,
                    motor1_speed=motor1_speed,
                    motor2_speed=motor2_speed,
                    motor1_current=motor1_current,
                    motor2_current=motor2_current,
                )
            else:
                preview = preview_joint_command(
                    board_id=board_id,
                    control_mode=mode,
                    motor_enable=motor_enable,
                    motor1_angle=motor1_angle,
                    motor2_angle=motor2_angle,
                    motor1_speed=motor1_speed,
                    motor2_speed=motor2_speed,
                    motor1_current=motor1_current,
                    motor2_current=motor2_current,
                )
            text = f"CAN 0x{preview.can_id:03X}: {preview.payload.hex(' ')}"
            self.last_motion_preview = preview
            self.motion_preview_var.set(text)
            self._log(preview.description)
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Motion Preview Error", str(exc))

    def copy_live_positions(self) -> None:
        try:
            feedback = self._selected_board_feedback()
            self.motion_m1_pos_var.set(f"{feedback.motor1.angle:.2f}")
            self.motion_m2_pos_var.set(f"{feedback.motor2.angle:.2f}")
            self._log(
                f"Copied live angles from board 0x{feedback.board_id:02X}: "
                f"joint1={feedback.motor1.angle:.2f} joint2={feedback.motor2.angle:.2f}"
            )
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Live Position Error", str(exc))

    def jog_joint(self, joint_number: int, delta_degrees: float) -> None:
        try:
            feedback = self._selected_board_feedback()
            self.motion_m1_pos_var.set(f"{feedback.motor1.angle:.2f}")
            self.motion_m2_pos_var.set(f"{feedback.motor2.angle:.2f}")
            if joint_number == 1:
                self.motion_m1_pos_var.set(f"{feedback.motor1.angle + delta_degrees:.2f}")
                self.motion_enable_var.set("0x01")
            elif joint_number == 2:
                self.motion_m2_pos_var.set(f"{feedback.motor2.angle + delta_degrees:.2f}")
                self.motion_enable_var.set("0x02")
            else:
                raise ValueError("joint_number must be 1 or 2")
            self.preview_motion()
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Jog Error", str(exc))

    def _jog_degrees(self) -> float:
        value = abs(float(self.motion_jog_degrees_var.get()))
        if value <= 0:
            raise ValueError("Jog degrees must be greater than zero")
        return value

    def toggle_arm(self) -> None:
        if self.armed:
            self._set_armed(False)
            self._log("Motion preview disarmed")
            return

        try:
            controller = self._require_controller()
            board_id = int(self.motion_board_var.get(), 0)
            feedback = controller.get_latest_feedback(board_id)
            if feedback is None:
                raise ZCANException(
                    "Cannot arm until live feedback is available for the selected board."
                )
            self._set_armed(True)
            self._log(f"Motion preview armed for board 0x{board_id:02X}")
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Arm Error", str(exc))

    def send_armed_motion(self) -> None:
        try:
            if not self.armed:
                raise ZCANException("Arm before sending a motion command")
            controller = self._require_controller()
            preview = self.last_motion_preview
            if preview is None:
                raise ZCANException("Preview a motion command before sending")
            if preview.board_id != int(self.motion_board_var.get(), 0):
                raise ZCANException("Preview board does not match selected board")

            def work() -> None:
                before = controller.get_latest_feedback(preview.board_id)
                controller.send_previewed_motor_command(preview)
                threading.Event().wait(0.35)
                after = controller.get_latest_feedback(preview.board_id)
                self.ui_queue.put(("motion_sent", (preview, before, after)))

            self._run_worker("Sending one-shot motion command...", work)
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Send Error", str(exc))

    def send_trajectory_motion(self) -> None:
        try:
            controller = self._require_controller()
            board_id = int(self.motion_board_var.get(), 0)
            hand = "left" if LEFT_HAND_BASE_ID <= board_id < LEFT_HAND_BASE_ID + NUM_BOARDS_PER_HAND else "right"
            enable = int(self.motion_enable_var.get(), 0)
            if enable & ~0x03 or enable == 0:
                raise ValueError("Enable must include joint 1 and/or joint 2 only")
            joint1, joint2 = joint_names_for_board(board_id)
            targets: dict[str, float] = {}
            if enable & 0x01:
                targets[joint1] = float(self.motion_m1_pos_var.get())
            if enable & 0x02:
                targets[joint2] = float(self.motion_m2_pos_var.get())

            mode = self.motion_mode_var.get()
            trajectory_speed = float(self.motion_trajectory_speed_var.get())
            firmware_speed = max(
                int(self.motion_m1_speed_var.get(), 0),
                int(self.motion_m2_speed_var.get(), 0),
            )
            current = max(
                int(self.motion_m1_current_var.get(), 0),
                int(self.motion_m2_current_var.get(), 0),
            )

            def work() -> None:
                before = controller.get_latest_feedback(board_id)
                previews = controller.send_joint_trajectory(
                    targets=targets,
                    hand=hand,
                    control_mode=mode,
                    velocity_degrees_per_second=trajectory_speed,
                    update_hz=50.0,
                    lookahead_seconds=0.18,
                    minimum_lookahead_degrees=3.0,
                    firmware_speed=firmware_speed,
                    current=current,
                    use_broadcast=False,
                )
                threading.Event().wait(0.35)
                after = controller.get_latest_feedback(board_id)
                last_preview = previews[-1] if previews else None
                self.ui_queue.put(("trajectory_sent", (previews, trajectory_speed, last_preview, before, after)))

            self._run_worker("Sending trajectory motion...", work)
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Trajectory Send Error", str(exc))

    def send_zero_torque(self) -> None:
        try:
            controller = self._require_controller()
            feedback = self._selected_board_feedback()
            preview = controller.preview_motor_command(
                board_id=feedback.board_id,
                control_mode="zero_torque",
                motor_enable=0x00,
                motor1_pos=feedback.motor1.position,
                motor2_pos=feedback.motor2.position,
                motor1_speed=0,
                motor2_speed=0,
                motor1_current=10,
                motor2_current=10,
            )

            def work() -> None:
                controller.send_previewed_motor_command(preview)
                self.ui_queue.put(("zero_torque_sent", (preview, None, None)))

            self._run_worker("Sending zero-torque command...", work)
        except Exception as exc:
            self._error(str(exc))
            messagebox.showerror("Zero Torque Error", str(exc))

    def start_receive(self) -> None:
        controller = self._require_controller()
        controller.start_background_receive()
        self.status_var.set("Receiving")
        self._log("Background receive started")

    def stop_receive(self) -> None:
        controller = self._require_controller()
        controller.stop_background_receive()
        self.status_var.set("Connected")
        self._log("Background receive stopped")

    def _run_worker(self, status: str, func: Callable[[], None]) -> None:
        self.status_var.set(status)

        def wrapped() -> None:
            try:
                func()
            except Exception as exc:
                self.ui_queue.put(("error", exc))

        threading.Thread(target=wrapped, daemon=True).start()

    def _poll_controller_events(self) -> None:
        controller = self.controller
        if controller is not None:
            for event in controller.drain_events(max_events=100):
                self._handle_event(event)
            if controller.last_receive_error is not None:
                self._error(f"Receive stopped: {controller.last_receive_error}")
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
            self.status_var.set("Connected")
            mode = "SIM" if self.simulate else "hardware"
            self._log(f"Connected ({mode}); motion guard={self.motion_max_angle_delta_var.get()} deg")
        elif kind == "firmware":
            self._update_firmware(payload)  # type: ignore[arg-type]
            self.status_var.set("Connected")
        elif kind == "feedback_enabled":
            self.status_var.set("Receiving")
            self._log_feedback_results("Feedback enabled", payload)  # type: ignore[arg-type]
        elif kind == "feedback_disabled":
            self.status_var.set("Connected")
            self._log_feedback_results("Feedback disabled", payload)  # type: ignore[arg-type]
        elif kind == "errors_cleared":
            self.status_var.set("Receiving")
            self._set_armed(False)
            self._log_feedback_results("Errors cleared", payload)  # type: ignore[arg-type]
        elif kind == "motion_sent":
            self.status_var.set("Receiving")
            self._set_armed(False)
            preview, before, after = payload  # type: ignore[misc]
            self._log(f"Sent one-shot motion command: {preview.description}")
            self._log_motion_feedback_delta(before, after)
        elif kind == "zero_torque_sent":
            self.status_var.set("Receiving")
            self._set_armed(False)
            preview, before, after = payload  # type: ignore[misc]
            self._log(f"Sent zero-torque command: {preview.description}")
            self._log_motion_feedback_delta(before, after)
        elif kind == "trajectory_sent":
            self.status_var.set("Receiving")
            previews, speed, last_preview, before, after = payload  # type: ignore[misc]
            if last_preview is not None:
                self._log(
                    f"Sent trajectory: frames={len(previews)} "
                    f"speed={speed:.1f} deg/s final={last_preview.description}"
                )
            else:
                self._log(f"Trajectory had no movement: speed={speed:.1f} deg/s")
            self._log_motion_feedback_delta(before, after)
        elif kind == "calibration_done":
            self.status_var.set("Receiving")
            plan, csv_path, results = payload  # type: ignore[misc]
            self._log_calibration_results(plan, csv_path, results)
        elif kind == "reactive_grasp_done":
            self.status_var.set("Receiving")
            result = payload  # type: ignore[assignment]
            self._log(
                "Reactive grasp complete: "
                f"reason={result.reason} frames={result.sent_frames} "
                f"contacted={[f'0x{board:02X}' for board in result.contacted_boards]} "
                f"stopped={list(result.stopped_joints)}"
            )
        elif kind == "error":
            self.status_var.set("Error")
            self._set_armed(False)
            self._error(str(payload))
            messagebox.showerror("DexHand Error", str(payload))

    def _update_firmware(self, versions: dict[str, dict[int, int]]) -> None:
        for side_versions in versions.values():
            for board_id, version in side_versions.items():
                self._set_board_values(
                    board_id,
                    firmware=format_firmware_version(version),
                    last="firmware",
                    summary="Firmware read OK",
                )
        self._log(f"Firmware: {versions}")

    def _log_feedback_results(self, title: str, results: object) -> None:
        self._log(title)
        for result in results:
            status = "ack" if result.acknowledged else "no_ack"
            self._log(f"  board=0x{result.board_id:02X} {status}")

    def _log_motion_feedback_delta(
        self,
        before: BoardFeedback | None,
        after: BoardFeedback | None,
    ) -> None:
        if before is None or after is None:
            self._log("Motion feedback delta unavailable")
            return
        joint1, joint2 = joint_display_names_for_board(after.board_id)
        delta1 = after.motor1.angle - before.motor1.angle
        delta2 = after.motor2.angle - before.motor2.angle
        self._log(
            f"Feedback delta board 0x{after.board_id:02X}: "
            f"{joint1} {before.motor1.angle:.2f}->{after.motor1.angle:.2f} "
            f"({delta1:+.2f} deg), "
            f"{joint2} {before.motor2.angle:.2f}->{after.motor2.angle:.2f} "
            f"({delta2:+.2f} deg)"
        )

    def _log_calibration_results(
        self,
        plan: CalibrationPlan,
        csv_path: str | None,
        results: object,
    ) -> None:
        results = list(results)
        self._log(
            f"Calibration complete: {plan.hand} {plan.joint_name} "
            f"trials={len(results)} csv={csv_path or 'not saved'}"
        )
        for result in results:
            self._log(
                f"  speed={result.speed} current={result.current_ma}mA "
                f"target={result.target_angle_deg:.2f} "
                f"start={self._format_optional_float(result.start_angle_deg)} "
                f"end={self._format_optional_float(result.end_angle_deg)} "
                f"delta={self._format_optional_float(result.measured_delta_deg)} "
                f"status={result.status}"
            )
            if result.message:
                self._error(f"Calibration trial error: {result.message}")

    def _handle_event(self, event: DexHandEvent) -> None:
        self._log(event.description)
        board_id = event.board_id if event.board_id is not None else event.frame.can_id & 0x7F
        if event.kind == "feedback":
            self._set_board_values(board_id, last="feedback", summary=event.description)
            if event.feedback is not None:
                self._update_live_feedback(event.feedback)
        elif event.kind == "config":
            self._set_board_values(board_id, last="config", summary=event.description)
        elif event.kind == "error":
            self._set_board_values(board_id, last="error", summary=event.description)
            self._set_armed(False)
            self._error(event.description)

    def _update_live_feedback(self, feedback: BoardFeedback) -> None:
        try:
            selected_board = int(self.motion_board_var.get(), 0)
        except ValueError:
            selected_board = None
        if feedback.board_id != selected_board:
            return
        joint1, joint2 = joint_display_names_for_board(feedback.board_id)
        self.motion_live_var.set(
            f"Live board 0x{feedback.board_id:02X}: "
            f"{joint1} pos={feedback.motor1.position} angle={feedback.motor1.angle:.2f} "
            f"current={feedback.motor1.current}mA | "
            f"{joint2} pos={feedback.motor2.position} angle={feedback.motor2.angle:.2f} "
            f"current={feedback.motor2.current}mA"
        )

    def _set_board_values(
        self,
        board_id: int,
        firmware: str | None = None,
        last: str | None = None,
        summary: str | None = None,
    ) -> None:
        item_id = self.board_rows.get(board_id)
        if item_id is None:
            return
        values = list(self.board_table.item(item_id, "values"))
        if firmware is not None:
            values[2] = firmware
        if last is not None:
            values[3] = last
        if summary is not None:
            values[4] = summary[:220]
        self.board_table.item(item_id, values=values)

    def _require_controller(self) -> DexHandController:
        if self.controller is None or not self.controller.is_connected:
            raise ZCANException("Connect to DexHand first")
        return self.controller

    def _format_optional_float(self, value: float | None) -> str:
        if value is None:
            return "n/a"
        return f"{value:.2f}"

    def _selected_board_feedback(self) -> BoardFeedback:
        controller = self._require_controller()
        board_id = int(self.motion_board_var.get(), 0)
        feedback = controller.get_latest_feedback(board_id)
        if feedback is None:
            raise ZCANException(f"No live feedback available for board 0x{board_id:02X}")
        return feedback

    def _update_motion_joint_labels(self) -> None:
        try:
            board_id = int(self.motion_board_var.get(), 0)
        except ValueError:
            self.motion_m1_label_var.set("Joint 1 deg")
            self.motion_m2_label_var.set("Joint 2 deg")
            self.motion_joints_var.set("Enter a valid board id")
            return
        joint1, joint2 = joint_display_names_for_board(board_id)
        self.motion_m1_label_var.set(f"{joint1} deg")
        self.motion_m2_label_var.set(f"{joint2} deg")
        self.motion_joints_var.set(f"Board 0x{board_id:02X}: {describe_board_joints(board_id)}")
        controller = self.controller
        feedback = controller.get_latest_feedback(board_id) if controller is not None else None
        if feedback is not None:
            self._update_live_feedback(feedback)
        else:
            self.motion_live_var.set("No live feedback for selected board")

    def _set_armed(self, armed: bool) -> None:
        self.armed = armed
        self.arm_var.set("Armed (preview only)" if armed else "Disarmed")

    def _log(self, text: str) -> None:
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")

    def _error(self, text: str) -> None:
        self.error_text.insert("end", text + "\n")
        self.error_text.see("end")

    def _on_close(self) -> None:
        try:
            self.disconnect()
        finally:
            self.destroy()


def main() -> None:
    app = DexHandDashboard()
    app.mainloop()


if __name__ == "__main__":
    main()
