# BrickMotion Studio — CarForge V4 Neural Vehicle Platform & `bmcar` Studio Report

## Overview

**CarForge V4** combines a **100% physically verified LEGO automotive CAD engine (`bm::gen::car8`)**, **248-car CarDNA extraction (`dna_extractor.py`)**, **locally trained Apple Silicon MPS PyTorch neural models (`CarForge-Net` + `CarCritic-Net`)**, a **`.car8` DSL LoRA SFT pipeline**, and a native **5-tab Metal 3D Workstation (`bmcar.app`)**:

1. **Master-Builder V4 SNOT Geometry**:
   - **All 10 Speed Champions street cabins** feature sculpted **3D curved SNOT doors (`11477`)** sweeping into recessed louvered `2412b` intakes PLUS **aerodynamic wing mirrors (`36840` black stalk + `98138` body/carbon/chrome mirror cap)**.
   - **Curved 3D front bumper cheeks (`11477` + `3024` intake steps)** on aerodynamic noses (`supercar`, `hypercar`, `lmp_lemans`) and **29 hollow-stud open chrome exhaust pipes (`85861`)** across all 13 rear modules.
   - **Hard C++ `craft` Gate** enforcing driver-facing steering wheels (`3829c01` at `r0` toward `+Z`), contrasting bucket seats (`4079`), and live `SNOT %` / `half-stud %` metrics on every generated build.
2. **Trained Local PyTorch MPS Neural Models (`native/data/car8/models/`)**:
   - **Visual-Grounded Dataset** (`neural_dataset.py`): **876 paired Vision + 3×Text CLIP ViT-B/32 vehicles** (**628** verified V4 builds + **all 248/248 rendered real `cars8` MOCs**).
   - **`CarForge-Net`** (`carforge_net.pt`, **7.52M params**, 30.1 MB, trained in `69.3 s` on M1 Pro MPS): Modality-invariant SwiGLU residual trunk + hierarchical chassis-conditioned multi-head decoder supporting BOTH **zero-shot Text-to-Car** (`90.5%` Top-1 / `98.1%` Top-3 front archetype, `87.6%` chassis, `87.6%` LEGO colour) AND **Photo / Sketch-to-LEGO-Car** (`88.6%` chassis, `75.2%` Top-3 front, `77.1%` colour from raw pixels + foreground paint prior!).
   - **`CarCritic-Net`** (`carcritic_net.pt`, **1.93M params**, 7.7 MB, trained in `10.4 s` on M1 Pro MPS): Contrastive Visual Craftsmanship & Prompt-Alignment Critic (`82.9%` pairwise ranking accuracy, `0.0206` craftsmanship MAE) powering closed-loop **Neural Dream & Refine** reranking (`--dream`).
3. **Supervised `.car8` DSL LoRA Dataset & Trainer (`native/data/car8/lora_dsl/`)**:
   - **380 ChatML instruction examples** (`342 train` / `38 valid`: all 118 `.car8` module recipes, 8 add-ons, 5 BrickForge SNOT sculptures, freeform `root` DSL, and 248 CarDNA-to-Spec examples) + ready-to-run `train_dsl_lora.py` supporting both Apple Silicon `mlx-lm` and Colab/CUDA `peft`/`trl` (Qwen2.5-Coder 3B/7B).
4. **CarForge V4 `bmcar.app` Native Metal Studio**:
   - `376px` 5-tab workstation (`AI & DNA | Chassis | Sculpt | Paint | Inspect`) with **✨ Neural AI Design**, **📷 Photo → Car… (`⌘⇧P`)**, **🧠 Neural Dream (CLIP + Critic)** toggle, 248-car CarDNA Browser & Crossbreeder, visual 16-colour LEGO swatch grid, 120 FPS Interior Cutaway (`X`), Exploded View, Live JSON/DSL Hot-Reload Editor, and 50-step Undo/Redo (`⌘Z`/`⌘⇧Z`).

---

## Trained Neural AI Showcase (Photo-to-LEGO-Car & Zero-Shot Neural Dream)

![CarForge V4 Trained Neural AI & Photo-to-Car Showcase](neural-v4-showcase.png)

