"""Pieces in LDraw space, part-name normalisation, part meshes and each part's own rotation symmetries."""
from __future__ import annotations

import itertools
import json
import lzma
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
LDRAW = ROOT / 'public' / 'ldraw'
DATA = Path('/Users/mac/Projects/BrickMotion-Data')
SYM_CACHE = DATA / 'brickfit' / 'e1' / 'sym.json'


@dataclass(frozen=True, eq=False)
class Piece:
    part: str
    R: np.ndarray  # 3x3
    t: np.ndarray  # 3
    colour: int = 16


@lru_cache(maxsize=1)
def _aliases() -> dict[str, str]:
    """BrickNet alias rows whose matrix is identity: src part == dst part."""
    p = DATA / 'bricknet' / 'part_aliases.json.xz'
    if not p.exists():
        return {}
    rows = json.loads(lzma.decompress(p.read_bytes())).get('rows', [])
    ident = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    return {r['src'].lower(): r['dst'].lower() for r in rows if r.get('final_matrix_3x4') == ident}


def norm_name(name: str) -> str:
    """'3023b.dat' -> '3023'; aliases applied; patterns and suffixed variants (3069bp01) kept."""
    n = name.strip().lower().replace('\\', '/').split('/')[-1]
    n = n[:-4] if n.endswith('.dat') else n
    n = _aliases().get(n, n)
    m = re.fullmatch(r'(\d+)[a-d]', n)
    return m.group(1) if m else n


ROTS24 = [np.array(m, dtype=float) for m in
          (np.array(p) * np.array(s)[:, None] for p in itertools.permutations(np.eye(3, dtype=int))
           for s in itertools.product((1, -1), repeat=3))
          if round(np.linalg.det(m)) == 1]


def _split_files(text: str) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    cur, first = '', None
    for line in text.splitlines():
        m = re.match(r'\s*0\s+FILE\s+(.+?)\s*$', line)
        if m:
            cur = m.group(1).lower()
            first = first or cur
            files.setdefault(cur, [])
            continue
        if re.match(r'\s*0\s+NOFILE', line):
            continue
        files.setdefault(cur, []).append(line)
    if first is not None:
        files[''] = files.get(first, []) + files.get('', [])
    return files


def _type1(tok: list[str]) -> tuple[int, np.ndarray, np.ndarray, str]:
    v = [float(x) for x in tok[2:14]]
    c = tok[1].lower()
    c = int(c, 16) if c.startswith('0x') else int(c) if c.lstrip('-').isdigit() else 16
    return c, np.array(v[3:12]).reshape(3, 3), np.array(v[0:3]), ' '.join(tok[14:])


def read_model(path: Path) -> list[Piece]:
    """All parts of an .ldr/.mpd with submodels defined in the file flattened to world poses."""
    files = _split_files(Path(path).read_text(errors='replace'))
    out: list[Piece] = []

    def walk(name: str, R: np.ndarray, t: np.ndarray, colour: int, depth: int) -> None:
        for line in files.get(name, []):
            tok = line.split()
            if len(tok) < 15 or tok[0] != '1':
                continue
            c, r, p, ref = _type1(tok)
            c = colour if c == 16 else c
            key = ref.lower()
            if key in files and key != name and depth < 32:
                walk(key, R @ r, R @ p + t, c, depth + 1)
            else:
                out.append(Piece(norm_name(ref), R @ r, R @ p + t, c))

    walk('', np.eye(3), np.zeros(3), 16, 0)
    return out


@lru_cache(maxsize=1)
def _lib_index() -> dict[str, Path]:
    idx: dict[str, Path] = {}
    for sub in ('p/48', 'p', 'parts/s', 'parts'):  # later wins: parts over primitives
        d = LDRAW / sub
        if d.is_dir():
            for f in d.iterdir():
                key = (('s/' if sub == 'parts/s' else '48/' if sub == 'p/48' else '') + f.name).lower()
                idx[key] = f
    return idx


def _lib_file(ref: str) -> Path | None:
    return _lib_index().get(ref.strip().lower().replace('\\', '/'))


@lru_cache(maxsize=4096)
def _mesh(ref: str) -> np.ndarray:
    """Vertices (N,3) of an LDraw library file, subfiles expanded."""
    f = _lib_file(ref)
    if f is None:
        return np.zeros((0, 3))
    pts = []
    for line in f.read_text(errors='replace').splitlines():
        tok = line.split()
        if not tok:
            continue
        if tok[0] == '1' and len(tok) >= 15:
            _, r, p, sub = _type1(tok)
            v = _mesh(sub.lower())
            if len(v):
                pts.append(v @ r.T + p)
        elif tok[0] in ('3', '4'):
            n = int(tok[0])
            pts.append(np.array([float(x) for x in tok[2:2 + 3 * n]]).reshape(n, 3))
    return np.concatenate(pts) if pts else np.zeros((0, 3))


def part_vertices(part: str) -> np.ndarray:
    for ref in (f'{part}.dat', f'{part}b.dat', f'{part}a.dat'):
        v = _mesh(ref)
        if len(v):
            return np.unique(np.round(v, 2), axis=0)
    return np.zeros((0, 3))


_SYM: dict[str, list[int]] | None = None


def _compute_sym(part: str) -> list[int]:
    from scipy.spatial import cKDTree
    v = part_vertices(part)
    if len(v) == 0:
        return [0]  # unknown geometry: identity only
    if len(v) > 4000:
        v = v[np.random.default_rng(0).choice(len(v), 4000, replace=False)]
    tree = cKDTree(v)
    out = []
    for i, S in enumerate(ROTS24):
        d, _ = tree.query(v @ S.T)
        if np.mean(d < 0.6) >= 0.99:
            out.append(i)
    return out or [0]


def _ident_index() -> int:
    return next(i for i, S in enumerate(ROTS24) if np.allclose(S, np.eye(3)))


def sym_group(part: str) -> list[np.ndarray]:
    """Rotations S (about the part origin) with S(part) == part, from its mesh."""
    global _SYM
    if _SYM is None:
        _SYM = json.loads(SYM_CACHE.read_text()) if SYM_CACHE.exists() else {}
    if part not in _SYM:
        _SYM[part] = _compute_sym(part)
    return [ROTS24[i] for i in _SYM[part]]


def save_sym_cache() -> None:
    if _SYM is not None:
        SYM_CACHE.parent.mkdir(parents=True, exist_ok=True)
        SYM_CACHE.write_text(json.dumps(_SYM))
