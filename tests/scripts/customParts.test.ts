import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { afterEach, beforeEach, expect, test } from 'vitest';
import { installCustomParts, saveCustomParts } from '../../scripts/custom-parts';

let root: string, repo: string, library: string;
const put = (base: string, rel: string, text: string) => { mkdirSync(dirname(join(base, rel)), { recursive: true }); writeFileSync(join(base, rel), text); };
const get = (base: string, rel: string) => readFileSync(join(base, rel), 'utf8');
const ours = (body: string) => `0 Tile\n0 Name: x.dat\n0 Author: BrickMotion Studio\n${body}`;
const theirs = (body: string) => `0 Tile\n0 Name: x.dat\n0 Author: Someone Else\n${body}`;
beforeEach(() => { root = mkdtempSync(join(tmpdir(), 'custom-parts-')); repo = join(root, 'repo'); library = join(root, 'ldraw'); put(library, 'parts/3001.dat', theirs('brick')); });
afterEach(() => rmSync(root, { recursive: true, force: true }));

test('installs missing parts, subfolders included', () => {
  put(repo, 'parts/a.dat', ours('1')); put(repo, 'parts/s/as01.dat', ours('2'));
  expect(installCustomParts(repo, library).installed).toEqual(['parts/a.dat', 'parts/s/as01.dat']);
  expect(get(library, 'parts/s/as01.dat')).toBe(ours('2'));
  expect(installCustomParts(repo, library).installed).toEqual([]);
});
test('an official part of the same number wins', () => {
  put(repo, 'parts/a.dat', ours('1')); put(library, 'parts/a.dat', theirs('official'));
  expect(installCustomParts(repo, library)).toMatchObject({ installed: [], official: ['parts/a.dat'] });
  expect(get(library, 'parts/a.dat')).toBe(theirs('official'));
});
test('an edited installed copy is reported, never overwritten', () => {
  put(repo, 'parts/a.dat', ours('old')); put(library, 'parts/a.dat', ours('new'));
  expect(installCustomParts(repo, library)).toMatchObject({ installed: [], edited: ['parts/a.dat'] });
  expect(get(library, 'parts/a.dat')).toBe(ours('new'));
});
test('a dry run writes nothing', () => {
  put(repo, 'parts/a.dat', ours('1'));
  expect(installCustomParts(repo, library, true).installed).toEqual(['parts/a.dat']);
  expect(existsSync(join(library, 'parts/a.dat'))).toBe(false);
});
test('save keeps our new parts and leaves library parts alone', () => {
  put(library, 'parts/b.dat', ours('1')); put(library, 'parts/._b.dat', ours('junk'));
  expect(saveCustomParts(repo, library)).toEqual({ saved: ['parts/b.dat'], edited: [] });
  expect(get(repo, 'parts/b.dat')).toBe(ours('1'));
  expect(existsSync(join(repo, 'parts/3001.dat'))).toBe(false);
});
test('save replaces a changed copy only when asked to', () => {
  put(repo, 'parts/a.dat', ours('old')); put(library, 'parts/a.dat', ours('new'));
  expect(saveCustomParts(repo, library)).toEqual({ saved: [], edited: ['parts/a.dat'] });
  expect(get(repo, 'parts/a.dat')).toBe(ours('old'));
  expect(saveCustomParts(repo, library, { overwrite: true }).saved).toEqual(['parts/a.dat']);
  expect(get(repo, 'parts/a.dat')).toBe(ours('new'));
});
test('save takes parts by other authors when named', () => {
  put(library, 'parts/c.dat', theirs('1')); put(library, 'parts/s/cs01.dat', theirs('2'));
  expect(saveCustomParts(repo, library, { names: ['c', 's/cs01.dat'] }).saved).toEqual(['parts/c.dat', 'parts/s/cs01.dat']);
  expect(() => saveCustomParts(repo, library, { names: ['nope'] })).toThrow('nope');
});
