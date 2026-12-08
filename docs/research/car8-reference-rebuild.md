# Car8 Reference-Rebuild Learning

Goal: let BrickMotion rebuild a specific human car MOC (reference: `MOC-283448_Linse_Lexus_LS400_8w_MOD_V3.io`, 369 parts) from that car itself, learned rather than hand-authored.

## What was built

| Piece | Path |
| --- | --- |
| Car8 corpus builder (whole cars, LS400 held out) | `python/brickgen/car8_corpus.py` |
| Pretrained-init fine-tuning (`--init`) | `python/brickgen/train.py` |
| Reference brick-sequence encoder (`--reference`) | `python/brickgen/model.py` (`ReferenceEncoder`), wired through `train.py`, `generate.py` |
| Inference from a reference car (`--reference-from`) | `python/brickgen/generate.py` |

Base model: `BrickMotion-Data/brickgen/brickgen_v3_best_ce.pt` (101M params, 5,536-part / 192-colour vocab, 3D-blueprint conditioning).

## Corpus

`.cache/brickgen/car8_corpus/` — 188 whole cars from `BrickMotion-Data/MOC/cars8`:

- train 167 cars / 40,490 placements
- val 21 cars, including all three held-out LS400 variants (V1, V2, V3)
- built on the existing corpus_v3 vocab; small OOV set mapped via base molds/aliases (340 generic fallbacks total)

## Measured results (held-out car8 val)

| Stage | part acc | colour acc | parent acc | rot24 acc | score |
| --- | --- | --- | --- | --- | --- |
| Pretrained v3 (zero-shot on car8) | 17.9% | 27.7% | 39.6% | 54.7% | 0.263 |
| + car8 fine-tune (buggy colour mapping) | 36.5% | 41.2% | 57.7% | 67.4% | 0.861 |
| + **1-based colour fix** | 37.0% | **72.1%** | 58.3% | 68.1% | 0.972 |
| + reference encoder | **41.9%** | 74.0% | **62.0%** | 71.7% | **1.075** |
| + size head / volume loss / broad corpus | 39.0% | 55.8% | 63.3% | 62.9% | 0.836\* |

\* Not comparable to the rows above: the broad corpus validates on a harder, more diverse set
(298 train / 24 val models, 92,455 placements) instead of 167 car-only models. Part, parent and
rot24 accuracy held up on harder data; colour accuracy reflects the broader colour distribution.

Fine-tune runs: `.cache/brickgen/car8_run_colorfix/`, `.cache/brickgen/car8_ref_run/`,
`.cache/brickgen/car8_v4_run/`.

## Priority 1-4 work (part-size prior, volume loss, reference length, bigger corpus)

| Change | Where | Result |
| --- | --- | --- |
| Part-size prior at sampling | `generate.py` `_build_part_size_prior`, `--size-prior` | 1x1 plates in the rebuilt car: **78 → 21 parts (23% → 6%)**, now below the reference's 10% |
| Structural size head | `model.py` `head_size` / `head_part_size`, `--size-head` | predicts a 4-class volume bucket, then decodes the part within it |
| Volume-weighted part loss | `model.py` `volume_weighted_loss`, `--volume-loss` | per-token CE scaled by part volume (clamped 0.35-3.0) |
| Reference-conditioned length | `generate.py` `--match-length` | stops at the reference brick count (362) or 92% blueprint coverage |
| Hard stand constraint | `generate.py` `require_stand` | grounds a uniformly elevated build by exact plate translation, then trims only truly unsupported bricks |
| Bigger corpus | `python/brickgen/broad_corpus.py` | 298 train models / 92,455 placements from all of `MOC/` + verified builds |

## Next levers (sculpted vocabulary, surface closure, stability)

