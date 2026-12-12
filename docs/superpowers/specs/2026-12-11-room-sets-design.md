# Room sets: put a model in a real 3D room

Date: 2026-12-11. Status: draft, awaiting owner approval.

## Intent

The owner wants renders like the brick_fang reels: a finished LEGO model standing on a real
surface (a wooden table, a green cutting mat) inside a believable room (shelves, a TV, props),
the room softly out of focus, the camera moving around the model. Today the app only offers a
flat backdrop colour and a plain floor (34 presets in `kScenes`,
`native/app/bmapp/src/commands.cpp`).

Because the reels move the camera, the room must be real 3D: true parallax, the room's light and
reflections on the bricks, the model's shadow and reflection on the table. A photo backdrop is
out — it reads as a flat poster as soon as the camera turns.

## Goals

- A **set** = a 3D room + the surface the model stands on + the room's light + a default camera
  and focus. Picked in the desktop app next to Look › Scene; the model sets itself down on the
  set's surface automatically.
- **Import your own** room (glTF/GLB) and mark the stand surface.
- A **built-in library** of 5–8 sets, made with the same import path (library sets are just
  prepared imports).
- Rooms render in the **brick renderer**, in the same ray-traced scene as the bricks: contact
  shadow on the table, the model reflected in it, glass bricks showing the room, one clean
  depth-of-field blur across bricks and room.
- Works with build animation (pieces flying in), camera keyframes and movie export.

## Non-goals

- A set kit / room builder from parts (floor + wall + props) — rejected in favour of import.
- Photo backplates or 2D backdrops.
- Editing the room (moving furniture, materials) inside BrickMotion. Rooms are authored elsewhere.
- Rooms in the web app.
- Physics or animated room contents.

## Anti-goals (failure even if it "works")

- The brick look changes when **no set** is picked. With no set, every shading mode must stay
  pixel-identical to today, gated by the existing render tests.
- Bricks look pasted onto the room: no contact shadow, no reflection, a seam in the blur, or
  brick lighting that does not match the room's light.
