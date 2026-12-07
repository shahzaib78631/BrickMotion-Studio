"""CarBuilder: deterministic, native-certified LEGO car MOC builder.

Turns a real car's blueprint dimensions (design sheet) into a physically
certified, buildable LEGO MOC using BrickLayer-Studio (`bricklayer.BrickBuild`)
backed by the native C++ libbmcore geometry/connector/stability engine.

A different car = a new `CarDesign` dict. The whole pipeline is deterministic.
"""
from __future__ import annotations

__all__ = ["design", "blueprint", "kit", "chassis", "interior", "engine", "body", "builder"]
