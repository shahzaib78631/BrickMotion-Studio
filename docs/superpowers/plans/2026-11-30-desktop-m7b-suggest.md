# BrickMotion Desktop — Milestone 7b (Suggest and Techniques) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Rust app suggests what to place next (builders' habits, mirror, row, open connections, techniques), draws the best suggestion as a viewport ghost, and has the 43-technique library with its 7 calculators.

**Architecture:** The suggestion engine is new C++ in `bmapp`. It is built on the existing `PlacementSolver` (connectors, seats, collision) and on the BrickNet habits table. `AssemblyInspection` runs it on the existing worker. One new session command places several parts as one undo step, and one new viewport call draws a list of ghosts. `bmffi` and `bm` expose these. egui gets one floating panel and the ghost's keys.

**Tech Stack:** As M7a. `serde_json` (already used by `brickmotion`) is added to `crates/bm`. No other new dependency.

**Spec:** [Phase 10 extras](2026-11-22-native-phase10-extras.md) §2 and §3; [parity ledger](../specs/2026-11-19-native-app-parity.md) row 149; [desktop design](../specs/2026-11-25-rust-egui-app-design.md), milestone 7.

**Behaviour reference:** `src/suggest/{engine,fitsAt,geometry,techniques}.ts`, `src/state/suggest.ts`, `src/ui/SuggestPanel.tsx`, `tests/suggest/*.test.ts`. On 2026-11-30 all 21 of those tests ran and passed under Homebrew's Node v23.10.0, none skipped (`/opt/homebrew/bin/node node_modules/vitest/vitest.mjs run tests/suggest`). The shell's default Node 16 cannot start vitest.

## Owner decisions

Each has a default. Task 1 records the answers in `desktop/docs/m7b-rulings.md`. No code is written before that.

| # | Question | Default used below |
|---|---|---|
| 1 | Are the web's mirror and row suggestions wanted as they are? (The M7a plan's open question.) | Yes, same rules |
| 2 | Open connections: the selected pieces only, as the web does, or the whole focused model, as Phase 10 §2 says? | The selection, at most 12. With nothing selected, the focused model's, at most 12. Nearest the pointer's last spot on the model first |
| 3 | When do ghosts show? The web shows them always. | Only while the Suggest panel is open, with a "Show ghost" switch remembered in Preferences |
| 4 | Which habits? The web's next-piece list uses a separate 124-model table. | BrickNet only (67,185 models), already in the app. The 124-model table is not ported, nor its "often place it right after" line |
| 5 | Base branch. The checkout is `feat/renderer/v5` (`c0db6b83`). It holds another editor's uncommitted changes in `world_renderer.h`, `rtpt_world.metal` and `world_rtpt.mm`. M7a's later commits are in that history but not on `main`. | A new branch `feat/desktop-m7b` from `c0db6b83`, in its own worktree with its own native build |
| 6 | Traced looks do not draw ghosts. `Renderer::Impl::draw` returns before them when a traced frame is submitted. By reading the code, a live placement's ghost is also missing in Real-Time. What should happen? | While a ghost or a placement shows, Path Traced and Real-Time draw as raster, so the traced picture is off for as long as a ghost is up. Alternative: no ghosts in traced looks, list only. Drawing ghosts into the traced picture needs `native/render`, so it waits for the renderer work |

## Global Constraints

- **M1–M7a Global Constraints still hold:**
  - Calm UI: one stroke-icon family, one blue accent `#4f8cff`, orange only for the playhead, an 8-px grid, 12.5-pt text in two weights. The web's coloured kind chips become plain secondary text.
  - Bundle id `com.brickmotion.studio.rs`. Stage named files only. No commits on `main`. Never push. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Tests use `new_for_test` / `new_for_test_cc` and never touch the real support folder. The session stays single-threaded.
- **Screens are mocked up and approved before they are built (Task 1).** The approved design wins over this plan's text.
- **Other editors' files:** `native/render` is not edited. If any file a task lists has uncommitted changes that are not yours, stop and ask. Never hunk-stage around them without asking.
- **Existing engine behaviour does not change.** `PlacementSolver::{solve, fits, fitNew, seatAt}`, `AssemblyInspection::{habitFits, fittingParts}`, the collision world and `mate` keep their results. Additions only. An internal refactor is allowed where the existing tests pin the results.
- **"Matches the web" means the assertions in `tests/suggest`, not its matrices.** The native connectors differ from the web's. A recipe that cannot be solved natively is reported in the rulings with the reason, never dropped or special-cased.
- **No logic in Rust.** Ranking, wording and calculator results come from bmapp.
- **Determinism:** no time budgets in the engine. Limits are counts, every sort is `std::stable_sort`, and rounding that the web does with `Math.round` is `std::floor(x + 0.5)`.
- **Every document change is one named undo step and refuses a stale (generation, version).**
- **Every verification command** (native, `cargo test`, `bundle.sh`) runs with `BM_LDRAW_DIR` and `BM_HABITS` set. `public/ldraw` and `public/data` are git-ignored, so a new worktree has neither, and data tests skip without them. A skipped suggest test is a failure:
  ```bash
  export BM_LDRAW_DIR=/Users/mac/Projects/BrickMotion-Studio/public/ldraw BM_HABITS=/Users/mac/Projects/BrickMotion-Studio/public/data/suggest/habits.json
  ```
