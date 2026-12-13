## Moving along a piece’s own axes (2026-11-02)

Dragging a piece normally slides it onto the studs (or the floor). Hold **Alt** while dragging to
place it exactly where the pointer is, without snapping — that is how a prop with no connector for
the job (a sword into a scabbard’s slot) is threaded in by hand; **Fit** does the same thing from a
selection.

Press **L**, or the **World / Local** button in the viewport toolbar (and in the editing pad), to
switch the transform orientation — the same idea as Blender’s local orientation. With **Local** on:

- the **arrow keys** and the pad’s arrow buttons step along the *piece’s* axes, not the world grid.
  A part turned 45° moves out at 45°; a part turned a quarter turn moves along the world axis its
  own x points down, and the step stays a whole stud. A piece turned to any other angle is off the
  stud grid, so its step is exact (1 LDU resolution) along its own axis.
- the **gizmo’s** handles already follow the piece’s axes for both moving and turning. For a piece
  off the stud grid the drag snaps in that piece’s *own* frame — a whole stud along its own axes, a
  plate upwards — so it stays on its own grid instead of being pulled back onto the world’s.

The anchor is the first selected piece (Blender’s active object), which the cyan selection cage
already frames in the same way. `R` and the pad’s Rotate stay world-vertical quarter turns; use the
rotate handle for a turn about the piece’s own axis.

## Sliding into place in the animation (2026-11-02)

The flight planner already tried a connector's own axis before dropping a piece straight down, so
a pin slides into its hole and an axle into its clip. It now also knows about **documented
placements**: a piece seated in a reviewed slot (a katana in `19141`'s sword slot) is offered that
slot's line as a way in — the piece's own longest axis, both ways round — ahead of the drop, with
the mesh sweep still deciding. A sword therefore slides into the scabbard up its blade (a sideways
push) instead of falling through it, and a plain stud stack still drops straight on. A way in set
by hand (the **W** arrow) still wins over all of it.

The slot test uses the same interface rule as **Fit**, so a katana other than the one the LDraw
example names counts when its grip sits exactly where the documented one does.

## Fit selected pieces (2026-11-02)

Select two pieces and press **Fit** in the selection bar. The one that is already joined to the
rest of the model stays put; the loose one is slotted into it, in one undo step, and the sidebar
explains the refusal when nothing fits.

Two kinds of joint are tried, in order:

1. **A documented slot** — the placement examples a host's own LDraw source carries (the two
   `0 !HELP Positioning of Swords` poses in `19141.dat`), plus reviewed profiles. These are
   audited poses, so they win outright. A slot is also offered to a *different* insert when that
   insert's joint columns sit exactly where the documented insert's do: `21459`'s katana grip is
   at the same place, and the same way round, as `30173a`'s, so the documented sword pose seats
   it identically — and the collision verdict confirms the blade lies in the scabbard's slots
   rather than through them.
