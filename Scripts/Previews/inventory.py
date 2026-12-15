"""Check preview declarations and ownership without evaluating any preview."""

from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess

from Scripts.release_verification import _mask_non_code, _project_file_paths

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SOURCE = "Modules/PokedexPreviewSupport/Scenarios.swift"


def declarations():
    project = json.loads(subprocess.check_output([
        "plutil", "-convert", "json", "-o", "-", ROOT / "Pokedex.xcodeproj/project.pbxproj"
    ]))
    paths = _project_file_paths(project)
    objects = project["objects"]
    targets = defaultdict(list)
    for target in objects.values():
        if target["isa"] != "PBXNativeTarget":
            continue
        for phase_id in target["buildPhases"]:
            phase = objects[phase_id]
            if phase["isa"] == "PBXSourcesBuildPhase":
                for item in phase["files"]:
                    ref = objects[item].get("fileRef")
                    entry = objects.get(ref, {})
                    path = entry["path"] if entry.get("sourceTree") == "SOURCE_ROOT" else paths.get(ref)
                    if path:
                        targets[path].append(target["name"])

    tracked = subprocess.check_output([
        "git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.swift"
    ], cwd=ROOT).decode().split("\0")
    for path in sorted(set(tracked) | set(targets)):
        if not path.endswith(".swift"):
            continue
        source = ROOT / path
        if source.resolve() != source or not source.is_relative_to(ROOT) or ".." in source.parts:
            raise ValueError(f"Invalid source path {path}")
        if not source.exists() and path not in targets:
            continue
        content = source.read_bytes()
        if b"#Preview" not in content and b"PreviewProvider" not in content:
            continue
        text = content.decode()
        lines = text.splitlines()
        code = _mask_non_code(text)
        for match in re.finditer(r"#Preview\b|\bPreviewProvider\b", code):
            line = code.count("\n", 0, match.start())
            yield (path, lines[line].strip(), ",".join(sorted(targets[path])) or "uncompiled",
                   hashlib.sha256(content).hexdigest())


def verify():
    with (HERE / "eligibility.tsv").open() as stream:
        records = list(csv.reader(stream, delimiter="\t"))[1:]
    if [tuple(row[:4]) for row in records] != list(declarations()):
        raise ValueError("Preview source or membership changed. Review eligibility before generation.")
    for path, _, owner, _, decision, issue, reason, retirement in records:
        if not all((issue, reason, retirement)) or decision not in {"include", "covered", "defer"}:
            raise ValueError(f"Missing preview disposition for {path}")
        if (decision == "include") != (path == SOURCE and owner == "PokedexPreviewSupport"):
            raise ValueError(f"Unexpected generator input {path}")
    return [row[1] for row in records if row[4] == "include"]


if __name__ == "__main__":
    print(verify())