- **Both native trees stay green:** `native/build-app` (last 688/688) and `native/build-rust`. Task 1 re-measures the baseline on the base commit, since renderer commits have landed since those numbers.

## Review Focus

1. **A large model** (Sagrada, 12,060 pieces): selecting pieces quickly must not freeze the window or pile up threads (Tasks 4 and 8).
2. **Keys:** Tab, backtick and Esc while typing, placing a part, with a menu open, or with no ghost must keep today's meaning (Task 7).
3. **Document changes under a ghost:** edit, undo, focus a submodel, open another file, play. The ghost must go, and Tab must never place a stale suggestion (Tasks 5, 7 and 8).
4. **Traced viewports:** a ghost must be visible in Real-Time and Path Traced looks, not only Standard (Task 5).
5. **Odd calculator numbers:** zero, negative, huge and non-finite inputs show "—" or a sensible row, and never crash (Task 2).

## File Structure

| File | Responsibility |
|---|---|
| `native/app/bmapp/src/technique_math.{h,cpp}` | The 7 calculators (pure) |
| `native/app/bmapp/include/bmapp/techniques.h`, `src/techniques.cpp` | Technique rows, search, calculator rows as the UI shows them |
| `native/app/bmapp/src/techniques_data.cpp` | Generated from `techniques.ts` |
| `scripts/suggest-to-cpp.mts` | Writes that table and the calculator fixture |
| `native/app/bmapp/src/placement_solver.{h,cpp}` | Adds ghost-aware links, seats and open sites |
| `native/app/bmapp/src/suggest.{h,cpp}` | Sources, recipe search, ranking, spot fits |
| `native/app/bmapp/include/bmapp/suggest.h` | The structs the shells see |
| `desktop/bmffi/src/suggest.cpp`, `crates/bm/src/suggest.rs` | C ABI and wrapper |
| `desktop/crates/brickmotion/src/suggest.rs` | Job, freshness, ghost state |
| `desktop/crates/brickmotion/src/chrome/{suggest_panel,technique_card}.rs` | The panel, and the technique card with its calculator |

---

### Task 1: Mockup, decisions and baseline

**Files:**
- Create: `desktop/docs/m7b-suggest-mockup.html`, `desktop/docs/m7b-rulings.md`

- [ ] **Step 1: Ask the six owner questions** and record the answers.
- [ ] **Step 2: Mock up** in the M7a mockup's style, with real values:
  - the panel with suggestions (kind as secondary text, title, why, Place);
  - the open-connection chips, and the "What fits this Technic hole" state with Back;
  - the empty and working states;
  - technique search, an open technique card, and all seven calculators;
  - a ghost in the viewport with its key hint "Tab place · ` next · Esc hide";
  - the ribbon's Suggest tab: the existing What Fits, plus Suggest (toggle) and Techniques.
- [ ] **Step 3: Get approval.** Record changes in the rulings. Stop here until the owner approves.
- [ ] **Step 4: Make the worktree** on the base from question 5 with its own native builds. Record the results of both `ctest` trees, `bmapp_tests`, `bmffi_tests` and `cargo test --workspace` as the baseline.
- [ ] **Step 5: Commit:** `docs(desktop): M7b mockup and rulings`.

### Task 2: Techniques and calculators in bmapp

**Files:**
- Create: `scripts/suggest-to-cpp.mts`, `native/app/bmapp/src/technique_math.{h,cpp}`, `native/app/bmapp/include/bmapp/techniques.h`, `native/app/bmapp/src/techniques.cpp`, `native/app/bmapp/src/techniques_data.cpp` (generated), `native/app/bmapp/tests/data/technique-math.json` (generated)
- Test: `native/app/bmapp/tests/techniques_test.cpp`

**Interfaces (produces):**

