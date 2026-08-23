"""Small shared helpers for DexHand Tk GUIs."""

from __future__ import annotations

import queue
import threading
from abc import ABC, abstractmethod
from typing import Callable

from dexhand_protocol import HandProbeResult


STRENGTH_PRESETS = {
    "gentle": 20,
    "normal": 30,
    "firm": 50,
}


SAFETY_GUARD_PRESETS = {
    "Conservative 10 deg": 10.0,
    "Trajectory 45 deg": 45.0,
    "Full pose 100 deg": 100.0,
}


FINGER_JOINTS = {
    "Thumb": ("thumb_rotation", "thumb_dip", "thumb_mcp"),
    "Spread": ("finger_spread",),
    "Index": ("index_dip", "index_mcp"),
    "Middle": ("middle_dip", "middle_mcp"),
    "Ring": ("ring_dip", "ring_mcp"),
    "Little": ("little_dip", "little_mcp"),
}


SIMPLE_POSES = {
    "Open": {
        "thumb_dip": 0.0,
        "thumb_mcp": 0.0,
        "thumb_rotation": 0.0,
        "finger_spread": 0.0,
        "index_dip": 0.0,
        "index_mcp": 0.0,
        "middle_dip": 0.0,
        "middle_mcp": 0.0,
        "ring_dip": 0.0,
        "ring_mcp": 0.0,
        "little_dip": 0.0,
        "little_mcp": 0.0,
    },
    "Fist": {
        "thumb_dip": 18.0,
        "thumb_mcp": 35.0,
        "thumb_rotation": 12.0,
        "finger_spread": 0.0,
        "index_dip": 45.0,
        "index_mcp": 80.0,
        "middle_dip": 45.0,
        "middle_mcp": 85.0,
        "ring_dip": 45.0,
        "ring_mcp": 80.0,
        "little_dip": 45.0,
        "little_mcp": 75.0,
    },
    "Pinch": {
        "thumb_dip": 30.0,
        "thumb_mcp": 45.0,
        "thumb_rotation": 35.0,
        "finger_spread": 5.0,
        "index_dip": 35.0,
        "index_mcp": 60.0,
        "middle_dip": 0.0,
        "middle_mcp": 0.0,
        "ring_dip": 0.0,
        "ring_mcp": 0.0,
        "little_dip": 0.0,
        "little_mcp": 0.0,
    },
    "Point": {
        "thumb_dip": 10.0,
        "thumb_mcp": 25.0,
        "thumb_rotation": 15.0,
        "finger_spread": 0.0,
        "index_dip": 0.0,
        "index_mcp": 0.0,
        "middle_dip": 45.0,
        "middle_mcp": 85.0,
        "ring_dip": 45.0,
        "ring_mcp": 80.0,
        "little_dip": 45.0,
        "little_mcp": 75.0,
    },
}


def choose_detected_hand(result: HandProbeResult, preferred: str = "left") -> str:
    """Choose the best detected side, using preference only for an exact tie."""
    counts = {
        side: len(result.firmware_versions.get(side, {}))
        for side in ("left", "right")
    }
    best_count = max(counts.values())
    if best_count > 0:
        candidates = [side for side, count in counts.items() if count == best_count]
        if preferred in candidates:
            return preferred
        return candidates[0]
    if result.probable_hand in ("left", "right"):
        return result.probable_hand
    if result.probable_hand == "both" and preferred in ("left", "right"):
        return preferred
    raise RuntimeError(
        "No DexHand boards responded. Check hand power, CAN-FD cable, adapter, and channel."
    )


class GuiWorkerMixin(ABC):
    ui_queue: queue.Queue[tuple[str, object]]

    def run_worker(self, status: str, func: Callable[[], None]) -> None:
        self.set_status(status)

        def wrapped() -> None:
            try:
                func()
            except Exception as exc:
                self.ui_queue.put(("error", exc))

        threading.Thread(target=wrapped, daemon=True).start()

    @abstractmethod
    def set_status(self, status: str) -> None:
        raise NotImplementedError


def parse_int_list(text: str, label: str) -> tuple[int, ...]:
    values = []
    for item in text.replace(";", ",").split(","):
        item = item.strip()
        if item:
            values.append(int(item, 0))
    if not values:
        raise ValueError(f"Enter at least one {label} value")
    return tuple(values)
