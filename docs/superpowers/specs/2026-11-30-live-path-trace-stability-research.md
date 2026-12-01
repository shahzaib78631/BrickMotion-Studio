# Live Path Traced: temporal stability research (2026-11-30)

Status: diagnosis measured; the design below is a hypothesis, nothing implemented.

## Measured (M1 Pro, 40425 Nutcracker, build playing at 24 fps)
Flicker = mean |change per frame of (live - converged reference)|, grey levels 0-255.

| Run (1100x1200, fixed camera) | error | flicker, all | flicker, steady pixels |
|---|---|---|---|
| nothing moves (floor of the method) | 1.00 | 0.07 | 0.07 |
| HEAD, playing | 1.11 | 0.41 | 0.33 |
| no moved-influence region | 1.72 | 0.43 | 0.22 |
| history never shortened | 1.86 | 0.70 | 0.22 |
| two draws per frame | 1.17 | 0.48 | 0.39 |
| native trace, no TAAU | 1.30 | 0.53 | 0.47 |
| jitter off | 1.67 | 0.37 | 0.30 |
| SHaRC decay / GI checkerboard held | 1.11 | 0.41 | 0.33 |
| HEAD at 1800x2000 | 1.04 | 0.28 | 0.20 |

- The 16:54 recording predates a19666df (renderer edited 19:59-20:10). c0db6b83 in the same harness
  shows the recording's dotted edges; raw change per frame 1.68 against 0.64 at HEAD (0.69 reference;
  the two builds plan the model slightly differently). Likely, not proven, to be the recorded build.
- 2.4% of 4x4 blocks truly change per frame; 62% of the blocks HEAD changes by >1.5 are spurious.
- Flicker by place: floor 64% (72% of pixels), edges 19% (6% of pixels), brick interiors 17%.
- The trade is the root cause: the influence region shortens history (noise); removing it ghosts.
  Temporal reuse must guess whether a change is noise or signal.
- Orbit: live 1.80, but a 3x3-blurred reference scores 1.09 on the same metric, so this mostly cannot
  yet tell flicker from softness. Needs its own metric.
- The live shader has no reservoirs: "ReSTIR" in its description is not in rtpt.metal.

## Hypothesis: Plate + Delta
L(frame) = P(settled scene) + D(flying pieces only). The app owns the timeline: which pieces move is
known exactly, so nothing has to be guessed.
1. P: lighting of the settled scene, accumulated without resets. Floor in a world-space texture
   (holds under a moving camera); bricks in object/world space later.
2. D for visibility: V_full - V_settled = -V_settled * (1 - V_movers), same ray for both. Zero, with
   zero variance, for every ray that misses the movers. Instance masks (movers 1, settled 2; today
   all are 0xFF in path_scene.mm) make the mover test cheap. Accumulated only where D can be nonzero.
3. GI and gloss: residual, traced only where a path can reach a mover.
4. Seating: when a piece lands, P absorbs the converged D at the seated pose in a short ease.
   Look-ahead: the next settled pose is known, so its plate can be prepared while the piece flies.
5. Edges: 4x MSAA G-buffer coverage, so silhouettes need no history.

Falsifiers: V_movers-only rays are not cheaper; D's variance stays near the full estimator's;
seating pops; the world-space floor blurs contact creases. A stage that fails its gate is dropped.

## Stages and gates
0. Harness in repo (fixed camera, orbit, seat), references, gates as tests.
1. World-space floor plate + floor D. Gate: floor flicker <= half of HEAD, error no worse than HEAD.
2. Direct light on bricks. Gate: steady-pixel flicker <= 0.15.
3. MSAA coverage. Gate: edge flicker <= half.
4. GI and gloss residual; moving camera. Gate set with the orbit metric from stage 0.
5. Export: two-sided (past and future frames) accumulation from the known timeline.
Budget: today's passes sum to about 13 ms on one frame of this model; no stage may exceed it by 2 ms.