```cpp
// bmapp/techniques.h
enum class TechniqueFace { Top, Side, Under };
enum class Calculator { None, AngledWall, RoundWall, WedgeFor, TechnicPolygon, LowellSphere, SnotSpacing, Taper };
struct RecipeStep { std::string part; int on = -1; TechniqueFace face = TechniqueFace::Top; };  // part has ".dat"
struct Technique {
  std::string id, section, name, url, goal, rule, pitfall;
  std::vector<std::string> parts, steps, tags;
  std::vector<RecipeStep> recipe;
  Calculator calculator = Calculator::None;
};
const std::vector<Technique>& techniques();
std::vector<uint32_t> searchTechniques(const std::string& query);  // indices, best first
struct CalculatorField { std::string label; double value = 0, step = 1; };
struct CalculatorRow { std::string label, value, note; };
std::vector<CalculatorField> calculatorFields(Calculator kind);    // with the web's starting values
std::vector<CalculatorRow> calculate(Calculator kind, double a, double b, double c);
```

- [ ] **Step 1: Write the generator.** `npx tsx scripts/suggest-to-cpp.mts` writes `techniques_data.cpp` and the fixture from the TypeScript sources; `--check` exits 1 when either file differs. The fixture holds the web functions' raw results for:
  - `pythagoreanTriples(25)`;
  - `angledWall` at 0, 22.5, 36.87, 45, 60 and 90;
  - `roundWall` at 1, 10, 17, 18 and 100;
  - `wedgeFor` at 14, 36.87 and 45;
  - `technicPolygon` at (4,5), (8,5), (16,7) and (7,5);
  - `lowellSphere` at 6.8, 13.6 and 27.2;
  - `snotSpacing` at 1, 2, 6 and 11;
  - `taper` at (28,7,42) and (28,20,42).
- [ ] **Step 2: Write the tests** (`[bmapp][techniques]`):
  - `the table is the web's`: 43 rows, 20 with a recipe, 17 with a calculator, 6 sections, 2 without a url, unique ids, and every recipe step's `on` is less than its own index.
  - `search ranks as the web's`: "round tower" starts `round-hinge-wall`, `jumper-taper`, `jumper-taper-2d` and has 12 results. "45 degree wall" starts `angle-near-triples`, `snot-side-stud-brick`, `angle-basics` (19). "sideways tiles" starts `snot-geometry`, `snot-side-stud-brick`, `snot-headlight` (13). Blank gives none.
  - `calculators match the web`: every fixture row, numbers within 1e-9 and text exactly.
  - `rows read as the panel shows them`: `calculate(RoundWall, 18)` starts {"Hinge plates","14"}, {"Sides","28"}, {"Turn per hinge","12.86°"}, {"Outside diameter","20 studs"}. `calculate(Taper, 28, 7, 42)` starts {"Step","2 studs every 4 floors"}.
  - `odd numbers never crash`: every kind with each field set to 0, −1, 1e12, NaN and infinity returns within 100 ms, and no label, value or note contains "nan", "inf" or "Infinity". `calculate(Taper, 28, 28, 42)` is one row {"Step","—","The two widths are the same."}. `calculate(TechnicPolygon, 2, 5)` and `(0, 5)` show "—" for every value.
  - `every technique part is in the library`: no missing recipe or parts entry.
- [ ] **Step 3: Run them to see them fail.** `cmake --build native/build-rust --target bmapp_tests && native/build-rust/app/bmapp/bmapp_tests "[techniques]"`. Expected: does not compile (no `techniques.h`).
- [ ] **Step 4: Implement.** Labels and formats are `SuggestPanel.tsx`'s `Calculator`. An input that is not finite, or is below the kind's minimum (angles 0–90, sides 3, everything else 1), gives the rows with "—". Inputs are capped at 10,000.
- [ ] **Step 5: Run the tests.** Expected: pass, 0 skipped. `npx tsx scripts/suggest-to-cpp.mts --check` exits 0.
- [ ] **Step 6: Commit:** `feat(bmapp): the 43 building techniques and their calculators`.

### Task 3: Solver: open sites, links and seats with ghosts

**Files:**
- Modify: `native/app/bmapp/src/placement_solver.{h,cpp}`
- Test: `native/app/bmapp/tests/suggest_solver_test.cpp`

**Interfaces (produces):**

```cpp
struct GhostPart { std::string part; bm::Xform pose; };
enum class SiteKind { Stud, AntiStud, TechnicHole, TechnicPin, AxleHole, Axle, Clip, Bar, BarHole, Hinge, Ball, BallSocket, Other };
/// What a connector is, whichever data source it came from.
SiteKind siteKind(const bm::connect::Connector&);
const char* siteLabel(SiteKind);  // "free stud", "open underside", "Technic hole", "Technic pin", "axle hole",
                                  // "axle", "clip", "bar", "bar hole", "hinge", "ball", "ball socket", ""
struct OpenSite { ConnectorSite site; SiteKind kind; bm::Vec3 at; };
struct Seat { bm::Xform pose; uint32_t links; bool natural; };

// PlacementSolver
/// Unoccupied, visible connectors of `piece`, one per place (several sources can describe one hole).
std::vector<OpenSite> openSites(uint32_t piece, std::span<const uint32_t> hidden);
/// Connectors of the model and of `ghosts` this part mates at exactly this pose. None when it mates
/// nothing, overlaps the model or a ghost, or duplicates either.
std::optional<uint32_t> linksAt(std::string_view part, const bm::Xform& pose, std::span<const GhostPart> ghosts);
/// Clean seats of `part` on a site, natural ones first, then most links, then nearest the host's
/// origin. A site whose piece is >= the model's size is on ghosts[piece - size].
std::vector<Seat> seats(std::string_view part, ConnectorSite site, std::span<const GhostPart> ghosts, size_t limit, size_t& checks);
```

