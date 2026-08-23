"""Design system and custom widgets for the DexHand021 dashboard.

The dashboard deliberately stays dependency-free: ttk is used for the form
controls that it renders well, while cards, buttons, and sliders are drawn on
small canvases so their appearance is consistent across Windows themes.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable


# ---------------------------------------------------------------------------
# Central design tokens

COLORS = {
    "canvas": "#f4f7fb",
    "canvas_alt": "#eef3f8",
    "sidebar": "#12243a",
    "sidebar_hover": "#1b3552",
    "sidebar_selected": "#1677e8",
    "sidebar_text": "#b8c7d9",
    "card": "#ffffff",
    "card_border": "#dce4ee",
    "shadow": "#dfe7f1",
    "text": "#142033",
    "text_muted": "#65748a",
    "text_faint": "#94a1b2",
    "accent": "#1478e8",
    "accent_hover": "#0d68cf",
    "accent_pressed": "#0a59b5",
    "accent_soft": "#eaf4ff",
    "danger": "#e53935",
    "danger_hover": "#cb2e2b",
    "danger_pressed": "#b52523",
    "success": "#18a66a",
    "success_soft": "#e8f8f1",
    "warning": "#ef8c18",
    "field": "#fbfcfe",
    "field_hover": "#f4f8fc",
    "border": "#d7e0ea",
    "border_hover": "#b8c7d8",
    "disabled": "#edf1f5",
    "disabled_text": "#a8b2c0",
    "console": "#0f1b2d",
    "console_text": "#d6e2f0",
    "console_muted": "#7f91a8",
}

SPACING = {"xxs": 4, "xs": 6, "sm": 8, "md": 12, "lg": 16, "xl": 20, "xxl": 24}
RADII = {"sm": 7, "md": 10, "lg": 14, "pill": 18}
FONT_SIZES = {"caption": 8, "label": 9, "body": 10, "section": 11, "title": 16}
METRICS = {"button_height": 38, "button_compact_height": 32, "card_padding": 16, "field_padding": 8}

# Backwards-compatible named exports used by the dashboard module.
CANVAS_BG = COLORS["canvas"]
SIDEBAR_BG = COLORS["sidebar"]
SIDEBAR_BG_ACTIVE = COLORS["sidebar_selected"]
SIDEBAR_TEXT = COLORS["sidebar_text"]
SIDEBAR_TEXT_ACTIVE = "#ffffff"
CARD_BG = COLORS["card"]
CARD_BORDER = COLORS["card_border"]
TOPBAR_BG = COLORS["card"]
TEXT_PRIMARY = COLORS["text"]
TEXT_MUTED = COLORS["text_muted"]
TEXT_FAINT = COLORS["text_faint"]
ACCENT = COLORS["accent"]
DANGER = COLORS["danger"]
SUCCESS = COLORS["success"]
WARNING = COLORS["warning"]
BORDER_LIGHT = COLORS["border"]
FIELD_BG = COLORS["field"]
FONT_FAMILY = "Segoe UI"
MONO_FONT_FAMILY = "Cascadia Mono"


SECTION_ICONS = {
    "Settings": "⚙",
    "Status & Utilities": "⌁",
    "Hand Preview": "◫",
    "Finger Targets": "◎",
    "Presets": "◇",
    "Staged Action": "▤",
    "Activity / Diagnostics": "⌁",
}


def configure_style(root: tk.Misc) -> ttk.Style:
    """Configure all native ttk elements from the same design tokens."""

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.option_add("*Font", (FONT_FAMILY, FONT_SIZES["body"]))
    root.option_add("*TCombobox*Listbox.font", (FONT_FAMILY, FONT_SIZES["body"]))
    root.option_add("*TCombobox*Listbox.background", CARD_BG)
    root.option_add("*TCombobox*Listbox.selectBackground", COLORS["accent_soft"])
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT_PRIMARY)

    style.configure(".", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["body"]))
    style.configure("Canvas.TFrame", background=CANVAS_BG)
    style.configure("PageTitle.TLabel", background=CANVAS_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["title"], "bold"))
    style.configure("PageMuted.TLabel", background=CANVAS_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.configure("TopBar.TFrame", background=TOPBAR_BG)
    style.configure("TopBarTitle.TLabel", background=TOPBAR_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["title"], "bold"))
    style.configure("TopBarIcon.TLabel", background=TOPBAR_BG, foreground=ACCENT, font=(FONT_FAMILY, 21, "bold"))
    style.configure("TopBar.TLabel", background=TOPBAR_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.configure("ControlLabel.TLabel", background=TOPBAR_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["body"], "bold"))
    style.configure("StatusConnected.TLabel", background=TOPBAR_BG, foreground=SUCCESS, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"))
    style.configure("StatusDisconnected.TLabel", background=TOPBAR_BG, foreground=TEXT_FAINT, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"))
    style.configure("StatusWarning.TLabel", background=TOPBAR_BG, foreground=WARNING, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"))

    style.configure("Sidebar.TFrame", background=SIDEBAR_BG)
    style.configure("SidebarBrand.TLabel", background=SIDEBAR_BG, foreground="#ffffff", font=(FONT_FAMILY, 11, "bold"))
    style.configure("SidebarBrandIcon.TLabel", background=SIDEBAR_BG, foreground="#60a9ff", font=(FONT_FAMILY, 23, "bold"))
    style.configure("SidebarFoot.TLabel", background=SIDEBAR_BG, foreground=SIDEBAR_TEXT, font=(FONT_FAMILY, FONT_SIZES["caption"]))

    style.configure("CardOuter.TFrame", background=CANVAS_BG)
    style.configure("CardBody.TFrame", background=CARD_BG)
    style.configure("CardTitle.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["section"], "bold"))
    style.configure("CardTitleIcon.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, 14, "bold"))
    style.configure("CardSubtitle.TLabel", background=COLORS["accent_soft"], foreground=ACCENT, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"), padding=(7, 2))
    style.configure("Card.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["body"]))
    style.configure("CardStrong.TLabel", background=CARD_BG, foreground=TEXT_PRIMARY, font=(FONT_FAMILY, FONT_SIZES["body"], "bold"))
    style.configure("CardMuted.TLabel", background=CARD_BG, foreground=TEXT_MUTED, font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.configure("CardFaint.TLabel", background=CARD_BG, foreground=TEXT_FAINT, font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.configure("CardAccent.TLabel", background=CARD_BG, foreground=ACCENT, font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.configure("CardSuccess.TLabel", background=CARD_BG, foreground=SUCCESS, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"))
    style.configure("Card.TFrame", background=CARD_BG)
    style.configure("TableHeader.TFrame", background="#f8fafc")
    style.configure("TableHeader.TLabel", background="#f8fafc", foreground=TEXT_MUTED, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"))
    style.configure("TableRow.TFrame", background=CARD_BG)
    style.configure("Rule.TFrame", background="#edf1f5")

    style.configure("TButton", background=FIELD_BG, foreground=TEXT_PRIMARY, borderwidth=1, bordercolor=BORDER_LIGHT, focusthickness=1, focuscolor=ACCENT, padding=(12, 8), font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.map("TButton", background=[("disabled", COLORS["disabled"]), ("pressed", "#e5ecf4"), ("active", COLORS["field_hover"])], foreground=[("disabled", COLORS["disabled_text"])], bordercolor=[("focus", ACCENT), ("active", COLORS["border_hover"])])

    input_options = dict(fieldbackground=FIELD_BG, foreground=TEXT_PRIMARY, bordercolor=BORDER_LIGHT, lightcolor=BORDER_LIGHT, darkcolor=BORDER_LIGHT, insertcolor=TEXT_PRIMARY, padding=METRICS["field_padding"])
    style.configure("TEntry", **input_options)
    style.configure("TSpinbox", **input_options, arrowsize=13, arrowcolor=TEXT_MUTED)
    style.configure("TCombobox", **input_options, arrowsize=14, arrowcolor=TEXT_MUTED)
    for widget_style in ("TEntry", "TSpinbox", "TCombobox"):
        style.map(widget_style, bordercolor=[("focus", ACCENT), ("active", COLORS["border_hover"]), ("disabled", COLORS["border"])], fieldbackground=[("readonly", FIELD_BG), ("disabled", COLORS["disabled"])], foreground=[("disabled", COLORS["disabled_text"])])
    style.configure("TCheckbutton", background=CARD_BG, focuscolor=ACCENT)
    style.configure("TScrollbar", background="#cbd5e1", troughcolor=CANVAS_BG, bordercolor=CANVAS_BG, arrowcolor=TEXT_MUTED, width=11)
    style.map("TScrollbar", background=[("active", "#aebaca"), ("pressed", "#8f9cad")])
    style.configure("Treeview", fieldbackground=CARD_BG, background=CARD_BG, foreground=TEXT_PRIMARY, borderwidth=1, bordercolor=BORDER_LIGHT, rowheight=30, font=(FONT_FAMILY, FONT_SIZES["label"]))
    style.map("Treeview", background=[("selected", COLORS["accent_soft"])], foreground=[("selected", ACCENT)])
    style.configure("Treeview.Heading", background="#f7f9fc", foreground=TEXT_MUTED, borderwidth=0, font=(FONT_FAMILY, FONT_SIZES["label"], "bold"), padding=(8, 7))
    style.map("Treeview.Heading", background=[("active", "#eef3f8")])
    return style


def _rounded_rect_points(x0: float, y0: float, x1: float, y1: float, radius: float) -> list[float]:
    radius = max(0.0, min(radius, (x1 - x0) / 2, (y1 - y0) / 2))
    return [x0 + radius, y0, x1 - radius, y0, x1, y0, x1, y0 + radius,
            x1, y1 - radius, x1, y1, x1 - radius, y1, x0 + radius, y1,
            x0, y1, x0, y1 - radius, x0, y0 + radius, x0, y0]


class ModernButton(tk.Canvas):
    """Rounded, theme-independent button with complete interaction states."""

    def __init__(self, master: tk.Misc, *, text: str, command: Callable[[], object] | None = None,
                 style: str = "Secondary.TButton", state: str = "normal", width: int | None = None,
                 height: int | None = None, surface: str | None = None, **kwargs: object) -> None:
        self._text, self._command, self._button_style, self._state = text, command, style, state
        self._hovered = self._pressed = self._focused = False
        self._surface = surface or self._infer_surface(master)
        requested_width = 112 if width is None else (max(48, width * 9 + 24) if width < 30 else width)
        requested_height = height or (64 if style.startswith("Nav") else METRICS["button_height"])
        super().__init__(master, width=requested_width, height=requested_height, background=self._surface,
                         highlightthickness=0, borderwidth=0, takefocus=1,
                         cursor="hand2" if state != "disabled" else "arrow", **kwargs)
        self.bind("<Configure>", self._redraw, add="+")
        self.bind("<Enter>", self._on_enter); self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press); self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", self._on_focus); self.bind("<FocusOut>", self._on_focus)
        self.bind("<space>", self._on_key); self.bind("<Return>", self._on_key)
        self.after_idle(self._redraw)

    @staticmethod
    def _infer_surface(master: tk.Misc) -> str:
        try:
            style = str(master.cget("style"))
        except (tk.TclError, AttributeError):
            style = ""
        if style.startswith("Sidebar"):
            return SIDEBAR_BG
        if style.startswith("Canvas"):
            return CANVAS_BG
        return CARD_BG

    def _colors(self) -> tuple[str, str, str]:
        semantic = self._button_style.split(".", 1)[0]
        if self._state == "disabled":
            return COLORS["disabled"], COLORS["border"], COLORS["disabled_text"]
        if semantic == "Accent":
            fill = COLORS["accent_pressed"] if self._pressed else COLORS["accent_hover"] if self._hovered else ACCENT
            return fill, fill, "#ffffff"
        if semantic == "Danger":
            fill = COLORS["danger_pressed"] if self._pressed else COLORS["danger_hover"] if self._hovered else DANGER
            return fill, fill, "#ffffff"
        if semantic in {"Nav", "NavSelected"}:
            selected = semantic == "NavSelected"
            fill = SIDEBAR_BG_ACTIVE if selected else COLORS["sidebar_hover"] if self._hovered else SIDEBAR_BG
            return fill, fill, "#ffffff" if selected or self._hovered else SIDEBAR_TEXT
        fill = "#eaf2fb" if self._pressed else COLORS["field_hover"] if self._hovered else CARD_BG
        border = ACCENT if self._focused else COLORS["border_hover"] if self._hovered else BORDER_LIGHT
        return fill, border, TEXT_PRIMARY

    def _redraw(self, _event: tk.Event | None = None) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        width, height = max(2, self.winfo_width()), max(2, self.winfo_height())
        fill, border, foreground = self._colors()
        semantic = self._button_style.split(".", 1)[0]
        radius = RADII["sm"] if semantic in {"Nav", "NavSelected"} else RADII["md"]
        inset = 2 if self._focused and self._state != "disabled" else 1
        self.create_polygon(_rounded_rect_points(inset, inset, width - inset, height - inset, radius),
                            smooth=True, fill=fill, outline=border, width=2 if self._focused else 1)
        weight = "bold" if semantic in {"Accent", "Danger", "NavSelected"} else "normal"
        self.create_text(width / 2, height / 2, text=self._text, fill=foreground,
                         font=(FONT_FAMILY, FONT_SIZES["label"], weight), justify="center")

    def _on_enter(self, _event: tk.Event) -> None:
        if self._state != "disabled":
            self._hovered = True; self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = self._pressed = False; self._redraw()

    def _on_press(self, _event: tk.Event) -> None:
        if self._state != "disabled":
            self.focus_set(); self._pressed = True; self._redraw()

    def _on_release(self, event: tk.Event) -> None:
        armed = self._pressed and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        self._pressed = False; self._redraw()
        if armed and self._state != "disabled" and self._command is not None:
            self._command()

    def _on_focus(self, event: tk.Event) -> None:
        self._focused = event.type == tk.EventType.FocusIn; self._redraw()

    def _on_key(self, _event: tk.Event) -> str:
        if self._state != "disabled" and self._command is not None:
            self._command()
        return "break"

    def configure(self, cnf: object | None = None, **kwargs: object) -> object:  # type: ignore[override]
        if cnf is not None:
            return super().configure(cnf)
        redraw = False
        if "text" in kwargs:
            self._text = str(kwargs.pop("text")); redraw = True
        if "command" in kwargs:
            self._command = kwargs.pop("command")  # type: ignore[assignment]
        if "state" in kwargs:
            self._state = str(kwargs.pop("state")); redraw = True
            super().configure(cursor="arrow" if self._state == "disabled" else "hand2")
        if "style" in kwargs:
            self._button_style = str(kwargs.pop("style")); redraw = True
        result = super().configure(**kwargs) if kwargs else None
        if redraw and self.winfo_exists():
            self._redraw()
        return result

    config = configure


class ModernScale(tk.Canvas):
    """Compact rounded slider with hover, drag, focus, and disabled states."""

    def __init__(self, master: tk.Misc, *, variable: tk.Variable, from_: float = 0.0,
                 to: float = 100.0, command: Callable[[float], object] | None = None,
                 state: str = "normal", height: int = 26, **kwargs: object) -> None:
        self.variable, self.from_, self.to, self.command = variable, float(from_), float(to), command
        self._state, self._hovered, self._dragging, self._focused = state, False, False, False
        super().__init__(master, height=height, background=CARD_BG, highlightthickness=0,
                         borderwidth=0, takefocus=1, cursor="hand2", **kwargs)
        self.variable.trace_add("write", lambda *_: self._redraw())
        self.bind("<Configure>", self._redraw, add="+")
        self.bind("<Enter>", lambda _e: self._set_hover(True)); self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._set_from_event); self.bind("<B1-Motion>", self._set_from_event)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_dragging", False))
        self.bind("<FocusIn>", lambda _e: self._set_focus(True)); self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<Left>", lambda _e: self._nudge(-1.0)); self.bind("<Right>", lambda _e: self._nudge(1.0))
        self.after_idle(self._redraw)

    def _value(self) -> float:
        try:
            return max(self.from_, min(self.to, float(self.variable.get())))
        except (tk.TclError, TypeError, ValueError):
            return self.from_

    def _set_hover(self, value: bool) -> None:
        self._hovered = value; self._redraw()

    def _set_focus(self, value: bool) -> None:
        self._focused = value; self._redraw()

    def _set_from_event(self, event: tk.Event) -> None:
        if self._state == "disabled":
            return
        self.focus_set(); self._dragging = True
        left, right = 9.0, max(10.0, self.winfo_width() - 9.0)
        ratio = max(0.0, min(1.0, (event.x - left) / (right - left)))
        value = self.from_ + ratio * (self.to - self.from_)
        self.variable.set(round(value, 2))
        if self.command is not None:
            self.command(value)

    def _nudge(self, amount: float) -> str:
        if self._state != "disabled":
            self.variable.set(max(self.from_, min(self.to, self._value() + amount)))
        return "break"

    def _redraw(self, _event: tk.Event | None = None) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        width, height = max(20, self.winfo_width()), max(16, self.winfo_height())
        left, right, cy = 9, width - 9, height / 2
        ratio = 0.0 if self.to == self.from_ else (self._value() - self.from_) / (self.to - self.from_)
        thumb_x = left + ratio * (right - left)
        disabled = self._state == "disabled"
        self.create_line(left, cy, right, cy, fill=COLORS["disabled"] if disabled else "#e5ebf1", width=5, capstyle=tk.ROUND)
        if thumb_x > left:
            self.create_line(left, cy, thumb_x, cy, fill=COLORS["disabled_text"] if disabled else ACCENT, width=5, capstyle=tk.ROUND)
        radius = 7 if self._hovered or self._dragging or self._focused else 6
        self.create_oval(thumb_x - radius, cy - radius, thumb_x + radius, cy + radius,
                         fill=CARD_BG if not disabled else COLORS["disabled"],
                         outline=ACCENT if self._focused else "#6f8197", width=2 if self._focused else 1)

    def configure(self, cnf: object | None = None, **kwargs: object) -> object:  # type: ignore[override]
        if cnf is not None:
            return super().configure(cnf)
        if "state" in kwargs:
            self._state = str(kwargs.pop("state")); self._redraw()
        return super().configure(**kwargs) if kwargs else None

    config = configure


class RoundedCard(ttk.Frame):
    """White rounded card with a restrained border and shallow shadow."""

    def __init__(self, master: tk.Misc, *, title: str | None = None, subtitle: str | None = None,
                 icon: str | None = None, radius: int = RADII["lg"], padding: int = METRICS["card_padding"],
                 expand: bool = False, **kwargs: object) -> None:
        super().__init__(master, style="CardOuter.TFrame", **kwargs)  # type: ignore[arg-type]
        self._radius, self._last_size, self._expand, self._inset = radius, (0, 0), expand, 7
        self._canvas = tk.Canvas(self, highlightthickness=0, bd=0, background=CANVAS_BG)
        self._canvas.pack(fill="both", expand=True)
        self.body = ttk.Frame(self._canvas, style="CardBody.TFrame", padding=padding)
        self._window = self._canvas.create_window(self._inset, self._inset, anchor="nw", window=self.body)
        if title:
            header = ttk.Frame(self.body, style="CardBody.TFrame")
            header.pack(fill="x", pady=(0, SPACING["md"]))
            resolved_icon = icon if icon is not None else SECTION_ICONS.get(title)
            if resolved_icon:
                ttk.Label(header, text=resolved_icon, style="CardTitleIcon.TLabel").pack(side="left", padx=(0, SPACING["sm"]))
            ttk.Label(header, text=title, style="CardTitle.TLabel").pack(side="left")
            if subtitle:
                ttk.Label(header, text=subtitle, style="CardSubtitle.TLabel").pack(side="right")
        self.content = ttk.Frame(self.body, style="CardBody.TFrame")
        self.content.pack(fill="both", expand=True)
        self._canvas.bind("<Configure>", self._on_canvas_configure, add="+")
        self.body.bind("<Configure>", self._on_body_configure, add="+")

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self._canvas.itemconfigure(self._window, width=max(1, event.width - self._inset * 2))
        if self._expand:
            self._canvas.itemconfigure(self._window, height=max(1, event.height - self._inset * 2))
            self._redraw(event.width, event.height)
        else:
            self._redraw(event.width, self.body.winfo_reqheight() + self._inset * 2)

    def _on_body_configure(self, _event: tk.Event | None = None) -> None:
        if self._expand:
            return
        height = self.body.winfo_reqheight() + self._inset * 2
        width = self._canvas.winfo_width() or self.body.winfo_reqwidth() + self._inset * 2
        if height != self._canvas.winfo_height():
            self._canvas.configure(height=height)
        self._redraw(width, height)

    def _redraw(self, width: int, height: int) -> None:
        if width <= 4 or height <= 4 or (width, height) == self._last_size:
            return
        self._last_size = (width, height)
        self._canvas.delete("card-shape")
        self._canvas.create_polygon(_rounded_rect_points(4, 5, width - 2, height - 2, self._radius),
                                    smooth=True, fill=COLORS["shadow"], outline="", tags="card-shape")
        self._canvas.create_polygon(_rounded_rect_points(1, 1, width - 5, height - 5, self._radius),
                                    smooth=True, fill=CARD_BG, outline=CARD_BORDER, width=1, tags="card-shape")
        self._canvas.tag_lower("card-shape")
