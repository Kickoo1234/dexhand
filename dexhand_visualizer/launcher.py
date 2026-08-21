"""Child-process lifecycle helper used by the Tkinter dashboard."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import IO, Any


def build_viewer_command(
    hand: str,
    bridge_host: str,
    bridge_port: int,
    bridge_token: str,
    executable: str | None = None,
) -> list[str]:
    if hand not in ("left", "right"):
        raise ValueError("hand must be 'left' or 'right'")
    return [
        executable or sys.executable,
        "-m",
        "dexhand_visualizer",
        "--hand",
        hand,
        "--bridge-host",
        bridge_host,
        "--bridge-port",
        str(bridge_port),
        "--bridge-token",
        bridge_token,
    ]


class ViewerProcessManager:
    """Own at most one visualizer process and clean it up with the dashboard."""

    def __init__(self, popen_factory: Callable[..., Any] = subprocess.Popen) -> None:
        self._popen_factory = popen_factory
        self._process: Any | None = None

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def launch(
        self,
        hand: str,
        bridge_host: str,
        bridge_port: int,
        bridge_token: str,
        executable: str | None = None,
    ) -> bool:
        if self.is_running:
            return False
        self._process = self._popen_factory(
            build_viewer_command(
                hand,
                bridge_host,
                bridge_port,
                bridge_token,
                executable,
            ),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True

    def consume_exit_error(self) -> str | None:
        process = self._process
        if process is None or process.poll() is None:
            return None
        self._process = None
        if process.returncode == 0:
            return ""
        stderr: IO[str] | None = process.stderr
        detail = stderr.read().strip() if stderr is not None else ""
        return detail or f"3D viewer exited with code {process.returncode}"

    def close(self) -> None:
        process = self._process
        self._process = None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1.0)