Classification, first match wins:
- `Clip` → Clip. `Finger` → Hinge.
- `Generic`: `placement == "hinge"` → Hinge; `bounding` starting "sph" or `placement == "free"` → Ball (male) or BallSocket (female); else Other.
- `Cyl`:
  - a section of shape T → Other;
  - any section of shape A and no R section → Axle or AxleHole;
  - widest R or S radius within 0.6 of 6, and for a male length ≤ 8 → Stud or AntiStud;
  - an R section within 0.6 of 8 → TechnicPin or TechnicHole;
  - an R section within 0.6 of 4 → Bar or BarHole;
  - else Other.

Seats are natural when a Stud takes an AntiStud, or the reverse. Where the mate rule needs it, each call tries the same signs, sides and offsets as `seatsOn`. `checks` counts collision tests.

- [ ] **Step 1: Write the tests** (`[bmapp][suggest]`; each also asserts the model is unchanged):
  - `a Technic brick has one open site per hole`: 3701 alone has exactly 3 TechnicHole sites. With a 2780 in one, it has 2.
  - `a plain brick has only studs and undersides`: 3001 has 8 Stud sites and no TechnicPin, Bar or Clip site.
  - `hidden and mated sites are not open`: 3001 at y 0 under 3001 at y −24 has no open Stud; the same with a hidden piece passed in lists none of its sites.
  - `labels`: one assertion each for 2780 (pin), 3705 (axle), 4085c (clip), 30374 (bar), 3937 (hinge), and a ball and a socket from `bricknet-joints.json`.
  - `linksAt counts every neighbour and refuses overlap`: a 3020 bridging two 3001s mates both and counts more than `seatAt` on either. One 4 LDU lower gives none.
  - `a ghost blocks and holds like a piece`: 3003 on a ghost 3003 has links; at the ghost's own pose it has none.
  - `the old answers are unchanged`: `solve`, `fits`, `fitNew` and `seatAt` before and after on the 10 pairs of `placement_aim_test.cpp`, via the existing tests.
- [ ] **Step 2: Run them to see them fail.** Expected: does not compile (no `openSites`).
- [ ] **Step 3: Implement.** Where `seatsOn` is generalised to take a target connector and its occupants, the existing callers pass what they used before.
- [ ] **Step 4: Run** `bmapp_tests "[suggest]"`, then all of `bmapp_tests`. Expected: all pass, 0 skipped. Record in the rulings any classification that had to change.
- [ ] **Step 5: Commit:** `feat(bmapp): open connection sites, and seats that know about ghosts`.

### Task 4: The suggestion engine

**Files:**
- Create: `native/app/bmapp/include/bmapp/suggest.h`, `native/app/bmapp/src/suggest.{h,cpp}`
- Modify: `native/app/bmapp/include/bmapp/assembly_inspection.h`, `src/assembly_inspection.cpp` (three methods), `src/habits.{h,cpp}` (the `partners` table)
- Test: `native/app/bmapp/tests/suggest_test.cpp`

**Interfaces (produces):**

```cpp
// bmapp/suggest.h
enum class SuggestionKind { Mirror, Repeat, Habit, Fit, Technique };
struct PartToPlace { std::string part; int color = 16; PartPose pose; };
struct Suggestion {
  SuggestionKind kind;
  std::string title, why, technique;  // technique: its id, or ""
  std::string undoName;               // "Place Headlight brick" (technique), else "Place Part"
  std::vector<PartToPlace> pieces;
  uint32_t anchor = UINT32_MAX, links = 0;
};
struct OpenConnection { uint32_t piece = 0, connector = 0; std::string label; Vec3 at; };

// AssemblyInspection
std::vector<Suggestion> suggest(const PieceList& anchors, size_t limit);   // {}: the last visible piece
std::vector<OpenConnection> openConnections(const PieceList& pieces, Vec3 near, size_t limit);  // {}: all
std::vector<Suggestion> spotFits(const OpenConnection& spot, size_t limit);
```