2. **A connector seat** — a free male column of one piece and a female socket of the other of the
   same family (stud, Technic pin, minifig bar), seated with the placement engine's own rule, so
   fitting and dragging always agree on where the joint is. The minifig-bar family includes the
   two snaps LDCad uses for hand-held things, which are not cylinders: `SNAP_CLP` (the clip a bar
   is pushed into — a hand, a bar holder) and `SNAP_FGR` (the friction grip a hand closes round —
   a blaster's handle). A hand therefore takes a sword, a lightsaber blade, a loudhailer, a
   crossbow or a 4L bar by the clip it actually holds them with, and that wins over the wrist stud
   the arm mounts on.

Slots and sockets are **occupied** by the pieces already in them (tested with the same pose check
the attachment layer uses), so fitting a second sword finds the scabbard's free slot instead of
burying the one that is filled. `19141`'s second slot is a reflected pose in the official data
(negative determinant), so it is only used with **Settings → mirror reference placements** on;
until then Fit says exactly that instead of double-booking the first slot.

The result is an exact LDU pose (off the stud grid when the slot says so), checked with the same
collision verdict a drag uses. See `src/plan/fitSelection.ts`, `src/state/fit.ts`, and the tests
`tests/plan/fitSelection.test.ts` / `tests/state/fit.test.ts`.

## Smart joint-aware editing (2026-11-02)

The Build editor now includes an oriented cyan selection cage, connector-pivot rotation handles with 15° snapping, exact signed-angle increments, World/Local transform axes, and 6D joint-aware hinge/ball/slider/rigid-module guidance. Dragging and keyboard transforms respect detected joints by default, with an explicit **Joints** toggle for manual overrides. Collision ON screens intermediate hinge angles with a cached static collision world and adaptive sampling. For capabilities, source citations, caveats, and tests see [Smart Joint Editing](docs/SMART_JOINTS_IMPLEMENTATION.md); the existing [Precision Attachments](docs/PRECISION_ATTACHMENTS.md) remain available.

```sh
npm run verify:smart-joints:offline
npm run test:smart-joints   # after npm ci
```

## Precision Attachments (LDraw/LDCad extension)

**New:** documented and reviewed non-cylindrical placements complement the existing LDCad shadow snap engine. The first supported pair is **scabbard 19141 + katana 30173/30173a**, with exact positions from official LDraw `!HELP` data, source provenance, occupancy checking, rotated-host matching, editor drag precision targets, model floating-check integration, and construction dependency recognition. Arbitrary `!HELP` examples are not automatically trusted; the second official sword placement has **negative determinant** and is offered only as an explicit, warned mirrored *display* pose. This does not simulate friction or grant mesh-collision exceptions.

See [`docs/PRECISION_ATTACHMENTS.md`](docs/PRECISION_ATTACHMENTS.md) for researched sources, design decisions, limitations, extension API and tests. Run `npm run verify:attachments:offline` for a network-free regression check; run `npm run test:attachments` with dependencies installed for Vitest integration checks.

# BrickMotion Studio — V8 twenty-iteration kinematics and mechanics upgrade

**Newest upgrade:** 10 robustness/fix iterations followed by 10 researched mechanics and integration iterations, with 20 targeted offline regressions and 6 additional property checks. See [`V8_20_ITERATION_REPORT.md`](V8_20_ITERATION_REPORT.md), [`V8_MECHANICS_GUIDE.md`](V8_MECHANICS_GUIDE.md), and [`V8_VERIFICATION_RESULTS.md`](V8_VERIFICATION_RESULTS.md).

**New V8:** offset slider-cranks, Scotch yokes, signed linear coupling, hydraulic-piston displacement, backlash gears, detents, sampled cam profiles, indexed dwell mechanisms, ideal two-wheel differential drive, and sampled spatial motion-clip JSON. Existing V4/V5/V6/V7 mechanics remain supported. Real-set collision/physics and direct saved-video integration are not yet certified. Full production build requires dependency download and remains unverified in the offline environment.

```bash
npm ci
npm run setup
npm run dev
npm run verify:v8:all
```

---

> **V7 mechanics + kinematics integration:** The **Mechanisms** panel now solves real spatial linkages and authored mechanical transmissions **together**, with spur, bevel, planetary and internal gears, worm drives, belts/chains, CV/Hooke drives, racks, lead screws, winches, differentials, Ackermann steering, ideal wheel rolling, cam followers, clutches, holding brakes, joint stops and ratchets. New cylindrical/planar/universal spatial joints, multi-turn continuation, independently locked spatial motors, safe geometry proposals, V7 rig import/export and sampled sweep controls are included. This is *ideal kinematics*, not certified contact/forces, and the full browser build is still unverified. See [V7_MECHANICS_KINEMATICS.md](V7_MECHANICS_KINEMATICS.md) and [V7_VERIFICATION_RESULTS.md](V7_VERIFICATION_RESULTS.md).

> **V6 spatial linkage and geometry upgrade:** The **Mechanisms** panel now offers a bounded, experimental 6-DOF spatial linkage solver (hinge/slider/ball/weld/link constraints with explicit ground and closed-loop correction), a 33-position forward/reverse linkage sweep with evidence export, geometry-screened mechanism hypotheses, and ideal straight-line wheel rolling. Original V4/V5 planners, keyframe editing, and transmission networks remain intact. These are sampled/ideal kinematics, not contact physics, collision certification, or independently benchmarked real LEGO-set results. See [V6_SPATIAL_KINEMATICS.md](V6_SPATIAL_KINEMATICS.md).

> **V5 transmission network update:** Mechanism Lab now includes an authorable multi-input ideal transmission solver (gears, belts, chains, worm drives, racks, screws, differentials and clutches), a multi-coupling network composer, independent secondary-motor animation tracks, review-only mechanism hints, and a sampled kinematic sweep report. See [V5_TRANSMISSION_ENGINE.md](V5_TRANSMISSION_ENGINE.md) for exact scope, equations, instructions and validation limits. The V4 collision pipeline remains separate; full automatic whole-set mechanism reconstruction is **not yet implemented**.

# 🧱 BrickMotion Studio

Design brick-built sets, or have Claude invent them, then export a vertical (9:16) build animation for TikTok, Reels or Shorts. Parts start laid out on a white studio floor, fly into place in build order, and the video ends on a hero orbit.

## Setup

Needs Node 22+ and Chrome (MP4 export uses the browser's H.264 encoder).

```bash
npm install
npm run setup   # once: downloads the LDraw parts library (~150 MB zip, ~620 MB unpacked) and the Rebrickable catalog
npm run dev     # open http://localhost:5173
```

`npm run setup` puts the parts in `public/ldraw/` and the catalog in `public/data/`. Both are git-ignored. `npm run build` copies them into `dist/` too (≈700 MB), so the app is meant to run locally.

### LDraw data

The parts library is downloaded on demand. To fetch it manually, official parts are at <https://library.ldraw.org/library/updates/complete.zip> and unofficial parts at <https://library.ldraw.org/library/unofficial/ldrawunf.zip>. Unzip them into `public/ldraw/`.

Keep it current the way BrickLink Studio does, without re-downloading everything by hand:

```bash
npm run update:parts                 # check library.ldraw.org, apply any new release, rebuild the catalog
npm run update:parts -- --check      # report local vs upstream only
npm run update:parts -- --studio     # also add parts the installed BrickLink Studio has
npm run update:parts -- --shadow     # also refresh the LDCad connector (shadow) pack
npm run update:parts -- --catalog-only
```

`update:parts` compares the library version in `LDConfig.ldr` with the published snapshot (`Last-Modified` is remembered in `.cache`, so an unchanged library costs one request). A snapshot apply also removes parts upstream has dropped; `--from <zip|dir>` merges a local `complete.zip`, a monthly update zip or an extracted library instead (nothing is deleted).

**Custom parts** (prints drawn here, and a few parts the published libraries lack) live in `data/custom-parts/`, which git tracks. `setup` and `update:parts` put any missing one back into `public/ldraw/`; an official part with the same number always wins. After drawing a new part into `public/ldraw/parts/` with `0 Author: BrickMotion Studio` in its header, keep it with:

```bash
npm run parts:custom -- --save            # save new or changed BrickMotion parts (then commit)
npm run parts:custom -- --save 78522p03   # also keep a named part by another author
npm run parts:custom                      # only put missing ones back
```

`data:studio-parts` fills gaps from a local Studio install on its own — it adds the parts Studio ships that your library is missing, reports what differs, and only replaces differing files with `--refresh` (the public snapshots are usually newer, so replacement is opt-in).

## Kinebrick-inspired Mechanism Lab + BrickLink Studio import

The left rail now includes **Mechanisms**, an interactive, non-destructive
inspector for LDraw/Technic connections, hinge and gear candidates, a live
scrubbable kinematic driver, manual rotate/slide experimentation, and JSON/
Graphviz diagnostic exports. The existing Standard Motion V4 solver drives
supported mechanisms; normal build playback and keyframe editing remain
independent. The project import menu also supports BrickLink Studio **`.io`**
files (including conventional encrypted Studio archives). Mechanical inference
is advisory and does not establish physical collision clearance or forces.
Read [MECHANISM_LAB_UPGRADE.md](MECHANISM_LAB_UPGRADE.md) for the full workflow,
limitations and tests.

## Scene cameras, lighting and region-based preview

BrickMotion now includes a **Scene** panel in the 3D viewport. Add and select
multiple cameras, and add Sun / Point / Spot / Ambient lights with real scene
shadows, adjustable brightness, color, targeting and exposure. Align a camera to
the editor view, lock it to view, or use **Numpad 0** to see its output-aspect
frame. Use **Ctrl+B** inside camera view to draw a camera region, and optionally
**Crop Preview & MP4 to region**; **Ctrl+Alt+B** clears it. Toggle thirds and
safe-area guides, duplicate or delete objects, and save all settings with the
project. A selected camera replaces the procedural video camera only if **Use
active camera in Preview & MP4** is enabled; older projects stay unchanged.

**Camera and light edits do not restart Standard Motion v4 planning.** See
[SCENE_CAMERA_LIGHTING_VIEWPORT.md](SCENE_CAMERA_LIGHTING_VIEWPORT.md) for a full
feature list, controls, compatibility notes and current testing limitations.

## Workflow

1. **Get a plan**
   - **✨ AI → Generate with Claude**: describe a set ("a tiny orange seaplane with twin floats"). Needs your Claude API key in **☰ → Settings**. The key stays in this browser.
   - **✨ AI → Copy AI prompt**: copies a prompt for any chat assistant (ChatGPT, Claude.ai…). Paste its answer under **✨ AI → Paste plan**.
   - **Import…**: open a `.json` plan, an LDraw `.ldr` / `.mpd` model, or a BrickLink Studio `.io` file (for example a model from the LDraw OMR).
   - Or build by hand: pick parts on the left; arrow keys move, PageUp/PageDown change height, R rotates, Delete removes.
2. **Fix it**: the **Checks** panel lists floating and overlapping pieces. Click a piece to move it, recolour it or swap the part. **✨ AI → Fix with Claude** sends the checks and your note back to Claude.
3. **Place assemblies**: Open **Assembly** in the left rail. Each nested submodel use has its own row. Drag a model row onto the Build viewport floor to set a spot, or select a row and enter X/Z in studs and an angle in degrees. The old model-name chip strip has been removed from the viewport. Select and drag a floor marker to reposition it; enable the transform gizmo to translate or rotate around Y (15° increments, Shift for free rotation). The **Auto** action restores automatic placement. Enable **Show models at build spots in viewport** to display each placed main model and submodel directly on its selected floor footprint in Build mode, including during marker dragging. This is an editor-only preview; source brick coordinates and the animation’s final installed geometry are never changed. **Loose pieces follow the model** is a separate animation option: turning it off keeps waiting parts at their original floor locations. Spot edits are undoable (Ctrl/Cmd+Z) and stored in your project. After a Construction V2/V3 plan succeeds, the panel also lists the generated **construction subassemblies** (upper body, lower body, head module, mechanical preassembly); select one and enter X/Z/angle or **Auto** to place its work bay. The **Checks** tab lists overlapping build areas without moving any manual spots.
4. **Organize selected pieces**: Shift-click to select multiple parts. Right-click a selected part (or empty viewport space while several parts are selected) and choose **Group selected pieces** for a selection group, or **Create submodel from selection…** for a new reusable, independently editable submodel. Clicking a grouped piece selects its group; Alt-click selects only that piece. **Ungroup selected** removes selection grouping without changing the build hierarchy.
5. **Animate with keyframes**: In the timeline footer choose **Timeline** (Blender-inspired Dope Sheet) instead of **Build** (automatic assembly). Select a brick or top-level submodel in the viewport, press **I** to insert Location/Rotation/Scale keys, advance to another frame, and edit its transform values. Drag and multi-select keyframe diamonds, choose Bezier/Linear/Constant interpolation, use copy/paste and undo/redo, or turn on **Auto Key** to record gizmo transforms. Timeline has its **own** frame clock and works even if Construction V2 cannot plan a build route. To **edit the generated construction animation**, click **Edit Build in Timeline** on the Build toolbar, then use the linked Build strip and add motion-offset keys over it. You can change the procedural Build's start frame and speed, or return to Build to change assembly steps; the manually authored keys remain. To edit **each generated brick flight**, use **Bake selected** (others remain linked) or **Bake all & detach** (self-contained keyframe animation). The Dope Sheet now includes per-brick transforms and a Visibility track, plus a Check motion advisory. Keyframes save with the project but do **not** change authored LDraw geometry. See [KEYFRAME_TIMELINE_NOTES.md](KEYFRAME_TIMELINE_NOTES.md) and [BAKED_FLIGHTS_NOTES.md](BAKED_FLIGHTS_NOTES.md) for controls, safety notes and limitations.
6. **Preview**: **▶ Preview** plays the automatic construction animation inside a 9:16 frame. Set the length (5–60 s), how pieces arrive (one by one, in batches, step by step), the export FPS, the hero orbit and an optional logo. Flights rise above already assembled pieces before crossing the scene, with swept-volume collision checks for simultaneous flights.
7. **Export MP4**: Open **Video** and export with **Build** active for an automatic-construction MP4, or with **Timeline** active for a keyframed MP4. Timeline export includes linked Build motion when enabled, samples the animation at the selected output FPS (regardless of authoring FPS), and renders the same object poses and visibility as the Dope Sheet. H.264 supports selectable 24, 25, 30, 48, 50, 60, 90 or 120 fps at your chosen size. Browser support for high FPS varies. Timeline MP4 export runs a sampled collision-warning preflight for edited motion. It is not mesh collision certification. Timeline export follows the Build camera (including framing and the hero orbit) when motion comes from a Build, including fully baked Standard Motion tracks. Fully hand-keyed clips use a fixed camera fitted to the animated scene; camera keyframing is future work.
8. **Export COLLADA (.dae)**: In **Capture**, *COLLADA (.dae)* saves the finished model — or the planned build animation as sampled keyframes — as a standard COLLADA scene: parts, colours, the current camera and the studio rig. Files open in Blender, three.js or BrickLink Studio. `npm run render:eyesight -- <project.brickmotion>` renders the same project through BrickLink Studio's own EyeSight path tracer (needs Studio installed; see [BRICKLINK_RENDERING_PIPELINE.md](BRICKLINK_RENDERING_PIPELINE.md)).

Projects save automatically (📁 Projects), and the last one reopens on load.

## Standard Motion — editable motion-aware assembly

In **Video → Planner**, select **Standard Motion v3 — mechanics + kinematics (editable preview)**. This is a new, independent mode based on Standard; it does **not** replace Standard, Construction V2/V3 or the strictly verified V4.

- **Build** keeps Standard's staging and submodel handling, but can **reorder two-sided connected groups before route planning**. For example, if Standard would install both minifigure legs and then move the hips through one of them, Standard Motion tests **leg A → hips → leg B**, the reverse order and hips-first. It also handles simple two-ended typed mechanical connector hubs. Explicit `assembly.after` and `assembly.attachTo` requirements take precedence; the saved plan and Standard mode remain unchanged. It generates alternatives for hinges, clips, ball joints, studs, pins, axles and cylindrical fits from matched LDCad world-space connector data. Bounded spatial indices now check already installed bricks, staging-floor occupants and simultaneously flying parts with sampled/swept AABBs, and prefer routes with fewer possible obstructions. A detected connection can be inserted sideways along the joint axis rather than dropped through its mate; host overlaps are relaxed only during nearby seating, not during early travel. For obstructed flights, the updated v3 engine tries a locally sized overhead route and ten face/diagonal detours, not just four fixed offsets, and reruns the collision review after choosing all routes. The newest revision also uses true fixed-pivot rotation during inferred hinge/clip/ball final approaches, pure connector-axis slide during stud/pin/axle insertion, and conservative filtering when another joint would lock that motion. Exact world joint-space interpolation avoids the straight-chord drift between keyed pivot poses. These are still **uncertified preview routes**, not multi-body inverse kinematics, gear/linkage dynamics or verified mesh clearance.
- If the assembly dependency graph is invalid (for example, a missing attachment parent), the engine uses an **unverified per-part fallback** instead of abandoning valid bricks. The project retains the original geometry and final positions; nothing silently changes to force parts to fit.
- Select **Timeline**, or click **Edit all part keyframes** in Build. For **every valid leaf**, the planner converts its move into its **own editable Location X/Y/Z, Rotation X/Y/Z, Scale X/Y/Z and Visibility tracks**, including nested submodel bricks. Expand any part in the Dope Sheet to see and edit its channels. The keyframes are saved in the project and can be exported from Timeline.
- Previously edited part tracks are preserved. Only missing per-brick tracks are generated automatically, to avoid overwriting manual corrections. The regular **Rebake all** command intentionally overwrites flight tracks. After updating the engine, regenerate **Build**, then rebake if you want existing baked keyframes to inherit new paths; make a backup of manual edits first. **Timeline → Review routes** lists the first 200 possible trajectory obstructions. Click a brick to filter to its own nine channels and jump to the reported time; **Check motion** separately checks the edited keyframed result. Neither check is collision certification.

If the selected model is very large or a generated transform cannot be represented exactly by the editor's standard keyframe channels, the editor reports the limitation and leaves the procedural Build available. All Standard Motion preview paths require visual inspection. See **[STANDARD_MOTION_ENGINE.md](STANDARD_MOTION_ENGINE.md)** and **[STANDARD_MOTION_V3_MECHANICS_KINEMATICS.md](STANDARD_MOTION_V3_MECHANICS_KINEMATICS.md)** for architecture, mechanical motion, how to use it, tests and limitations.

## Standard Motion v4 — mechanical graph, continuous mesh review and joint stops

Select **Video → Planner → Standard Motion v4** to use the independent three-phase upgrade while preserving Standard Motion v3. V4 builds a world-space connector graph with rigid clusters and checks against conflicting installed joints; evaluates motion throughout each sweep using conservative envelopes plus the Construction mesh oracle; and honors optional, explicitly entered signed hinge/slider stops. Results are **clear, blocked or unverified**. Blocked routes trigger alternative path proposals; unresolved previews remain editable and require acknowledgement before video export. It does not infer unknown stops or certify unsupported compound movements.

This release includes the user's LEGO 5590 MPD and its minimal geometry in `samples/` and `public/ldraw/`, plus the bundled LDCad Shadow metadata in `public/data/ldcad-shadow.json`. No further 5590 DAT geometry files are necessary. For implementation notes, validation limits, example joint-limit JSON and remaining LDraw metadata requests, see **[STANDARD_MOTION_V4_PHASES_1_3.md](STANDARD_MOTION_V4_PHASES_1_3.md)**.

## Plan format

```json
{
  "format": "brickmotion-plan",
  "version": 1,
  "name": "Mini Jet",
  "steps": [
    { "pieces": [{ "part": "3034", "color": "Dark Bluish Grey", "x": 2, "y": 0, "z": 0, "rot": 0 }] },
    { "pieces": [{ "submodel": "engine", "x": 4, "y": 1, "z": -3, "rot": 0 }] }
  ],
  "submodels": {
    "engine": { "steps": [{ "pieces": [{ "part": "3710", "color": "Dark Bluish Grey", "x": 0, "y": 0, "z": 0, "rot": 0 }] }] }
  }
}
```

- `part` is an LDraw part id (`3001` = Brick 2 × 4). `color` is an LDraw colour name or code.
- `x`, `z` are in studs and `y` is in plates (1 brick = 3 plates, up is positive). The position is the minimum corner of the rotated footprint and the bottom of the piece. `rot` is 0, 90, 180 or 270.
- Submodels are built aside and then attached in one move **unless their manually chosen build spot already matches the installed position and orientation**; in that case they are built in place and do not fly away and back. Submodels can be placed several times.
- Assembly spots are optional plan metadata. Top-level `"assemblySpot": {"x": 10, "z": -5, "angle": 90}` places the main model by its footprint centre. `"loosePiecesFollow": false` leaves its floor layout in the original frame (default is true). `"showModelAtSpot": true` previews independently placed submodels as well as the main model at their floor spots (default is false). A submodel-use item may have `"assembly": {"buildSpot": {"x": 8, "z": -3, "angle": 45}}`, positioned in the main model's original frame. Planner-generated bays are stored separately under `"workBaySpots": {"$upper:<group id>": {"x": 8, "z": -3, "angle": 45}}`; group IDs are exact planner scope IDs, so duplicate submodel uses keep independent bays. Spot coordinates use studs; angles use degrees. These fields are optional, so older projects keep their old layout.
- Construction V2 now supports **independently rotated submodel build spots** (including nested submodels and non-right angles). It stages each piece at a verified pose, rotates the finished group only inside a collision-free enclosing sphere, and replays the entire scene before compiling the video. Cross-orientation sweeps use conservative bounds; a genuinely un-certifiable path reports a planner error instead of teleporting or changing your spot. Main model rotations work with both planners.
- Selection groups use an optional `"assembly": {"group": "Group 1"}` field on each member. These groups affect editor selection only; they do not alter build order or animation.
- A Blender-style object animation uses optional `"animation": {"fps": 24, "startFrame": 1, "endFrame": 250, "tracks": [...]}` metadata. Each object track references a unique `(model, target)` pair and keys its Location, Euler Rotation and Scale channels on integer frames. For **linked construction editing**, `"buildLayers": {"": {"startFrame": 1, "speed": 1}}` adds generated Build motion as the base for the main model; manually keyed tracks apply as non-destructive offsets. Both Timeline and Build can be exported to MP4. Generated Build's individual flight paths can be baked into independent keyframes, without modifying their planner source. Motion review reports potential bounds overlaps, not mesh-level certification. Rigs/IK are future work.
- Imported LDraw pieces that sit off the grid use `"ldu": [x, y, z]` and `"matrix": [9 numbers]` instead of `x/y/z/rot`.

A sample is in [`samples/mini-jet.plan.json`](samples/mini-jet.plan.json).

## Development

```bash
npm test            # Vitest
npm run typecheck
npm run build
```

Code map: `src/ldraw` (parsing and geometry), `src/plan` (format and edits), `src/model` (assembly and checks), `src/anim` (pacing, floor layout, flights, camera), `src/export` (MP4), `src/ai` (prompts and the Claude call), `src/ui` (React).

## Credits

- Part geometry: the [LDraw parts library](https://library.ldraw.org/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (ldraw.org).
- Part names and categories: [Rebrickable.com](https://rebrickable.com/).
- three.js for 3D, Mediabunny for MP4 encoding.

LEGO® is a trademark of the LEGO Group, which does not sponsor or endorse this app.

### Construction V2 audit and complex-model failures

See [CONSTRUCTION_V2_10156_AUDIT.md](CONSTRUCTION_V2_10156_AUDIT.md) for the October 24 collision/timing audit, focused fixes, and a 113-piece proxy test of the 10156-1 truck layout. The real edited truck MPD/project was not available; its exact V2 routing failure is not claimed fixed. The Build timeline offers an explicit Standard-planner option on V2 failures, with a warning about uncertified routes.

### LEGO 5590 geometry reproduction

See [CONSTRUCTION_V2_5590_FINDINGS.md](CONSTRUCTION_V2_5590_FINDINGS.md) for a **real-mesh** reproducible audit of the 1,258-piece Whirl 'N Wheel Super Truck. Construction V2 now recognizes narrow, verified Technic snap contacts at the completed pose; it still **cannot certify this entire model** because of gear/rack engagements, flexible 755/756 hose chains and unexplained helicopter contacts. No unchecked collision waiver or automatic uncertified fallback is applied.

To reproduce with the supplied minimal LDraw library, unzip `5590-minimal-ldraw.zip`, then run:

```bash
npx tsx scripts/diagnose-construction-mpd.ts /path/to/5590.mpd /path/to/ldraw full ./5590-diagnostic.json
# Or replace full with truck, trailer, or helicopter to isolate an assembly.
```

## Construction V2 adaptive planner

For complex LDraw and Technic models, Video > Planner includes **Adaptive — V2, then uncertified preview**. It attempts rigid collision-checked Construction V2 and, for recognized limitations only, provides an explicitly **uncertified** Standard motion preview with the V2 failure preserved. It never hides missing geometry or invalid input, and requires acknowledgement before exporting an uncertified MP4. Preformed hose-segment composites, final-pose-only gear-mesh recognition, orientation-aware swept checks, and updated cache certification are documented in [CONSTRUCTION_V2_GENERALIZED.md](CONSTRUCTION_V2_GENERALIZED.md).

### Construction V2 search diagnostics

Video → Planner now exposes Standard (20 s), Extended (60 s), and Diagnostic (120 s) V2 search budgets. Each preset also adjusts state and route-candidate limits without weakening collision checks. For model-specific CLI diagnostics, `scripts/diagnose-construction-mpd.ts` accepts `--budget=standard|extended|diagnostic`. See `CONSTRUCTION_V2_BUDGET_EXPERIMENT.md` for measured LEGO 5590 results: extra time uncovered unresolved helicopter contacts and did not complete the truck's large route search.

## Construction V3: guided rigid planning

Video → Planner now also offers **Construction V3 — guided, certified only** and **Construction V3 — guided, preview fallback**. V3 uses connector-guided near/far route proposals, scoped BVH obstacle acceleration, authored-step/dependency-aware ordering, hierarchical submodel scopes, and the existing strict swept-mesh validation and forward replay. The preview fallback is explicitly uncertified. Both V2 and V3 share the configurable search-budget presets for comparison.

For architecture, executable diagnostics, measured LEGO 5590 benchmark results, supported behavior, and remaining limitations, see [CONSTRUCTION_V3_IMPLEMENTATION.md](CONSTRUCTION_V3_IMPLEMENTATION.md). The supplied 1,258-piece 5590 model is **not yet fully certified**: the original V3 contact audit found three unexplained helicopter geometry relationships; the subsequent mechanical-interface upgrade reduces that to two. The 554-piece truck still exceeds a 20-second strict planning budget. These failures are surfaced instead of being silently waived.

## Construction V4: global-scene articulated planning (experimental)

Video → Planner now also offers **Construction V4 — global scene, articulation-aware**. V4 plans one global scene of rigid clusters, builds a typed joint graph from LDCad connector evidence, carries localized pose-anchored connector policies, measures residual final-pose render surfaces, and adds continuous arc/annulus rotation certificates. Its forward step-module search and global backward search share a deterministic work budget. V4 is **certified only**: it never emits a partial or uncertified animation.

V4's helicopter final-contact audit passes with zero unresolved contacts, and it fully plans small fixtures, but the 305-piece helicopter and 1,258-piece 5590 do not yet complete within the 300-second acceptance budget. The remaining blocker is search over a truly interleaved part order, not a collision-check waiver. See [docs/diagnostics/construction-v4.md](docs/diagnostics/construction-v4.md) for the architecture, measured status and known limitations.

## Construction V3 mechanical-interface upgrade

The new [MECHANICAL_CONSTRAINT_ENGINE.md](MECHANICAL_CONSTRAINT_ENGINE.md) documents the LDCad profile-aware connector matcher, typed world-space joint topology, guided insertion axes, scoped static-contact certificates, and model-specific diagnostics. `scripts/diagnose-construction-mpd.ts` accepts `--inspect-interfaces` and `--focus-parts=...` to explain nearby connectors. The **Build** footer now exposes detailed contact rejection reasons and lets you copy them for debugging.

On the real LEGO 5590, the new connector match resolves the previously rejected 4073/4349 helicopter pair. **Two helicopter contacts remain unresolved and the complete model still does not produce a certified animation.** With the same 20-second truck budget, V3 advanced from 35 to 37 removed planning units and reduced candidate tests from 63,793 to 30,419; the truck still times out. Metadata and joint labels are *not* full kinematic simulation or mesh certification.

For exact-pose LEGO 5590 surface-contact reviews and the corrected V3 connector-matcher module path, see [CONSTRUCTION_V3_EXACT_SURFACE_CERTIFICATES.md](CONSTRUCTION_V3_EXACT_SURFACE_CERTIFICATES.md).

### Construction V3 incremental search improvements (2026-10-24)

Construction V3 now prunes obstructed withdrawal prefixes, caches **negative**
ray checks only while the same obstacle stays fixed, chooses blocker-guided
removal order, and attempts direct overhead transfers before detours. The Web
Worker's planning progress updates are throttled, and the editor reports a
plan's deepest verified removal sequence during V3 fallback. Existing continuous
collision checks and forward replay remain mandatory. See
[`CONSTRUCTION_V3_SCALABILITY.md`](CONSTRUCTION_V3_SCALABILITY.md) for reproducible
LEGO 5590 benchmarks and unsupported rigid-joint cases.

### Construction V3 constrained departures

V3 includes a bounded multi-turn configuration-space fallback. The latest
extension can start from the assembled pose for verified first-edge connector
release and uses strict swept-mesh checks on all subsequent edges. Search
budgets, explicit uncertified fallback, and V2 mode remain available. See
`CONSTRUCTION_V3_CONSTRAINED_MOTION.md` for the benchmark and unsupported
articulated-motion cases. No collision-certified LEGO 5590 timeline has been
produced yet.

## Standard Motion v4 — mechanical stages (phases 4–6)

Standard Motion v4 can now optionally append deterministic gear-coupled, articulated closed-loop and reduced-coordinate gravity demonstrations **after** the v4 assembly. Motion is authored by per-instance JSON, saved as world-rigid timeline samples, and can be rebaked to editable keyframes. Post-build demonstration now receives a conservative saved **CLEAR / BLOCKED / UNVERIFIED** continuous triangle-surface verdict; incomplete or closely contacting geometry remains **UNVERIFIED**. The gravity preview is **not** full rigid-body/contact simulation. See [STANDARD_MOTION_V4_PHASES_4_6.md](STANDARD_MOTION_V4_PHASES_4_6.md) and `samples/mechanisms/` for setup examples and limitations. Legacy v3 and all Construction planners are unchanged.


## Standard Motion v4 — continuous mechanism clearance and automatic mechanics

This experimental enhancement checks the **saved mechanism playback** between keyframes for moving/moving and moving/parked mesh collisions, reporting CLEAR, BLOCKED or UNVERIFIED with pair/time diagnostics. LDraw headers and matched LDCad Shadow connectors can also automatically identify hinges, shafts, gears and turntables; where the constraints permit, the editor offers an **opt-in** one-click mechanism suggestion. It never invents tooth counts, measured stops or masses. It does not certify physical gear contact clearance or replace a production-grade rigid-body solver. See [STANDARD_MOTION_V4_COLLISION_AUTODETECTION.md](STANDARD_MOTION_V4_COLLISION_AUTODETECTION.md). The 5590 static coverage audit is in `samples/5590-v4-mechanical-coverage.json`.

### Standard Motion v4 planning repair (helicopter)

See [STANDARD_MOTION_V4_PLANNING_REPAIR.md](STANDARD_MOTION_V4_PLANNING_REPAIR.md) for the large-model planning-stall fix, conservative collision-review policy, real-geometry helicopter regression, and installation/verification steps. Use `npm run verify:v4:helicopter:offline` to reproduce the 305-piece motion-postprocessor test. Large-model v4 uses a single-pass Standard baseline; **Standard Motion v3 behavior is unchanged**.

## Instruction PDFs → MPD

Turn official LEGO building-instruction booklets into an MPD with the right parts, colours and
official step order (Phase 1: each step's new parts are laid out beside the model, ready to place):

```bash
export REBRICKABLE_API_KEY=…   # free key from your Rebrickable account settings
npm run instructions -- --name 40859 --set 40859-1 --pdf 6668730 --pdf 6668732
```

`--pdf` takes a LEGO booklet id, a URL or a local file. Booklets of one figure continue their
step numbers; a booklet that starts again at step 1 becomes another figure (a submodel). The
result and a `report.md` listing everything to check go to `.cache/instructions/<name>/`.
Needs the Python tools once: `cd python && uv sync`.

Raster Studio-style booklets (one step per page, pale blue parts panels) are also
supported. Install Tesseract (`brew install tesseract` on macOS) for those PDFs.
Extract and inspect a booklet without an inventory/API call:

```bash
npm run instructions -- --name fishing --extract-only --strict --pdf /path/to/booklet.pdf
```

This writes `extraction.json` with page images, individual part crops, source and
artwork hashes, OCR diagnostics and unparsed pages. Panel-free steps are retained.
Obscured step labels are provisionally inferred only between agreeing adjacent
sequences, with the observed label preserved and an explicit review diagnostic.
The raster adapter does not interpret arbitrary multi-step page layouts; review
unparsed pages and quantities before using the evidence for placement.

For a MOC, use `--inventory /path/to/inventory.json` instead of `--set`.
The JSON is a nonempty array with the same `SetPart` schema as the cached
`rebrickable-parts.json`; colour numbers must be **LDraw**, not Rebrickable IDs.
Each row needs a unique `element` matching key (a real element ID or a local
alphanumeric key), `ldrawPart`, positive `quantity`, `color`, `spare`, `image`
(URL or null), `part`, and `colorName`. Without a booklet inventory page, reference
image URLs are needed for automatic visual part matching. Local inventory mode
makes no Rebrickable element lookups.

**Current output is an unplaced parts layout, not a completed set.** Extraction
and matching do not establish 3D poses, attachment legality or buildability. The
separate geometric reconstruction benchmark still requires known-model evidence
and cannot yet reconstruct these arbitrary booklets reliably. `--strict` exits
with status 2 for extraction review issues/unparsed pages, and for every unplaced
MPD export. It never certifies a loose-parts layout as a complete model. Failed
PDF/OCR operations preserve the previous extraction. Use distinct `--name` values
for independent runs.

The matching stage also writes `placement-job.json`: page-specific step IDs,
absolute image/callout paths, resolved parts and quantities, repeated-sub-build
metadata, unresolved entries, source hashes and unassigned inventory. Unassigned
stock may be a foundation shown without a callout; it is never automatically
inserted into a model. This handoff contains evidence and no placeholder poses.
See [the reconstruction status](docs/brickheadz/CERTIFIED_GEOMETRIC_SOLVER.md)
for the finite-candidate solver's limits and reproducible benchmark flags.

### Real-booklet reconstruction milestone

A separate, limited image solver now reconstructs small studs-up plate/tile
sequences from the actual booklet crops. It detects studs, estimates the camera,
uses arrow endpoints for exploded placements, and scores projected LDraw polygons.
The inference API receives part identities/counts and images, never reference poses.

| Real-image case | Exact recovered pieces |
| --- | ---: |
| Superman steps 1–4, including an exploded placement and omitted foundation | 6/6 |
| Superman step 34, two sub-build panels | 3/3 |
| Batman steps 1–2, different colours and plate orientation | 3/3 |

These compare part, colour, translation and rotation-equivalent vertex geometry
within 0.001 LDU **at each step**, so swapping identical pieces between steps fails.
The Batman fixture uses one rigid transform of the source model to align its
foundation with the solver's canonical frame. Resizing/padding the Superman inputs also passes. This does not
establish reconstruction of complete sets, SNOT placements, arbitrary page styles,
or attaching the detached sub-build to the full figure.

First generate the matching evidence using the `instructions` command above
(use `--name heroes-complete-regression` for the paths below). Then run:

```bash
cd python
uv run --extra vision python ../scripts/reconstruct_real_sequence.py \
  --job ../.cache/instructions/heroes-complete-regression/placement-job.json \
  --reference ../benchmarks/instructions/superman-opening-reference.ldr \
  --subbuild-reference ../benchmarks/instructions/superman-34-audited.ldr
```

For the Batman holdout, add `--model 1 --last-step 2 --subbuild-step 0`, replace
`--reference` with `../benchmarks/instructions/batman-opening-reference.ldr`, and
omit `--subbuild-reference`. Choose a separate `--out` folder for independent runs.
References are optional and loaded only after inference and MPD export. Results,
per-step camera/fit measurements, source hashes and CAD previews go under
`.cache/instructions/real-sequence/milestone/` unless `--out` is specified.

The step-34 evaluation fixture is separately audited: its two 2×4 tiles cover
one 4×4 plate without overlap. The older full-figure hand placement had the second
tile 10 LDU too close; it is preserved and is not used as this sub-build's truth.
Real-image integration tests require the local extracted booklet images; they
explicitly skip when those private inputs are unavailable:
`cd python && uv run --extra vision pytest -q tests/test_booklet_real_sequence.py`.

### Reusing the video part classifier for booklets

The existing video-trained checkpoints are in `python/.cache/part_classifier/`
(`model1.pt`/`vocab1.json`: 79 classes; `model2.pt`/`vocab2.json`: 398 raw classes).
`part_classifier.py` supplies the architecture and `part_render.py` the labelled
LDraw renderer. This classifier proposes part identity for an isolated crop;
it does not estimate studs, arrows, camera parameters, or 3D poses.

A booklet adaptation pilot reuses `model2.pt`'s encoder, removes primitive geometry
classes, copies the relevant classifier rows, and adds missing training classes.
It freezes the early encoder blocks and fine-tunes the last block/head. The
original checkpoints are never overwritten. Reproduce with:

```bash
cd python
uv run --extra vision --extra vision-train python ../scripts/train_booklet_classifier.py
```

Defaults use the `heroes-complete-regression/placement-job.json` above and write
new weights and evidence to `.cache/instructions/part-learning/pilot/` in the
repository root. Specify `--out` to keep experiments separate. The saved checkpoint
contains its vocabulary, preprocessing version, parent hash and training metadata.

The pilot used 63 Superman crops plus 372 labelled LDraw replay renders across
93 classes. A separate synthetic view per class selected the checkpoint. All 67
Batman crops were held out; 19 near-duplicate Superman artworks were excluded
before training. The same background preprocessing and 93-class head are used
for the before/after comparison. Top-1 template-label matches rose **31/67 →
50/67**, while the independently audited subset stayed **2/3 → 2/3** (only two
unique artworks). Most labels are **silver labels from the existing matcher**;
these results do not establish general recognition accuracy. Twelve held-out
labels fall outside this pilot's vocabulary. The black 4×4 plate is still confused
with larger plates. The model remains experimental and is not enabled in the
PDF pipeline automatically.

Inspect ranked proposals for an isolated callout crop:

```bash
cd python
uv run --extra vision --extra vision-train python -m brickheadz.booklet_classifier \
  --checkpoint ../.cache/instructions/part-learning/pilot/best.pt /path/to/crop.png
```

`dataset.json` records the split, label provenance and excluded duplicates;
`report.json` records metrics and every held-out prediction. Run the data-isolation,
checkpoint-reuse and preprocessing tests with
`uv run --extra vision --extra vision-train pytest -q tests/test_booklet_classifier.py`.

### Experimental stud/arrow detection and placement ranking

Two small models are now trained and available for opt-in evaluation. Neither is
automatically enabled in the PDF pipeline, and complete-set reconstruction remains
unresolved.

The 472,166-parameter keypoint model reuses the video classifier's first three
encoder blocks and predicts stud centres, arrow tips and subpixel offsets. The
pilot trained on 500 synthetic LDraw scenes plus six Superman panels; 96 synthetic
scenes with different part IDs selected the checkpoint and detection thresholds.
Five Batman panels were reserved for testing. The frozen annotations in
`benchmarks/instructions/keypoint-labels.json` are CV proposals reviewed visually
by the coding agent, not independent human annotations. Unknown channels are
excluded from both loss and metrics, and image hashes guard against changed inputs
and exact duplicates crossing the split.

| Reviewed Batman test | Existing detector | Learned detector |
| --- | ---: | ---: |
| Studs, two fully labelled panels | 32/32, no false positives | 32/32, no false positives; 0.29 px mean error |
| Arrow tips, five panels | 0/6, no false positives | 3/6, seven false positives |

Matching uses a four-pixel tolerance. The three remaining Batman panels have no
complete stud labels. Arrow performance is insufficient for unattended use; more
varied real arrow annotations and a new untouched test booklet are needed before
claiming improvement beyond this pilot.

The 88,337-parameter placement ranker adapts the existing verifier using five
Superman candidate groups and one Superman validation group. On two Batman groups,
the saved verifier selected the correct placement in 1/2 groups and the adapted
model in 2/2. This isolated ranking test supplies labelled prior geometry. Its
report records that limitation; it does not measure autonomous reconstruction.
The original video and verifier checkpoints are preserved.

Reproduce training and the separate reconstruction comparison from the repository
root (use a new `--out` directory to preserve an experiment):

```bash
cd python
uv run --extra vision --extra vision-train python ../scripts/train_booklet_keypoints.py
uv run --extra vision --extra vision-train python ../scripts/train_real_pose_ranker.py
uv run --extra vision --extra vision-train python ../scripts/evaluate_learned_booklet.py
```

The scripts use the extracted booklet images and local LDraw library. Defaults
write checkpoints, split manifests and reports beneath
`.cache/instructions/keypoint-learning/pilot/` and
`.cache/instructions/pose-learning/pilot/`. The pose report was re-evaluated after
aligning the Batman reference frame, with the trained weights unchanged; superseded
reports are retained explicitly. For an individual image:

```bash
cd python
uv run --extra vision --extra vision-train python -m brickheadz.keypoint_model \
  --checkpoint ../.cache/instructions/keypoint-learning/pilot/best.pt /path/to/panel.png
```

The reconstruction comparison writes
`.cache/instructions/keypoint-learning/assembly-evaluation/report.json` and MPDs.
Baseline, raw learned centres, contour-refined centres, fused detections, and the
learned detector plus ranker all preserve the three small cases above under strict
per-step checks. Superman images were used in training; only the three Batman
pieces are held out. Camera estimation still uses contour-derived stud dimensions,
and geometric agreement checks remain in force when the ranker selects candidates.
The inference path receives images and part identities/counts; references are
loaded only for evaluation after reconstruction.

Tests for masked labels, checkpoint reuse, split isolation, invalid ranker outputs
and per-step reconstruction:

```bash
cd python
uv run --extra vision --extra vision-train pytest -q \
  tests/test_keypoint_learning.py tests/test_booklet_real_sequence.py
```

The arrow follow-up adds long/bent shafts, white outlines, multiple directions,
occlusion-aware stud targets and a separate per-channel arrow loss weight.
`arrow-learning-labels.json` adds reviewed Superman arrow examples and negatives;
Batman is development data after the original pilot, while Aquaman supplies a
separate transfer test. Batman and Aquaman images are excluded from training.
Local crops around real arrow tips preserve head detail during augmentation.
Train and compare saved checkpoints without overwriting the original pilot:

```bash
cd python
uv run --extra vision --extra vision-train python ../scripts/train_booklet_keypoints.py \
  --resume ../.cache/instructions/keypoint-learning/pilot/best.pt \
  --labels ../benchmarks/instructions/arrow-learning-labels.json \
  --out ../.cache/instructions/keypoint-learning/arrows-v3 \
  --train-scenes 1000 --val-scenes 160 --steps 1000 --arrow-weight 2 \
  --real-fraction .7 --focus-arrows .6 --every 200
uv run --extra vision --extra vision-train python ../scripts/evaluate_arrow_detectors.py
```

The saved v3 checkpoint was selected at step 800 using synthetic validation;
neither Batman nor Aquaman images entered training. The comparison reports the
learned head separately from an optional red-arrow shaft/head geometry check:

| Arrow case | Pilot: correct / extras | v3 learned: correct / extras | v3 hybrid: correct / extras |
| --- | ---: | ---: | ---: |
| Batman, six tips | 3/6 / 7 | 4/6 / 1 | 6/6 / 1 |
| Aquaman, seventeen tips | 4/17 / 18 | 7/17 / 6 | 8/17 / 6 |

Batman is a development regression. Aquaman supplied a separate learned-model
transfer check; its failures were subsequently inspected during geometry work,
so the hybrid's Aquaman result is also a development diagnostic. Coarse Aquaman
annotations were corrected against magnified source pixels, with both saved
models re-evaluated and weights/thresholds unchanged. The report records the
correction and retains the superseded labels. No independent human annotations
or new blind hybrid test are claimed.

The geometry check requires a narrow shaft, wider head, tapering endpoint and an
abrupt transition from head to shaft, with complete component context;
red parts alone do not qualify. It supplies the two missed Batman red tips and
preserves learned black-arrow proposals. Geometry-only outputs have score zero
as a source marker, not a neural probability. Enable it explicitly with
`python -m brickheadz.keypoint_model --checkpoint /path/to/best.pt --arrow-geometry /path/to/panel.png`
or `LearnedObserver(..., arrow_geometry=True)`. The reconstruction comparison
includes `hybrid-and-ranker`; all three small cases still pass per-step checks.
Black sideways arrows and some blurred/diagonal tips remain unresolved.
The synthetic-only v2 attempt is preserved separately: it reduced false positives
but regressed to 1/6 Batman tips, so it was not promoted.

For large PDF diagrams, `detect_pdf_keypoints.py` uses overlapping tiles, rejects
uncertain seam predictions and merges duplicates in original-image coordinates.
It writes every page's overlay, a searchable `index.html`, contact sheets and
`report.json` with source/checkpoint hashes. Full-page proposals include parts
callouts and repeated assemblies; their count is not an inventory or accuracy
measurement. Example MOC run from the repository root:

```bash
python/.venv/bin/python scripts/detect_pdf_keypoints.py \
  /Users/mac/Downloads/MOC-244965_Lefty2444_fishing_boat_and_farmhouse.pdf \
  --checkpoint .cache/instructions/keypoint-learning/arrows-v3/best.pt \
  --out .cache/instructions/keypoint-learning/moc-studs-v3 --heads studs \
  --booklet .cache/instructions/fishing-regression/booklets/MOC-244965_Lefty2444_fishing_boat_and_farmhouse/booklet.json \
  --review-labels benchmarks/instructions/moc-stud-labels.json
```

Both the pilot and v3 stud detectors processed all 265 pages (262 instruction pages).
The v3 run produced 11,679 proposals on instruction pages. In the three selected
review regions it found 22 visible studs, missed none and produced one false
positive on door details (the pilot produced four). These are coding-agent-reviewed labels on a small, unrepresentative
sample. The MOC images and labels are excluded from training. The review requires
the exact PDF hash and rendering DPI; matching counts prioritize valid pairs
within the pixel tolerance before localization distance.

### Arrow direction pilot

Tip detection alone does not establish direction. `arrow-direction-labels.json`
records arrow identities, tip/head-base pairs, purpose annotations and nullable
shaft paths. Direction follows **head base → tip** in image coordinates (x right,
y down), rather than the displacement from the distant tail of a bent callout.
There are 16 real training arrows from Superman, 23 Batman/Aquaman development
arrows, and eight new Doctor Doom arrows from two panels on one page. The alternate
Batman-language booklet was excluded as duplicate artwork. Doctor Doom crops
record their PDF hash, page, render DPI and bounds. Annotations were reviewed by
the coding agent; they are not independent human ground truth. Head-base lengths
are approximate directional anchors, and an unannotated shaft is explicitly null.

The direction model adds 33,667 trainable parameters to the frozen v3 stud/tip
detector, including a small RGB detail branch that preserves background/black-arrow
contrast. The legacy preprocessing zeroes both paper and black interiors; it stays
on the frozen detector, while the new branch receives the original RGB. A test
guards this difference. The initial 18,595-parameter frozen-feature-only attempt
was rejected after reversing real arrows; its report remains under `pilot/`.
The new outputs are a local direction vector and an experimental head-base
distance. Synthetic arrows now include labelled head bases and bent shaft paths;
coordinate transforms rotate vectors through their endpoints and mask cropped
heads. Quarter-turn augmentation covers all image orientations. Original weights
are preserved, and the trainer verifies that every frozen detector parameter and
buffer remains unchanged. Reproduce with:

```bash
cd python
uv run --extra vision --extra vision-train python ../scripts/train_arrow_direction.py \
  --out ../.cache/instructions/arrow-direction/rgb-preserved --steps 1200
uv run --extra vision --extra vision-train python -m brickheadz.arrow_direction \
  --checkpoint ../.cache/instructions/arrow-direction/rgb-preserved/best.pt \
  --hybrid /path/to/panel.png
```

Checkpoints, split metadata, validation history, direction overlays and a report
are written to `.cache/instructions/arrow-direction/rgb-preserved/`. Checkpoint selection
uses synthetic validation angular error, penalizing missing directions at 180 degrees; real evaluation labels never select
weights or thresholds. The report separates direction at supplied reference tips
(`oracleTipDirection`) from detected tips with direction within 15 degrees
(`directedCorrect`, also requiring a four-pixel tip match). It includes reversed
directions, false arrows, missed tips and an always-down direction baseline.
Missing/near-zero vectors abstain, and direction confidence is not calibrated.
Doctor Doom was a new test for the first pilot; its failures informed the detail
branch design, so follow-up results are development diagnostics rather than a new
blind test.

`DirectionObserver` exposes image direction vectors to the reconstruction report.
They are metadata only: direction is not yet interpreted as a 3D movement
constraint. Purpose classification and shaft segmentation are not trained in this
pilot. Add `--direction-checkpoint /path/to/best.pt` to
`evaluate_learned_booklet.py` for the opt-in direction rollout. Run its tests with
`uv run --extra vision --extra vision-train pytest -q tests/test_arrow_direction.py`.

The follow-up direction experiment expands real training to 39 arrows using
`arrow-direction-expanded-labels.json`. Batman and Aquaman are then training
diagnostics, not held-out scores. Doctor Doom remains excluded from training, but
its earlier failures make it a development check. The original 16-arrow split and
its reports are retained. Warm-start and evaluate the expanded model with:

```bash
cd python
uv run --extra vision --extra vision-train python ../scripts/train_arrow_direction.py \
  --labels ../benchmarks/instructions/arrow-direction-expanded-labels.json \
  --resume-direction ../.cache/instructions/arrow-direction/rgb-preserved/best.pt \
  --out ../.cache/instructions/arrow-direction/expanded-real --steps 800 \
  --learning-rate .0003 --real-fraction .7
uv run --extra vision --extra vision-train python ../scripts/evaluate_arrow_direction.py
```

The evaluator writes `.cache/instructions/arrow-direction/evaluation/report.json`
with an explicit role for every booklet. Correct-tip-but-reversed predictions
fail the direction metric, and missing heads remain misses even if direction at
a supplied reference point is accurate. The existing tip detector stays frozen;
this pilot does not resolve its missed small arrows in new page styles.

## BrickHeadz generative construction engine

A two-phase (so far) engine for generating new, structurally valid BrickHeadz.

**Phase 1 — dataset intelligence.** Turns the official OMR BrickHeadz MPD corpus
into a structured dataset plus a derived construction grammar (head/body/leg
proportions, per-role part vocabulary, connection patterns, colour usage).

```bash
cd python && uv sync          # once
npm run brickheadz:build      # or: cd python && uv run python -m brickheadz all
```

Writes per-model records, the grammar and a report to `.cache/brickheadz/`. The
semantic layer (head / face / hair / torso / arms / legs / base / accessory) is
derived from LDCad connectors and geometry, and every piece keeps its original
part, colour and matrix. Over the current 78-model corpus it detects a head in
100% and a face in 99%. See [docs/brickheadz/PHASE1_DATASET_DNA.md](docs/brickheadz/PHASE1_DATASET_DNA.md).

**Phase 2 — procedural generator.** Builds a new BrickHeadz on the stud grid and
writes a studio plan (the studio emits the MPD from it).

```bash
cd python
uv run python -m brickheadz generate --seed 1 --name MyHero   # random character
uv run python -m brickheadz generate --spec hero.json         # or a specific one
uv run python -m brickheadz sample --count 30                 # batch + validate
```

The head is a real BrickHeadz SNOT shell (`22885` bricks with side studs) around a
studs-up core, with mounted round eyes, a brick-bonded body, legs and a stand.
Every model is checked for overlap, connection and ground support; 30/30 random
samples pass, and the output passes the studio's own plan schema and MPD importer.
See [docs/brickheadz/PHASE2_GENERATOR.md](docs/brickheadz/PHASE2_GENERATOR.md).

**Phase 3 — mesh certification.** Runs generated models through the studio's real
triangle-SAT collision oracle and its connection checker.

```bash
npm run brickheadz:sample     # generate a batch
npm run brickheadz:verify     # certify them (non-zero exit on failure)
```

`CLEAR` means no two pieces interpenetrate and nothing floats. Running this caught
and fixed two real placement defects in the generator (the `22885` head brick's
asymmetric AABB and grid-placing side-stud parts); 20/20 random models now certify
clean. See [docs/brickheadz/PHASE3_VALIDATOR.md](docs/brickheadz/PHASE3_VALIDATOR.md).

**Phase 4 — learned headwear/hair patterns.** Learns reusable headwear/hair
sub-assemblies from the corpus and recombines them onto generated figures, then
certifies and repairs each result.

```bash
npm run brickheadz:patterns   # learn the pattern library
npm run brickheadz:cast       # generate + certify + repair (20 models)
```

58 hair and 68 face patterns are learned at the dominant 4×4 head size. The
generate → certify → repair loop drops only the offending pattern pieces; a
20-model batch certifies **20/20 CLEAR**. See
[docs/brickheadz/PHASE4_PATTERNS.md](docs/brickheadz/PHASE4_PATTERNS.md).

**Phase 5 — inventory-constrained generation.** Build from the parts you have: the
generator uses only the shapes and colours in a parts list, substitutes within it,
and shrinks the figure when the list is tight.

```bash
cd python && uv run python -m brickheadz generate --inventory parts.json --cast --out ../.cache/brickheadz/inv
```

`--inventory` reads the Rebrickable parts export (or `{part: qty}` JSON, or
`part,color,quantity` CSV). Output is guaranteed to use only listed shapes and
colours and reports any shortfall. See
[docs/brickheadz/PHASE5_INVENTORY.md](docs/brickheadz/PHASE5_INVENTORY.md).

**Phase 6 — photo + parts → model.** One front photo and a parts inventory produce
a certified MPD: colours/proportions come from the image (or a vision model),
geometry from the template, and the proportions/headwear from an offline
render-and-match search, all certified by the mesh oracle.

```bash
cd python
uv run python -m brickheadz spec --image hero.png --inventory parts.json --vision   # needs ANTHROPIC_API_KEY
cd .. && npm run brickheadz:fit -- hero.png tests/fixtures/brickheadz/inventory.json
```

`--vision` infers hair/face/prop/colours with a vision model; `--hints` supplies
them by hand. `brickheadz:fit` searches proportions × headwear, certifies, and
emits the MPD from the certified plan. It also accepts a **video** (build/orbit
clip): frames are sampled, the best front frame is chosen, and the same chain runs.

```bash
npm run brickheadz:fit -- clip.mp4 tests/fixtures/brickheadz/inventory.json
```

See [docs/brickheadz/PHASE6_IMAGE_TO_MODEL.md](docs/brickheadz/PHASE6_IMAGE_TO_MODEL.md).

### Trained LEGO Art booklet reader

The numbered charts in the Iron Man (31199) and Marilyn Monroe (31197) booklets
can be reconstructed locally. From the repository root, run the solver with a
booklet PDF and the letter of the portrait printed in the booklet.

```sh
PYTHONPATH=python python/.venv/bin/python -m booklet_mpd.solve \
  .cache/instructions/omr-catalog/pdf/31199-6332227.pdf \
  --art-variant A --out iron-man.mpd
```

To export every variant and its page-level recognition counts, use
`python -m booklet_mpd.art_mosaic BOOKLET.pdf --out-dir OUTPUT` in the same
environment. The reader uses the digital PDF's vector circles to locate cells,
a trained softmax classifier to read the rasterized numerals, and booklet
swatches and text to check colors. The palette, panel order and common frame
assembly are reviewed profiles. It selects the booklet's round-piece option
for the signature area. Each framed portrait contains 2,488 pieces.

The supplied numeral weights can be reproduced with
`python/.venv/bin/python scripts/train_art_digits.py PATH_TO_31199_PDF`.
Training uses 4,862 cell and legend examples from the first two portraits. The
third Iron Man portrait yielded 2,296/2,296 correct chart numerals. On the
separate Marilyn Monroe PDF the classifier read 9,138/9,184 correctly before
correction. Both booklets were used during development. Physical pose
verification is a separate measurement. Run
`python/.venv/bin/python scripts/score_art_mosaic.py MODEL.mpd REFERENCE.mpd`
to compare part centers, colors and transformed mesh vertices. The report
states when the reference chart aligns under reflection.

The general 3D placement experiment can be reproduced with
`python/.venv/bin/python scripts/train_layout_ranker.py --out RANKER.json`
using the existing layout-comparator training crops. Set
`BOOKLET_LAYOUT_RANKER` to the resulting file to enable it in the general PDF
solver. Its six-set development benchmark supplies candidate placements,
the prior assembly and a reference-fitted camera. Top-choice accuracy was
84.1% across 157 decisions versus 83.9% for the geometric score.

### Tracked lighthouse reconstruction

For the nine-step 30023 booklet, the small-set solver can track the base across
successive crops and use four reviewed layer relationships for the platform,
lantern and cap. The input manifest supplies part identities, cropped step
images and those relationships. Search computes the placements from LDraw
geometry. To reproduce the measured run from the first step:

```sh
python/.venv/bin/python scripts/solve_small_booklet.py --beam 2 \
  --track-base --reviewed-layers --out-dir output/booklet-3d-evaluation/fresh
python/.venv/bin/python scripts/score_small_booklet.py \
  --model output/booklet-3d-evaluation/fresh/model.json
```

All 25 part origins matched after rigid registration and the documented
inventory color correction. Nineteen poses matched the reference exactly,
and 21 passed the external-surface and connector comparison. Raw exact
agreement was 18/25. Four round tower bricks differed in orientation under the
external comparison. Two transparent round bricks passed that comparison but
differed under the exact CAD comparison. The independent PDF-only run found
no part callouts in this booklet and produced an empty, incomplete model.
