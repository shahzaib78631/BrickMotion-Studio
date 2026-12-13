/**
 * Parts the public libraries do not have: prints drawn here, plus a few by LDraw authors
 * that are missing from the published zips. public/ldraw is git-ignored and can be
 * downloaded again at any time, so the copies that count live in data/custom-parts.
 *
 *   npm run parts:custom                      # put missing custom parts into public/ldraw
 *   npm run parts:custom -- --save            # keep new or changed BrickMotion parts in the repo
 *   npm run parts:custom -- --save 78522p03   # also keep a named part by another author
 *
 * `npm run setup` and `npm run update:parts` do the first by themselves, and
 * `update:parts` also saves new BrickMotion parts before it touches the library.
 */
import { execFileSync } from 'node:child_process';
import { closeSync, copyFileSync, existsSync, mkdirSync, openSync, readFileSync, readdirSync, readSync, realpathSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const CUSTOM_PARTS = fileURLToPath(new URL('../data/custom-parts', import.meta.url));

/** .dat files under parts/ and p/, relative to `root`, sorted. */
function datFiles(root: string): string[] {
  const out: string[] = [];
  const walk = (rel: string) => {
    if (!existsSync(join(root, rel))) return;
    for (const e of readdirSync(join(root, rel), { withFileTypes: true })) {
      if (e.name.startsWith('.')) continue;
      if (e.isDirectory()) walk(`${rel}/${e.name}`);
      else if (e.name.toLowerCase().endsWith('.dat')) out.push(`${rel}/${e.name}`);
    }
  };
  walk('parts'); walk('p');
  return out.sort();
}

/** Our own parts carry "0 Author: BrickMotion Studio" in the header. */
function isOurs(path: string): boolean {
  const head = Buffer.alloc(1024), fd = openSync(path, 'r');
  try { return /^0 Author:\s*BrickMotion Studio\b/m.test(head.toString('utf8', 0, readSync(fd, head, 0, head.length, 0))); } finally { closeSync(fd); }
}

const same = (a: string, b: string) => readFileSync(a).equals(readFileSync(b));
function copy(from: string, to: string) { mkdirSync(dirname(to), { recursive: true }); copyFileSync(from, to); }

/** Adds missing custom parts to the library. A file already there is never overwritten. */
export function installCustomParts(source: string, library: string, dryRun = false) {
  const out = { installed: [] as string[], official: [] as string[], edited: [] as string[] };
  for (const rel of datFiles(source)) {
    const from = join(source, rel), to = join(library, rel);
    if (!existsSync(to)) { out.installed.push(rel); if (!dryRun) copy(from, to); }
    else if (!same(from, to)) (isOurs(to) ? out.edited : out.official).push(rel);
  }
  return out;
}

/** Copies custom parts from the library into the repo folder. */
export function saveCustomParts(source: string, library: string, opts: { overwrite?: boolean; names?: string[] } = {}) {
  const out = { saved: [] as string[], edited: [] as string[] };
  const named = (opts.names ?? []).map((n) => {
    const rel = `parts/${n.replace(/\\/g, '/').replace(/^parts\//, '').replace(/\.dat$/i, '')}.dat`;
    if (!existsSync(join(library, rel))) throw new Error(`No such part in the library: ${n}`);
    return rel;
  });
  for (const rel of [...new Set([...datFiles(library).filter((r) => isOurs(join(library, r))), ...named])].sort()) {
    const from = join(library, rel), to = join(source, rel);
    if (existsSync(to) && same(from, to)) continue;
    if (existsSync(to) && !opts.overwrite) { out.edited.push(rel); continue; }
    copy(from, to); out.saved.push(rel);
  }
  return out;
}

export function reportInstall(r: ReturnType<typeof installCustomParts>) {
  if (r.installed.length) console.log(`✓ custom parts restored: ${r.installed.join(', ')}`);
  if (r.official.length) console.log(`  the library now has its own version of: ${r.official.join(', ')} (kept the library's)`);
  if (r.edited.length) console.log(`  changed since last saved: ${r.edited.join(', ')} (run \`npm run parts:custom -- --save\` to keep the installed version)`);
}

function main() {
  const argv = process.argv.slice(2), library = join(process.cwd(), 'public', 'ldraw');
  if (!existsSync(join(library, 'parts'))) { console.error(`No parts library at ${library}. Run \`npm run setup\` once first.`); process.exit(1); }
  if (argv.includes('--save')) {
    const { saved } = saveCustomParts(CUSTOM_PARTS, library, { overwrite: true, names: argv.filter((a) => !a.startsWith('--')) });
    console.log(saved.length ? `✓ saved to data/custom-parts: ${saved.join(', ')}\n  commit that folder to keep them` : '✓ every custom part is already saved');
    return;
  }
  const r = installCustomParts(CUSTOM_PARTS, library);
  reportInstall(r);
  if (r.installed.length) execFileSync(process.execPath, ['--import', 'tsx', 'scripts/update-parts.ts', '--catalog-only'], { stdio: 'inherit' });
  else console.log('✓ no custom part was missing');
}

if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))) main();
