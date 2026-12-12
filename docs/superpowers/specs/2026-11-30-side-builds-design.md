# Side builds: see them, and choose where they are joined

Approved by the owner 2026-11-30 (mockup in chat; "All three choices").

**Why.** The planner joins some pieces on the floor beside the model before they fly in. The
timeline shows only those that are submodels of the file, and nothing turns it off.

**Finding.** Groups the planner makes (`UnitSource::Grown`, `Body`) exist because one of their pieces has no way
in alone. In 40425 Nutcracker (Bottom Up) both pairs, 3023+3024 and 99780+92593, leave a piece
blocked when they are not joined. So "off" alone is not enough.

**Goals**
- A Side builds lane (in place of Submodels): every group, the file's or the planner's. The bar
  spans the joining; its end is the move into the model. A click selects its pieces; hovering
  says why they join first. Parts of a group carry a link icon.
- Per group, from the bar and a part's menu: At the side, At the model, One by one, Automatic.
- Build Settings, Join parts: At the side (the default, so projects stay as they are) / At the model.
- At the model: the same order; the group is joined just before its way in, then pushed in. No
  clear room: it stays at the side and a note says so.
- One by one: no group. A piece with no way in says so before it is chosen.

**Non-goals.** Changing the build order; moving a floor spot (assembly spots do that).
**Anti-goals.** Pieces silently popping into place; a second accent colour; a cluttered lane.

**Approaches.** (1) Switch groups off: rejected, pieces are blocked. (2) Side and Model only: always
valid, but no choice for submodels that build fine in place. (3) All three: chosen.

**Builder's calls.** The choice is kept on the group's own items (`assembly.join`, with a `joinGroup` shared by the
group's parts; on the use, for a submodel), so it survives replans and reordered steps. A spot placed
for a submodel beats the project default, and the group's own choice beats both. Undo is one step.
