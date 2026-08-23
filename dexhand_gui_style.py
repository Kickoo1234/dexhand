"""Visual theme for the DexHand021 Control Center dashboard.

Plain ttk has no rounded corners, drop shadows, or per-widget hover states
beyond what `ttk.Style` maps expose, so this module leans on what actually
works reliably across ttk's `clam` theme: solid color blocks, borders, and
`style.map()` state transitions. `RoundedCard` is the one place that reaches
for a raw `tk.Canvas` (rounded rectangles aren't a ttk primitive at all).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# ---------------------------------------------------------------------------
# Palette

CANVAS_BG = "#f2f4f7"
SIDEBAR_BG = "#1b2537"
SIDEBAR_BG_ACTIVE = "#28334a"
SIDEBAR_TEXT = "#aab4c8"
SIDEBAR_TEXT_ACTIVE = "#ffffff"
SIDEBAR_BORDER = "#101828"

CARD_BG = "#ffffff"
CARD_BORDER = "#e2e5ea"
TOPBAR_BG = "#ffffff"
TOPBAR_BORDER = "#e2e5ea"

TEXT_PRIMARY = "#1c2434"
TEXT_MUTED = "#6b7280"
TEXT_FAINT = "#9aa2b1"

ACCENT = "#2f6fed"
ACCENT_HOVER = "#255ad1"
ACCENT_TEXT = "#ffffff"

DANGER = "#e5484d"
DANGER_HOVER = "#cc3f44"

SUCCESS = "#22a06b"
WARNING = "#e08a1c"
INFO = "#2f6fed"

BORDER_LIGHT = "#e6e8ec"
FIELD_BG = "#f8f9fb"

FONT_FAMILY = "Segoe UI"


def configure_style(root: tk.Misc) -> ttk.Style:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.option_add("*Font", (FONT_FAMILY, 10))

    # Most plain (unstyled) ttk.Frame/ttk.Label usage in this app lives
    # inside card bodies, so the *default* style matches a card's white
    # background -- only the page canvas, sidebar, and top bar (each
    # explicitly styled below) need to opt out of it.
    style.configure(".", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 10))

    style.configure("Canvas.TFrame", background=CANVAS_BG)
    style.configure("PageTitle.TLabel", background=CANVAS_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 15, "bold"))
    style.configure("PageMuted.TLabel", background=CANVAS_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, 9))
    style.configure("TopBar.TFrame", background=TOPBAR_BG)
    style.configure("TopBarTitle.TLabel", background=TOPBAR_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 14, "bold"))
    style.configure("TopBar.TLabel", background=TOPBAR_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, 9))
    style.configure("StatusConnected.TLabel", background=TOPBAR_BG, foreground=SUCCESS, font=(FONT_FAMILY, 9, "bold"))
    style.configure("StatusDisconnected.TLabel", background=TOPBAR_BG, foreground=TEXT_FAINT, font=(FONT_FAMILY, 9, "bold"))
    style.configure("StatusWarning.TLabel", background=TOPBAR_BG, foreground=WARNING, font=(FONT_FAMILY, 9, "bold"))

    # Sidebar ------------------------------------------------------------
    style.configure("Sidebar.TFrame", background=SIDEBAR_BG)
    style.configure(
        "Nav.TButton",
        background=SIDEBAR_BG,
        foreground=SIDEBAR_TEXT,
        borderwidth=0,
        focusthickness=0,
        padding=(14, 10),
        font=(FONT_FAMILY, 10),
        anchor="w",
    )
    style.map(
        "Nav.TButton",
        background=[("active", SIDEBAR_BG_ACTIVE)],
        foreground=[("active", SIDEBAR_TEXT_ACTIVE)],
    )
    style.configure(
        "NavSelected.TButton",
        background=SIDEBAR_BG_ACTIVE,
        foreground=SIDEBAR_TEXT_ACTIVE,
        borderwidth=0,
        focusthickness=0,
        padding=(14, 10),
        font=(FONT_FAMILY, 10, "bold"),
        anchor="w",
    )
    style.map(
        "NavSelected.TButton",
        background=[("active", SIDEBAR_BG_ACTIVE)],
        foreground=[("active", SIDEBAR_TEXT_ACTIVE)],
    )
    style.configure("SidebarBrand.TLabel", background=SIDEBAR_BG, foreground=SIDEBAR_TEXT_ACTIVE, font=(FONT_FAMILY, 12, "bold"))
    style.configure("SidebarFoot.TLabel", background=SIDEBAR_BG, foreground=SIDEBAR_TEXT, font=(FONT_FAMILY, 8))

    # Cards ----------------------------------------------------------------
    style.configure("CardOuter.TFrame", background=CANVAS_BG)
    style.configure("CardBody.TFrame", background=CARD_BG)
    style.configure("CardTitle.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 11, "bold"))
    style.configure("CardSubtitle.TLabel", background=CARD_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, 9))
    style.configure("Card.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 10))
    style.configure("CardMuted.TLabel", background=CARD_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, 9))
    style.configure("CardFaint.TLabel", background=CARD_BG, foreground=TEXT_FAINT, font=(FONT_FAMILY, 9))
    style.configure("Card.TFrame", background=CARD_BG)

    # Buttons ----------------------------------------------------------------
    style.configure(
        "TButton",
        background=FIELD_BG,
        foreground=TEXT_PRIMARY,
        borderwidth=1,
        bordercolor=BORDER_LIGHT,
        focusthickness=0,
        padding=(10, 7),
        font=(FONT_FAMILY, 9),
    )
    style.map(
        "TButton",
        background=[("disabled", CARD_BG), ("pressed", BORDER_LIGHT), ("active", "#eef1f5")],
        foreground=[("disabled", TEXT_FAINT)],
    )
    style.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground=ACCENT_TEXT,
        borderwidth=0,
        focusthickness=0,
        padding=(12, 7),
        font=(FONT_FAMILY, 9, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", "#a9c0f5"), ("pressed", ACCENT_HOVER), ("active", ACCENT_HOVER)],
        foreground=[("disabled", "#ffffff")],
    )
    style.configure(
        "Danger.TButton",
        background=DANGER,
        foreground="#ffffff",
        borderwidth=0,
        focusthickness=0,
        padding=(12, 7),
        font=(FONT_FAMILY, 9, "bold"),
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", "#f3aeb0"), ("pressed", DANGER_HOVER), ("active", DANGER_HOVER)],
    )
    style.configure(
        "Tool.TButton",
        background=CARD_BG,
        foreground=TEXT_PRIMARY,
        borderwidth=1,
        bordercolor=BORDER_LIGHT,
        focusthickness=0,
        padding=(8, 10),
        font=(FONT_FAMILY, 9),
    )
    style.map("Tool.TButton", background=[("active", "#eef1f5"), ("disabled", CARD_BG)])

    # Inputs ----------------------------------------------------------------
    style.configure("TEntry", fieldbackground=FIELD_BG, bordercolor=BORDER_LIGHT, padding=5)
    style.configure("TSpinbox", fieldbackground=FIELD_BG, bordercolor=BORDER_LIGHT, padding=5)
    style.configure("TCombobox", fieldbackground=FIELD_BG, bordercolor=BORDER_LIGHT, padding=5)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD_BG)])
    style.configure("Horizontal.TScale", background=CARD_BG, troughcolor=BORDER_LIGHT)
    style.configure("TCheckbutton", background=CARD_BG)
    style.configure("TLabelframe", background=CARD_BG, bordercolor=BORDER_LIGHT)
    style.configure("TLabelframe.Label", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 10, "bold"))
    style.configure("Treeview", fieldbackground=CARD_BG, background=CARD_BG, bordercolor=BORDER_LIGHT)
    style.configure("Treeview.Heading", background=FIELD_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, 9, "bold"))

    return style


def _rounded_rect_points(x0: float, y0: float, x1: float, y1: float, radius: float) -> list[float]:
    radius = max(0.0, min(radius, (x1 - x0) / 2, (y1 - y0) / 2))
    return [
        x0 + radius, y0,
        x1 - radius, y0,
        x1, y0,
        x1, y0 + radius,
        x1, y1 - radius,
        x1, y1,
        x1 - radius, y1,
        x0 + radius, y1,
        x0, y1,
        x0, y1 - radius,
        x0, y0 + radius,
        x0, y0,
    ]


class RoundedCard(ttk.Frame):
    """A white, rounded-corner card. Put content into ``card.content``, not
    into ``card.body`` or the card itself: ``body`` also hosts the optional
    title header (pack-managed), so anything else placed directly into it
    would collide with grid()-based content; ``content`` is a fresh frame
    with no other siblings, safe for either geometry manager. The rounded
    background is a canvas underlay sized to whatever ``body`` naturally
    needs."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str | None = None,
        subtitle: str | None = None,
        radius: int = 10,
        padding: int = 14,
        expand: bool = False,
        **kwargs: object,
    ) -> None:
        super().__init__(master, style="CardOuter.TFrame", **kwargs)  # type: ignore[arg-type]
        self._radius = radius
        self._shape: int | None = None
        self._last_size: tuple[int, int] = (0, 0)
        # Compact cards (the default) shrink-wrap to their content's natural
        # size. `expand=True` instead lets the card's *parent* geometry
        # manager (e.g. sticky="nsew" + rowconfigure weight) drive its size,
        # for cards like the Activity log that should fill leftover space.
        self._expand = expand

        self._canvas = tk.Canvas(self, highlightthickness=0, bd=0, background=CANVAS_BG)
        self._canvas.pack(fill="both", expand=True)

        self.body = ttk.Frame(self._canvas, style="CardBody.TFrame", padding=padding)
        self._window = self._canvas.create_window(0, 0, anchor="nw", window=self.body)

        if title:
            header = ttk.Frame(self.body, style="CardBody.TFrame")
            header.pack(fill="x", pady=(0, 10))
            ttk.Label(header, text=title, style="CardTitle.TLabel").pack(side="left")
            if subtitle:
                ttk.Label(header, text=subtitle, style="CardSubtitle.TLabel").pack(side="right")

        self.content = ttk.Frame(self.body, style="CardBody.TFrame")
        self.content.pack(fill="both", expand=True)

        self._canvas.bind("<Configure>", self._on_canvas_configure, add="+")
        self.body.bind("<Configure>", self._on_body_configure, add="+")

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self._canvas.itemconfigure(self._window, width=event.width)
        if self._expand:
            self._canvas.itemconfigure(self._window, height=event.height)
            self._redraw(event.width, event.height)
        else:
            self._redraw(event.width, self.body.winfo_reqheight())

    def _on_body_configure(self, _event: tk.Event | None = None) -> None:
        if self._expand:
            return
        height = self.body.winfo_reqheight()
        width = self._canvas.winfo_width() or self.body.winfo_reqwidth()
        if height != self._canvas.winfo_height():
            self._canvas.configure(height=height)
        self._redraw(width, height)

    def _redraw(self, width: int, height: int) -> None:
        if width <= 2 or height <= 2 or (width, height) == self._last_size:
            return
        self._last_size = (width, height)
        points = _rounded_rect_points(1, 1, width - 1, height - 1, self._radius)
        if self._shape is None:
            self._shape = self._canvas.create_polygon(
                points, smooth=True, fill=CARD_BG, outline=CARD_BORDER, width=1
            )
            self._canvas.tag_lower(self._shape)
        else:
            self._canvas.coords(self._shape, *points)
