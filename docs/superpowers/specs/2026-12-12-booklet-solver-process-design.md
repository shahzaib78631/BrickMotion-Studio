# Booklet solver: follow the by-hand process

Status: approved by the owner on 2026-12-12. No code changed for this design yet.

## Intent

Set 40812 (Snowman Ornaments, two models, 31 steps each, 168 parts) was solved by hand from its PDF. The
owner wants our own solver to solve booklets the same way by itself, following the same line of thought.

"Teach" here means: each habit used by hand becomes an explicit rule or check in the solver. No model is
trained, and no outside AI is called.

**What can't be copied directly.** By hand, I looked at a picture and saw which stud a part sits on. The solver
has no such sight. Its replacement is to try many positions, draw each one over the page, and keep the ones that
match. The order of reasoning and the checks are copied; the seeing is replaced by trying and comparing.

## Where the solver stands on 40812

| Test | Parts right |
|---|---|
| Solver alone, start to finish | 85 / 168 |
| Correct model given before each step | 120 / 168 |
| Same, camera locked to the right view | 125 / 168 (482 s instead of 1196 s) |

The 43 parts still wrong in the last test:

| Kind of step | Parts | Steps |
|---|---|---|
| Side build drawn as numbered mini-steps | 28 | top hat 13, 14, 23, 28; night cap 26, 28 |
| Side build in a cream box | 3 | top hat 21; night cap 29 |
| Ordinary steps | 10 | top hat 1, 3, 16, 29, 30; night cap 1, 6, 27, 30 |
| Hanger rings, no connector data | 2 | step 31 of both |

For 29 of the 43, the right layout scores higher on the page than the solver's choice. On steps holding 28 of
those, the complete right layout was not among the layouts it kept. Those are failures of search, not of scoring.

**Cause of the largest group, tested.** `subbuild.py` can already solve a unit from numbered mini-step pictures
("stages"), but `rawimages.subbuild_images` only finds them inside a filled box. This booklet draws them on the
open page, and splits the last one into about 100 image tiles over a starburst. So the pictures never reach
placement, and the parts are placed loose on the main model.

Supplying the pictures by hand, camera locked, with no change to the solver:

| Step | Today | With the pictures | Unit built right? |
|---|---|---|---|
| Top hat 13 | 4 / 6 | 6 / 6 | yes |
| Top hat 14 | 1 / 8 | 8 / 8 | yes |
| Top hat 28 | 2 / 6 | 6 / 6 | yes |
| Top hat 23 | 0 / 3 | 1 / 3 | yes, but attached wrongly |
| Night cap 26 | 0 / 6 | 0 / 6 | 5 of 6, and attached wrongly |
| Night cap 28 | 0 / 6 | 0 / 6 | no, 2 of 6 |
| Top hat 12, 22 and night cap 14 (already right) | 11 / 11 | 11 / 11 | yes |

So the pictures recover 14 of the 28 parts. The other 14 need better unit solving or better attachment. The white
preview box is read as a side build on some steps (top hat 22, 23, night cap 14), but removing it changed no
result.

**Step 1.** With the base plate and the camera given, night cap step 1 becomes right and top hat step 1 stays
wrong. The cause of the second is still open.

Evidence: `.cache/booklet-mpd/runs/40812-bagfix/` (`tf.py`, `tf_all.txt`, `score.py`, `build.py`, and `sg.py`, `sg_all.txt` for
the two tests above).

## The process, as rules

| # | What I did by hand | Rule for the solver | Today |
|---|---|---|---|
| 1 | Read the whole booklet first: two models, where each starts, which pages belong to one step | A reading pass makes a plan before any placement: models, camera sections, and for each step its pictures by role (side-build stage, main picture, preview, tip, bag page) | Partly. Roles are missing |
| 2 | Fixed one stud grid on the base plate and one camera per section | One camera per section, estimated from several pages together and then held, including for the section's first steps | Camera settles only after a few steps |
| 3 | Built each side build apart, in its own frame, then attached it as one piece | Side builds are units: solved from their stages, attached whole, copied for "2x" | Exists, but not fed from open pages |
| 4 | Read a mid-air part as "goes to the arrow's tip" and found it seated on the next page | A part drawn apart is placed by its seat. The next page, where it is seated, decides between seats | Partly. The next page is only a tie-break |
| 5 | Worked out height from what the part rests on, not from the picture | Every part must connect. Height choices that look alike are kept as separate options | Connection is checked; look-alike heights are often dropped |
| 6 | Expected pairs to mirror across the centre line | For "2x" parts and left/right units, the mirrored position is always among the options tried | Only in late clean-up |
| 7 | Drew the model over the page, looked for the mismatch, and fixed that part | After each step: render, find the area that disagrees, retry only the parts in it, and keep the change only if the page and the connections both agree | Whole-step polish is off by default |
| 8 | When a later page disagreed, went back to the step that caused it | Keep several models alive. A page that contradicts the model reopens the earlier step that placed the disagreeing parts | Goes back at most 3 steps, and only when the fit is visibly bad |
| 9 | Counted parts against the list, and checked overlaps and joints at the end | The same final checks, reported per step | Exists |

