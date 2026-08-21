"""Shared model metadata loaded from the visualizer's canonical JSON asset."""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files


@dataclass(frozen=True)
class JointMarker:
    joint: str
    label: str
    board_id: int
    motor: int
    segment: str
    kind: str
    position: tuple[float, float, float]
    pivot: tuple[float, float, float]
    axis: tuple[float, float, float]
    limits: tuple[float, float]
    drag_axis: str
    drag_degrees_per_pixel: float
    couplings: tuple[tuple[str, float], ...]


def build_joint_metadata(hand: str = "left") -> tuple[JointMarker, ...]:
    if hand not in ("left", "right"):
        raise ValueError("hand must be 'left' or 'right'")
    source = files("dexhand_visualizer").joinpath("web", "hand-model.json")
    entries = json.loads(source.read_text(encoding="utf-8"))
    board_base = 0x01 if hand == "left" else 0x07
    mirror = 1.0 if hand == "left" else -1.0
    return tuple(
        JointMarker(
            joint=entry["joint"],
            label=entry["label"],
            board_id=board_base + int(entry["board_offset"]),
            motor=int(entry["motor"]),
            segment=entry["segment"],
            kind=entry.get("kind", "joint"),
            position=(
                float(entry["position"][0]) * mirror,
                float(entry["position"][1]),
                float(entry["position"][2]),
            ),
            pivot=(
                float(entry["pivot"][0]) * mirror,
                float(entry["pivot"][1]),
                float(entry["pivot"][2]),
            ),
            axis=tuple(float(value) for value in entry["axis"]),
            limits=tuple(float(value) for value in entry["limits"]),
            drag_axis=str(entry["drag_axis"]),
            drag_degrees_per_pixel=float(entry["drag_degrees_per_pixel"]),
            couplings=tuple(
                (str(name), float(value))
                for name, value in entry.get("couplings", {}).items()
            ),
        )
        for entry in entries
    )
