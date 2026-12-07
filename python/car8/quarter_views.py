"""CPU orthographic depth, normal, and colour views of Car8's LDraw triangles."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from assembly_model.ldraw import LDrawLibrary
from booklet_mpd.solver.render import mesh, rasterize
from car8.flatten import flatten, read


@dataclass(frozen=True)
class Camera:
    name: str
    eye: tuple[float, float, float]
    down: tuple[float, float, float]
    bounds: tuple[int, int, int, int]


# Each view shares its scale and framing across all candidates.
CAMERAS = (
    Camera("Front", (0, 0, -1), (0, 1, 0), (-138, 138, -123, 61)),
    Camera("Side", (1, 0, 0), (0, 1, 0), (-230, 230, -123, 61)),
    Camera("Top", (0, -1, 0), (0, 0, 1), (-138, 138, -230, 230)),
    Camera("Front three-quarter", (0.57, -0.33, -0.76), (0, 1, 0), (-230, 230, -139, 91)),
)


@dataclass
class SurfaceView:
    camera: Camera
    depth: np.ndarray
    normals: np.ndarray
    colours: np.ndarray
    axes: np.ndarray
    u: np.ndarray
    v: np.ndarray

    @property
    def visible(self) -> np.ndarray:
        return np.isfinite(self.depth)

    def coordinate(self, axis: int) -> np.ndarray:
        """Recover a chassis-space coordinate from the three projected axes."""
        right, down, depth = self.axes[:, axis]
        depth_term = np.where(self.visible, self.depth, 0) * depth
        return self.u[None, :] * right + self.v[:, None] * down + depth_term


def model_triangles(model: Path, library: LDrawLibrary) -> tuple[np.ndarray, np.ndarray]:
    files, order = read(model)
    triangles, colours = [], []
    for part, colour, rotation, translation, _ in flatten(files, order[0]):
        local = mesh(library, part)
        if not len(local):
            raise ValueError(f"missing LDraw geometry for {part}")
        triangles.append(local @ rotation.T + translation)
        colours.append(np.full(len(local), colour, np.int32))
    return np.concatenate(triangles), np.concatenate(colours)


def project(model: tuple[np.ndarray, np.ndarray], camera: Camera, cell: int = 2) -> SurfaceView:
    triangles, colours = model
    eye = np.array(camera.eye, dtype=float)
    eye /= np.linalg.norm(eye)
    right = np.cross(eye, camera.down)
    right /= np.linalg.norm(right)
    down = np.cross(right, eye)
    axes = np.array([right, down, -eye])
    u0, u1, v0, v1 = camera.bounds
    u = np.arange(u0 + cell / 2, u1, cell)
    v = np.arange(v0 + cell / 2, v1, cell)
    points = triangles @ axes.T
    # Pixel centres are at integer coordinates after this conversion.
    points[:, :, :2] = (points[:, :, :2] - [u[0], v[0]]) / cell
    shape = (len(v), len(u))
    depth, index = rasterize(points, np.arange(len(points), dtype=np.int64), shape)
    visible = index >= 0
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    surface = normals[index[visible]]
    surface /= np.linalg.norm(surface, axis=1, keepdims=True)
    # LDraw primitives can carry both windings. Use the visible face normal.
    surface[surface @ eye < 0] *= -1
    visible_normals = np.zeros((*shape, 3), np.float32)
    visible_normals[visible] = surface
    visible_colours = np.full(shape, -1, np.int32)
    visible_colours[visible] = colours[index[visible]]
    return SurfaceView(camera, depth, visible_normals, visible_colours, axes, u, v)


def capture(model: Path, library: LDrawLibrary, cell: int = 2,
            cameras: tuple[Camera, ...] = CAMERAS) -> dict[str, SurfaceView]:
    geometry = model_triangles(model, library)
    return {camera.name: project(geometry, camera, cell) for camera in cameras}
