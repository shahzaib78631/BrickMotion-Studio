"""Placement and carrier evidence shared by the construction atlas and its model catalog."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
import sqlite3
import zlib

import numpy as np

from .part_knowledge import part_id

PART_FORMS = {
    "slotted-grille": frozenset({"2412a", "2412b", "15561"}),
    "cheese-slope": frozenset({"54200", "50746", "85984"}),
    "sideways-bracket": frozenset({"99780", "99781", "36840", "36841", "99206", "99207", "44728"}),
}
MOTIONS = {"revolute", "prismatic", "cylindrical", "spherical", "flexible"}

MODEL_SCHEMA = """
CREATE TABLE model_catalog(id INTEGER PRIMARY KEY, source TEXT NOT NULL, name TEXT UNIQUE NOT NULL,
    training INTEGER NOT NULL, pieces INTEGER NOT NULL, joints INTEGER NOT NULL, geometry BLOB NOT NULL);
CREATE TABLE model_parts(part TEXT, model INTEGER, placements INTEGER, PRIMARY KEY(part,model));
CREATE TABLE part_forms(part TEXT, form TEXT, PRIMARY KEY(part,form));
CREATE TABLE catalog_interfaces(carrier TEXT, member TEXT, role TEXT, joint_kind TEXT,
    occurrences INTEGER, models INTEGER, sample_model INTEGER, sample_edge INTEGER, carrier_index INTEGER,
    PRIMARY KEY(carrier,member,role,joint_kind));
CREATE INDEX interfaces_by_member ON catalog_interfaces(member,carrier,role,joint_kind);
CREATE TABLE motif_parts(part TEXT, motif INTEGER, PRIMARY KEY(part,motif));
CREATE TABLE motif_roles(role TEXT, motif INTEGER, PRIMARY KEY(role,motif));
CREATE TABLE motif_interfaces(motif INTEGER, carrier TEXT, member TEXT, role TEXT, joint_kind TEXT, location TEXT,
    PRIMARY KEY(motif,carrier,member,role,joint_kind,location));
"""


class ModelEvidence:
    def __init__(self, data: dict):
        self.data = data
        self.names = [part_id(piece["part"]) for piece in data["pieces"]]
        self.poses = np.array([piece["matrix"] for piece in data["pieces"]], dtype=float).reshape(-1, 4, 4)
        self.inverse = np.linalg.pinv(self.poses)
        graph = [dict() for _ in self.names]
        if len(data["edges"]) != len(data["edge_details"]):
            raise ValueError("Native joint metadata does not match the connector graph")
        for i, (a, b, *_rest) in enumerate(data["edges"]):
            graph[a][b] = graph[b][a] = i
        self.neighbors = graph
        if data["edges"]:
            pairs = np.array(data["edges"], dtype=float)[:, :2].astype(np.intp)
            a, b = pairs.T
            cos = np.einsum("ij,ij->i", self.poses[a, :3, 1], self.poses[b, :3, 1])
            lengths = np.linalg.norm(self.poses[a, :3, 1], axis=1) * np.linalg.norm(self.poses[b, :3, 1], axis=1)
            cos /= np.maximum(lengths, 1e-9)
            self.roles = np.select([cos >= 0.985, cos <= -0.985, abs(cos) < 0.05],
                                   ["aligned", "inverted-mount", "sideways-mount"], default="oblique-mount").tolist()
        else:
            self.roles = []
        self.has_aligned_neighbor = [any(self.roles[i] == "aligned" for i in row.values()) for row in graph]

    def tags_for(self, carrier: int, edge: int) -> list[str]:
        role = self.roles[edge]
        native = self.data["edge_details"][edge]
        tags = [role]
        if native["kind"] in MOTIONS:
            tags.append("articulated-interface")
        if self.data["edges"][edge][2] > 1:
            tags.append("multi-mate-interface")
        if role != "aligned" and self.has_aligned_neighbor[carrier]:
            tags.append("direction-change-carrier")
        return tags

    @staticmethod
    def motif_links(payload: dict):
        members = payload["source_placement_indices"]
        for carrier, anchor in zip(payload["source_anchor_indices"], payload["anchors"]):
            for i in anchor[3]:
                yield carrier, members[i], "boundary"
        for i, j in payload["joints"]:
            yield members[i], members[j], "internal"
            yield members[j], members[i], "internal"

    def interface(self, carrier: int, member: int, edge: int) -> dict:
        a, b, mates, grip = self.data["edges"][edge]
        if {carrier, member} != {a, b}:
            raise ValueError("Placements are not the endpoints of the reported mate")
        relative = self.inverse[carrier] @ self.poses[member]
        cosine = np.dot(self.poses[carrier, :3, 1], self.poses[member, :3, 1]) / (
            max(np.linalg.norm(self.poses[carrier, :3, 1]) * np.linalg.norm(self.poses[member, :3, 1]), 1e-9))
        return {
            "carrier_index": carrier, "member_index": member,
            "carrier_part": self.names[carrier], "member_part": self.names[member],
            "carrier_in_model_frame": self.poses[carrier].tolist(),
            "member_in_model_frame": self.poses[member].tolist(),
            "member_in_carrier_frame": relative.tolist(),
            "up_axis_angle_degrees": math.degrees(math.acos(float(np.clip(cosine, -1, 1)))),
            "native_edge": [a, b], "mates": mates, "engagement_ldu": grip,
            "joint": self.data["edge_details"][edge],
            "inferred_tags": self.tags_for(carrier, edge),
        }


def save_model(db: sqlite3.Connection, name: str, source: str, train: bool, evidence: ModelEvidence) -> int:
    data = evidence.data
    stored = {key: data[key] for key in ("pieces", "edges", "edge_details", "groups", "submodels")}
    model = db.execute("INSERT INTO model_catalog VALUES (NULL,?,?,?,?,?,?)",
                       (source, name, train, len(evidence.names), len(evidence.roles),
                        zlib.compress(json.dumps(stored, separators=(",", ":")).encode(), level=2))).lastrowid
    db.executemany("INSERT INTO model_parts VALUES (?,?,?)",
                   ((part, model, count) for part, count in Counter(evidence.names).items()))
    entries = defaultdict(list)
    for edge, (a, b, *_rest) in enumerate(data["edges"]):
        kind = data["edge_details"][edge]["kind"]
        for carrier, member in ((a, b), (b, a)):
            for tag in evidence.tags_for(carrier, edge):
                entries[evidence.names[carrier], evidence.names[member], tag, kind].append((edge, carrier))
    db.executemany("""INSERT INTO catalog_interfaces VALUES (?,?,?,?,?,1,?,?,?)
        ON CONFLICT DO UPDATE SET occurrences=occurrences+excluded.occurrences,models=models+1""",
                  ((*key, len(occurrences), model, *occurrences[0]) for key, occurrences in entries.items()))
    return model
