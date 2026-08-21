"""Dashboard-connected DexHand021 3D companion viewer."""

from .app import main
from .metadata import JointMarker, build_joint_metadata

__all__ = ["JointMarker", "build_joint_metadata", "main"]
