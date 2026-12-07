"""BrickGen-Auto: End-to-End Trained Neural Vehicle MOC AI System.

Combines:
  1. Canonical Vehicle Representation (`canonical.py`):
     - Exact bilateral X=0 symmetry-plane alignment, -Z front orientation, Y_up=0 ground
     - Atomic SymBrick bilateral mirror-pair collapse (1.5-1.8x compression, guaranteed symmetry)
     - 6-Stage automotive functional build ordering (strictly connector-parent causal)
     - Physics-legal automotive color-role tagging for 20x palette augmentation
  2. High-Res Aspect-Matched 3D Vehicle Blueprint (`blueprint3d.py`):
     - (7, 16, 12, 32) voxel tensor: [occ, R, G, B, is_glass, is_light, is_wheel]
     - 8-dim physical proportion & stance vector + 22-dim causal frontier tracker
  3. Stage-1 `VehicleBlueprintFlow3D` (`blueprint_flow.py`):
     - Multimodal (Text + Photo CLIP) 3D DiT Rectified Flow generating novel 3D vehicle blueprints
  4. Stage-2 `VehicleBrickGen` (`brick_model.py`, `train_brickgen.py`):
     - Symmetry-coupled, stage-aware, blueprint-conditioned 3D Pose-Grounded Brick Transformer
     - Warm-started from pretrained 96M BrickGen v3 with focused automotive vocabulary (~1,500+ parts)
  5. Native C++ `libbmcore` Symmetry-Coupled Decoder & Closed-Loop DPO (`generate.py`, `dpo.py`):
     - Exact triangle-triangle collision & Studio connector grounding (stud, SNOT, clip, hinge, technic)
     - Atomic chiral bilateral mirror validation + Metal `bmshot` CLIP Vision & Critic reranking
"""
from __future__ import annotations

from pathlib import Path

DATA_ROOT = Path("/Users/mac/Projects/BrickMotion-Data")
VEHICLE_AI_ROOT = DATA_ROOT / "vehicle_ai"
DEFAULT_CORPUS_DIR = VEHICLE_AI_ROOT / "corpus"
DEFAULT_MODELS_DIR = VEHICLE_AI_ROOT / "models"
DEFAULT_V3_CKPT = DATA_ROOT / "brickgen" / "brickgen_v3.pt"
DEFAULT_V3_CORPUS = DATA_ROOT / "brickgen" / "corpus_v3"
