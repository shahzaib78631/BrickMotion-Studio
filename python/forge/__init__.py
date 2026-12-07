"""BrickMotion Forge — Scale-Agnostic Neuro-Symbolic LEGO Vehicle Architecture."""

from .brick_sdk import Assembly, ForgeClient, ForgeError, VerifyReport, mat_mul, rot_x, rot_y, rot_z
from .motif_miner import MotifLibrary, mine_corpus
from .orchestrator import ForgeBuildResult, ForgeOrchestrator, VehicleBlueprint, make_provider
from .part_dict import PartDictionary, build_part_dictionary
from .part_usage_atlas import mine_part_usage_atlas
from .subassembly import PartUsageAtlas, SubAssembly
from .surface_solver import (
    MeshSurface,
    ParametricLoftSurface,
    SurfaceSolveOptions,
    SurfaceSolver,
    WheelWellSpec,
    generate_supercar_obj,
)

__all__ = [
    "Assembly",
    "ForgeBuildResult",
    "ForgeClient",
    "ForgeError",
    "ForgeOrchestrator",
    "MeshSurface",
    "MotifLibrary",
    "ParametricLoftSurface",
    "PartDictionary",
    "SurfaceSolveOptions",
    "SurfaceSolver",
    "VehicleBlueprint",
    "VerifyReport",
    "WheelWellSpec",
    "build_part_dictionary",
    "generate_supercar_obj",
    "make_provider",
    "mat_mul",
    "mine_corpus",
    "rot_x",
    "rot_y",
    "rot_z",
]
