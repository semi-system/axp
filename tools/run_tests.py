#!/usr/bin/env python3
"""Layered test runner for AXP (RULE.md §6, PLAN.md §9).

Stages run in order: repo, determinism, spec-examples, machine-model,
parse, diag, sema, layout, ir-interp, encode, native, repro. A stage becomes active when its
milestone lands; until then it is reported as PENDING. The native and
repro stages need Linux; elsewhere they are reported as SKIPPED with a
warning, never silently.

Usage:
    python3 tools/run_tests.py                 # all stages
    python3 tools/run_tests.py --stage repo    # one stage (repeatable)
"""

import argparse
import os
import platform
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REQUIRED_FILES = [
    "PLAN.md",
    "RULE.md",
    "PROGRESS.md",
    "README.md",
    ".github/workflows/ci.yml",
    "tools/run_tests.py",
    "tools/bench.py",
    "tools/check_commits.py",
    "tools/cpu_probe.py",
]

SPEC_DOCS = [
    "syntax", "types", "semantics", "memory", "layout", "abi", "ir", "elf",
    "altinstr", "determinism", "asm", "aliasing", "attributes", "mitigations",
    "bench", "machine-model", "prelude",
]
REQUIRED_FILES += ["docs/spec/{}.md".format(name) for name in SPEC_DOCS]

MACHINE_DIR = "bootstrap/axpc0/target/x86_64/machine"
MACHINE_TARGETS = ["skylake", "icelake", "sapphirerapids", "zen3", "zen4", "zen5"]
REQUIRED_FILES += ["{}/{}.json".format(MACHINE_DIR, name) for name in ["schema"] + MACHINE_TARGETS]

# Documents whose ```axp blocks are parse tests (docs/spec/syntax.md §10).
EXAMPLE_SOURCES = ["PLAN.md", "README.md"] + ["docs/spec/{}.md".format(name) for name in SPEC_DOCS]
EXAMPLE_OUT = os.path.join("build", "spec_examples")

# (stage name, milestone that activates it, needs Linux)
STAGES = [
    ("repo", "M0", False),
    ("determinism", "M0", False),
    ("spec-examples", "M0", False),
    ("machine-model", "M0", False),
    ("parse", "M1", False),
    ("diag", "M1", False),
    ("sema", "M2", False),
    ("layout", "M2", False),
    ("ir-interp", "M3", False),
    ("encode", "M4", False),
    ("native", "M4", True),
    ("repro", "M4", True),
]

PASS, FAIL, PENDING, SKIPPED = "PASS", "FAIL", "PENDING", "SKIPPED"


def is_linux():
    return platform.system() == "Linux"


def stage_repo():
    """Every file the rules depend on must exist."""
    missing = [p for p in REQUIRED_FILES if not os.path.isfile(os.path.join(ROOT, p))]
    for path in missing:
        print("  missing: " + path)
    return FAIL if missing else PASS


# Iterating a set (or frozenset) leaks hash order into output (PLAN §5).
SET_ITERATION = re.compile(r"\bfor\b[^\n#]*\bin\s+(frozenset|set)\s*\(")


def python_sources(subdir):
    base = os.path.join(ROOT, subdir)
    if not os.path.isdir(base):
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".py"):
                found.append(os.path.join(dirpath, name))
    return found


def stage_determinism():
    """Lint bootstrap sources for patterns that break reproducible output."""
    failures = 0
    for path in python_sources("bootstrap"):
        with open(path, encoding="utf-8") as handle:
            for lineno, line in enumerate(handle, start=1):
                if SET_ITERATION.search(line):
                    failures += 1
                    rel = os.path.relpath(path, ROOT)
                    print("  {}:{}: iterating a set; use sorted(...) or a dict".format(rel, lineno))
    return FAIL if failures else PASS


def extract_axp_blocks(text):
    """Return the bodies of ```axp fenced blocks, or raise ValueError on an unclosed fence."""
    blocks = []
    current = None
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if current is None:
            if stripped == "```axp":
                current = (lineno, [])
        elif stripped == "```":
            blocks.append(current)
            current = None
        else:
            current[1].append(line)
    if current is not None:
        raise ValueError("unclosed ```axp fence opened at line {}".format(current[0]))
    return [(start, "\n".join(lines) + "\n") for start, lines in blocks]


def is_complete_file(body):
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        return stripped.startswith("module ")
    return False