Rules (the web's, with question 4's ranking):
- **Mirror:** the plane is `symmetryPlane`'s (at least 4 pieces, x or z, centre rounded to 10 LDU and ±10, share ≥ 0.6, position tolerance 0.75). Positions are looked up in a 1-LDU grid, so it is O(n). Candidates are the anchors, then the last 4 pieces, newest first. The wedge pairs swap part. The pose is S·R·S.
- **Repeat:** the last piece and the previous one of the same part. The step must be longer than 0.75 and shorter than 200 LDU.
- **Habit:** the existing `habitFits` (limit 8) per anchor. The why line is `habitWhy`.
- **Fit:** the best `spotFits` row of each of the first two open connections that are not studs. Title "<part> in the open <label>".
- **Technique:** each recipe solved with the web's backtracking search: the first 12 seats per step, and 1500 checks per recipe. A face is read in the host part's own frame: Top is a male opening towards −Y, Under a female towards +Y, Side within 30° of level. At most 3 recipes are kept, not counting those whose `parts` hold the anchor's part.
- **Order:** the best of each kind first, in the order Mirror, Repeat, Habit, Fit, Technique; then the rest in that same order. Inside a kind: links for Mirror and Repeat, models for Habit, the web's technique score for Technique. Duplicate part-and-pose sets are dropped.
- **spotFits:** first the habits whose pose mates the spot, by models. Then the web's candidates (14 habit partners, `STAPLES`, 8 of the kind's `partners`) seated on the spot. One row per part, and the web's scores and why lines.
- **Wording** is the web's, verbatim from `engine.ts` and `fitsAt.ts`, using part descriptions as names. Mirror: "Mirror <part>", "The model is symmetric about X; this is the other side of a piece you placed." Repeat: "Continue the row of <part>", "Same step as your last two <part> pieces." Technique: its name, then "<goal> <rule>".
- **Anchors:** Mirror and Habit use every anchor. Recipes and the fit kind use the first, as the web does.
- **openConnections** lists no Stud, AntiStud or Other site (studs are everywhere). `spotFits` still answers for a stud when it is given one.
- **Cost:** Technique is skipped for an anchor with no open site. `openConnections` on the whole model stops after 2000 pieces, nearest first.

- [ ] **Step 1: Write the tests** with the web's own cases:
  - `completes a symmetric model`: 3020 at 0 and 3024 at (−30,−8,−10), (30,−8,−10), (−10,−8,−10), anchor the last. The first suggestion is Mirror at (10,−8,−10).
  - `continues a row`: 3958 at 0 and 3024 at (−50,−8,−50), (−30,−8,−50). There is a Repeat at (−10,−8,−50).
  - `headlight brick`: on 3001, the `snot-headlight` suggestion's parts are 4070 and 3070b, and the tile's up axis is level within 1e-6.
  - `every recipe has a place`: each of the 20 recipes solves on 3001 or 3958 (a hidden `maxTechniques` in the internal `suggest.h` lifts the cap).
  - `nothing inside another piece`: the two stacked 3001s. No suggested origin has −48 < y < 0 with |x| < 40 and |z| < 20, and the list is not empty.
  - `habits sit on the plate`: 3958 alone has a Habit at y −8, and every suggestion has links > 0.
  - `a pin for a Technic hole`: 3701's first open connection is "Technic hole", and its `spotFits` include one of 2780, 3673, 6558, 4274, 43093.
  - `a free stud takes plates and bricks`: 3020's stud at (30,−8,10) has at least 4 fits, all with y < 0, at least one naming BrickNet.
  - `wedges mirror to their pair`: a symmetric base with 41770a on one side suggests 41769a on the other.
  - `the same question gives the same answer`: two runs are equal field by field.
  - `no habits table`: with `BM_HABITS` missing, Mirror, Repeat and Technique still come.
  - `wording`: title, why and undoName of one Mirror, one Repeat and one Technique row, exactly.
  - `bad input`: an out-of-range anchor, a hidden anchor, an empty model and a piece with no connectors give an empty list.
  - `[.slow] large model`: Sagrada 21065, when `BM_SAGRADA` names it. A fresh inspection's first `suggest` finishes within 10 s, and a second one on another piece within 500 ms.
- [ ] **Step 2: Run them to see them fail.** Expected: does not compile.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `bmapp_tests "[suggest]"`, the slow case once, and all of `bmapp_tests`. Expected: pass, 0 skipped. A recipe that has no place is listed in the rulings with the step that fails, and the owner is told before Task 8.
- [ ] **Step 5: Commit:** `feat(bmapp): next-piece suggestions`.

### Task 5: Place several parts, and draw several ghosts

**Files:**
- Modify: `native/app/bmapp/include/bmapp/session.h`, `src/session.cpp`, `src/commands.{h,cpp}`, `include/bmapp/viewport.h`, `src/viewport.mm`
- Test: `native/app/bmapp/tests/place_parts_test.cpp`, `native/app/bmapp/tests/ghosts_test.cpp`

