"""Learn reusable connected construction patches from the BrickMotion CAD corpus."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import blake2s
import json
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
import zlib

import numpy as np

from .native import BrickGenNative, ROOT
from .part_catalog import LIBRARY
from .part_knowledge import DEFAULT_DATA, DEFAULT_DB, corpus_paths, part_id
from .technique_metadata import MODEL_SCHEMA, PART_FORMS, ModelEvidence, save_model

DEFAULT_ATLAS = ROOT / ".cache/brickgen/technique-atlas.sqlite"
WEB_GUIDE = ROOT / "python/knowledge/construction-techniques.json"
FAMILIES = {
    "curve": r"curved|macaroni|barrel|dome|windscreen|bowed",
    "slope": r"\bslope\b|sloped|bevel",
    "arch": r"\barch\b|archway|mudguard",
    "wedge": r"\bwedge\b|cut corner|cut.*degree|triangular",
    "offset": r"centre stud|center stud|\bstuds? offset\b|\bjumper\b|\bheadlight\b",
    "snot": r"\bbracket\b|studs? on (?:the )?side|side studs?|\bheadlight\b",
}
TOPICS = (*FAMILIES, "angle", "roof", "slotted-grille", "cheese-slope")
BUILDING = re.compile(r"castle|blacksmith|temple|house|hotel|cottage|museum|town hall|\btower\b|cabin|station|church|village|modular|bookshop|library|street|diner|pagoda|roof", re.I)
SCHEMA = """
CREATE TABLE catalogue(part TEXT PRIMARY KEY, title TEXT, topics TEXT);
CREATE TABLE motifs(id INTEGER PRIMARY KEY, signature TEXT UNIQUE, domain TEXT, model TEXT, size INTEGER,
                    width REAL, height REAL, depth REAL, diversity INTEGER, payload BLOB);