def stage_spec_examples():
    """Extract every ```axp block into build/spec_examples (parsed from M1)."""
    out_dir = os.path.join(ROOT, EXAMPLE_OUT)
    os.makedirs(out_dir, exist_ok=True)
    for name in sorted(os.listdir(out_dir)):
        if name.endswith((".axp", ".axps")):
            os.remove(os.path.join(out_dir, name))
    failures = 0
    files = snippets = 0
    for rel in EXAMPLE_SOURCES:
        path = os.path.join(ROOT, rel)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        try:
            blocks = extract_axp_blocks(text)
        except ValueError as exc:
            print("  {}: {}".format(rel, exc))
            failures += 1
            continue
        stem = rel.replace("/", "_").replace(".md", "")
        for index, (start, body) in enumerate(blocks, start=1):
            if not body.strip():
                print("  {}:{}: empty axp block".format(rel, start))
                failures += 1
                continue
            complete = is_complete_file(body)
            ext = ".axp" if complete else ".axps"
            target = os.path.join(out_dir, "{}-{:03d}{}".format(stem, index, ext))
            with open(target, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("// extracted from {}:{}\n".format(rel, start))
                handle.write(body)
            if complete:
                files += 1
            else:
                snippets += 1
    print("  extracted {} complete file(s) and {} snippet(s) into {}".format(
        files, snippets, EXAMPLE_OUT.replace(os.sep, "/")))
    print("  parsing them is enabled by the parse stage (M1)")
    return FAIL if failures else PASS


# Minimal JSON Schema subset (type, enum, required, properties,
# additionalProperties: false, items, local $ref) — stdlib only (RULE §5.1).
def _type_ok(value, name):
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    raise ValueError("unsupported schema type: " + name)


def validate(value, schema, root, path, errors):
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError("only local $ref is supported: " + ref)
        target = root
        for part in ref[2:].split("/"):
            target = target[part]
        validate(value, target, root, path, errors)
        return
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, name) for name in names):
            errors.append("{}: expected {}, got {!r}".format(path, "/".join(names), value))
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append("{}: {!r} not in {}".format(path, value, schema["enum"]))
        return
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append("{}: missing required key '{}'".format(path, key))
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append("{}: unexpected key '{}'".format(path, key))
        for key in props:
            if key in value:
                validate(value[key], props[key], root, "{}.{}".format(path, key), errors)
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate(item, schema["items"], root, "{}[{}]".format(path, index), errors)


def stage_machine_model():
    """Validate target machine-model files against schema.json (docs/spec/machine-model.md)."""
    import json
    base = os.path.join(ROOT, MACHINE_DIR)
    try:
        with open(os.path.join(base, "schema.json"), encoding="utf-8") as handle:
            schema = json.load(handle)
    except (OSError, ValueError) as exc:
        print("  cannot load schema.json: {}".format(exc))
        return FAIL
    failures = 0
    for name in MACHINE_TARGETS:
        path = os.path.join(base, name + ".json")
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            print("  {}.json: {}".format(name, exc))
            failures += 1
            continue
        errors = []
        validate(data, schema, schema, name, errors)
        if data.get("name") != name:
            errors.append("{}: 'name' must equal the file name".format(name))
        for error in errors:
            print("  " + error)
        failures += len(errors)
    print("  {} target file(s) checked".format(len(MACHINE_TARGETS)))
    return FAIL if failures else PASS


def stage_pending():
    return PENDING


HANDLERS = {
    "repo": stage_repo,
    "determinism": stage_determinism,
    "spec-examples": stage_spec_examples,
    "machine-model": stage_machine_model,
}


def main():
    parser = argparse.ArgumentParser(description="AXP layered test runner")
    parser.add_argument("--stage", action="append", default=[],
                        help="run only this stage (repeatable)")
    args = parser.parse_args()

    known = [name for name, _, _ in STAGES]
    for name in args.stage:
        if name not in known:
            print("unknown stage: {} (known: {})".format(name, ", ".join(known)), file=sys.stderr)
            return 2

    results = []
    for name, milestone, needs_linux in STAGES:
        if args.stage and name not in args.stage:
            continue
        print("[{}] (from {})".format(name, milestone))
        if needs_linux and not is_linux():
            print("  WARNING: needs Linux to run ELF binaries; use CI or WSL")
            status = SKIPPED
        else:
            status = HANDLERS.get(name, stage_pending)()
        print("  -> " + status)
        results.append((name, status))

    print()
    for name, status in results:
        print("{:<12} {}".format(name, status))
    failed = [name for name, status in results if status == FAIL]
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