**Interfaces (produces):**

```cpp
// Session: one undo step, named `name` (Suggestion::undoName); selects the new pieces; refuses a stale revision
Changed placeParts(const std::vector<PartToPlace>& parts, int step, const std::string& name, uint64_t generation, uint64_t version);
// Viewport
void showGhosts(const std::vector<PartToPlace>& parts, uint64_t generation, uint64_t version);
void clearGhosts();
```

- [ ] **Step 1: Write the tests:**
  - `several parts are one undo step`: 4070 and 3070b give +2 pieces, both selected, undo name "Place Headlight brick". One undo gives −2; redo gives +2.
  - `all or nothing`: one missing part or one invalid pose refuses, with no change and no undo entry. An empty list refuses.
  - `a stale revision refuses`, with the text "The model changed. Preview the placement again."
  - `places into the focused submodel and the given step`.
  - `ghosts change the picture, in every look`: for Standard, Path Traced and Real-Time, a frame with ghosts differs from one without inside the ghost's projected box. After `clearGhosts` it matches the first one again (exactly in Standard; mean difference below 2/255 in the traced looks).
  - `a live placement owns the preview`: `previewPart` hides ghosts. `showGhosts` during a placement draws nothing until the placement ends.
  - `ghosts go when the document moves on`: an edit, a focus change, playback, or a stale revision passed in. Clearing ghosts leaves a live placement alone, and `placementPreview().state` is never changed by ghosts.
- [ ] **Step 2: Run them to see them fail.** Expected: do not compile.
- [ ] **Step 3: Implement.** `placeParts` is `placePartCommand`'s body over the list, in one `Command`. Ghosts are separate state from `placement`, drawn with `Renderer::setPlacementPreview`. `Renderer::Impl::draw` returns before drawing previews when a traced frame is submitted, and `viewport.mm:1102` drops only `pathTraced` while placing. Under question 6's default, a shown ghost counts as not `still` (line 1100 looks only at `placement.state`), and while a ghost or a placement shows `paint.realtimePathTrace` is cleared too. Before changing it, confirm with a failing test that a placement's ghost is missing in Real-Time. Under the alternative, leave `paint` alone, draw no ghosts in traced looks, and replace the traced cases above with `ghosts leave a traced picture unchanged`.
- [ ] **Step 4: Run** `bmapp_tests` and the `native/build-app` ctest. Expected: pass at the Task 1 baseline plus the new cases.
- [ ] **Step 5: Commit:** `feat(bmapp): place several parts in one step; viewport ghosts`.

### Task 6: bmffi and bm

**Files:**
- Create: `desktop/bmffi/src/suggest.cpp`, `desktop/crates/bm/src/suggest.rs`
- Modify: `desktop/bmffi/include/bmffi.h`, `crates/bm-sys/src/lib.rs`, `crates/bm/src/{lib,session,viewport,motion}.rs`, `crates/bm/Cargo.toml`, `crates/bm/tests/render.rs`
- Test: `desktop/bmffi/tests/suggest_test.cpp`, `desktop/crates/bm/tests/suggest.rs`

**Interfaces (produces), 22 functions:**
- `bm_session_place_parts`, `bm_viewport_show_ghosts`, `bm_viewport_clear_ghosts`, each taking arrays of `BmPartToPlace {const char* part; int32_t color; BmMat3 rotation; BmVec3 position;}`.
- `bm_inspection_suggest`, `bm_inspection_spot_fits` → `BmSuggestions*`; `bm_suggestions_{len, at, title, why, technique, undo_name, piece, piece_part, free}`.
- `bm_inspection_open_connections` → `BmOpenConnections*`; `bm_open_connections_{len, at, label, free}`.
- `bm_techniques_json`, `bm_techniques_search_json(query)`, `bm_calculator_json(kind, a, b, c)` → `BmString`.

Rust: `bm::suggest::{Suggestion, SuggestionKind, PartToPlace, OpenConnection, Technique, CalculatorKind, CalculatorField, CalculatorRow, techniques, search_techniques, calculator_fields, calculate}`; `Inspection::{suggest, open_connections, spot_fits}`; `Session::place_parts(&[PartToPlace], Option<usize>, &str, u64, u64) -> Change`; `Viewport::{show_ghosts, clear_ghosts}`. `calculator_fields` come with the techniques JSON.