- Cluttered UI (see owner's "calm professional UI" rule): one place to pick a set, depth on demand.
- Recreating a specific creator's rooms. Only CC0 or own-made assets in the library.

## Constraints

- **Units.** glTF rooms are metres, y up. Bricks are LDU with +Y down (1 LDU = 0.4 mm; a brick
  model is tens of cm). A set stores the scale/transform that maps room into LDU space.
- **Animation.** The brick tracer (`src/metal/rtpt.mm`) already updates per-piece transforms and
  TLAS masks every frame (mover 0x01 / settled 0x02 / seating 0x04). The room is static and must
  not slow that per-frame update down.
- **The brick floor is specialised.** The brick RTPT has a world-space floor plate, an exact
  per-pixel screen-space floor and floor light bins (`floor.metal`, `floor_light.metal`). With a set
  on, the stand surface replaces the analytic floor; how the plate idea carries over (e.g. the plate
  sits on the table top and samples its texture) is the builder's call, but contact shadows and
  reflections on the stand surface must be at least as good as today's floor.
- **Lighting.** The brick renderer lights with a 4-direction studio rig (`LightRig`,
  `include/bmr/camera.h`) and has no HDR environment. In a set, light comes from the set: an HDR
  environment (outside the windows / around the room), its sun if any, and the room's own bounce.
  The world renderer already has the HDR pipeline (filtered env mips, HDR sun extraction,
  `loadEnvironmentHdr`) and textured PBR shading (`rtpt_world.metal`, `world_loader.mm`), and the
  exact DFG tables already live in `shaders/common.metal` — reuse, don't rewrite.
- **Storage.** `RenderLook.scene` holds a web scene id or `#rrggbb`; native keeps its own values in
  `settings.native.look` so the web never sees unknown ids. A set follows the same rule, and any
  consumer resolves scenes through `sceneBackdrop()` (or a sibling resolver for sets).
- **Assets.** Library content is CC0 (e.g. Poly Haven models + HDRIs). Downloading assets and
  their size in the app bundle need the owner's OK; test assets live on the external drive
  (`/Volumes/Shahzaib SS/BrickMotion-test-models/`), not in the repo.
- **Performance target.** Live Path Traced must stay interactive on the M1 Pro with a typical room
  (≤ ~1–2 M triangles, 2k textures). Exact budget to be measured in the spike.
- Owner edits `rtpt_world.metal` / `world_rtpt.mm` outside these sessions: read the current file
  before changing it; never overwrite their edits.

## Approaches considered

1. **Rooms join the brick renderer** — *chosen by the owner.* Room meshes enter the brick tracer's
   acceleration structure as static instances. A ray hitting a brick gets brick shading; a ray
   hitting the room gets the world renderer's textured PBR shading. Keeps animation and the tuned
   brick look; gets true contact shadows, reflections, glass and DOF. Largest renderer job.
2. **Bricks join the world renderer.** One lighting model, but the world renderer has static
   instances only — it would need animation built and the whole brick look (ABS, studs, edges,
   glass) re-ported. Fights the reels. Rejected.
3. **Render separately and composite.** Fastest; loses the model's reflection in the table, fakes
   shadows, shows a seam in the blur. Kept only as a named fallback if 1 proves impossible.

## Decided

- Real 3D rooms, for reel-style moving-camera videos.
- Library built on top of import.
- Approach 1.
- Order of work (three projects, in this order):
  1. **Renderer**, proven first by a throwaway `bmshot` spike: one CC0 room, one model, one orbit
     render in Live Path Traced. Its findings come back to the owner before the real build.
  2. **Set format + import UI**, mocked up first and approved before building.
  3. **Library content.**

## Builder's calls (proposed by Claude, owner may override)

- Full room in **Live Path Traced** and in exports (still + movie). The other shading modes show a
  simple raster preview of the room for editing (textured, no GI); the builder may decide a mode
  shows nothing but a placeholder if raster is too costly — say so.
- A set is a folder: the glTF/GLB, an optional HDR, and a small `set.json` with: id, label, scale
  and transform to LDU, stand surface (point, normal, extent — the area the model may sit in),
  light (HDR file, rotation, intensity, sun on/off), default camera (eye, target, fov) and focus
  distance/aperture.
- Picking a set: the model's lowest point is placed on the stand surface at its centre; the user
  can slide it within the stand extent.
- Library location: an app-support folder, not inside the repo; first-run copies or the owner
  installs them. User imports go to the same folder.
- Set selection is saved **per document** under `settings.native.look.set` (id), with
  `RenderLook.scene` untouched so turning a set off restores the previous backdrop. A document that
  names a set missing on this machine falls back to its backdrop and shows a quiet warning.
- **Setting the model down is render-time only.** The set's transform (room → LDU, stand point) is
  applied when rendering; the document's pieces, flight paths, side-build lanes and saves are not
  moved. Pieces that fly in from below the floor may pass through the table; that is accepted in v1.
- The set's default camera **seeds** the camera only when the document has no camera keyframes;
  it never replaces existing keyframes.
- v1 stand surfaces are **flat and horizontal** (a rectangle on a table top, desk or floor), so the
  existing floor plate maps onto them. Curved or sloped stands are out of scope.
- The HDR rotation is set per set (and adjustable), not animated over a movie.

## Left to the builder

- How room geometry shares the TLAS with pieces (mask bit, separate BLAS per room mesh, merged
  static BLAS) and how room hits reach world PBR material data.
- How room light is gathered for brick shading (HDR env + sun + room bounce through the existing
  surface cache / world GI) and how the studio rig is retired in set mode.
- How the floor plate / screen-space floor adapt to an arbitrary stand surface.
- Raster-preview implementation for non-path-traced modes.
- Exact performance budget, measured in the spike.

## Done looks like

- Spike: an orbit movie of a real model on a CC0 room's table, with visible contact shadow, the
  model reflected in the table, blurred room behind, no seam — shown to the owner.
- Project 1: rooms in the brick renderer with tests; no-set renders pixel-identical.
- Project 2: approved mockup, then import + pick-a-set in the desktop app.
- Project 3: 5–8 library sets the owner signs off on.
