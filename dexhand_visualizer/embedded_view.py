"""Read-only 3D hand preview embedded directly into a Tk window.

Unlike the pop-out interactive viewer (`dexhand_visualizer.app`/`launcher.py`,
its own top-level window with full joint drag-to-command support), this
renders the same Three.js hand model in a stripped preview mode -- no
toolbar/inspector chrome, camera orbit/zoom only, no joint picking or
commanding -- docked directly into a `tk.Frame`.

pywebview only wires up a WebView2 control through `webview.create_window()`
/ `webview.start()`, each of which owns its own top-level window and event
loop. Embedding a *child* control means driving pywebview's platform classes
(`Window`, `EdgeChrome`) directly and reparenting the resulting control's
HWND into the Tk widget, which surfaces a few things that orchestration
normally hides:

* `Window.real_url` is only set inside `Window._initialize()`, which is only
  ever called from pywebview's own window management. We set it directly so
  EdgeChrome's ready-handler navigates to our URL instead of silently
  loading pywebview's blank default page.
* `EdgeChrome.evaluate_js()` blocks on a WinForms `SynchronizationContext`
  continuation that requires an active `Application.Run()` message loop.
  Tk's mainloop is what actually owns this thread's message queue here, so
  that continuation never runs and the call deadlocks. We only ever need
  one-way calls into the page (pushing live joint angles), so we use
  `CoreWebView2.ExecuteScriptAsync` and never wait on its result.
* The page loads `hand-model.json` and its ES modules with `fetch()`/
  `import()`, which Chromium refuses for `file://` origins. We serve the
  viewer's `web/` directory over a small local HTTP server instead, the same
  way the pop-out viewer relies on pywebview's `http_server=True`.
* WebView2/WinForms controls require an STA COM apartment, but Python's
  default thread is MTA on Windows -- see `run_on_sta_thread`.
"""

from __future__ import annotations

import ctypes
import functools
import http.server
import json
import logging
import shutil
import tempfile
import threading
import tkinter as tk
from importlib.resources import files
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

logger = logging.getLogger(__name__)

_user32 = ctypes.windll.user32


def run_on_sta_thread(func: Callable[[], None]) -> None:
    """Run ``func`` to completion on a dedicated STA thread, then return.

    Embedding WebView2 requires an STA apartment; re-raises any exception
    ``func`` raised, on the calling thread, once the STA thread finishes.
    """
    import clr

    clr.AddReference("System.Threading")
    from System.Threading import ApartmentState, Thread as NetThread, ThreadStart

    outcome: list[BaseException] = []

    def _run() -> None:
        try:
            func()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller's thread
            outcome.append(exc)

    thread = NetThread(ThreadStart(_run))
    thread.SetApartmentState(ApartmentState.STA)
    thread.Start()
    thread.Join()
    if outcome:
        raise outcome[0]


class _WebAssetServer:
    """One shared localhost static server for the visualizer's web/ assets."""

    _instance: "_WebAssetServer | None" = None
    _lock = threading.Lock()

    def __init__(self, root: Path) -> None:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="DexHandViewerAssets", daemon=True
        )
        self._thread.start()

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @classmethod
    def shared(cls) -> "_WebAssetServer":
        with cls._lock:
            if cls._instance is None:
                web_dir = Path(str(files("dexhand_visualizer").joinpath("web")))
                cls._instance = cls(web_dir)
            return cls._instance