| Change | Where | Result on the LS400 rebuild |
| --- | --- | --- |
| Learned zone → part vocabulary | `python/brickgen/zone_prior.py`, `--zone-prior` | mined from 342 human cars; headlights → `98138`/`6141`, flanks → `85984`/`15068`, wings → `15712`/`48336` |
| Surface-closure term | `generate.py` `--surface` (tracker `surface` mask) | sculpted parts rewarded on shell voxels, penalised inside |
| Stability-aware decoding | `generate.py` `--stability` + periodic unsupported rollback | margin −226 → **−180**; single-stud cantilevers penalised |
| Combined | — | distinct parts 33 → 28, blueprint IoU 0.603 → **0.636**, coverage 0.799 → 0.712 |

Still a chassis. These terms re-rank placements; they do not create a skin. The research notes
in [`real-looking-lego-generation.md`](./real-looking-lego-generation.md) explain why: a realistic
build is a **stable core plus a closed tiled shell**, and the literature's successful systems
(BrickGPT, Image2Lego, SM-GA) all include a separate merge/skin stage and a much larger stable
dataset. The next step is a **shell-first two-stage generator**, not more re-ranking terms.

Rebuild with everything enabled:

```sh
PYTHONPATH=python BM_LDRAW_DIR=public/ldraw python/.venv/bin/python -m brickgen generate \
  "<car description>" --ckpt .cache/brickgen/car8_v4_run/brickgen.pt \
  --blueprint-from <V3.io> --reference-from <V3.io> --match-length --size-prior 0.8 \
  --style moc --scale xl --min-parts 250 --max-parts 400 --samples 2 \
  --out out.ldr --render out.png
```

## End-to-end rebuild status

`brickgen generate --reference-from <V3.io>` now produces a certified 364-part model
(0 overlaps, 1 group) with blueprint IoU 0.61 / coverage 0.80, matching the reference's
part count (362) — but it still reads as a plate-lattice chassis rather than a finished car:

- Part mix is fixed: 1x1 filler is now 6% (reference: 10%), shifted onto structural plates.
- Still only **33 distinct part types vs the reference's 68**: the model lacks the sculpted
  vocabulary that makes a car read as a car (`15573`, `35480`, `85984` in quantity, `2420`).
- `stands=False` comes from *tipping/unsupported* geometry, not a floating model: the
  generated lattice reaches beyond its own footprint.
- No roof, hood lid, doors or fenders: the blueprint occupies volume, but the model has no
  concept of a surface or a closed shell.

## Bugs found and fixed

- `car8_corpus.py` mapped colours 0-based while BrickGen colour tokens are 1-based (0 = PAD),
  so every black part was read as padding. This alone moved colour accuracy 41% → 72%.
- `broad_corpus.py` silently dropped every MOC over 384 parts (25 of 60 in a sample); it now
  keeps them as connected base slices. Corpus: 188 → 298 models.
- Grounding used the Y-up bbox *top* index instead of the bottom, shifting models the wrong
  way; corrected to `min_yup` (index 1).
- The stand trim popped valid bricks down to 6 parts; now it only removes genuinely
  unsupported bricks and never goes below `min_parts`.
- Motif grafting in `moc_architect` could flag `center_grafted` and then fail to place,
  leaving no grille (see `dbs_front`/V3 notes).

## Next steps

The levers above are implemented; the remaining gap is architectural, not another scoring term.
See [`real-looking-lego-generation.md`](./real-looking-lego-generation.md) for the literature.

1. **Shell-first two-stage generation.** Generate a stable structural core, then run a dedicated
   skin pass over exposed faces that places tiles/slopes/cheese slopes with seam stagger and
   closure. This is the Image2Lego/SM-GA merge stage applied to the native connector solver, and
   it is the direct fix for "it is a chassis".
2. **Large stable synthetic dataset.** Use the core+skin generator to synthesise 10k+ verified
   8-wide cars, caption them, and fine-tune BrickGen — the StableText2Brick recipe at car scale
   (47k vs our 298).
3. **Bond/stagger scoring.** Penalise candidates that extend a straight seam; reward half-stud
   offsets and alternating orientation.
4. **Surface-aware evaluation.** Track surface-closure ratio (exposed studs covered),
   seam-stagger index, distinct part count and stability margin — not only blueprint IoU.

