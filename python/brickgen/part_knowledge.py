"""Fit an inspectable part-use model from native connector graphs."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile

import numpy as np

from .native import BrickGenNative, ROOT

DEFAULT_DB = ROOT / ".cache/brickgen/part-knowledge.sqlite"
DEFAULT_DATA = ROOT.parent / "BrickMotion-Data"
DOMAINS = ("omr", "moc", "cars")
TECHNIQUES = ROOT / "python/knowledge/part-techniques.json"
MODEL_EXTENSIONS = {".ldr", ".mpd", ".io"}

SCHEMA = """
CREATE TABLE models(id INTEGER PRIMARY KEY, source TEXT, name TEXT, pieces INTEGER, joints INTEGER);
CREATE TABLE uses(model INTEGER, part TEXT, color INTEGER, count INTEGER);
CREATE TABLE mates(model INTEGER, host TEXT, part TEXT, orientation TEXT, count INTEGER, pose TEXT);
CREATE TABLE partner(source TEXT, host TEXT, part TEXT, orientation TEXT, count INTEGER, models INTEGER);
CREATE TABLE frequency(source TEXT, part TEXT, count INTEGER, models INTEGER);
CREATE TABLE techniques(topic TEXT, name TEXT, source TEXT, parts TEXT, evidence TEXT);
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
"""


def part_id(name: str) -> str:
    return name.strip().lower().replace("\\", "/").removesuffix(".dat")


def orientation(relative: np.ndarray) -> str:
    same_axis = relative[:3, 1]
    cosine = same_axis[1] / max(np.linalg.norm(same_axis), 1e-9)
    if cosine > 0.985:
        return "aligned"
    if cosine < -0.985:
        return "inverted"
    return "sideways" if abs(cosine) < 0.05 else "angled"


def model_rows(data: dict) -> tuple[Counter, dict]:
    pieces = data["pieces"]
    names = [part_id(piece["part"]) for piece in pieces]
    matrices = np.array([piece["matrix"] for piece in pieces]).reshape(-1, 4, 4)
    counts = Counter(zip(names, (p["color"] for p in pieces)))
    rows = {}
    if not data["edges"]:
        return counts, rows
    edges = np.array([(edge[0], edge[1]) for edge in data["edges"]], dtype=np.intp)
    parents, children = np.concatenate((edges, edges[:, ::-1])).T
    inverse = np.linalg.pinv(matrices)
    relatives = inverse[parents] @ matrices[children]
    for parent, child, relative in zip(parents, children, relatives):
        key = (names[parent], names[child], orientation(relative))
        if key not in rows:
            rows[key] = [0, json.dumps(relative[:3].round(4).tolist(), separators=(",", ":"))]
        rows[key][0] += 1
    return counts, rows


def inventory(data: dict) -> Counter:
    return Counter(part_id(piece["part"]) for piece in data["pieces"])


def model_signature(data: dict) -> str:
    # Collapse copies whose part coordinates differ only by a global translation.
    pieces = data["pieces"]
    positions = np.array([piece["matrix"][3:12:4] for piece in pieces])
    relative = (positions - positions.min(axis=0)).round(2)
    rows = sorted((part_id(piece["part"]), piece["color"], tuple(at),
                   tuple(round(value, 3) for i, value in enumerate(piece["matrix"][:12]) if i % 4 != 3))
                  for piece, at in zip(pieces, relative))
    return sha256(json.dumps(rows).encode()).hexdigest()


def corpus_paths(data_root: Path):
    moc = data_root / "MOC"
    for name, root in (("omr", data_root / "omr/models"), ("moc", moc), ("cars", moc / "cars8")):
        for path in sorted(root.rglob("*")):
            if name == "moc" and path.is_relative_to(moc / "cars8"):
                continue
            if path.is_file() and path.suffix.lower() in MODEL_EXTENSIONS:
                yield name, path


def normalized_title(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def train(output: Path, data_root: Path, holdout: Path, holdout_terms: list[str]) -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, prefix=f".{output.name}.", delete=False) as temp:
        transient = Path(temp.name)
    engine = BrickGenNative(use_studio=False)
    try:
        target = engine.load_model(holdout)
        if not target.get("ok") or not target["pieces"]:
            raise ValueError(f"Cannot load holdout {holdout}: {target.get('error', 'empty model')}")
        target_bom = inventory(target)
        terms = tuple(filter(None, map(normalized_title, [holdout.stem, *holdout_terms])))
        report = {"holdout": holdout.name, "holdout_terms": holdout_terms, "sources": {},
                  "excluded": [], "skipped": []}
        seen = set()
        with closing(sqlite3.connect(transient)) as db:
            db.executescript(SCHEMA)
            db.execute("PRAGMA temp_store=MEMORY")
            for source, path in corpus_paths(data_root):
                stats = report["sources"].setdefault(source, dict(scanned=0, models=0, pieces=0, joints=0))
                stats["scanned"] += 1
                if path.resolve() == holdout.resolve() or any(term in normalized_title(path.stem) for term in terms):
                    report["excluded"].append(path.name)
                    continue
                data = engine.load_model(path)
                if not data.get("ok") or not data["pieces"]:
                    report["skipped"].append([source, path.name, data.get("error", "empty model")])
                    continue
                bom = inventory(data)
                # Catch closely related recolours and renamed variants as well as exact copies.
                if sum((bom & target_bom).values()) / sum((bom | target_bom).values()) >= 0.95:
                    report["excluded"].append(path.name)
                    continue
                signature = model_signature(data)
                if signature in seen:
                    continue
                seen.add(signature)
                counts, mates = model_rows(data)
                n, edges = data["n_pieces"], len(data["edges"])
                model = db.execute("INSERT INTO models(source,name,pieces,joints) VALUES (?,?,?,?)",
                                   (source, str(path.relative_to(data_root)), n, edges)).lastrowid
                db.executemany("INSERT INTO uses VALUES (?,?,?,?)",
                               ((model, part, color, count) for (part, color), count in counts.items()))
                db.executemany("INSERT INTO mates VALUES (?,?,?,?,?,?)",
                               ((model, *key, *value) for key, value in mates.items()))
                stats["models"] += 1
                stats["pieces"] += n
                stats["joints"] += edges
                if sum(s["models"] for s in report["sources"].values()) % 200 == 0:
                    db.commit()
                    print(f"Trained on {sum(s['models'] for s in report['sources'].values())} models", flush=True)
            if not seen:
                raise ValueError(f"No eligible training models in {data_root}")
            db.executescript("""
                INSERT INTO partner SELECT source,host,part,orientation,SUM(count),COUNT(*)
                FROM mates JOIN models ON models.id=mates.model GROUP BY source,host,part,orientation;
                INSERT INTO frequency SELECT source,part,SUM(count),COUNT(DISTINCT model)
                FROM uses JOIN models ON models.id=uses.model GROUP BY source,part;
                CREATE INDEX use_part ON uses(part);
                CREATE INDEX mate_part ON mates(part);
                CREATE INDEX partner_host ON partner(host,source);
                CREATE INDEX frequency_part ON frequency(part);
            """)
            with TECHNIQUES.open() as stream:
                notes = json.load(stream)
            db.executemany("INSERT INTO techniques VALUES (?,?,?,?,?)",
                           ((n["topic"], n["name"], n["source"], json.dumps(n["parts"]), n["evidence"])
                            for n in notes))
            report["distinct_parts"] = db.execute("SELECT COUNT(DISTINCT part) FROM frequency").fetchone()[0]
            report["learned_mate_patterns"] = db.execute(
                "SELECT COUNT(*) FROM (SELECT DISTINCT host,part,orientation FROM partner)").fetchone()[0]
            report["web_techniques"] = len(notes)
            db.execute("INSERT INTO metadata VALUES ('training',?)", (json.dumps(report),))
            db.commit()
        transient.replace(output)
        return report
    finally:
        engine.close()
        transient.unlink(missing_ok=True)


class UsageModel:
    """Smoothed directed part/host/orientation probabilities with domain backoff."""

    def __init__(self, path: Path, domain: str | None = None):
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        self.db.row_factory = sqlite3.Row
        self.domain = domain
        self.hosts = {}
        self.base = dict(self.db.execute("SELECT part,SUM(models) FROM frequency GROUP BY part"))
        self.total = sum(self.base.values()) + len(self.base) + 1

    def close(self):
        self.db.close()

    def host_counts(self, host: str) -> tuple[dict, float]:
        if host not in self.hosts:
            counts = defaultdict(float)
            for source, part, direction, models in self.db.execute(
                "SELECT source,part,orientation,models FROM partner WHERE host=?", (host,)
            ):
                counts[part, direction] += models * (3 if source == self.domain else 1)
            self.hosts[host] = (counts, sum(counts.values()))
        return self.hosts[host]

    def boost(self, host: str, part: str, direction: str) -> float:
        counts, total = self.host_counts(host)
        base = (self.base.get(part, 0) + 1) / self.total / 4
        posterior = (counts.get((part, direction), 0) + 20 * base) / (total + 20)
        return max(0.0, math.log(posterior / base))

    def explain(self, part: str, limit: int = 12) -> dict:
        return {
            "part": part,
            "sources": [dict(row) for row in self.db.execute(
                "SELECT source,count,models FROM frequency WHERE part=? ORDER BY models DESC", (part,))],
            "observed_colours": [dict(row) for row in self.db.execute("""
                SELECT color,COUNT(DISTINCT model) AS models FROM uses
                WHERE part=? GROUP BY color ORDER BY models DESC,color LIMIT ?
                """, (part, limit))],
            "attachments": [dict(row) for row in self.db.execute("""
                SELECT host,orientation,SUM(count) AS occurrences,COUNT(*) AS models,
                       MIN(name) AS example
                FROM mates JOIN models ON model=id WHERE part=?
                GROUP BY host,orientation ORDER BY models DESC,occurrences DESC,host LIMIT ?
                """, (part, limit))],
            "poses": [{**dict(row), "relative_transform": json.loads(row["relative_transform"])}
                      for row in self.db.execute("""
                SELECT host,orientation,source,name AS example,pose AS relative_transform
                FROM mates JOIN models ON model=id WHERE part=?
                ORDER BY count DESC,source,name,host LIMIT ?
                """, (part, limit))],
            "web_techniques": [{**dict(row), "parts": json.loads(row["parts"])}
                               for row in self.db.execute("SELECT * FROM techniques")
                               if part in json.loads(row["parts"])],
        }


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--db", type=Path, default=DEFAULT_DB)
    actions = cli.add_subparsers(dest="action", required=True)
    fit = actions.add_parser("train")
    fit.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    fit.add_argument("--holdout", type=Path, required=True)
    fit.add_argument("--exclude-title", action="append", default=[])
    explain = actions.add_parser("explain")
    explain.add_argument("part", nargs="?")
    actions.add_parser("report")
    args = cli.parse_args()
    if args.action == "train":
        result = train(args.db, args.data_root, args.holdout, args.exclude_title)
    else:
        with closing(UsageModel(args.db)) as model:
            if args.action == "report":
                result = json.loads(model.db.execute("SELECT value FROM metadata WHERE key='training'").fetchone()[0])
            elif args.part:
                result = model.explain(part_id(args.part))
                with closing(BrickGenNative(use_studio=False)) as engine:
                    bounds, has_mesh, connectors = engine.part_info(result["part"])
                    result["catalogue"] = {"local_bounds_ldu": bounds.tolist() if has_mesh else None,
                                            "native_connectors": connectors}
            else:
                result = [dict(row) for row in model.db.execute("SELECT * FROM techniques ORDER BY topic")]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