class EmbeddedHandView(tk.Frame):
    """A read-only, pannable/zoomable preview of the current DexHand model.

    Reuses the pop-out viewer's Three.js renderer, loaded in ``mode=preview``:
    no toolbar/inspector chrome, and no joint picking/dragging -- only camera
    orbit (drag) and zoom (scroll) are live. Falls back to a placeholder
    label if WebView2 is unavailable, rather than failing the whole
    dashboard.
    """

    def __init__(self, master: tk.Misc, *, hand: str = "left", **kwargs: Any) -> None:
        super().__init__(master, **kwargs)
        self._hand = hand
        self._edge: Any = None
        self._chwnd: int | None = None
        self._cache_dir: str | None = None
        self.bind("<Destroy>", lambda _event: self.close(), add="+")
        try:
            self._construct_webview()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Embedded 3D preview unavailable: %s", exc)
            self._show_placeholder(str(exc))

    def _construct_webview(self) -> None:
        import clr

        clr.AddReference("System.Windows.Forms")
        from System.Windows.Forms import Control
        from webview.platforms.edgechromium import EdgeChrome
        from webview.platforms.winforms import _is_chromium
        from webview.window import Window

        if not _is_chromium():
            raise RuntimeError(
                "Microsoft Edge WebView2 Runtime was not found. Install it from "
                "https://developer.microsoft.com/microsoft-edge/webview2/ to enable "
                "the embedded 3D preview."
            )

        self.update_idletasks()
        width = max(self.winfo_width(), 200)
        height = max(self.winfo_height(), 150)

        control = Control()
        window = Window(
            f"dexhand-preview-{id(self)}",
            "DexHand preview",
            url=self._preview_url(),
            html=None,
            js_api=None,
            width=width,
            height=height,
            x=None,
            y=None,
            resizable=True,
            fullscreen=False,
            min_size=(160, 120),
            hidden=False,
            frameless=False,
            easy_drag=False,
            minimized=False,
            on_top=False,
            confirm_close=False,
            background_color="#e7eaec",
            transparent=False,
            text_select=False,
            localization=None,
            zoomable=False,
            draggable=False,
            vibrancy=False,
        )
        # See module docstring: pywebview never called Window._initialize()
        # for this window, so real_url would otherwise stay None.
        window.real_url = window.original_url

        cache_dir = tempfile.mkdtemp(prefix="dexhand_preview_")
        edge = EdgeChrome(control, window, cache_dir)

        chwnd = int(str(control.Handle))
        _user32.SetParent(chwnd, self.winfo_id())
        _user32.MoveWindow(chwnd, 0, 0, width, height, True)

        self._edge = edge
        self._chwnd = chwnd
        self._cache_dir = cache_dir
        self.bind("<Configure>", self._on_resize, add="+")

    def _preview_url(self) -> str:
        server = _WebAssetServer.shared()
        return f"http://127.0.0.1:{server.port}/index.html?hand={self._hand}&mode=preview"

    def _on_resize(self, _event: tk.Event) -> None:
        if self._chwnd is None:
            return
        _user32.MoveWindow(self._chwnd, 0, 0, self.winfo_width(), self.winfo_height(), True)
        # Tk lays this widget out *after* the page has already done its
        # first render at whatever tiny/default size WebView2 started with,
        # and there's no guarantee WebView2's compositor has caught up to
        # the new native bounds by the time a script fires right after
        # MoveWindow returns -- so nudge it now and again shortly after.
        self._refit_after_resize()
        self.after(150, self._refit_after_resize)

    def _refit_after_resize(self) -> None:
        if self._edge is None:
            return
        script = (
            "window.dispatchEvent(new Event('resize'));"
            "if (window.__dexhandViewer) window.__dexhandViewer.fitView(false);"
        )
        try:
            self._edge.webview.CoreWebView2.ExecuteScriptAsync(script)
        except Exception:  # noqa: BLE001
            pass

    def _show_placeholder(self, reason: str) -> None:
        label = ttk.Label(
            self,
            text="3D preview unavailable\n" + reason,
            anchor="center",
            justify="center",
            wraplength=260,
        )
        label.pack(fill="both", expand=True)

    def set_hand(self, hand: str) -> None:
        if hand == self._hand:
            return
        self._hand = hand
        if self._edge is None:
            return
        try:
            self._edge.load_url(self._preview_url())
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not switch embedded preview hand: %s", exc)

    def set_measured_angles(self, angles: dict[str, float]) -> None:
        if self._edge is None:
            return
        payload = json.dumps({str(joint): float(angle) for joint, angle in angles.items()})
        script = f"if (window.__dexhandViewer) {{ window.__dexhandViewer.setMeasuredAngles({payload}); }}"
        try:
            # Fire-and-forget: see module docstring for why we never await
            # the result of ExecuteScriptAsync here.
            self._edge.webview.CoreWebView2.ExecuteScriptAsync(script)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Embedded preview angle push failed: %s", exc)

    def close(self) -> None:
        edge = self._edge
        self._edge = None
        self._chwnd = None
        if edge is not None:
            try:
                edge.webview.Dispose()
            except Exception:  # noqa: BLE001
                pass
        cache_dir = self._cache_dir
        self._cache_dir = None
        if cache_dir:
            shutil.rmtree(cache_dir, ignore_errors=True)
