import type { FlatPart } from './flatten';
import { normalizeName } from './parse';
import type { Snap } from './shadow';

/** The library part an embedded copy refers to: `<title> - <part>.dat` → `<part>`. */
export function embeddedPartId(name: string): string | null {
  const base = normalizeName(name).split('/').pop()!.replace(/\.dat$/, '').trim();
  const match = /^.+?\s+-\s+([a-z0-9_.-]+)$/.exec(base);
  return match ? match[1] : null;
}

type Geometry = { count: number; centre: [number, number, number]; area: number };

function geometry(part: FlatPart): Geometry {
  let count = 0;
  let area = 0;
  const sum = [0, 0, 0];
  for (const tris of [part.tris, part.doubleSided])
    for (const pts of tris.values())
      for (let i = 0; i + 8 < pts.length; i += 9) {
        const ax = pts[i], ay = pts[i + 1], az = pts[i + 2];
        const bx = pts[i + 3], by = pts[i + 4], bz = pts[i + 5];
        const cx = pts[i + 6], cy = pts[i + 7], cz = pts[i + 8];
        const ux = bx - ax, uy = by - ay, uz = bz - az;
        const vx = cx - ax, vy = cy - ay, vz = cz - az;
        area += 0.5 * Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx);
        for (const [x, y, z] of [[ax, ay, az], [bx, by, bz], [cx, cy, cz]]) {
          sum[0] += x;
          sum[1] += y;
          sum[2] += z;
        }
        count++;
      }
  return count ? { count, centre: [sum[0] / (count * 3), sum[1] / (count * 3), sum[2] / (count * 3)], area } : { count, centre: [0, 0, 0], area };
}

const close = (a: number, b: number, tolerance: number) => Math.abs(a - b) <= tolerance;

/**
 * An embedded copy may re-use a library part's connectors only when its actual
 * geometry is the same part. A matching name is not evidence: authors rename
 * files freely, so compare the flattened triangles as well.
 */
export function sameGeometry(a: FlatPart, b: FlatPart, tolerance = 0.5): boolean {
  const ga = geometry(a), gb = geometry(b);
  if (!ga.count || !gb.count || ga.count !== gb.count) return false;
  if (!a.bodyBox || !b.bodyBox || !a.fullBox || !b.fullBox) return false;
  for (const box of ['bodyBox', 'fullBox'] as const)
    for (let k = 0; k < 3; k++)
      if (!close(a[box]!.min[k], b[box]!.min[k], tolerance) || !close(a[box]!.max[k], b[box]!.max[k], tolerance)) return false;
  for (let k = 0; k < 3; k++) if (!close(ga.centre[k], gb.centre[k], tolerance)) return false;
  return close(ga.area, gb.area, Math.max(1, ga.area * 0.01));
}

/**
 * The plain parts a printed part may be printed on, by LDraw's naming: `78522p03` → `78522`
 * (`bl_` marks a part taken from BrickLink). Names only; check the shape with `sameBody`.
 */
export function plainPartIds(id: string): string[] {
  const key = normalizeName(id).replace(/\.dat$/, '').replace(/^bl_/, '');
  if (key.includes('/')) return [];
  const out: string[] = [];
  for (let at = key.indexOf('p', 1); at > 0 && at < key.length - 1; at = key.indexOf('p', at + 1))
    if (/\d[a-z]?$/.test(key.slice(0, at))) out.push(key.slice(0, at));
  return out;
}

/** Whether two parts fill the same space at the same place. A print may sit a little proud. */
export function sameBody(a: FlatPart, b: FlatPart, tolerance = 1): boolean {
  if (!a.bodyBox || !b.bodyBox) return false;
  for (let k = 0; k < 3; k++)
    if (!close(a.bodyBox.min[k], b.bodyBox.min[k], tolerance) || !close(a.bodyBox.max[k], b.bodyBox.max[k], tolerance)) return false;
  return true;
}

/** The snaps of `plain` that nothing in `have` already covers: same kind, same gender, on the same line. */
export function missingSnaps(plain: readonly Snap[], have: readonly Snap[]): Snap[] {
  const covers = (h: Snap, s: Snap) => {
    if (h.kind !== s.kind || h.gender !== s.gender || (h.group ?? '') !== (s.group ?? '')) return false;
    const d = [s.start[0] - h.start[0], s.start[1] - h.start[1], s.start[2] - h.start[2]];
    if (h.kind === 'gen') return Math.hypot(d[0], d[1], d[2]) < 1;
    const dot = h.axis[0] * s.axis[0] + h.axis[1] * s.axis[1] + h.axis[2] * s.axis[2];
    if (Math.abs(dot) < 0.99) return false;
    const along = d[0] * h.axis[0] + d[1] * h.axis[1] + d[2] * h.axis[2];
    if (Math.hypot(d[0] - h.axis[0] * along, d[1] - h.axis[1] * along, d[2] - h.axis[2] * along) > 1) return false;
    const end = along + Math.sign(dot) * s.length;
    return Math.min(Math.max(along, end), h.length) - Math.max(Math.min(along, end), 0) > -0.5;
  };
  return plain.filter((s) => !have.some((h) => covers(h, s)));
}
