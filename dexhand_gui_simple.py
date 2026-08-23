"""DexHand021 Control Center dashboard."""

from __future__ import annotations

import queue
import time
import tkinter as tk
from dataclasses import replace
from tkinter import filedialog, messagebox, ttk

from dexhand_actions import (
    DashboardMotionGate,
    DashboardMotionLease,
    MotionBusyError,
    StagedActionCoordinator,
    StagedRunSettings,
)
from dexhand_gui_common import (
    FINGER_JOINTS,
    GuiWorkerMixin,
    SAFETY_GUARD_PRESETS,
    SIMPLE_POSES,
    STRENGTH_PRESETS,
    choose_detected_hand,
)
from dexhand_gui_style import (
    ACCENT,
    CANVAS_BG,
    CARD_BG,
    COLORS,
    FONT_FAMILY,
    MONO_FONT_FAMILY,
    ModernButton,
    ModernScale,
    RoundedCard,
    configure_style,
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
    all_joint_names,
    joint_display_name,
    resolve_joint,
)
from dexhand_simulation import SimulatedDexHandController
from dexhand_live_control import ViewerControlService, ViewerMotionSettings
from dexhand_visualizer.bridge import ViewerBridgeServer
from dexhand_visualizer.embedded_view import EmbeddedHandView, run_on_sta_thread
from dexhand_visualizer.launcher import ViewerProcessManager
from dexhand_visualizer.metadata import build_joint_metadata


def _joint_column(joint: str) -> str:
    """Which Finger Targets table column a joint belongs in.

    Only the thumb has a rotation joint, and finger_spread is a single
    shared motor (not one per finger) -- see dexhand_gui_common.FINGER_JOINTS.
    """
    if joint == "finger_spread" or joint.endswith("_rotation"):
        return "rotation"
    if joint.endswith("_dip"):
        return "dip"
    if joint.endswith("_mcp"):
        return "mcp"
    raise ValueError(f"Unrecognized joint for finger-targets column: {joint}")