## Flagship 21-Vehicle Master Fleet (V4 SNOT Doors, Wing Mirrors & Hollow Exhausts)

![BrickMotion Studio CarForge V4 Master Fleet](fleet-showcase.png)

## Non-Rigid Power Engine, CarDNA Crossbreeder & Exploded Inspector

![CarForge V4 Power Showcase](addons-showcase.png)

## Macro Craftsmanship Audit (Wheel Orientation, Seats, Flush Fenders & Wing Mirrors)

![Car8 Macro Craftsmanship Audit](macro-quality-check.png)

---

## Automated Verification Scoreboard (V4)

| Suite | Result |
| :--- | :--- |
| Catch2 `bmcore_tests "[car8]"` (46 test cases: all 21 V4 flagships + hard `craft` gate, mirror symmetry, legal colours, OMR `76897`, parametric/freeform, 17 add-on variants, 18 synthesized cars, 100 orthogonal V4 Speed Champions combos) | **PASS** — **46 / 46** test cases (**5,281 / 5,281 assertions**) |
| Randomized cross-module + palette + wing + wheel + livery + LHD/RHD fuzzer (`bm car8 fuzz --count 60`) | **PASS** — **60 / 60 (100.0%)** |
| Exhaustive `10 × 10 × 10` Speed Champions cross-module matrix (`connected`, `overlaps`, `pivots`, `keepout`, `craft`) | **PASS** — **1,000 / 1,000 (100.00%)** |
| Local PyTorch MPS Training (`CarForge-Net` 7.52M + `CarCritic-Net` 1.93M on 876 multimodal CLIP vehicles) | **PASS** — Text `90.5%` Top-1 (`98.1%` Top-3), Photo `88.6%` chassis, Critic `82.9%` rank acc |
| `bmcar.app` CarForge V4 Metal Studio (`-Wall -Wextra -Werror`) + GPU Showcase Renders | **PASS** — **0 warnings**, all 4 showcase sheets visually verified |

---

## Quick Usage

### 1. Launch `bmcar.app` CarForge V4 Neural Studio
```bash
BM_LDRAW_DIR=public/ldraw open native/build/render/bmcar.app
```
- Type any natural-language concept in **Tab 0 (`AI & DNA`)** and click **✨ Neural AI Design** (with **🧠 Neural Dream** toggled on for closed-loop CLIP Vision + `CarCritic-Net` reranking).
- Click **📷 Photo → Car…** (`⌘⇧P`) to pick ANY real car photo, render, or sketch and build a verified LEGO MOC from it.

### 2. CLI Neural Design, Photo-to-Car & Crossbreeding
```bash
# Zero-shot Neural Dream from free-form text (runs locally on Apple Silicon MPS):
BM_LDRAW_DIR=public/ldraw python/.venv/bin/python python/car8/ai_designer.py \
  "sleek crimson Italian coastal grand tourer for Amalfi highway" --mode neural --dream --out /tmp/gt.car8.json

# Photo-to-LEGO-Car from any image file:
BM_LDRAW_DIR=public/ldraw python/.venv/bin/python python/car8/ai_designer.py \
  --mode neural --image /path/to/car_photo.jpg --dream --out /tmp/from_photo.car8.json

# Retrain CarForge-Net + CarCritic-Net whenever you add more cars to cars8:
python/.venv/bin/python python/car8/dna_extractor.py /Users/mac/Projects/BrickMotion-Data/MOC/cars8
BM_LDRAW_DIR=public/ldraw python/.venv/bin/python python/car8/neural_dataset.py --n-synth 800 --max-real 300
python/.venv/bin/python python/car8/train_carforge.py --epochs 220 --critic-epochs 120
```

### 3. Fine-Tune a Dedicated `.car8` DSL LoRA Writer (Qwen2.5-Coder 3B / 7B)
```bash
# Re-export latest verified .car8 modules & CarDNA specs:
python/.venv/bin/python python/car8/export_dsl_lora.py

# Fine-tune locally on Apple Silicon via mlx-lm (or pass --backend peft on Colab A100):
python native/data/car8/lora_dsl/train_dsl_lora.py --backend mlx --model mlx-community/Qwen2.5-Coder-3B-Instruct-4bit
```
