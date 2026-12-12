/**
 * Local additions to the LDCad Shadow Library (CC BY-SA 4.0, Roland Melkert
 * and contributors): connectors a part has in its LDraw geometry that the
 * upstream shadow files do not describe. Each is merged into the shadow pack
 * when it is read, so no re-import is needed; a line the upstream file
 * already has is not added twice. Candidates to contribute upstream
 * (github.com/RolandMelkert/LDCadShadowLibrary).
 */
export const SHADOW_PATCHES: Readonly<Record<string, string>> = {
  /**
   * stud3a is the same 4 LDU stud tube as stud3 (y = 0 to -4); the upstream
   * library describes stud3 but has no shadow for this bottom-less variant.
   */
  'stud3a.dat': '0 !LDCAD SNAP_INCL [ref=stud3.dat]',
  /**
   * axlehol6 is one tooth of an axle hole; its origin is the hole centre and
   * its 1 LDU height is stretched along the hole. The full-hole snap is the
   * same one axlehole.dat uses, so overlapping teeth dedupe in the app.
   */
  'axlehol6.dat': '0 !LDCAD SNAP_CYL [id=axleHole] [gender=F] [caps=none] [secs=A 6 1] [slide=true] [pos=0 1 0] [scale=YOnly]',
  /**
   * peghole.dat is the 2 LDU end of a Technic pin hole, opening at y = 0
   * and running to y = 2; npeghol7 is the 1 LDU lower half of a peg hole,
   * centred at z = 10.
   */
  'peghole.dat': '0 !LDCAD SNAP_CYL [id=pegHole] [gender=F] [caps=none] [secs=R 8 2] [slide=true] [pos=0 0 0] [ori=1 0 0 0 -1 0 0 0 -1]',
  'npeghol7.dat': '0 !LDCAD SNAP_CYL [id=pegHole] [gender=F] [caps=none] [secs=R 8 1] [slide=true] [pos=0 0 10] [ori=1 0 0 0 -1 0 0 0 -1]',
  /**
   * stud23 and stud23d open along +y, stud12 along -y; all are 4 LDU stud
   * tubes. axleend2 is the beveled male end of an axle.
   */
  'stud23.dat': '0 !LDCAD SNAP_INCL [ref=stud.dat] [ori=1 0 0 0 -1 0 0 0 -1]',
  'stud23d.dat': '0 !LDCAD SNAP_INCL [ref=stud.dat] [ori=1 0 0 0 -1 0 0 0 -1]',
  'stud12.dat': '0 !LDCAD SNAP_INCL [ref=stud3.dat]',
  'axleend2.dat': '0 !LDCAD SNAP_CYL [id=axle] [gender=M] [caps=none] [secs=A 6 2.5] [slide=true] [pos=0 2.5 0] [scale=YOnly]',
  /**
   * connect2 is the same 20 LDU pin shaft as connect, without the base collar.
   */
  'connect2.dat': '0 !LDCAD SNAP_CYL [gender=M] [caps=one] [secs=R 8 2   R 6 16   _L 6.25 2]',
  /**
   * Wheel rim 44772: three pin holes on a 20 LDU bolt circle, each modelled
   * as peghole.dat at z = -12 and z = 8 with a 16 LDU cylinder between them
   * (a 20 LDU through hole centred at z = -2, along z). peghole.dat only
   * describes a hole's 2 LDU end, so the whole hole is described here with
   * the library's own connhole.dat. Hub 92909's three pins fit them.
   */
  '44772.dat': [
    '0 !LDCAD SNAP_INCL [ref=connhole.dat] [pos=0 20 -2] [ori=1 0 0 0 0 -1 0 1 0]',
    '0 !LDCAD SNAP_INCL [ref=connhole.dat] [pos=17.321 -10 -2] [ori=1 0 0 0 0 -1 0 1 0]',
    '0 !LDCAD SNAP_INCL [ref=connhole.dat] [pos=-17.321 -10 -2] [ori=1 0 0 0 0 -1 0 1 0]',
  ].join('\n'),
};

/** The pack's files with the local patches merged in (lower-case keys). */
export function withShadowPatches(files: Readonly<Record<string, string>>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(files)) out[k.toLowerCase().replace(/\\/g, '/')] = v;
  const squash = (l: string) => l.trim().replace(/\s+/g, ' ');
  for (const [k, patch] of Object.entries(SHADOW_PATCHES)) {
    const have = out[k] ?? '';
    const known = new Set(have.split(/\r?\n/).map(squash));
    const add = patch.split('\n').filter(l => !known.has(squash(l)));
    if (add.length) out[k] = [have, ...add].filter(Boolean).join('\n');
  }
  return out;
}
