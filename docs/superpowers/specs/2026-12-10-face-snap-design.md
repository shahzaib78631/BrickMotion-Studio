# Face-to-face snapping (placement help) — design

Date: 2026-12-10 · Status: approved by owner, built (uncommitted) · Size: small change

## Why

Booklet steps use parts that hold by friction against their neighbours, not by a stud: e.g. two
54200 cheese slopes laid on their sides, back to back or bottom to bottom. Today such a piece can
only be placed freely; it lands touching but off-grid (Y −4.03, −2.01 in the owner's model), and
lining it up by hand is slow.

## Decided by the owner

- Face contact is **placement help only**: it never becomes a connection. The piece stays loose
  (Check flags it, the joint graph does not hold it, its flight is the planner's usual choice).

## Dropped: the hollow-underside fit

Proposed earlier as a second feature. Measured: the 54200's open underside is a 12 × 12 LDU
square, exactly the anti-stud that already snaps onto studs. A plate or tile edge is 8 LDU
thick, so nothing else grips in there. There is no real fit to model, so the existing stud snap
stays the only way that underside connects (it does snap onto a side stud such as 87087's,
checked). Owner to confirm dropping it.

## Behaviour

When placing or dragging with snapping on:

1. Connector seats win as now. Face snapping is tried only when no clean connector seat is
   found within reach.
2. The face under the pointer (`frontSurface`) is the target, if it is **flat**: the triangles
   of that piece that lie in one plane with the hit triangle.
3. The moving part keeps its current orientation (R turns it as now). Its face that looks most
   directly back at the target (normal within 10° of opposite) is the contact face. Without
   such a face it is the side of its bounding box facing the target.
4. The part is moved along the normal until the two faces touch (flush, no gap, no overlap).
5. In the face plane it is lined up, in this order:
   - centre on centre when the two face centres are within half a stud;
   - otherwise edge on edge when an edge of the contact face is within 4 LDU of a target-face
     edge (each of the two in-plane directions on its own);
   - otherwise on the target piece's own grid: half-stud (10 LDU) steps across, plate (8 LDU)
     steps up its height.
6. The result is a free placement (`PlacedFreely`), never `PlacedOnConnector`. If it overlaps
   another piece it shows blocked, as now.
7. ⌥ (snapping off) bypasses it, as now.

## Non-goals

- No connection, no joint, no Check change, no flight change.
- No sloped-to-sloped mating beyond what step 3 finds (the face normals do the work; no special
  slope rules).
- No change to the Swift app.

## Where

`native/app/bmapp/src/placement_solver.cpp` (`solve()`'s free branch, next to the existing
back-off along the ray) and `placement_worker.mm` if the hit normal must be passed in. Desktop
gets it through bm-sys with no Rust change. Tests in `placement_solver_test.cpp`: two 54200s
back to back and bottom to bottom land flush and centred; a connector seat in reach still wins;
⌥ still places freely. `[placement]` metrics must not move.

## As built (changes from the above)

- Step 1: face snapping runs only when there is **no connector seat at all**. A blocked stud
  seat still shows red, so aiming at studs is never quietly turned into a loose placement.
- Step 2: the target face is the first face plane the pointer's ray crosses inside the face's
  outline, not only the triangle it hit: a hollow underside's rim counts even though the ray
  goes on into the hollow.
- Step 5, grid: the moving part's outline (its box), not its contact face, goes on the grid,
  so a bevelled bottom (54200's is inset 1 LDU) still lands on half-stud lines.
- Step 6: a face pose that would overlap falls back to today's behaviour instead of red.
- `[placement]` metrics: all seated counts identical; only "tile on brick" red 1→0 and 3→1
  (no connector seat there; the tile now lands flush instead of red).

## Left to the builder

The exact flat-face grouping tolerance, and the face-centre definition (area-weighted).
