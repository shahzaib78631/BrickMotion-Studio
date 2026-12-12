# Counterfactual Affordance Intelligence — prototype results

> Historical experiment. The scores below came from a candidate-only identity split
> that could expose test parts as hosts and was used for checkpoint selection. The
> original compiler could select a pose that missed the label. The current pipeline
> checks posed geometry against a measured target and reserves both roles of held-out
> identities for test. See the [revised architecture and pilot](affordance-architecture.md).

Implementation of the "LEGO understanding, not LEGO generation" proposal. Three phases
built, one falsifiable result obtained, one label-design flaw found.

## What was built

| Stage | Module | What it does |
| --- | --- | --- |
| Phase 1 — measurement | `brickgen/affordance.py` | `Phi`: a signed triangle volume estimate, directional area heuristics, surface heights, bounds and native check fields |
| Phase 2 — experiments | `brickgen/affordance_experiments.py` | native-legal placement of every candidate on every host, measures `dPhi`, emits capability labels |
| Phase 3 — learning | `brickgen/affordance_net.py` | predicts `(shape(candidate), shape(host), Phi(context)) -> capabilities`, evaluated on **held-out part identities** |
| Phase 4 — compile | `brickgen/affordance_compile.py` | intent -> enumerate candidates -> learned affordance -> native-verified part choice |

## The measurement had to be fixed twice

Both earlier versions were measuring noise and I said so before building on them:

| Version | Flaw | Symptom |
| --- | --- | --- |
| v1 | bbox volume + rounded normal buckets | `n_planes` = 14 for a brick, a tile *and* a cheese slope; `open_dirs` duplicated `n_planes`; volume was bbox not mesh |
| v2 | 2.5 LDU voxel shell + flood fill | plates are only 4 LDU thick, so the shell leaked: a 1x4 plate measured **0** volume |

v3 computes the signed volume descriptor from triangles. The earlier diagnostic reported these values for known parts.

| Part | Volume (LDU^3) | Up-facing area |
| --- | --- | --- |
| 1x2 plate `3023` | 5,639 | 308 |
| cheese slope `54200` | 2,909 | 282 |
| grille tile `2412b` | 705 | 187 |
| 1x4 brick `3010` | 56,660 | 1,244 |

## The falsifiable result

19,733 experiments over 47 parts. Two protocols:

| Protocol | macro-F1 | majority baseline |
| --- | --- | --- |
| random split (seen parts) | 0.874 | — |
| **held-out part identities (9 unseen parts)** | **0.895** | **0.287** |

Per-capability F1 on unseen parts: `offset_plane` 0.925, `extend_flank` 0.942,
`add_end_face` 0.913, `extend_length` 0.887, `add_up_surface` 0.853,
`invert_surface` 0.851, `raise_top` 0.0 (no held-out part ever produced it — data gap).

The historical model scored above majority on this split. That comparison measured
heuristic labels for poses from a candidate-only identity split.

## The flaw this exposed

The capability labels are **not independent** — they count the same geometric fact
several ways. Measured co-occurrence:

- `add_up_surface -> offset_plane`: **0.99**
- `extend_flank` fires on **100%** of large parts
- `offset_plane -> extend_flank`: 1.00

Consequence: the intent compiler is degenerate. Asking for `offset_plane`,
`invert_surface` or `add_up_surface` returns the same large plate (`3958`), because a
large plate genuinely achieves all three. Only `extend_flank` discriminated, and it
picked a different part (`2456`).

So the pipeline is sound but the target is not yet a capability space. Compiler output
for four intents, all native-verified (0 overlaps, 1 group):

| Intent | Chosen part | Predicted | Specificity z | Verified |
| --- | --- | --- | --- | --- |
| offset_plane | 3958 | 0.965 | 2.70 | yes |
| invert_surface | 3958 | 0.930 | 3.04 | yes |
| add_up_surface | 3958 | 0.922 | 2.92 | yes |
| extend_flank | 2456 | 0.992 | 1.89 | yes |

## What the next iteration must change

1. **Redesign labels to be mutually exclusive.** Instead of "did area in direction D
   increase", ask "what is the *distinguishing* consequence": a piece is
   `surface_inverter` only if its down-facing share exceeds its up-facing share; a
   `plane_raiser` only if it raises the top without adding deck area. Derive labels by
   dominance, not by thresholding each independently.
2. **Normalise by the piece's own footprint.** Most variance is explained by part size
   (a 4x8 plate does everything). Predicting *delta per added LDU^3* removes the
   "biggest part wins" collapse.
3. **Growth experiments, not single-part placements.** Real affordances appear in
   3-piece combinations (bracket + slope + tile); 2-piece pairs cannot express them.
4. **Design-intent tests that are actually discriminative.** "Offset a surface one plate
   while keeping the outer silhouette" — a constraint a big plate cannot satisfy — is a
   real test. "Add up-facing area" is not.

## Honest status

- Understanding-from-geometry: this historical split could expose test part geometry
  through the host role. The corrected protocol requires separate test and validation identities.
- Capability→design compilation: the historical compiler ranked parts, with independent
  native static checks. The updated compiler verifies the requested geometric target.
- Phase 5 (creative assembly search) and Phase 6 (BrickBench evaluation): not started.

The experiments exposed a gap between scoring broad geometric labels and satisfying
a specific geometric request. The revised architecture starts from measurable requests.