CREATE TABLE tags(topic TEXT, motif INTEGER, PRIMARY KEY(topic,motif));
CREATE TABLE sightings(motif INTEGER, model TEXT, PRIMARY KEY(motif,model));
CREATE TABLE anchors(part TEXT, motif INTEGER, PRIMARY KEY(part,motif));
CREATE TABLE vocab(topic TEXT, part TEXT, examples INTEGER, PRIMARY KEY(topic,part));
CREATE TABLE notes(topic TEXT, name TEXT, source TEXT, explanation TEXT);
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
"""


def library_parts(root: Path = LIBRARY) -> dict[str, tuple[str, tuple[str, ...]]]:
    rules = {name: re.compile(regex, re.I) for name, regex in FAMILIES.items()}
    result = {}
    for path in sorted((root / "parts").glob("*.dat")):
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            title = stream.readline().strip().removeprefix("0 ")
        key = path.stem.lower()
        tags = [name for name, pattern in rules.items() if pattern.search(title)]
        tags.extend(form for form, members in PART_FORMS.items() if form in TOPICS and key in members)
        result[key] = (title, tuple(tags))
    return result


def connected_patch(seed: int, graph: list[set[int]], distances: np.ndarray,
                    size: int, allowed: np.ndarray) -> list[int]:
    seen = {seed}
    frontier = graph[seed].copy()
    while frontier and len(seen) < size:
        node = min(frontier, key=lambda i: (distances[i], i))
        frontier.remove(node)
        if not allowed[node]:
            continue
        seen.add(node)
        frontier.update(graph[node] - seen)
    return sorted(seen)


def rounded_matrices(matrices: np.ndarray, rows: list[int], origin: np.ndarray) -> list:
    local = matrices[rows, :3].copy()
    local[:, :, 3] -= origin
    return local.round(4).tolist()


def patches(data: dict, labels: dict, architecture: bool):
    pieces = data["pieces"]
    if len(pieces) < 4 or not data["edges"]:
        return
    names = [part_id(p["part"]) for p in pieces]
    labels_by_node = [set(labels.get(name, ("", ()))[1]) for name in names]
    poses = np.array([p["matrix"] for p in pieces]).reshape(-1, 4, 4)
    bounds = np.array([p["bbox"] for p in pieces])
    centers = (bounds[:, :3] + bounds[:, 3:]) / 2
    graph: list[set[int]] = [set() for _ in pieces]
    for a, b, *_ in data["edges"]:
        graph[a].add(b)
        graph[b].add(a)
    # Detect rotations in the native model rather than trusting a name like “hinge.”
    rotations = poses[:, :3, :3]
    non_right = ((np.abs(rotations) > 0.03) & (np.abs(rotations) < 0.97)).any(axis=(1, 2))
    model_height = max(1, float(np.ptp(centers[:, 1])))
    roof_line = centers[:, 1].min() + model_height * 0.45
    anchors = defaultdict(list)
    for i, node_labels in enumerate(labels_by_node):
        if non_right[i] and any(not non_right[j] for j in graph[i]):
            node_labels.add("angle")
        roof_path = any(re.search(r"roof|ridge|eaves|gable", path, re.I) for path in pieces[i]["path"])
        if roof_path or (architecture and centers[i, 1] < roof_line and
                         ("slope" in node_labels or non_right[i])):
            node_labels.add("roof")
        for topic in node_labels:
            if graph[i]:
                anchors[topic].append(i)
    windows = {}
    for topic, nodes in anchors.items():
        # Keep different spatial examples and families while controlling repeated rows of the same shutter.
        sample = {}
        for i in nodes:
            box = tuple(np.floor(centers[i] / 36).astype(int))
            sample.setdefault((box, names[i]), i)
        seeds = list(sample.values())
        if len(seeds) > 24:
            seeds = [seeds[i] for i in np.linspace(0, len(seeds) - 1, 24, dtype=int)]
        for seed in seeds:
            distances = np.linalg.norm(centers - centers[seed], axis=1)
            for size, reach in ((5, 52), (11, 85), (18, 118)):
                local = tuple(connected_patch(seed, graph, distances, size, distances <= reach))
                if len(local) >= 4:
                    windows.setdefault(local, set()).add(topic)
    for local, topics in windows.items():
        member = set(local)
        links = [(i, j) for i in local for j in sorted(graph[i]) if j in member and i < j]
        outer = Counter(j for i in local for j in graph[i] if j not in member)
        ports = sorted(outer, key=lambda i: (-outer[i], i))
        ints = {i: n for n, i in enumerate(local)}
        rows = list(local)
        origin = bounds[rows, :3].min(axis=0)
        dimensions = (bounds[rows, 3:].max(axis=0) - origin).round(2)
        mats = rounded_matrices(poses, rows, origin)
        anchor_mats = rounded_matrices(poses, ports, origin)
        pose_keys = sorted((names[i], np.rint(np.array(m).ravel() * 20).astype(int).tolist())
                           for i, m in zip(local, mats))
        anchor_keys = sorted((names[i], np.rint(np.array(m).ravel() * 20).astype(int).tolist())
                             for i, m in zip(ports, anchor_mats))
        key = blake2s(json.dumps([pose_keys, anchor_keys], separators=(",", ":")).encode(), digest_size=16).hexdigest()
        payload = {
            "pieces": [[names[i], pieces[i]["color"], m] for i, m in zip(local, mats)],
            "joints": [[ints[i], ints[j]] for i, j in links],
            "anchors": [[names[i], pieces[i]["color"], m, sorted(ints[j] for j in graph[i] & member)]
                        for i, m in zip(ports, anchor_mats)],
            "source_placement_indices": rows,
            "source_anchor_indices": ports,
            "origin_in_model": origin.tolist(),
            "steps": [pieces[i]["step"] for i in local],
        }
        yield key, topics, dimensions, payload


def build(atlas: Path, data_root: Path, knowledge: Path, holdouts: list[str]) -> dict:
    atlas.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=atlas.parent, prefix=f".{atlas.name}.", delete=False) as temp:
        scratch = Path(temp.name)
    report = {"models": Counter(), "catalog_models": Counter(), "catalog_placements": 0, "catalog_joints": 0,
              "holdouts": holdouts, "observations": Counter(), "unreadable": []}
    try:
        with closing(sqlite3.connect(knowledge.resolve().as_uri() + "?mode=ro", uri=True)) as prior:
            manifest = set(prior.execute("SELECT source,name FROM models"))
        titles = {}
        index_path = data_root / "omr/index.jsonl"
        if index_path.is_file():
            for row in index_path.read_text().splitlines():
                item = json.loads(row)
                titles[item["number"]] = item["name"]
        labels = library_parts()
        with closing(sqlite3.connect(scratch)) as db, closing(BrickGenNative(use_studio=False, with_metadata=True)) as engine:
            db.executescript(SCHEMA + MODEL_SCHEMA)
            db.executemany("INSERT INTO catalogue VALUES (?,?,?)", ((p, title, json.dumps(tags))
                           for p, (title, tags) in labels.items()))
            db.executemany("INSERT INTO part_forms VALUES (?,?)",
                           ((part, form) for form, parts in PART_FORMS.items() for part in sorted(parts)))
            terms = tuple(term.casefold() for term in holdouts if term)
            for domain, path in corpus_paths(data_root):
                name = str(path.relative_to(data_root))
                eligible = (domain, name) in manifest and not any(term in name.casefold() for term in terms)
                data = engine.load_model(path, detailed=True)
                if not data.get("ok") or not data["pieces"]:
                    report["unreadable"].append({"name": name, "error": data.get("error", "empty model")})
                    continue
                evidence = ModelEvidence(data)
                model = save_model(db, name, domain, eligible, evidence)
                report["catalog_models"][domain] += 1
                report["catalog_placements"] += len(evidence.names)
                report["catalog_joints"] += len(evidence.roles)
                if sum(report["catalog_models"].values()) % 200 == 0:
                    db.commit()
                    print(f"Indexed {sum(report['catalog_models'].values())} models", flush=True)
                if not eligible:
                    continue
                report["models"][domain] += 1
                title = titles.get(Path(name).parent.name, name)
                for key, topics, dims, payload in patches(data, labels, bool(BUILDING.search(title))):
                    parts = {p[0] for p in payload["pieces"]}
                    payload["source_model_id"] = model
                    cursor = db.execute("INSERT OR IGNORE INTO motifs VALUES (NULL,?,?,?,?,?,?,?,?,?)",
                                        (key, domain, name, len(payload["pieces"]), *map(float, dims), len(parts),
                                         zlib.compress(json.dumps(payload, separators=(",", ":")).encode(), level=2)))
                    motif = cursor.lastrowid if cursor.rowcount else db.execute(
                        "SELECT id FROM motifs WHERE signature=?", (key,)).fetchone()[0]
                    if cursor.rowcount:
                        db.executemany("INSERT OR IGNORE INTO anchors VALUES (?,?)",
                                       ((part, motif) for part, *_ in payload["anchors"]))
                        db.executemany("INSERT INTO motif_parts VALUES (?,?)", ((part, motif) for part in sorted(parts)))
                        links = set()
                        for carrier, member, location in evidence.motif_links(payload):
                            edge = evidence.neighbors[carrier][member]
                            kind = data["edge_details"][edge]["kind"]
                            links.update((evidence.names[carrier], evidence.names[member], role, kind, location)
                                         for role in evidence.tags_for(carrier, edge))
                        db.executemany("INSERT INTO motif_interfaces VALUES (?,?,?,?,?,?)",
                                       ((motif, *link) for link in sorted(links)))
                        db.executemany("INSERT INTO motif_roles VALUES (?,?)",
                                       ((role, motif) for role in sorted({link[2] for link in links})))
                    db.execute("INSERT OR IGNORE INTO sightings VALUES (?,?)", (motif, name))
                    for topic in sorted(topics):
                        report["observations"][topic] += 1
                        if db.execute("INSERT OR IGNORE INTO tags VALUES (?,?)", (topic, motif)).rowcount:
                            db.executemany("INSERT INTO vocab VALUES (?,?,1) ON CONFLICT DO UPDATE SET examples=examples+1",
                                           ((topic, part) for part in sorted(parts)))
            notes = json.loads(WEB_GUIDE.read_text())
            db.executemany("INSERT INTO notes VALUES (?,?,?,?)", ((r["topic"], r["name"], r["source"], r["explanation"])
                           for r in notes))
            report["catalogue_entries"] = len(labels)
            report["notes"] = len(notes)
            report["unique_motifs"] = db.execute("SELECT COUNT(*) FROM motifs").fetchone()[0]
            report["families"] = dict(db.execute("SELECT topic,COUNT(*) FROM tags GROUP BY topic"))
            report["motif_carrier_pairs"] = dict(db.execute("""SELECT location,COUNT(*) FROM
                (SELECT DISTINCT location,motif,carrier,member FROM motif_interfaces) GROUP BY location"""))
            report["carrier_patterns"] = db.execute("SELECT COUNT(*) FROM catalog_interfaces").fetchone()[0]
            if not report["unique_motifs"]:
                raise ValueError("No connected construction examples found")
            db.execute("INSERT INTO metadata VALUES ('training',?)", (json.dumps(report),))
            db.commit()
        scratch.replace(atlas)
        return report
    finally:
        scratch.unlink(missing_ok=True)


class TechniqueAtlas:
    def __init__(self, path: Path = DEFAULT_ATLAS):
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        self.db.row_factory = sqlite3.Row
        self.model_evidence = lru_cache(maxsize=8)(self._load_model_evidence)

    def close(self):
        self.model_evidence.cache_clear()
        self.db.close()

    def vocabulary(self, topic: str) -> dict[str, int]:
        return dict(self.db.execute("SELECT part,examples FROM vocab WHERE topic=?", (topic,)))

    def examples(self, topic: str, size: tuple[float, float, float] | None = None, limit: int = 12,
                 hosts: tuple[str, ...] = (), *, part: str | None = None, carrier: str | None = None,
                 role: str | None = None, kind: str | None = None, location: str | None = None,
                 details: bool = False) -> list[dict]:
        rank = "m.diversity DESC,m.size DESC"
        params = [topic]
        filters = []
        if hosts:
            marks = ",".join("?" for _ in hosts)
            filters.append(f"AND EXISTS (SELECT 1 FROM anchors WHERE motif=m.id AND part IN ({marks}))")
            params.extend(hosts)
        if carrier or role or kind or location:
            fields = [("carrier", carrier), ("member", part), ("role", role), ("joint_kind", kind),
                      ("location", location)]
            match = "".join(f" AND i.{field}=?" for field, value in fields if value is not None)
            filters.append(f"AND EXISTS (SELECT 1 FROM motif_interfaces i WHERE i.motif=m.id {match})")
            params.extend(value for _, value in fields if value is not None)
        elif part:
            filters.append("AND EXISTS (SELECT 1 FROM motif_parts WHERE motif=m.id AND part=?)")
            params.append(part)
        if size is not None:
            rank = "abs(m.width-?)+abs(m.height-?)+abs(m.depth-?), m.diversity DESC"
            params.extend(size)
        rows = self.db.execute(f"""SELECT m.*, (SELECT COUNT(*) FROM sightings WHERE motif=m.id) AS sources
            FROM tags t JOIN motifs m ON m.id=t.motif WHERE t.topic=? {' '.join(filters)}
            ORDER BY {rank},m.id LIMIT ?""", (*params, limit))
        results = [{**{k: r[k] for k in r.keys() if k != "payload"}, **json.loads(zlib.decompress(r["payload"]))} for r in rows]
        if details:
            for example in results:
                if "source_model_id" not in example:
                    raise ValueError("Rebuild the technique atlas to see carrier and orientation details")
                evidence = self.model_evidence(example["source_model_id"])
                links = {"boundary": [], "internal": []}
                roles = set()
                for carrier_idx, member_idx, relation in evidence.motif_links(example):
                    link = evidence.interface(carrier_idx, member_idx, evidence.neighbors[carrier_idx][member_idx])
                    links[relation].append(link)
                    roles.update(link["inferred_tags"])
                example["boundary_interfaces"] = links["boundary"]
                example["internal_interfaces"] = links["internal"]
                example["structural_tags"] = sorted(roles)
        return results

    def _load_model_evidence(self, model: int) -> ModelEvidence:
        geometry = self.db.execute("SELECT geometry FROM model_catalog WHERE id=?", (model,)).fetchone()
        return ModelEvidence(json.loads(zlib.decompress(geometry["geometry"])))

    def models(self, part: str | None, source: str | None, limit: int) -> list[dict]:
        fields = "m.id,m.source,m.name,m.training,m.pieces,m.joints"
        match = ""
        arguments = []
        if part:
            fields += ",p.placements"
            match = "JOIN model_parts p ON p.model=m.id AND p.part=?"
            arguments.append(part)
        return [dict(row) for row in self.db.execute(f"""SELECT {fields} FROM model_catalog m {match}
            WHERE (? IS NULL OR m.source=?) ORDER BY m.name LIMIT ?""", (*arguments, source, source, limit))]

    def model(self, name: str, part: str | None = None) -> dict:
        row = self.db.execute("SELECT id,source,name,training,pieces,joints FROM model_catalog WHERE name=?", (name,)).fetchone()
        if row is None:
            raise ValueError(f"No indexed model with path {name!r}")
        evidence = self.model_evidence(row["id"])
        chosen = range(len(evidence.names)) if part is None else [i for i, name in enumerate(evidence.names) if name == part]
        return {**dict(row), "placements": [
            {"index": i, **evidence.data["pieces"][i], "attachments": [
                evidence.interface(i, j, edge) for j, edge in evidence.neighbors[i].items()]}
            for i in chosen]}

    def interfaces(self, carrier: str | None, part: str | None, role: str | None, kind: str | None,
                   limit: int = 12) -> list[dict]:
        qualifiers = [("carrier", carrier), ("member", part), ("role", role), ("joint_kind", kind)]
        where = "".join(f" AND {field}=?" for field, value in qualifiers if value is not None)
        args = [value for _, value in qualifiers if value is not None]
        rows = self.db.execute(f"""SELECT i.*,m.name,m.source,m.training FROM catalog_interfaces i
            JOIN model_catalog m ON m.id=i.sample_model WHERE 1=1 {where}
            ORDER BY i.models DESC,i.occurrences DESC,i.carrier,i.member,i.role,i.joint_kind LIMIT ?""", (*args, limit))
        found = []
        for row in rows:
            evidence = self.model_evidence(row["sample_model"])
            a, b, *_rest = evidence.data["edges"][row["sample_edge"]]
            carrier_index = row["carrier_index"]
            member = b if a == carrier_index else a
            found.append({**dict(row), "example": evidence.interface(carrier_index, member, row["sample_edge"])})
        return found

    def part(self, part: str, limit: int) -> dict:
        entry = self.db.execute("SELECT * FROM catalogue WHERE part=?", (part,)).fetchone()
        result = dict(entry) if entry else {"part": part, "title": None, "topics": "[]"}
        result["topics"] = json.loads(result["topics"])
        result["exact_forms"] = [row[0] for row in self.db.execute("SELECT form FROM part_forms WHERE part=?", (part,))]
        result["observations"] = [dict(row) for row in self.db.execute("""
            SELECT m.source,COUNT(*) AS models,SUM(p.placements) AS placements
            FROM model_parts p JOIN model_catalog m ON m.id=p.model WHERE p.part=? GROUP BY m.source
            """, (part,))]
        result["as_member"] = self.interfaces(None, part, None, None, limit)
        result["as_carrier"] = self.interfaces(part, None, None, None, limit)
        return result


def add_interface_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--part", type=part_id, help="exact member LDraw ID when filtering a joint")
    parser.add_argument("--carrier", type=part_id, help="exact carrier LDraw ID")
    parser.add_argument("--role", help="inferred directional interface tag, such as sideways-mount")
    parser.add_argument("--joint-kind", help="native joint kind, such as fixed or revolute")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, default=DEFAULT_ATLAS)
    sub = parser.add_subparsers(dest="action", required=True)
    train = sub.add_parser("train")
    train.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    train.add_argument("--knowledge", type=Path, default=DEFAULT_DB)
    train.add_argument("--holdout", action="append", default=[])
    sub.add_parser("report")
    query = sub.add_parser("query", description="Retrieve learned motifs by part, carrier or attachment role.")
    query.add_argument("topic", choices=TOPICS)
    query.add_argument("--size", type=float, nargs=3)
    query.add_argument("--limit", type=int, default=8)
    query.add_argument("--compact", action="store_true", help="omit expanded per-anchor joint metadata")
    query.add_argument("--location", choices=("boundary", "internal"), help="limit attachment matching to one location")
    add_interface_filters(query)
    interfaces = sub.add_parser("interfaces", help="query exact attachment patterns across the catalog")
    add_interface_filters(interfaces)
    interfaces.add_argument("--limit", type=int, default=8)
    part = sub.add_parser("part", help="explain exact part forms and observed uses")
    part.add_argument("part", type=part_id)
    part.add_argument("--limit", type=int, default=5)
    models = sub.add_parser("models", help="list indexed source models, including catalog-only holdouts")
    models.add_argument("--part", type=part_id)
    models.add_argument("--source", choices=("omr", "moc", "cars"))
    models.add_argument("--limit", type=int, default=20)
    model = sub.add_parser("model", help="inspect exact placements and 3D joints in one source model")
    model.add_argument("name", help="relative source path from the models command")
    model.add_argument("--part", type=part_id)
    args = parser.parse_args()
    if args.action == "train":
        result = build(args.atlas, args.data_root, args.knowledge, args.holdout)
    else:
        if getattr(args, "limit", 1) < 1:
            parser.error("--limit must be positive")
        try:
            with closing(TechniqueAtlas(args.atlas)) as atlas:
                if args.action == "report":
                    result = json.loads(atlas.db.execute("SELECT value FROM metadata WHERE key='training'").fetchone()[0])
                elif args.action == "query":
                    result = {"examples": atlas.examples(args.topic, args.size, args.limit, part=args.part,
                                                          carrier=args.carrier, role=args.role, kind=args.joint_kind,
                                                          location=args.location, details=not args.compact),
                              "notes": [dict(r) for r in atlas.db.execute("SELECT * FROM notes WHERE topic=?", (args.topic,))]}
                elif args.action == "interfaces":
                    result = atlas.interfaces(args.carrier, args.part, args.role, args.joint_kind, args.limit)
                elif args.action == "part":
                    result = atlas.part(args.part, args.limit)
                elif args.action == "models":
                    result = atlas.models(args.part, args.source, args.limit)
                else:
                    result = atlas.model(args.name, args.part)
        except ValueError as exc:
            parser.error(str(exc))
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc) and "no such column: i.location" not in str(exc):
                raise
            parser.error("Rebuild the technique atlas before querying catalog metadata")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