- [ ] **Step 1: Write the tests** on both sides: the symmetric model's Mirror pose and its placing and undo; the 3 open holes of 3701 and a pin fit; 43 techniques with the "round tower" order; the round-wall rows; null handles, out-of-range indices, an invalid UTF-8 query and an unknown calculator kind return empty.
- [ ] **Step 2: Run them to see them fail.** `cmake --build native/build-rust --target bmffi_tests`; `cargo test -p bm --test suggest`. Expected: unknown functions.
- [ ] **Step 3: Implement.** The header count in `header_and_rust_decls_agree` goes from 430 to 452 (re-read the starting number first).
- [ ] **Step 4: Run** `bmffi_tests`, `cargo test -p bm`, and `nm -gU native/build-rust/bmffi/libbmffi.dylib | awk '{print $3}' | grep -vc '^_bm_'`. Expected: pass; the count is 0.
- [ ] **Step 5: Commit:** `feat(bmffi): suggestions, ghosts, techniques and calculators over the C ABI`.

### Task 7: The job, the ghost and its keys

**Files:**
- Create: `desktop/crates/brickmotion/src/suggest.rs`
- Modify: `src/{lib,app,shortcuts,support}.rs`
- Test: `desktop/crates/brickmotion/tests/suggest.rs`

**Interfaces (produces):**

```rust
pub struct Suggest { pub open: bool, pub list: Vec<Suggestion>, pub index: usize, pub dismissed: bool,
                     pub spot: Option<OpenConnection>, pub spots: Vec<OpenConnection>, /* job, kept inspection */ }
pub fn sync(app: &mut BrickMotionApp, ctx: &egui::Context);    // debounce, start, poll, show or clear the ghost
pub fn shown(app: &BrickMotionApp) -> Option<&Suggestion>;
pub fn next(app: &mut BrickMotionApp);
pub fn dismiss(app: &mut BrickMotionApp);
pub fn accept(app: &mut BrickMotionApp, index: usize);
pub fn ask_spot(app: &mut BrickMotionApp, spot: OpenConnection);
pub fn clear_spot(app: &mut BrickMotionApp);
// Prefs: #[serde(default = "default_true")] pub suggest_ghosts: bool
```

Rules:
- A change of (generation, version), selection or focus waits 150 ms, then asks for 8 suggestions and 12 connections. One job at a time: a newer question waits for the running one and only the newest waits.
- The worker returns its `Inspection` with the answer (a stale one is dropped). It is reused for the next question on the same (generation, version), so the model is copied once per edit.
- A ghost shows when the panel is open, `suggest_ghosts` is on, the list is fresh, and nothing is being placed, dragged or played.
- A spot is kept until the document changes or the selection leaves its piece.
- Key order: typing or an open menu, then a live placement, then a shown ghost (Tab accepts, backtick goes next, Esc dismisses), then the command registry. `accept` places into the selected step.

- [ ] **Step 1: Write the tests:**
  - `tab_places_the_ghost_in_one_undo`, and the new piece is selected.
  - `tab_with_a_ghost_does_not_move_focus`: egui's focused id is the same before and after.
  - `tab_without_a_ghost_is_unchanged`: with the panel closed, focus moves as before.
  - `backtick_shows_the_next_and_wraps`.
  - `esc_hides_the_ghost_then_clears_the_selection`: two presses. The next edit shows ghosts again.
  - `keys_belong_to_a_text_field`: typing a backtick in the technique search adds the character and does not change the index.
  - `placing_a_part_keeps_its_keys`: during a placement Tab cycles its grip.
  - `a_stale_suggestion_is_never_placed`: edit, then Tab in the same frame. Only the edit happened.
  - `undo_focus_open_and_play_clear_the_ghost` (four cases).
  - `closing_the_panel_clears_the_ghost`.
  - `fast_selection_runs_one_job_at_a_time`: 50 selection changes in 50 frames start at most 2 jobs, and the result is the last selection's.
  - `the_inspection_is_kept_between_selections`: two selections on one version capture once (counted by a test hook).
- [ ] **Step 2: Run them to see them fail.** `cargo test -p brickmotion --test suggest`. Expected: does not compile.
- [ ] **Step 3: Implement.** Reset in `adopt()` and `new_document_now()`.
- [ ] **Step 4: Run the tests.** Expected: pass.
- [ ] **Step 5: Commit:** `feat(desktop): suggestion ghosts with Tab, backtick and Esc`.

### Task 8: The Suggest panel

**Files:**
- Create: `desktop/crates/brickmotion/src/chrome/suggest_panel.rs`, `assets/icons/suggest.svg`
- Modify: `src/chrome/{mod,float_panel,ribbon}.rs`, `src/{commands,icons,app}.rs`
- Test: `desktop/crates/brickmotion/tests/suggest.rs`

**Interfaces:**
- Consumes: Task 7, `previews` thumbnails as `fits_panel.rs` draws them, `bm::gizmo::project`.
- Produces: `PanelKind::Suggest` "Suggest"; command `suggest.panel` (tab "Suggest", group "Next Piece", `When::Document`); `suggest_panel::show(app, ctx)`.

