"""Coordinate proposal search, native verification and vehicle export."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from itertools import islice
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from car8.flatten import flatten, read
from forge.brick_sdk import ForgeClient, ForgeError
from vehicle_builder.spec import Brief
from vehicle_builder.synthesis import Candidate, Catalogue, combinations, propose


def recipe(candidates: tuple[Candidate, ...]) -> str:
    lines = []
    for candidate in candidates:
        lines.append(f"group {candidate.feature}")
        for i, piece in enumerate(candidate.pieces):
            at = " ".join(map(str, piece.position))
            rotation = " ".join(map(str, piece.rotation))
            lines.append(f"{candidate.feature}_{i} = place {piece.part} {at} [ {rotation} ] {piece.colour}")
    return "\n".join(lines) + "\n"


def native_run(bm: Path, ldraw: Path, args: list[str], work: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "BM_LDRAW_DIR": str(ldraw)}
    return subprocess.run([str(bm), *args], cwd=work, env=env, text=True,
                          capture_output=True, timeout=120)


def gates(text: str, wheel_volumes: int) -> dict:
    readings = {name: {"pass": status == "PASS", "suppressed": int(suppressed), "detail": detail}
                for name, status, suppressed, detail in re.findall(
                    r"^(\w+)\s+(?:hard|soft)\s+(PASS|FAIL)\s+faults\s+\d+\s+suppressed\s+(\d+)\s+(.*)$",
                    text, re.MULTILINE)}
    required = ("connected", "overlaps", "pivots", "keepout", "craft", "stability", "certify")
    if any(name not in readings or not readings[name]["pass"] for name in required):
        raise ValueError("native gate failed or missing: " + ", ".join(
            name for name in required if not readings.get(name, {}).get("pass")))
    if any(readings[name]["suppressed"] for name in ("connected", "overlaps")):
        raise ValueError("unexpected connectivity or overlap suppression")
    if readings["keepout"]["detail"] != f"{wheel_volumes} volumes":
        raise ValueError(f"expected {wheel_volumes} wheel keep-out volumes")
    return readings


def trial(brief: Brief, candidates: tuple[Candidate, ...], bm: Path, ldraw: Path, work: Path) -> dict:
    source = recipe(candidates)
    (work / "vehicle.car8").write_text(source)
    native_spec = {"chassis": brief.platform, "front": "none", "cabin": "none", "rear": "none",
                   "palette": brief.palette, "inlineRecipe": source}
    (work / "native.json").write_text(json.dumps(native_spec))
    build = native_run(bm, ldraw, ["car8", "build", "--spec", "native.json", "--out", "vehicle.mpd",
                                  "--bricklink", "parts.xml", "--check-colours", "--certify"], work)
    (work / "verification.txt").write_text(build.stdout + build.stderr)
    if build.returncode:
        result = {"accepted": False, "reason": "native placement rejected", "witness": build.stderr.strip()}
        match = re.search(r"\binline\.car8:(\d+):", build.stderr)
        if match:
            line = int(match[1])
            for candidate in candidates:
                if 2 <= line <= len(candidate.pieces) + 1:
                    result["failed_feature"] = candidate.feature
                    break
                line -= len(candidate.pieces) + 1
        return result

    if brief.part_limits:
        files, order = read(work / "vehicle.mpd")
        actual = Counter(part.lower().removesuffix(".dat") for part, *_ in flatten(files, order[0]))
        exceeded = {part: {"built": actual[part], "limit": limit} for part, limit in brief.part_limits.items()
                    if actual[part] > limit}
        if exceeded:
            return {"accepted": False, "reason": "assembled vehicle exceeds part limits", "witness": exceeded}

    # The native CLI publishes an advisory certification result at build time.
    # Export a standalone plan and require a complete certificate on that plan too.
    gate_error = None
    try:
        readings = gates(build.stdout, brief.wheel_volumes)
    except ValueError as exc:
        gate_error = str(exc)
        if gate_error != "native gate failed or missing: certify":
            return {"accepted": False, "reason": gate_error, "witness": build.stdout}

    plan = native_run(bm, ldraw, ["plan", "vehicle.mpd", "--out", "assembly-plan.json"], work)
    file = work / "assembly-plan.json"
    if plan.returncode or not file.exists():
        return {"accepted": False, "reason": "native planner failed", "witness": plan.stderr.strip()}
    data = json.loads(file.read_text())
    certificate = data["certificate"]
    executable = (data["complete"] and certificate["moves"] > 0
                  and certificate["moves"] == certificate["certified"]
                  and not any(certificate[key] for key in ("crossings", "floating", "flagged", "offAxis", "unjoined"))
                  and bool(re.search(r"^  strict\s+0\b", plan.stdout, re.MULTILINE)))
    if gate_error or not executable:
        blockers = [{key: move.get(key) for key in ("parts", "pieces", "flag", "blocker")}
                    for move in data["moves"] if not move["certified"]]
        return {"accepted": False, "reason": "incomplete assembly certificate",
                "certificate": certificate, "witness": blockers or plan.stdout}
    count = int(re.search(r"^built\s+(\d+) pieces", build.stdout, re.MULTILINE)[1])
    quantities = [int(item.findtext("MINQTY", "0")) for item in ElementTree.parse(work / "parts.xml").findall("ITEM")]
    if any(quantity <= 0 for quantity in quantities) or sum(quantities) != count:
        return {"accepted": False, "reason": "parts list does not match the built vehicle"}
    return {"accepted": True, "parts": count, "certificate": certificate, "gates": readings}


def build_vehicle(brief: Brief, out: Path, bm: Path, ldraw: Path) -> dict:
    out.mkdir(parents=True, exist_ok=False)
    report = {"version": 1, "brief": asdict(brief), "attempts": []}
    destination = out / "report.json"
    try:
        with ForgeClient(bm_bin=bm, ldraw_dir=ldraw) as forge:
            catalogue = Catalogue(forge, {part for part, limit in brief.part_limits.items() if not limit})
            proposals = [propose(feature, catalogue) for feature in brief.features]
        report["proposal_counts"] = {feature.name: len(options) for feature, options in zip(brief.features, proposals)}
        missing = [feature.name for feature, options in zip(brief.features, proposals) if not options]
        if missing:
            report.update(accepted=False, reason="no local part assembly in the requested bounds", features=missing)
            return report

        rejected_prefixes: set[tuple[int, ...]] = set()
        states = combinations(proposals, rejected_prefixes, brief.part_limits)
        for cost, indices, candidates in islice(states, brief.max_candidates):
            with TemporaryDirectory(prefix=".attempt-", dir=out) as temporary:
                directory = Path(temporary)
                try:
                    result = trial(brief, candidates, bm, ldraw, directory)
                except subprocess.TimeoutExpired as exc:
                    result = {"accepted": False, "reason": f"native operation timed out after {exc.timeout}s"}
                report["attempts"].append({"cost": cost, "features": {
                    c.feature: {"parts": [p.part for p in c.pieces], **c.metrics} for c in candidates
                }, **result})
                if "failed_feature" in result:
                    # The native placement failed before any later feature was
                    # installed. Other suffixes cannot repair that same prefix.
                    prefix_length = next(i for i, c in enumerate(candidates, 1) if c.feature == result["failed_feature"])
                    rejected_prefixes.add(indices[:prefix_length])
                if result["accepted"]:
                    for name in ("vehicle.mpd", "parts.xml", "assembly-plan.json", "vehicle.car8", "verification.txt"):
                        shutil.move(directory / name, out / name)
                    report.update(result)
                    return report
        reason = "no certified candidate in the search budget" if report["attempts"] else "part limits exclude every candidate"
        report.update(accepted=False, reason=reason)
        return report
    except (ForgeError, OSError, ValueError) as exc:
        report.update(accepted=False, reason=str(exc))
        return report
    finally:
        destination.write_text(json.dumps(report, indent=2) + "\n")