class DexHandSimpleDashboard(GuiWorkerMixin, tk.Tk):
    def __init__(self, simulate: bool = False) -> None:
        super().__init__()
        self.simulate = simulate
        self.title("DexHand021 Control Center" + (" [SIM]" if simulate else ""))
        self.geometry("1400x880")
        self.minsize(1150, 720)

        self.controller: DexHandController | None = None
        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.joint_vars: dict[str, tk.DoubleVar] = {}
        self.joint_live_vars: dict[str, tk.StringVar] = {}
        self._fault_advice_active = False
        self._temperature_advice_active = False
        self._last_fault_event: DexHandEvent | None = None
        self._recent_fault_events: list[DexHandEvent] = []
        self._activity_entries: list[tuple[str, str, bool]] = []
        self._viewer_process = ViewerProcessManager()
        self._viewer_bridge: ViewerBridgeServer | None = None
        self._viewer_control: ViewerControlService | None = None
        self._viewer_button: ModernButton | None = None
        self._connect_button: ModernButton | None = None
        self._connecting = False
        self._connect_attempt_id = 0
        self._motion_gate = DashboardMotionGate()
        self._staged_actions = StagedActionCoordinator(
            self._motion_gate,
            lambda event, payload: self.ui_queue.put(
                ("staged_coordinator", (event, payload))
            ),
        )
        self._motion_buttons: list[ModernButton | ttk.Button] = []
        self._stage_tree: ttk.Treeview | None = None
        self._stage_joint_combo: ttk.Combobox | None = None
        self._stage_target_spinbox: ttk.Spinbox | None = None
        self._stage_add_button: ModernButton | ttk.Button | None = None
        self._stage_remove_button: ModernButton | ttk.Button | None = None
        self._stage_clear_button: ModernButton | ttk.Button | None = None
        self._stage_run_button: ModernButton | ttk.Button | None = None
        self._stage_stop_button: ModernButton | ttk.Button | None = None
        self._stage_display_to_joint = {
            joint_display_name(joint): joint for joint in all_joint_names()
        }

        self._pages: dict[str, ttk.Frame] = {}
        self._nav_buttons: dict[str, ModernButton] = {}
        self._current_page = "Control"
        self._preview_compact: EmbeddedHandView | None = None
        self._preview_large: EmbeddedHandView | None = None
        self._preview_large_holder: ttk.Frame | None = None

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
        self.activity_filter_var = tk.StringVar(value="All activity")
        self.stage_joint_var = tk.StringVar(value=joint_display_name(all_joint_names()[0]))
        self.stage_target_var = tk.DoubleVar(value=0.0)
        self.stage_settings_var = tk.StringVar(value="")
        self.connection_badge_var = tk.StringVar(value="Disconnected")

        configure_style(self)
        self._build_ui()
        self._sync_staged_settings()
        self.after(50, self._poll_controller_events)
        self.after(50, self._poll_ui_queue)
        self.after(100, self._poll_visualizer_process)
        self.after(250, lambda: self.connect(automatic=True))
        self.hand_var.trace_add("write", self._on_hand_selection_changed)
        self.channel_var.trace_add("write", lambda *_args: self._update_preview_caption())
        for setting_var in (
            self.mode_var,
            self.speed_var,
            self.strength_var,
            self.safety_guard_var,
        ):
            setting_var.trace_add("write", self._on_staged_setting_changed)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _make_motion_button(self, parent, **kwargs) -> ModernButton:
        button = ModernButton(parent, **kwargs)
        self._motion_buttons.append(button)
        return button

    # -- Layout scaffolding: sidebar, top bar, page container -------------

    def _build_ui(self) -> None:
        self.configure(background=CANVAS_BG)
        self.columnconfigure(0, weight=0)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        self._build_sidebar()

        main_area = ttk.Frame(self, style="Canvas.TFrame")
        main_area.grid(row=0, column=1, sticky="nsew")
        main_area.columnconfigure(0, weight=1)
        main_area.rowconfigure(1, weight=1)

        topbar = ttk.Frame(main_area, style="TopBar.TFrame", padding=(24, 14, 24, 16))
        topbar.grid(row=0, column=0, sticky="ew")
        self._build_topbar(topbar)

        page_container = ttk.Frame(main_area, style="Canvas.TFrame")
        page_container.grid(row=1, column=0, sticky="nsew")
        page_container.columnconfigure(0, weight=1)
        page_container.rowconfigure(0, weight=1)

        for name in ("Control", "Hand View", "Activity", "Settings", "About"):
            page = ttk.Frame(page_container, style="Canvas.TFrame")
            page.grid(row=0, column=0, sticky="nsew")
            self._pages[name] = page

        self._build_control_page(self._pages["Control"])
        self._build_hand_view_page(self._pages["Hand View"])
        self._build_activity_page(self._pages["Activity"])
        self._build_settings_page(self._pages["Settings"])
        self._build_about_page(self._pages["About"])

        self._show_page("Control")
        self._refresh_staged_action_view()

    def _build_sidebar(self) -> None:
        sidebar = ttk.Frame(self, style="Sidebar.TFrame", width=104)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)

        brand = ttk.Frame(sidebar, style="Sidebar.TFrame", padding=(8, 18, 8, 22))
        brand.pack(fill="x")
        ttk.Label(brand, text="✦", style="SidebarBrandIcon.TLabel").pack(anchor="center")
        ttk.Label(brand, text="DEXHAND", style="SidebarBrand.TLabel").pack(anchor="center", pady=(4, 0))

        nav_icons = {"Control": "⌂", "Hand View": "✋", "Activity": "⌁", "Settings": "⚙", "About": "ⓘ"}
        for name in ("Control", "Hand View", "Activity", "Settings", "About"):
            button = ModernButton(
                sidebar, text=f"{nav_icons[name]}\n{name}", style="Nav.TButton",
                surface=COLORS["sidebar"], height=68,
                command=lambda n=name: self._show_page(n),
            )
            button.pack(fill="x", padx=8, pady=3)
            self._nav_buttons[name] = button

    def _build_topbar(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)

        title_row = ttk.Frame(parent, style="TopBar.TFrame")
        title_row.grid(row=0, column=0, sticky="ew")
        ttk.Label(title_row, text="✦", style="TopBarIcon.TLabel").pack(side="left", padx=(0, 10))
        ttk.Label(title_row, text="DexHand021 Control Center", style="TopBarTitle.TLabel").pack(side="left")
        self._connection_dot = ttk.Label(title_row, text="●", style="StatusDisconnected.TLabel")
        self._connection_dot.pack(side="left", padx=(16, 4))
        self._connection_word = ttk.Label(
            title_row, textvariable=self.connection_badge_var, style="StatusDisconnected.TLabel"
        )
        self._connection_word.pack(side="left")
        ttk.Label(title_row, textvariable=self.status_var, style="TopBar.TLabel").pack(
            side="left", padx=(12, 0)
        )

        controls = ttk.Frame(parent, style="TopBar.TFrame")
        controls.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        controls.columnconfigure(2, weight=1)
        controls.columnconfigure(5, weight=1)
        controls.columnconfigure(8, weight=1)

        ttk.Label(controls, text="Hand", style="ControlLabel.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Combobox(
            controls, textvariable=self.hand_var, values=("left", "right"), state="readonly", width=14,
        ).grid(row=0, column=1, sticky="w")
        ttk.Label(controls, text="Channel", style="ControlLabel.TLabel").grid(row=0, column=3, sticky="e", padx=(20, 10))
        ttk.Spinbox(controls, from_=0, to=7, textvariable=self.channel_var, width=7).grid(row=0, column=4, sticky="w")
        ttk.Label(controls, text="Strength", style="ControlLabel.TLabel").grid(row=0, column=6, sticky="e", padx=(20, 10))
        ttk.Combobox(
            controls, textvariable=self.strength_var, values=tuple(STRENGTH_PRESETS),
            state="readonly", width=16,
        ).grid(row=0, column=7, sticky="w")
        self._connect_button = ModernButton(
            controls, text="⌁  Connect", style="Accent.TButton", command=self.connect, width=130,
        )
        self._connect_button.grid(row=0, column=9, padx=(24, 8))
        ModernButton(
            controls, text="⊗  Disconnect", style="Danger.TButton", command=self.disconnect, width=142,
        ).grid(row=0, column=10)

    def _set_connection_badge(self, connected: bool) -> None:
        self.connection_badge_var.set("Connected" if connected else "Disconnected")
        style = "StatusConnected.TLabel" if connected else "StatusDisconnected.TLabel"
        self._connection_dot.configure(style=style)
        self._connection_word.configure(style=style)

    def _show_page(self, name: str) -> None:
        if name not in self._pages:
            return
        if name == "Hand View" and self._preview_large is None and self._preview_large_holder is not None:
            self._preview_large = EmbeddedHandView(self._preview_large_holder, hand=self.hand_var.get())
            self._preview_large.pack(fill="both", expand=True)
        self._current_page = name
        for page_name, button in self._nav_buttons.items():
            button.configure(style="NavSelected.TButton" if page_name == name else "Nav.TButton")
        self._pages[name].tkraise()

    def _make_scroll_page(self, parent: ttk.Frame) -> tuple[tk.Canvas, ttk.Frame]:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0, background=CANVAS_BG)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

        body = ttk.Frame(canvas, style="Canvas.TFrame")
        window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))

        def _wheel(event: tk.Event) -> None:
            if getattr(event, "num", None) == 4:
                units = -1
            elif getattr(event, "num", None) == 5:
                units = 1
            else:
                delta = int(getattr(event, "delta", 0))
                if delta == 0:
                    return
                units = -1 if delta > 0 else 1
            canvas.yview_scroll(units, "units")

        def _bind_wheel(_e: tk.Event | None = None) -> None:
            canvas.bind_all("<MouseWheel>", _wheel)
            canvas.bind_all("<Button-4>", _wheel)
            canvas.bind_all("<Button-5>", _wheel)

        def _unbind_wheel(_e: tk.Event | None = None) -> None:
            canvas.unbind_all("<MouseWheel>")
            canvas.unbind_all("<Button-4>")
            canvas.unbind_all("<Button-5>")

        canvas.bind("<Enter>", _bind_wheel)
        canvas.bind("<Leave>", _unbind_wheel)
        return canvas, body

    # -- Control page -------------------------------------------------------

    def _build_control_page(self, parent: ttk.Frame) -> None:
        _canvas, body = self._make_scroll_page(parent)
        for col in (0, 1, 2):
            body.columnconfigure(col, weight=1, uniform="control")

        settings_card = RoundedCard(body, title="Settings")
        settings_card.grid(row=0, column=0, sticky="new", padx=(20, 8), pady=(20, 12))
        self._build_settings_fields(settings_card.content)

        status_card = RoundedCard(body, title="Status & Utilities")
        status_card.grid(row=0, column=1, sticky="new", padx=8, pady=(20, 12))
        self._build_status_utilities_card(status_card.content)

        preview_card = self._build_hand_preview_card(body)
        preview_card.grid(row=0, column=2, sticky="new", padx=(8, 20), pady=(20, 12))

        finger_card = self._build_finger_targets_card(body)
        finger_card.grid(row=1, column=0, columnspan=2, sticky="new", padx=(20, 8), pady=(0, 24))

        right_col = ttk.Frame(body, style="Canvas.TFrame")
        right_col.grid(row=1, column=2, sticky="new", padx=(8, 20), pady=(0, 24))
        right_col.columnconfigure(0, weight=1)

        presets_card = self._build_presets_card(right_col)
        presets_card.grid(row=0, column=0, sticky="ew")

        self._build_staged_action_panel(right_col)

    def _build_settings_fields(self, parent: ttk.Frame, *, wide: bool = False) -> None:
        parent.columnconfigure(0, weight=1)
        parent.columnconfigure(1, weight=1)

        def add_field(label: str, var: tk.Variable, kind: str, row: int, column: int,
                      *, values: tuple[str, ...] = (), span: int = 1) -> None:
            holder = ttk.Frame(parent, style="Card.TFrame")
            holder.grid(
                row=row, column=column, columnspan=span, sticky="ew",
                padx=(0, 12) if column == 0 and span == 1 else 0, pady=(0, 10),
            )
            ttk.Label(holder, text=label.upper(), style="CardMuted.TLabel").pack(anchor="w")
            if kind == "path":
                input_row = ttk.Frame(holder, style="Card.TFrame")
                input_row.pack(fill="x", pady=(4, 0))
                ttk.Entry(input_row, textvariable=var).pack(side="left", fill="x", expand=True)
                ModernButton(
                    input_row, text="□", width=3, height=34, command=self._browse_dll,
                ).pack(side="left", padx=(6, 0))
            elif kind == "combo":
                ttk.Combobox(holder, textvariable=var, values=values, state="readonly").pack(fill="x", pady=(4, 0))
            else:
                ttk.Entry(holder, textvariable=var).pack(fill="x", pady=(4, 0))

        add_field("DLL", self.dll_var, "path", 0, 0, span=2)
        add_field("Device", self.device_type_var, "entry", 1, 0)
        add_field("Index", self.device_index_var, "entry", 1, 1)
        add_field("Mode", self.mode_var, "combo", 2, 0, values=tuple(CONTROL_MODES), span=2)
        add_field("Deg/s", self.speed_var, "entry", 3, 0)
        add_field("Safety", self.safety_guard_var, "combo", 3, 1, values=tuple(SAFETY_GUARD_PRESETS))

    def _browse_dll(self) -> None:
        path = filedialog.askopenfilename(
            title="Select DexHand CAN-FD DLL",
            filetypes=(("DLL files", "*.dll"), ("All files", "*.*")),
        )
        if path:
            self.dll_var.set(path)

    def _build_status_utilities_card(self, body: ttk.Frame) -> None:
        for col in (0, 1):
            body.columnconfigure(col, weight=1)
        ModernButton(
            body, text="▤\nCopy Live Angles", style="Tool.TButton", command=self.copy_live_angles, height=76,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6), pady=(0, 8))
        ModernButton(
            body, text="△\nClear Errors", style="Tool.TButton", command=self.clear_errors, height=76,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 0), pady=(0, 8))
        self._make_motion_button(
            body, text="✋\nRelax Hand", style="Tool.TButton", command=self.relax_hand, height=76,
        ).grid(row=1, column=0, sticky="ew", padx=(0, 6))
        self._viewer_button = ModernButton(
            body, text="◇\n3D Hand", style="Tool.TButton", command=self.open_3d_viewer,
            state="disabled", height=76,
        )
        self._viewer_button.grid(row=1, column=1, sticky="ew", padx=(6, 0))

    def _build_hand_preview_card(self, parent: ttk.Frame) -> RoundedCard:
        card = RoundedCard(parent, title="Hand Preview", subtitle="3D")
        holder = ttk.Frame(card.content, width=300, height=230)
        holder.pack(fill="both", expand=True)
        holder.pack_propagate(False)
        self._preview_compact = EmbeddedHandView(holder, hand=self.hand_var.get())
        self._preview_compact.pack(fill="both", expand=True)

        caption = ttk.Frame(card.content)
        caption.pack(fill="x", pady=(10, 0))
        self._preview_caption_var = tk.StringVar()
        ttk.Label(caption, textvariable=self._preview_caption_var, style="CardMuted.TLabel").pack(side="left")
        ttk.Label(caption, text="●", style="CardSuccess.TLabel").pack(side="left", padx=(6, 0))
        ttk.Label(caption, text="Drag to rotate · Scroll to zoom", style="CardFaint.TLabel").pack(
            side="right"
        )
        self._update_preview_caption()
        return card

    def _update_preview_caption(self) -> None:
        if not hasattr(self, "_preview_caption_var"):
            return
        hand = self.hand_var.get().title()
        channel = self.channel_var.get()
        self._preview_caption_var.set(f"{hand} Hand  ·  Channel {channel}")

    def _build_finger_targets_card(self, parent: ttk.Frame) -> RoundedCard:
        card = RoundedCard(parent)
        body = card.content
        header = ttk.Frame(body, style="Card.TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="◎", style="CardTitleIcon.TLabel").pack(side="left", padx=(0, 8))
        ttk.Label(header, text="Finger Targets", style="CardTitle.TLabel").pack(side="left")
        ModernButton(
            header, text="↺  Reset", style="Tool.TButton", command=self._reset_finger_targets,
            width=88, height=32,
        ).pack(side="right")

        table = ttk.Frame(body, style="Card.TFrame")
        table.pack(fill="both", expand=True)
        for col, weight in ((0, 0), (1, 1), (2, 1), (3, 1), (4, 0)):
            table.columnconfigure(col, weight=weight)

        for col, text in enumerate(("FINGER", "ROTATION / SPREAD", "DIP", "MCP", "ACTION")):
            ttk.Label(table, text=text, style="TableHeader.TLabel").grid(
                row=0, column=col, sticky="ew", padx=0, pady=0, ipady=8
            )

        row = 1
        for finger, joints in FINGER_JOINTS.items():
            columns: dict[str, str | None] = {"rotation": None, "dip": None, "mcp": None}
            for joint in joints:
                columns[_joint_column(joint)] = joint

            if row > 1:
                ttk.Separator(table, orient="horizontal").grid(row=row * 2 - 2, column=0, columnspan=5, sticky="ew")
            finger_icons = {"Thumb": "♧", "Index": "♙", "Middle": "♧", "Ring": "♧", "Little": "♧", "Spread": "↔"}
            display_row = row * 2 - 1
            ttk.Label(table, text=f"{finger_icons.get(finger, '♧')}  {finger}", style="CardStrong.TLabel").grid(
                row=display_row, column=0, sticky="w", padx=8, pady=10
            )
            for col_index, key in enumerate(("rotation", "dip", "mcp"), start=1):
                joint = columns[key]
                if joint is None:
                    ttk.Label(table, text="—", style="CardFaint.TLabel").grid(
                        row=display_row, column=col_index, pady=10
                    )
                else:
                    self._build_joint_cell(table, joint, display_row, col_index)
            self._make_motion_button(
                table, text="Send  ▾", style="Tool.TButton", width=82, height=34,
                command=lambda name=finger: self.send_finger(name),
            ).grid(row=display_row, column=4, sticky="ew", padx=8, pady=10)
            row += 1
        return card

    def _build_joint_cell(self, parent: ttk.Frame, joint: str, row: int, column: int) -> None:
        cell = ttk.Frame(parent)
        cell.grid(row=row, column=column, sticky="ew", padx=6, pady=10)
        value_var = tk.DoubleVar(value=0.0)
        live_var = tk.StringVar(value="live n/a")
        self.joint_vars[joint] = value_var
        self.joint_live_vars[joint] = live_var
        ModernScale(cell, variable=value_var, from_=0.0, to=100.0).pack(fill="x")
        caption = ttk.Frame(cell)
        caption.pack(fill="x", pady=(2, 0))
        ttk.Label(caption, textvariable=value_var, style="CardAccent.TLabel", width=6).pack(side="left")
        ttk.Label(caption, textvariable=live_var, style="CardFaint.TLabel").pack(side="right", padx=(6, 0))

    def _reset_finger_targets(self) -> None:
        for var in self.joint_vars.values():
            var.set(0.0)
        self._log("Reset finger targets to 0 deg (not sent)")

    def _build_presets_card(self, parent: ttk.Frame) -> RoundedCard:
        card = RoundedCard(parent, title="Presets")
        body = card.content
        for col in (0, 1):
            body.columnconfigure(col, weight=1)
        preset_icons = {"Open": "♧", "Fist": "◆", "Pinch": "⌁", "Point": "↑"}
        for index, pose_name in enumerate(SIMPLE_POSES):
            ModernButton(
                body, text=f"{preset_icons.get(pose_name, '◇')}  {pose_name}", style="Tool.TButton",
                height=48,
                command=lambda name=pose_name: self.apply_pose(name),
            ).grid(row=index // 2, column=index % 2, sticky="ew", padx=5, pady=5)
        next_row = (len(SIMPLE_POSES) + 1) // 2
        self._make_motion_button(
            body, text="▷  Send Full Pose", style="Accent.TButton", command=self.send_full_pose,
        ).grid(row=next_row, column=0, columnspan=2, sticky="ew", padx=5, pady=(12, 5))
        self._make_motion_button(
            body, text="⌘  Debug Open", command=self.debug_open_pose,
        ).grid(row=next_row + 1, column=0, columnspan=2, sticky="ew", padx=5, pady=5)
        self._make_motion_button(
            body, text="◇  Open Assist", command=self.open_assist,
        ).grid(row=next_row + 2, column=0, columnspan=2, sticky="ew", padx=5, pady=5)
        return card

    def _build_staged_action_panel(self, parent: ttk.Frame) -> None:
        card = RoundedCard(parent, title="Staged Action")
        card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        panel = card.content
        panel.columnconfigure(0, weight=1)

        editor = ttk.Frame(panel)
        editor.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        editor.columnconfigure(0, weight=1)
        self._stage_joint_combo = ttk.Combobox(
            editor,
            textvariable=self.stage_joint_var,
            values=tuple(self._stage_display_to_joint),
            state="readonly",
            width=19,
        )
        self._stage_joint_combo.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._stage_joint_combo.bind("<<ComboboxSelected>>", self._on_stage_joint_selected)
        self._stage_target_spinbox = ttk.Spinbox(
            editor,
            textvariable=self.stage_target_var,
            from_=0.0,
            to=100.0,
            increment=0.5,
            width=7,
        )
        self._stage_target_spinbox.grid(row=0, column=1, padx=(0, 6))
        ttk.Label(editor, text="deg").grid(row=0, column=2, padx=(0, 6))
        self._stage_add_button = ModernButton(
            editor,
            text="Add",
            width=66,
            height=34,
            command=self.add_or_update_staged_joint,
        )
        self._stage_add_button.grid(row=0, column=3)

        table = ttk.Frame(panel)
        table.grid(row=1, column=0, sticky="ew")
        table.columnconfigure(0, weight=1)
        self._stage_tree = ttk.Treeview(
            table,
            columns=("joint", "target", "live", "delta"),
            show="headings",
            selectmode="browse",
            height=4,
        )
        for column, label, width, anchor in (
            ("joint", "Joint", 125, "w"),
            ("target", "Target", 60, "e"),
            ("live", "Live", 60, "e"),
            ("delta", "Delta", 60, "e"),
        ):
            self._stage_tree.heading(column, text=label)
            self._stage_tree.column(column, width=width, minwidth=48, anchor=anchor)
        self._stage_tree.grid(row=0, column=0, sticky="ew")
        stage_scrollbar = ttk.Scrollbar(
            table,
            orient=tk.VERTICAL,
            command=self._stage_tree.yview,
        )
        stage_scrollbar.grid(row=0, column=1, sticky="ns")
        self._stage_tree.configure(yscrollcommand=stage_scrollbar.set)
        self._stage_tree.bind("<<TreeviewSelect>>", self._on_staged_row_selected)

        edit_controls = ttk.Frame(panel)
        edit_controls.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        edit_controls.columnconfigure(2, weight=1)
        self._stage_remove_button = ModernButton(
            edit_controls,
            text="Remove",
            width=78,
            height=32,
            command=self.remove_staged_joint,
        )
        self._stage_remove_button.grid(row=0, column=0, padx=(0, 6))
        self._stage_clear_button = ModernButton(
            edit_controls,
            text="Clear",
            width=68,
            height=32,
            command=self.clear_staged_action,
        )
        self._stage_clear_button.grid(row=0, column=1)
        ttk.Label(
            panel,
            textvariable=self.stage_settings_var,
            style="CardMuted.TLabel",
            justify="left",
        ).grid(row=3, column=0, sticky="w", pady=(6, 0))

        run_controls = ttk.Frame(panel)
        run_controls.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        run_controls.columnconfigure(0, weight=1)
        run_controls.columnconfigure(1, weight=1)
        self._stage_run_button = self._make_motion_button(
            run_controls,
            text="Run Step",
            style="Accent.TButton",
            command=self.run_staged_action,
        )
        self._stage_run_button.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._stage_stop_button = ModernButton(
            run_controls,
            text="■  Stop",
            style="Danger.TButton",
            command=self.stop_staged_action,
            state="disabled",
        )
        self._stage_stop_button.grid(row=0, column=1, sticky="ew")
        ttk.Label(
            panel,
            text="Stop relaxes both motors on each affected board.",
            style="CardFaint.TLabel",
        ).grid(row=5, column=0, sticky="w", pady=(5, 0))

    # -- Hand View / Activity / Settings / About pages -----------------------

    def _build_hand_view_page(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)

        header = ttk.Frame(parent, style="Canvas.TFrame", padding=(20, 20, 20, 12))
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="Hand View", style="PageTitle.TLabel").pack(side="left")
        ModernButton(
            header, text="◇  Open Interactive Control Window", command=self.open_3d_viewer,
            width=236,
        ).pack(side="right")

        holder = ttk.Frame(parent, style="Canvas.TFrame", padding=(20, 0, 20, 20))
        holder.grid(row=1, column=0, sticky="nsew")
        self._preview_large_holder = holder

    def _build_activity_page(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)

        header = ttk.Frame(parent, style="Canvas.TFrame", padding=(20, 20, 20, 12))
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="⌁  Activity / Diagnostics", style="PageTitle.TLabel").pack(side="left")

        card = RoundedCard(parent, expand=True)
        card.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 20))
        log_frame = card.content
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(1, weight=1)

        activity_controls = ttk.Frame(log_frame)
        activity_controls.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        activity_controls.columnconfigure(1, weight=1)
        ttk.Label(activity_controls, text="Show", style="CardMuted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 6)
        )
        activity_filter = ttk.Combobox(
            activity_controls,
            textvariable=self.activity_filter_var,
            values=("All activity", "Warnings/errors only"),
            state="readonly",
            width=22,
        )
        activity_filter.grid(row=0, column=1, sticky="w")
        activity_filter.bind("<<ComboboxSelected>>", self._render_activity_log)
        ModernButton(
            activity_controls,
            text="▣  Copy Diagnostics",
            width=154,
            height=34,
            command=self.copy_diagnostics,
        ).grid(row=0, column=2, sticky="e", padx=(8, 0))

        self.log_text = tk.Text(
            log_frame,
            wrap="word",
            relief="flat",
            borderwidth=0,
            background=COLORS["console"],
            foreground=COLORS["console_text"],
            insertbackground=COLORS["console_text"],
            selectbackground="#244a73",
            selectforeground="#ffffff",
            font=(MONO_FONT_FAMILY, 9),
            padx=14,
            pady=12,
            spacing1=2,
            spacing3=4,
        )
        self.log_text.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.tag_configure("timestamp", foreground=COLORS["console_muted"])
        self.log_text.tag_configure("info_icon", foreground="#55a7ff")
        self.log_text.tag_configure("major_icon", foreground="#ff9b43")
        self.log_text.tag_configure("message", foreground=COLORS["console_text"])
        self.log_text.tag_configure("major", foreground="#ffd0a6")

    def _build_settings_page(self, parent: ttk.Frame) -> None:
        _canvas, body = self._make_scroll_page(parent)
        header = ttk.Frame(body, style="Canvas.TFrame", padding=(20, 20, 20, 12))
        header.pack(fill="x")
        ttk.Label(header, text="Settings", style="PageTitle.TLabel").pack(side="left")

        card = RoundedCard(body)
        card.pack(fill="x", padx=20, pady=(0, 20))
        self._build_settings_fields(card.content, wide=True)

    def _build_about_page(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        header = ttk.Frame(parent, style="Canvas.TFrame", padding=(20, 20, 20, 12))
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="About", style="PageTitle.TLabel").pack(side="left")

        card = RoundedCard(parent)
        card.grid(row=1, column=0, sticky="new", padx=20, pady=(0, 20))
        body = card.content
        ttk.Label(body, text="DexHand021 Control Center", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            body,
            text=(
                "Local control dashboard for the DexHand021 robotic hand over ZLG "
                "CAN-FD. Connects to hardware (or a software simulator), drives "
                "named-joint targets, staged multi-joint actions, and a live 3D "
                "preview of the hand model."
            ),
            style="Card.TLabel",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(8, 12))
        for label, value in (
            ("Hand model", "DexHand021, 6 boards / 12 motors per hand"),
            ("Transport", "ZLG USBCAN-FD, CAN-FD channel"),
            ("3D preview", "Embedded Three.js renderer (read-only camera)"),
        ):
            row = ttk.Frame(body)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label, style="CardMuted.TLabel", width=16).pack(side="left")
            ttk.Label(row, text=value, style="Card.TLabel").pack(side="left")

    def _selected_stage_joint(self) -> str:
        display = self.stage_joint_var.get()
        joint = self._stage_display_to_joint.get(display)
        if joint is None:
            raise ValueError("Select a valid joint")
        return joint

    def _on_stage_joint_selected(self, _event: tk.Event | None = None) -> None:
        joint = self._selected_stage_joint()
        staged = self._staged_actions.get(joint)
        if staged is not None:
            self.stage_target_var.set(staged)
        else:
            controller = self.controller
            if controller is not None:
                feedback = controller.get_latest_joint_feedback(joint, self.hand_var.get())
                if feedback is not None:
                    self.stage_target_var.set(max(0.0, min(100.0, feedback.angle)))
        self._refresh_staged_action_view()

    def _on_staged_row_selected(self, _event: tk.Event | None = None) -> None:
        tree = self._stage_tree
        if tree is None or not tree.selection():
            return
        joint = tree.selection()[0]
        self.stage_joint_var.set(joint_display_name(joint))
        target = self._staged_actions.get(joint)
        if target is not None:
            self.stage_target_var.set(target)
        self._refresh_staged_action_view()

    def add_or_update_staged_joint(self) -> None:
        try:
            joint = self._selected_stage_joint()
            existed = self._staged_actions.get(joint) is not None
            self._staged_actions.upsert(
                joint, self.stage_target_var.get(), self.hand_var.get(), "dashboard"
            )
        except Exception as exc:
            self.status_var.set("Invalid staged target")
            self._log(f"Could not stage joint: {exc}", major=True)
            return
        verb = "Updated" if existed else "Staged"
        target = self._staged_actions.get(joint)
        self._log(f"{verb} {joint_display_name(joint)} at {target:.2f} deg")
        self._refresh_staged_action_view(select_joint=joint)

    def remove_staged_joint(self) -> None:
        tree = self._stage_tree
        if tree is None or not tree.selection():
            return
        joint = tree.selection()[0]
        if self._staged_actions.remove(joint, "dashboard"):
            self._log(f"Removed {joint_display_name(joint)} from staged action")
        self._refresh_staged_action_view()

    def clear_staged_action(self) -> None:
        if self._staged_actions.clear("dashboard"):
            self._log("Cleared staged action")
        self._refresh_staged_action_view()

    def _refresh_staged_action_view(self, select_joint: str | None = None) -> None:
        tree = self._stage_tree
        if tree is None:
            return
        snapshot = self._staged_actions.snapshot(self.hand_var.get())
        expected = set(snapshot.joints)
        for item in tree.get_children():
            if item not in expected:
                tree.delete(item)
        controller = self.controller
        for index, (joint, target) in enumerate(snapshot.targets):
            live_text = "n/a"
            delta_text = "n/a"
            if controller is not None:
                feedback = controller.get_latest_joint_feedback(joint, snapshot.hand)
                if feedback is not None:
                    live_text = f"{feedback.angle:.2f}"
                    delta_text = f"{target - feedback.angle:+.2f}"
            values = (joint_display_name(joint), f"{target:.2f}", live_text, delta_text)
            if tree.exists(joint):
                tree.item(joint, values=values)
            else:
                tree.insert("", "end", iid=joint, values=values)
            tree.move(joint, "", index)
        if select_joint is not None and tree.exists(select_joint):
            tree.selection_set(select_joint)
            tree.see(select_joint)
        selected = self._staged_actions.get(self._selected_stage_joint())
        if self._stage_add_button is not None:
            self._stage_add_button.configure(text="Update" if selected is not None else "Add")
        current = STRENGTH_PRESETS.get(self.strength_var.get(), 0)
        self.stage_settings_var.set(
            f"{self.mode_var.get()} · {self.speed_var.get()} deg/s · "
            f"{current} mA · {self.safety_guard_var.get()}"
        )
        self._refresh_stage_controls()

    def _refresh_stage_controls(self) -> None:
        active = self._motion_gate.active
        staged_running = self._staged_actions.is_running
        editor_state = "disabled" if staged_running else "normal"
        if self._stage_joint_combo is not None:
            self._stage_joint_combo.configure(state="disabled" if staged_running else "readonly")
        if self._stage_target_spinbox is not None:
            self._stage_target_spinbox.configure(state=editor_state)
        for button in (
            self._stage_add_button,
            self._stage_remove_button,
            self._stage_clear_button,
        ):
            if button is not None:
                button.configure(state="disabled" if staged_running else "normal")

        controller_ready = (
            self.controller is not None
            and self.controller.is_connected
            and self.controller.is_receiving
        )
        can_run = (
            active is None
            and len(self._staged_actions) > 0
            and controller_ready
            and not self._fault_advice_active
            and not self._temperature_advice_active
        )
        if self._stage_run_button is not None:
            self._stage_run_button.configure(state="normal" if can_run else "disabled")
        if self._stage_stop_button is not None:
            can_stop = staged_running and not active.cancel_event.is_set()
            self._stage_stop_button.configure(state="normal" if can_stop else "disabled")

    def _set_motion_controls_running(self, running: bool) -> None:
        for button in self._motion_buttons:
            button.configure(state="disabled" if running else "normal")
        self._refresh_stage_controls()

    def _on_hand_selection_changed(self, *_args: object) -> None:
        hand = self.hand_var.get()
        if hand not in ("left", "right"):
            return
        self._motion_gate.cancel_active("hand_changed")
        if self._staged_actions.bind_hand(hand):
            self._log("Cleared staged action because the selected hand changed", major=True)
        if self._preview_compact is not None:
            self._preview_compact.set_hand(hand)
        if self._preview_large is not None:
            self._preview_large.set_hand(hand)
        self._update_preview_caption()
        self._refresh_staged_action_view()

    def _on_staged_setting_changed(self, *_args: object) -> None:
        self._sync_staged_settings()
        self._refresh_staged_action_view()

    def _sync_staged_settings(self) -> None:
        try:
            settings = StagedRunSettings(
                control_mode=self.mode_var.get(),
                velocity_degrees_per_second=float(self.speed_var.get()),
                current=STRENGTH_PRESETS[self.strength_var.get()],
                safety_guard_degrees=self._safety_guard_degrees(),
            )
        except (KeyError, ValueError):
            return
        self._staged_actions.set_settings(settings)

    def run_staged_action(self) -> None:
        try:
            controller = self._require_controller()
            if self._fault_advice_active:
                raise ValueError("Clear motor faults before running a staged action")
            if self._temperature_advice_active:
                raise ValueError("Allow the hand to cool before running a staged action")
            hand = self.hand_var.get()
            self._apply_safety_guard_to_controller(controller)
            self._sync_staged_settings()
            self._staged_actions.start(
                controller,
                hand,
                initiator="dashboard",
                viewer_motion=(self._viewer_control.motion if self._viewer_control else None),
            )
        except Exception as exc:
            self.status_var.set("Staged action not ready")
            self._log(f"STAGED ACTION BLOCKED: {exc}", major=True)
            self._refresh_stage_controls()
            return

    def stop_staged_action(self) -> None:
        if self._staged_actions.stop("user_stop"):
            self.status_var.set("Stopping staged action...")
            self._log("Stopping staged action; affected boards will be relaxed")
        self._refresh_stage_controls()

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
        self._motion_gate.cancel_active("disconnect")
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
        self._set_connection_badge(False)
        self._log("Disconnected")
        self._refresh_staged_action_view()

    def open_3d_viewer(self) -> None:
        controller = self._require_controller()
        if not controller.is_receiving:
            raise ZCANException("Start live feedback before opening the 3D viewer")
        hand = self.hand_var.get()
        if self._viewer_process.is_running:
            # pywebview can occasionally leave its child process alive after
            # the native window disappears.  There is no portable focus API,
            # so a second click is an explicit, recoverable restart.
            self._log("Restarting the existing 3D viewer session")
            self._shutdown_viewer_session()
        joints = tuple(marker.joint for marker in build_joint_metadata(hand))
        control = ViewerControlService(
            controller,
            hand,
            joints,
            target_callback=lambda joint, target: self.ui_queue.put(
                ("viewer_target", (joint, target))
            ),
            staged_actions=self._staged_actions,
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

        # Clearing firmware errors is a safety/recovery operation.  A viewer
        # drag whose pointer-up was lost must not be able to block it or retain
        # motion ownership while feedback is temporarily stopped.
        if self._viewer_control is not None:
            self._viewer_control.motion.cancel_all("Clearing motor errors")
            self._viewer_control.motion.wait_for_idle(timeout=1.0)

        def work() -> None:
            was_receiving = controller.is_receiving
            if was_receiving:
                controller.stop_background_receive()
            try:
                results = controller.clear_errors(hand=hand)
            finally:
                # A timeout or malformed clear-error response must not strand
                # the connected controller with feedback permanently stopped.
                if was_receiving and controller.is_connected and not controller.is_receiving:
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
        dashboard_motion = self._motion_gate.active
        motion_state = {
            **motion_state,
            "dashboard_owner": dashboard_motion.label if dashboard_motion is not None else None,
            "dashboard_cancel_reason": (
                dashboard_motion.cancel_reason if dashboard_motion is not None else None
            ),
        }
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

        def work(lease: DashboardMotionLease) -> None:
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
                cancel_event=lease.cancel_event,
            )
            lease.cancel_event.wait(0.5)
            after = {
                joint: controller.get_latest_joint_feedback(joint, hand)
                for joint in mcp_joints
            }
            events = [
                event.description
                for event in controller.drain_events(max_events=100)
                if event.kind in ("error", "warning")
            ]
            self.ui_queue.put(
                ("open_assist_done", (sent, before, after, events, lease.cancel_reason))
            )

        self._run_motion_worker("Opening with assist...", work, cancellable=True)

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
            board_ids = [
                board_id
                for board_id in range(base_id, base_id + NUM_BOARDS_PER_HAND)
                if controller.get_latest_feedback(board_id) is not None
            ]
            previews = controller.relax_boards(board_ids)
            self.ui_queue.put(("relaxed", len(previews)))

        self._run_motion_worker("Relaxing hand...", work)

    def _send_joint_targets(self, targets: list[tuple[str, float]], status: str) -> None:
        controller = self._require_controller()
        if self._fault_advice_active:
            self._log("MOTION BLOCKED: Clear motor faults before sending another pose", major=True)
            self.status_var.set("Motor fault - clear errors")
            return
        if self._temperature_advice_active:
            self._log("MOTION BLOCKED: Allow the hand to cool before sending another pose", major=True)
            self.status_var.set("Motor temperature warning")
            return
        self._apply_safety_guard_to_controller(controller)
        hand = self.hand_var.get()
        speed = float(self.speed_var.get())
        current = STRENGTH_PRESETS[self.strength_var.get()]
        mode = self.mode_var.get()

        def work(lease: DashboardMotionLease) -> None:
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
                cancel_event=lease.cancel_event,
            )
            self.ui_queue.put(("pose_sent", (sent, speed, lease.cancel_reason)))

        self._run_motion_worker(status + "...", work, cancellable=True)

    def _run_motion_worker(self, status: str, func, cancellable: bool = False) -> None:
        label = status.rstrip(".")
        try:
            lease = self._motion_gate.begin(label, cancellable=cancellable)
        except MotionBusyError as exc:
            self.status_var.set("Motion busy")
            self._log(str(exc), major=True)
            return
        self._set_motion_controls_running(True)

        def exclusive_work() -> None:
            control = self._viewer_control
            owner: str | None = None
            try:
                if control is not None:
                    owner = control.motion.begin_dashboard_motion(label)
                if cancellable:
                    func(lease)
                else:
                    func()
            finally:
                if control is not None and owner is not None:
                    control.motion.end_dashboard_motion(owner)
                self._motion_gate.end(lease)
                self.ui_queue.put(("motion_finished", lease.token))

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
                self._motion_gate.cancel_active("receive_error")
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
                self.after(100, self._poll_visualizer_process)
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
        self.after(100, self._poll_visualizer_process)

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
            self._staged_actions.set_blocked_reason(None)
            self._set_connection_badge(True)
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
            self._refresh_staged_action_view()
        elif kind == "connect_failed":
            attempt_id, error, automatic = payload  # type: ignore[misc]
            if attempt_id != self._connect_attempt_id:
                return
            self._connecting = False
            if self._connect_button is not None:
                self._connect_button.configure(state="normal")
            self._set_connection_badge(False)
            self.status_var.set("No hand detected - Connect to retry")
            label = "Automatic hand detection" if automatic else "Hand detection"
            self._log(f"{label} failed: {error}", major=True)
            if not automatic:
                messagebox.showerror("DexHand Connection", str(error))
            self._refresh_stage_controls()
        elif kind == "errors_cleared":
            self._fault_advice_active = False
            self._staged_actions.set_blocked_reason(
                "Allow the hand to cool before running a staged action"
                if self._temperature_advice_active
                else None
            )
            self.status_var.set("Connected and receiving")
            self._log("Errors cleared; motion commands can be tried again")
            self._refresh_stage_controls()
        elif kind == "pose_sent":
            previews, speed, cancel_reason = payload  # type: ignore[misc]
            if cancel_reason is None:
                self.status_var.set("Connected and receiving")
                self._log(f"Sent {len(previews)} trajectory frames at {speed:.1f} deg/s")
            else:
                self.status_var.set("Trajectory stopped by safety event")
                self._log(
                    f"Trajectory stopped ({cancel_reason}) after {len(previews)} frames; "
                    "clear the underlying fault before retrying",
                    major=True,
                )
        elif kind == "debug_open_done":
            self.status_var.set("Connected and receiving")
            for line in payload:  # type: ignore[union-attr]
                self._log(str(line))
        elif kind == "open_assist_done":
            sent, before, after, events, cancel_reason = payload  # type: ignore[misc]
            if cancel_reason is None:
                self.status_var.set("Connected and receiving")
                self._log(f"Open Assist sent {len(sent)} frames using cascaded_pid at firm current")
            else:
                self.status_var.set("Open Assist stopped by safety event")
                self._log(
                    f"Open Assist stopped ({cancel_reason}) after {len(sent)} frames",
                    major=True,
                )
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
        elif kind == "staged_coordinator":
            event, details = payload  # type: ignore[misc]
            if event == "edited":
                if details.get("source") == "viewer":
                    operation = details.get("operation")
                    joint = details.get("joint")
                    if operation == "upsert" and joint:
                        self._log(
                            f"3D viewer staged {joint_display_name(joint)} at "
                            f"{details['target_deg']:.2f} deg"
                        )
                    elif operation == "remove" and joint:
                        self._log(f"3D viewer removed {joint_display_name(joint)} from staging")
                    elif operation == "clear":
                        self._log("3D viewer cleared the staged action")
            elif event == "started":
                settings = details["settings"]
                targets_text = ", ".join(
                    f"{joint_display_name(joint)}={target:.2f}deg"
                    for joint, target in details["targets"].items()
                )
                self.status_var.set("Running staged action...")
                self._set_motion_controls_running(True)
                self._log(
                    f"Running staged action from {details['initiator']} with synchronized "
                    f"50 Hz setpoints: {targets_text}; mode={settings['control_mode']}, "
                    f"speed={settings['velocity_degrees_per_second']:.2f}deg/s, "
                    f"current={settings['current']}mA, "
                    f"guard={settings['safety_guard_degrees']:.2f}deg"
                )
            elif event == "stopping":
                self.status_var.set("Stopping staged action...")
            elif event == "finished":
                self._set_motion_controls_running(False)
                if details.get("error"):
                    self.status_var.set("Staged action failed")
                    self._log(f"STAGED ACTION FAILED: {details['error']}", major=True)
                elif details.get("result") is not None:
                    result = details["result"]
                    self.ui_queue.put(
                        (
                            "staged_action_done",
                            {
                                "sent": result["sent_frames"],
                                "samples": result["completed_samples"],
                                "cancel_reason": result["cancel_reason"],
                                "relaxed_boards": tuple(result["relaxed_boards"]),
                                "motion_observed": result["motion_observed"],
                                "max_measured_movement": result[
                                    "max_measured_movement_degrees"
                                ],
                            },
                        )
                    )
            self._refresh_staged_action_view()
        elif kind == "staged_action_done":
            result = payload  # type: ignore[assignment]
            reason = result["cancel_reason"]
            if reason is None:
                if result["motion_observed"] is False:
                    movement = result["max_measured_movement"] or 0.0
                    self.status_var.set("Staged action sent - no motion detected")
                    self._log(
                        f"STAGED ACTION WARNING: commands were transmitted, but feedback moved "
                        f"only {movement:.2f}deg. Try Normal strength, verify the selected mode, "
                        "and inspect diagnostics for firmware or motor errors.",
                        major=True,
                    )
                else:
                    self.status_var.set("Staged action complete")
                    self._log(
                        f"Staged action complete: {result['samples']} synchronized samples, "
                        f"{result['sent']} board command frames sent"
                    )
            elif reason == "user_stop":
                boards = result["relaxed_boards"]
                formatted = ", ".join(f"0x{board_id:02X}" for board_id in boards) or "none"
                self.status_var.set("Staged action stopped")
                self._log(
                    f"Staged action stopped after {result['samples']} synchronized samples "
                    f"({result['sent']} board command frames); "
                    f"relaxed affected boards: {formatted}",
                    major=True,
                )
            else:
                self.status_var.set("Staged action cancelled")
                self._log(
                    f"Staged action cancelled ({reason}) after {result['samples']} synchronized "
                    f"samples ({result['sent']} board command frames); "
                    "no additional relax command was sent",
                    major=True,
                )
        elif kind == "motion_finished":
            if not self._motion_gate.is_busy:
                self._set_motion_controls_running(False)
            self._refresh_staged_action_view()
        elif kind == "viewer_target":
            joint, target = payload  # type: ignore[misc]
            if joint in self.joint_vars:
                self.joint_vars[joint].set(float(target))
        elif kind == "error":
            self.status_var.set("Error")
            self._log(str(payload), major=True)
            self._refresh_stage_controls()
            messagebox.showerror("DexHand Error", str(payload))

    def _handle_event(self, event: DexHandEvent) -> None:
        if event.kind == "feedback" and event.feedback is not None:
            self._update_live_feedback()
        elif event.kind == "error":
            self._log(event.description, major=True)
            self._staged_actions.set_blocked_reason("Clear motor faults before running a staged action")
            self._motion_gate.cancel_active("motor_fault")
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
                self._staged_actions.set_blocked_reason(
                    "Allow the hand to cool before running a staged action"
                )
                self._motion_gate.cancel_active("temperature_warning")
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
        angles: dict[str, float] = {}
        for joint, live_var in self.joint_live_vars.items():
            feedback = controller.get_latest_joint_feedback(joint, hand)
            if feedback is not None:
                live_var.set(f"live {feedback.angle:.2f} deg")
                angles[joint] = feedback.angle
        if angles:
            if self._preview_compact is not None:
                self._preview_compact.set_measured_angles(angles)
            if self._preview_large is not None:
                self._preview_large.set_measured_angles(angles)
        self._refresh_staged_action_view()

    def _require_controller(self) -> DexHandController:
        if self.controller is None or not self.controller.is_connected:
            raise ZCANException("Connect to DexHand first")
        return self.controller

    def _log(self, text: str, major: bool = False) -> None:
        now = time.time()
        timestamp = time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
        self._activity_entries.append((timestamp, text, major))
        if len(self._activity_entries) > 2000:
            del self._activity_entries[:-2000]
            self._render_activity_log()
            return
        if self.activity_filter_var.get() == "All activity" or major:
            self._insert_activity_line(timestamp, text, major)

    def _insert_activity_line(self, timestamp: str, text: str, major: bool) -> None:
        icon = "▲" if major else "●"
        self.log_text.insert("end", f"{timestamp}  ", "timestamp")
        self.log_text.insert("end", f"{icon}  ", "major_icon" if major else "info_icon")
        self.log_text.insert("end", text + "\n", "major" if major else "message")
        self.log_text.see("end")

    def _render_activity_log(self, _event: tk.Event | None = None) -> None:
        major_only = self.activity_filter_var.get() == "Warnings/errors only"
        self.log_text.delete("1.0", "end")
        for timestamp, text, major in self._activity_entries:
            if not major_only or major:
                self._insert_activity_line(timestamp, text, major)
        self.log_text.see("end")

    @staticmethod
    def _format_optional_float(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.2f}"

    def _on_close(self) -> None:
        try:
            self.disconnect()
        finally:
            if self._preview_compact is not None:
                self._preview_compact.close()
            if self._preview_large is not None:
                self._preview_large.close()
            self.destroy()


def run_dashboard(simulate: bool = False) -> None:
    """Construct and run the dashboard on a dedicated STA thread.

    The embedded 3D preview hosts a WebView2 control, which requires an STA
    COM apartment; Python's default main thread is MTA on Windows. If
    pythonnet is unavailable for any reason, fall back to running directly
    -- the embedded preview then degrades to its placeholder instead of
    taking down the whole app.
    """

    def _run() -> None:
        app = DexHandSimpleDashboard(simulate=simulate)
        app.mainloop()

    try:
        run_on_sta_thread(_run)
    except ImportError:
        _run()


def main() -> None:
    run_dashboard()


if __name__ == "__main__":
    main()