Copy: "Mirror", "Continue the row", "Builders do this", "Fits here" and "Technique" for the kinds; "Open" before the chips, with "3 Technic holes" counted; "What fits this <label>" with "Back"; while working, "Looking for what fits…"; empty, "Nothing fits around this piece." or, in a spot, "Nothing fits there without hitting another piece."; "Show ghost" for the switch.

- [ ] **Step 1: Write the tests:**
  - `lists_suggestions_with_why`: the symmetric model shows "Mirror" and "The model is symmetric about X; this is the other side of a piece you placed."
  - `clicking_a_row_shows_its_ghost_and_place_places_it`. The whole row is clickable, not only its text.
  - `a_chip_asks_what_fits_and_back_returns`: 3701 shows "3 Technic holes". Clicking shows "What fits this Technic hole", frames that connection, and Back restores the list.
  - `show_ghost_off_keeps_the_list_and_is_remembered`.
  - `empty_and_working_states`, `closes_with_the_document`, `unselecting_uses_the_last_piece`.
  - `[ignored] large model`: with `BM_SAGRADA`, no frame over 100 ms on the UI thread while selecting 20 pieces, apart from the capture. Then place a piece with the panel open, 5 times. Record the capture time each edit costs; over 100 ms is told to the owner before the milestone closes.
- [ ] **Step 2: Run them to see them fail.** Expected: no command `suggest.panel`.
- [ ] **Step 3: Implement** to the approved mockup.
- [ ] **Step 4: Run the tests.** Expected: pass.
- [ ] **Step 5: Commit:** `feat(desktop): Suggest panel`.

### Task 9: Techniques and calculators in the panel

**Files:**
- Create: `desktop/crates/brickmotion/src/chrome/technique_card.rs`
- Modify: `src/chrome/suggest_panel.rs`, `src/commands.rs` (`suggest.techniques` opens the panel with the search focused)
- Test: `desktop/crates/brickmotion/tests/suggest.rs`

- [ ] **Step 1: Write the tests:**
  - `search_finds_techniques`: "round tower" lists "round-hinge-wall"'s name first; "zzz" shows "No technique matches. Try: round, angle, sideways, offset, sphere, taper."
  - `all_techniques_are_grouped`: 6 sections and 43 cards, reachable with nothing searched.
  - `suggested_techniques_come_first`.
  - `a_card_shows_rule_steps_pitfall_parts_and_source`. The source is a link that egui opens in the browser; the 2 rows without a url show none.
  - `every_calculator_edits_and_answers`: for each of the seven, the starting values give the Task 2 rows, and editing the first field changes a row. Clearing a field shows "—" and does not panic.
  - `card_state_survives_a_document_change` (the techniques are not about the document).
- [ ] **Step 2: Run them to see them fail.** Expected: no Techniques section.
- [ ] **Step 3: Implement.** Fields are `widgets.rs` number fields. Rows come from `bm::suggest::calculate` only.
- [ ] **Step 4: Run the tests.** Expected: pass.
- [ ] **Step 5: Commit:** `feat(desktop): technique library and calculators`.

### Task 10: Checks, screenshots and ledger

**Files:**
- Modify: `desktop/docs/m7b-rulings.md`, `docs/superpowers/specs/2026-11-19-native-app-parity.md` (row 149), `docs/superpowers/plans/2026-11-22-native-phase10-extras.md` (§2–§3)
- Create: `desktop/docs/m7b-{suggest,spot,techniques,ghost}.png` by an ignored `m7b_screenshots` test (`M7B_SHOTS=<absolute dir>`)

- [ ] **Step 1: Run every suite** and record it beside the Task 1 baseline: clippy `-D warnings`, `cargo test --workspace`, `bmapp_tests`, `bmffi_tests`, both ctest trees, `nm`, `scripts/suggest-to-cpp.mts --check`, `desktop/scripts/bundle.sh`. The bundle must contain `Contents/Resources/Suggest/habits.json` (the script skips a missing table silently, so copy it from the main checkout first). State the skip count of each native run.
- [ ] **Step 2: Take the screenshots** and compare them with the approved mockup. Fix a difference with a test, or rule on it.
- [ ] **Step 3: Update the ledger.** List what was not exercised by hand, and the by-hand checks for the owner: a Technic model, a symmetric vehicle, a recipe placed and undone, a ghost in each look, Sagrada.
- [ ] **Step 4: Commit:** `docs(desktop): M7b checks and screenshots`.

---

## Not in this plan

- The Swift app gets no Suggest panel. It keeps compiling and passing.
- "What fits here?" from a right-click on a stud. What Fits and the open-connection chips cover it; it can follow on the owner's word.
- `bmshot` ignoring the three rounding flags, "Seat loose pieces first" and "Check flights" as build options. They are open from M7a, and separate from Suggest.
- M7c (Generate) and M7d (Booklet).