## Approaches

1. **Teach our solver the process (picked by the owner).** Runs locally, reuses the existing placement, unit and
   scoring code, and targets the measured failures.
2. **Claude drives our tools.** Closest to the by-hand work and probably quickest, but it needs internet, costs
   money per booklet, and is not our own AI. Not part of this work.
3. **Train our own vision model.** Slowest and riskiest. Three learned rankers have already failed on 32
   booklets. Not part of this work.

## Design

Built in stages. Each stage is measured alone and stays only if it helps.

### Stage 0: the test

- Move the 40812 key, the start-to-finish scorer and the step-by-step test into the repo. 40812 has no official
  key, so it is not a graded set under `protocol.py`; it is used as a tuning set only, and its numbers are always
  reported as "against the hand-built key".
- Record start-to-finish baselines for 40812 and the four benchmark sets (40353, 41605, 40271, 41488).
- Hold back two sets with grade A answer keys: 40425 (validation) and 40377 (test). Following
  `python/booklet_mpd/protocol.py`, they are run once, after all stages are finished, with the old and the new
  solver side by side. Their failures are not looked at before that. This uses up 40377 as an untouched test set,
  which is my call and can be changed.

### Stage 1: side builds (28 parts at stake, 14 already shown to be recoverable)

- **Picture roles.** The reading pass labels each picture on a step's pages. Numbered mini-step pictures outside
  a box become the stages of one unit. A faded picture in a white box is a preview and is never solved. The last
  page's picture is the main one.
- **Feed the unit solver.** The stages go to the existing staged solver in the form it already accepts, with the
  step's parts and the repeat count.
- **Rebuild the last picture.** Join its tiles into one picture and remove the starburst, including behind white and
  blue parts.
- **Attach whole.** On these steps the main picture shows the unit already seated, with a black line pointing to
  the spot (two ends for "2x"). So the unit is placed as one rigid piece, seated, near where a black line ends.
  For "2x", the mirrored or turned copy is tried. Red arrows mean something else: a part drawn in the air, and
  where it goes.
- **The three steps that still fail** (top hat 23, night cap 26 and 28) are worked on next: two build the unit right
  or nearly right and attach it wrongly, one builds it wrongly.
- A unit that can't explain its pictures falls back to today's behaviour and is flagged.

### Stage 2: ordinary steps (10 parts at stake, and the start of both models)

- **Camera first.** Estimate the section's camera from its first pages together, then hold it, so step 1 is
  placed with a known view. Shown to fix night cap step 1. Top hat step 1 (black on black) needs its own
  diagnosis first.
- **Wider options where views look alike.** Keep separate options for height, for mirrored pairs and for the seat
  under each arrow.
- **Compare and fix.** The rule 7 loop, limited to parts in the area that disagrees and to a time limit.

### Stage 3: going back

About 40 parts are lost today to errors carried forward, but stages 1 and 2 will remove some of those errors at the
source. Stage 3 is sized only after the start-to-finish test is run again with stages 1 and 2 in place. If little
is left to gain, it is cut down.

- **Next page as judge.** A step is settled only after the following page has been scored with it.
- **Several models alive.** Carry a small set of different models, not near-copies of one.
- **Reopen the cause.** When a page disagrees, trace the disagreeing area to the parts drawn there and the step
  that placed them. Re-solve from that step, with a limit on how often this may happen.

### Stage 4: output

- Separate models are written side by side as submodels. Today they are written on top of each other.
- A short log per step in plain words: what it saw, what it tried, which check decided, and how sure it is. This
  is the solver's line of thought, so a wrong step can be traced to the rule that failed.

## Goals

Targets to aim for, not promises:

| Measure | Now | Target |
|---|---|---|
| 40812, correct model before each step | 125 | 150 after stage 2 |
| 40812, start to finish | 85 | 140 after stage 3 |
| Four benchmark sets, step by step | 327 / 384 | not lower after any stage |
| Held-back sets 40425 and 40377, start to finish | old solver, run at the end | new solver higher than old |

The highest possible score on 40812 is 165: the two hanger rings and the candy cane have no connector data.

## Not included

- Training a model, or calling Claude or any other outside service.
- Connector data for the rings and the candy cane. They are reported as not placed.
- The app's interface.

## What would make this a failure

- Rules that fit only this booklet. No set numbers, page numbers or part-specific positions may appear in the
  solver. The answer key is used only for scoring.
- A result that looks right on the page while parts float or sit at the wrong height.
- A step marked certain when it is wrong. An honest flag is better.

## Risks

- **The key is one person's reading of the pages.** The turn of the flower and the bow can't be confirmed, so
  scoring accepts any turn of those two parts.
- **Time.** A 40812 run takes about 13 minutes. Keeping several models alive could multiply that. Limit: 30
  minutes for this booklet.
- **Black parts on black parts** give little picture evidence (top hat steps 1 to 8). Connections and later pages
  have to decide there, and may not always manage.

## Left to the builder

Thresholds, how many models to keep, how picture roles are told apart, and file layout.
