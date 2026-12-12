# Per-piece snap sound — design

Date: 2026-12-11 · Status: awaiting owner approval

## Intent

The owner wants to choose the snap sound of a particular piece. Nothing sounds wrong today; this is
a creative control: "this piece lands with *that* recording". The project-wide sound setup stays the
default for every piece that isn't changed.

## Goals

- Per piece: **Sound** = Automatic (today's behaviour) · Silent · one exact recording from the
  snap library, with a ▶ preview.
- Per piece: **Volume** and **Pitch** for that piece only.
- Several selected pieces can be set at once.
- Saved in the project file; undoable like any other edit; survives replanning.
- Heard both in live timeline playback and in exported video (both use the same snap track).

## Non-goals

- Importing the owner's own sound files (only the bundled library for now).
- Per-piece copies of the full sound panel (click, brightness, room, …).
- Sounds for anything other than a piece landing.

## Anti-goals

- Changing what any untouched piece sounds like. A project with no per-piece choices must render
  a byte-identical snap track to today.
- A cluttered Properties panel: the Sound group is one row until a piece has its own sound.

## Approaches considered

1. **Pick the exact recording** + Volume + Pitch — **chosen by the owner.** Precise, previewable.
2. Pick a sound type (Small/Medium/Large/Pin/Silent) — simpler, but the app still picks the file.
3. Full sound panel per piece — most control, cluttered, hard to track; dropped.

## Design

### Saved data

On the piece's item in the plan, beside `assembly`, an optional object:

```json
"sound": { "recording": "fs-double-click-2.wav", "volume": 0.8, "pitch": 1.2 }
```

- `recording`: a library file name, or `"silent"`. Absent ⇒ Automatic.
- `volume` (0–2, default 1) and `pitch` (0.5–2, default 1): only written when not default.
- The whole object is removed when the piece is back to Automatic with default volume and pitch.
- An unknown file name (e.g. library changed) plays as Automatic.

### Which pieces' choices apply to a landing

A landing is one move, which may carry several pieces (a group or side build). The landing uses
the choice of its **first piece in file order that has one**; pieces without a choice don't dilute
it. *(Builder's call recorded here.)*

### Merging rule

Landings under ~30 ms apart are merged into one sound today. A landing with its own sound is
**never merged**: it plays its chosen sound on its own at its moment; the automatic landings around
it still merge among themselves.

### Sound rendering

- A chosen recording plays that file even when the project's source is Synth, and is excluded
  from the "don't repeat the last recording" memory so automatic picks are unaffected.
- The project's mix still applies on top (master volume, room, stereo pan, click filter);
  per-piece Volume and Pitch multiply on top of the project's.
- Silent: no voice at all for that landing.

### Interface

Properties › Piece, after "Arrives", a **Sound** row:

```
Sound      [ Automatic        ▾ ]  ▶
Volume     ━━━━━━●━━━━  100%        (only when Sound isn't Automatic)
Pitch      ━━━━━●━━━━━  1.00×       (only when Sound isn't Automatic)
```

- The dropdown lists: Automatic, Silent, then the 15 recordings grouped Small / Medium / Large
  with readable names (e.g. "Click 6", "Double click 2", "Brick 10").
- ▶ previews the chosen sound through the existing sample preview (with this piece's volume/pitch).
- Multi-selection: shows the shared value, or "Mixed"; changing it sets all selected pieces.
- Uses the existing fill-pill sliders and dropdown style; no new visual language.

### Layers touched

- native session: read/write `sound` on items; one command `setPieceSound(pieces, choice)` (undoable).
- `bms::snapEvents` / `webSnaps` / `WebVoices`: carry the per-landing choice; skip merge; play the
  chosen file with volume/pitch.
- bmffi + bm-sys + `bm::Session::{piece_sound, set_piece_sound}`; list of library recordings.
- Desktop Properties panel; preview via `SnapSound::request_sample`-style worker.

## Testing

- Native: a track with no choices is identical to before; Silent removes that landing's sound;
  a chosen file renders that file; a chosen landing isn't merged; save/load round-trip; undo.
- Desktop: setting Sound in Properties writes the piece; multi-select sets all; preview plays.

## Left to the builder

Exact control widths, the readable names list, and the preview's worker plumbing.
