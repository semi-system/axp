#!/usr/bin/env python3
"""Layered test runner for AXP (RULE.md §6, PLAN.md §9).

Stages run in order: repo, determinism, spec-examples, machine-model,
parse, parse-examples, fmt, diag, sema, layout, ir-interp, encode,
native, repro. A stage becomes active when its milestone lands; until
then it is reported as PENDING. The native and repro stages need Linux;
elsewhere they are reported as SKIPPED with a warning, never silently.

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
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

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
    ("parse-examples", "M1", False),
    ("fmt", "M1", False),
    ("diag", "M1", False),
    ("sema", "M2", False),
    ("layout", "M2", False),
    ("ir-interp", "M3", False),
    ("encode", "M4", False),
    ("native", "M4", True),
    ("repro", "M4", True),
    ("regalloc-stress", "M5", True),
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


TESTS_DIR = os.path.join(ROOT, "tests")


def _fixture_pairs(subdir, src_ext):
    base = os.path.join(TESTS_DIR, subdir)
    if not os.path.isdir(base):
        return []
    pairs = []
    for name in sorted(os.listdir(base)):
        if name.endswith(src_ext):
            pairs.append(os.path.join(base, name))
    return pairs


def stage_parse():
    """Golden AST tests: tests/parse/*.axp vs *.expected (M1)."""
    from bootstrap.axpc0.ast import dump
    from bootstrap.axpc0.diag import Diagnostics
    from bootstrap.axpc0.lexer import read_source
    from bootstrap.axpc0.parser import parse

    failures = 0
    count = 0
    for path in _fixture_pairs("parse", ".axp"):
        count += 1
        expected_path = path[:-len(".axp")] + ".expected"
        rel = os.path.relpath(path, ROOT)
        diags = Diagnostics()
        text = read_source(path, diags)
        # Diagnostics are rendered with a repo-relative path, not an
        # absolute host path, so golden files stay the same on every
        # machine (docs/spec/determinism.md).
        module = parse(text, rel, diags, snippet_mode=False)
        actual = dump(module)
        if diags.has_errors():
            failures += 1
            print("  {}: unexpected parse error(s):".format(rel))
            for d in diags:
                print("    " + d.render().replace("\n", "\n    "))
            continue
        if not os.path.isfile(expected_path):
            failures += 1
            print("  {}: missing {}".format(rel, os.path.relpath(expected_path, ROOT)))
            continue
        with open(expected_path, encoding="utf-8") as handle:
            expected = handle.read()
        if actual.rstrip("\n") != expected.rstrip("\n"):
            failures += 1
            print("  {}: AST does not match {}".format(
                rel, os.path.relpath(expected_path, ROOT)))
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


def _axp_sources_under(out_dir):
    if not os.path.isdir(out_dir):
        return []
    files = []
    for name in sorted(os.listdir(out_dir)):
        if name.endswith((".axp", ".axps")):
            files.append(os.path.join(out_dir, name))
    return files


def stage_parse_examples():
    """Every ```axp block extracted from the spec must parse (M1, the
    spec-drift check promised by docs/spec/syntax.md §10 and PLAN §8)."""
    from bootstrap.axpc0.diag import Diagnostics
    from bootstrap.axpc0.lexer import read_source
    from bootstrap.axpc0.parser import parse

    out_dir = os.path.join(ROOT, EXAMPLE_OUT)
    files = _axp_sources_under(out_dir)
    if not files:
        print("  no extracted examples found; run the spec-examples stage first")
        return FAIL
    failures = 0
    for path in files:
        snippet = path.endswith(".axps")
        rel = os.path.relpath(path, ROOT)
        diags = Diagnostics()
        text = read_source(path, diags)
        parse(text, rel, diags, snippet_mode=snippet)
        if diags.has_errors():
            failures += 1
            print("  {}: parse error(s):".format(rel))
            for d in diags:
                if d.severity.value == "error":
                    print("    " + d.render().replace("\n", "\n    "))
    print("  {} extracted example(s) checked".format(len(files)))
    return FAIL if failures else PASS


def _format_twice(path, snippet):
    from bootstrap.axpc0.diag import Diagnostics, Severity
    from bootstrap.axpc0.fmt import format_source

    with open(path, encoding="utf-8") as handle:
        original = handle.read()
    d1 = Diagnostics()
    out1 = format_source(original, path, d1, snippet_mode=snippet)
    if any(d.severity is Severity.ERROR for d in d1):
        return None, None  # not a fair idempotency subject; skip (see stage_fmt)
    d2 = Diagnostics()
    out2 = format_source(out1, path + " (reformatted)", d2, snippet_mode=snippet)
    return out1, out2


def stage_fmt():
    """`axp fmt` must be idempotent on every complete, error-free fixture
    (docs/spec/syntax.md §8; tests/parse, tests/fmt, and complete spec
    examples -- never .axps snippets, which are not meant to stand alone)."""
    paths = _fixture_pairs("parse", ".axp") + _fixture_pairs("fmt", ".axp")
    out_dir = os.path.join(ROOT, EXAMPLE_OUT)
    paths += [p for p in _axp_sources_under(out_dir) if p.endswith(".axp")]
    if not paths:
        print("  no fixtures found")
        return FAIL
    failures = 0
    skipped = 0
    for path in paths:
        out1, out2 = _format_twice(path, snippet=False)
        rel = os.path.relpath(path, ROOT)
        if out1 is None:
            skipped += 1
            continue
        if out1 != out2:
            failures += 1
            print("  {}: fmt is not idempotent".format(rel))
    print("  {} fixture(s) checked, {} skipped (parse errors)".format(len(paths) - skipped, skipped))
    return FAIL if failures else PASS


def stage_diag():
    """Golden diagnostic tests: tests/diag/*.axp vs *.expected (M1)."""
    from bootstrap.axpc0.diag import Diagnostics
    from bootstrap.axpc0.lexer import read_source
    from bootstrap.axpc0.parser import parse

    failures = 0
    count = 0
    for path in _fixture_pairs("diag", ".axp"):
        count += 1
        expected_path = path[:-len(".axp")] + ".expected"
        rel = os.path.relpath(path, ROOT)
        diags = Diagnostics()
        text = read_source(path, diags)
        parse(text, rel, diags, snippet_mode=False)
        actual = "\n".join(d.render() for d in diags)
        if not os.path.isfile(expected_path):
            failures += 1
            print("  {}: missing {}".format(rel, os.path.relpath(expected_path, ROOT)))
            continue
        with open(expected_path, encoding="utf-8") as handle:
            expected = handle.read()
        if actual.rstrip("\n") != expected.rstrip("\n"):
            failures += 1
            print("  {}: diagnostics do not match {}".format(
                rel, os.path.relpath(expected_path, ROOT)))
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


def stage_sema():
    """Golden Sema-diagnostic tests: tests/sema/*.axp vs *.expected (M2):
    the six passes (docs/spec/syntax.md §1.7), run end to end."""
    from bootstrap.axpc0.diag import Diagnostics
    from bootstrap.axpc0.lexer import read_source
    from bootstrap.axpc0.parser import parse
    from bootstrap.axpc0.sema import check_module

    failures = 0
    count = 0
    for path in _fixture_pairs("sema", ".axp"):
        count += 1
        expected_path = path[:-len(".axp")] + ".expected"
        rel = os.path.relpath(path, ROOT)
        diags = Diagnostics()
        text = read_source(path, diags)
        module = parse(text, rel, diags, snippet_mode=False)
        if not diags.has_errors():
            check_module(module, diags, rel)
        actual = "\n".join(d.render() for d in diags) if diags else rel + ": checked cleanly"
        if not os.path.isfile(expected_path):
            failures += 1
            print("  {}: missing {}".format(rel, os.path.relpath(expected_path, ROOT)))
            continue
        with open(expected_path, encoding="utf-8") as handle:
            expected = handle.read()
        if actual.rstrip("\n") != expected.rstrip("\n"):
            failures += 1
            print("  {}: diagnostics do not match {}".format(rel, os.path.relpath(expected_path, ROOT)))
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


def stage_layout():
    """Golden layout tests: tests/layout/*.axp vs *.expected (M2,
    docs/spec/layout.md): every fixture must be a valid program (no
    diagnostics), since layout is only meaningful once Sema accepts it."""
    from bootstrap.axpc0.diag import Diagnostics
    from bootstrap.axpc0.driver import format_layout_report
    from bootstrap.axpc0.lexer import read_source
    from bootstrap.axpc0.parser import parse
    from bootstrap.axpc0.sema import check_module

    failures = 0
    count = 0
    for path in _fixture_pairs("layout", ".axp"):
        count += 1
        expected_path = path[:-len(".axp")] + ".expected"
        rel = os.path.relpath(path, ROOT)
        diags = Diagnostics()
        text = read_source(path, diags)
        module = parse(text, rel, diags, snippet_mode=False)
        if diags.has_errors():
            failures += 1
            print("  {}: unexpected diagnostics:".format(rel))
            for d in diags:
                print("    " + d.render().replace("\n", "\n    "))
            continue
        program = check_module(module, diags, rel)
        if diags.has_errors():
            failures += 1
            print("  {}: unexpected Sema diagnostics:".format(rel))
            for d in diags:
                print("    " + d.render().replace("\n", "\n    "))
            continue
        actual = format_layout_report(program)
        if not os.path.isfile(expected_path):
            failures += 1
            print("  {}: missing {}".format(rel, os.path.relpath(expected_path, ROOT)))
            continue
        with open(expected_path, encoding="utf-8") as handle:
            expected = handle.read()
        if actual.rstrip("\n") != expected.rstrip("\n"):
            failures += 1
            print("  {}: layout does not match {}".format(rel, os.path.relpath(expected_path, ROOT)))
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


def stage_ir_interp():
    """tests/run/*.axp executed by the AXP-IR interpreter (M3, ir.md
    §7): "the reference implementation" every future native backend
    must match bit-for-bit (that cross-check becomes real once M4/M5
    exist; for now the interpreter's own output against `.expected`
    is the whole check). Also prints the lowered module's text format
    (ir.md §5) twice and requires the two texts to be byte-identical --
    the determinism half of "parses back to an identical in-memory
    form" that is checkable without the parser half (textfmt.py's
    module docstring explains why the parser itself is deferred)."""
    from bootstrap.axpc0.driver import _lower_file
    from bootstrap.axpc0.ir import interp as ir_interp
    from bootstrap.axpc0.ir import textfmt

    failures = 0
    count = 0
    for path in _fixture_pairs("run", ".axp"):
        count += 1
        expected_path = path[:-len(".axp")] + ".expected"
        rel = os.path.relpath(path, ROOT)
        module, diags, _module_path = _lower_file(path)
        if module is None:
            failures += 1
            print("  {}: unexpected diagnostics:".format(rel))
            for d in diags:
                print("    " + d.render().replace("\n", "\n    "))
            continue
        if textfmt.print_module(module) != textfmt.print_module(module):
            failures += 1
            print("  {}: printing the lowered IR twice gave different text".format(rel))
            continue
        try:
            stdout, code = ir_interp.run_program(module, "main")
        except ir_interp.InterpError as exc:
            failures += 1
            print("  {}: interpreter error: {}".format(rel, exc))
            continue
        actual = stdout.decode("utf-8", "replace") + "exit: {}\n".format(code)
        if not os.path.isfile(expected_path):
            failures += 1
            print("  {}: missing {}".format(rel, os.path.relpath(expected_path, ROOT)))
            continue
        with open(expected_path, encoding="utf-8") as handle:
            expected = handle.read()
        if actual.rstrip("\n") != expected.rstrip("\n"):
            failures += 1
            print("  {}: output does not match {}".format(rel, os.path.relpath(expected_path, ROOT)))
            print("    expected: {!r}".format(expected))
            print("    actual:   {!r}".format(actual))
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


def stage_encode():
    """Encoder golden bytes (M4, tests/encode/instructions.py): a pure
    byte-identity check against bytes once verified by hand against a
    real `objdump` disassembly (see that file's own docstring and the
    M4 decision log in PROGRESS.md) -- deliberately not re-invoking
    objdump here, so this stage needs nothing beyond Python itself."""
    from tests.encode.instructions import cases

    expected_path = os.path.join(TESTS_DIR, "encode", "instructions.expected")
    if not os.path.isfile(expected_path):
        print("  missing " + os.path.relpath(expected_path, ROOT))
        return FAIL
    with open(expected_path, encoding="utf-8") as handle:
        expected_lines = handle.read().rstrip("\n").split("\n")

    failures = 0
    actual_lines = []
    for name, data in cases():
        actual_lines.append("{}: {}".format(name, data.hex()))
    if len(actual_lines) != len(expected_lines):
        print("  {} case(s) produced, {} expected".format(len(actual_lines), len(expected_lines)))
        failures += 1
    for i, (actual, expect) in enumerate(zip(actual_lines, expected_lines)):
        if actual != expect:
            failures += 1
            print("  case {}: {!r} != expected {!r}".format(i, actual, expect))
    print("  {} instruction(s) checked".format(len(actual_lines)))
    return FAIL if failures else PASS


def _build_native(path, regalloc_limit=None):
    """Shared by `native`/`repro`/`regalloc-stress`: the same pipeline
    `axp build` runs, in-process (no subprocess) so these stages can
    run anywhere `run_tests.py` does. Returns `elf_bytes`, or raises
    on a lowering or codegen error (the caller decides how to report
    that). `regalloc_limit` is `regalloc-stress`'s own knob (see
    `stage_regalloc_stress`); `native`/`repro` never pass it, so they
    always exercise the real, unconstrained register-allocated tier
    (`codegen_ssa.py`), which is `link_module`'s default now."""
    from bootstrap.axpc0.driver import _lower_file
    from bootstrap.axpc0.target.x86_64 import link as x86_link

    module, diags, module_path = _lower_file(path)
    if module is None:
        raise RuntimeError("\n".join(d.render() for d in diags))
    return x86_link.link_module(module, module_path, regalloc_limit=regalloc_limit)


def _run_native_fixtures(regalloc_limit=None):
    """Shared by `native` and `regalloc-stress`: build every
    tests/run/*.axp fixture to a real ELF64 executable and run it,
    differentially checked against the exact same `.expected` the
    `ir-interp` stage already uses (PLAN §8: "differential test
    native <-> IR interpreter cho moi test"). Returns `(failures,
    count)`."""
    import stat
    import subprocess
    import tempfile

    failures = 0
    count = 0
    for path in _fixture_pairs("run", ".axp"):
        count += 1
        expected_path = path[:-len(".axp")] + ".expected"
        rel = os.path.relpath(path, ROOT)
        try:
            elf_bytes = _build_native(path, regalloc_limit=regalloc_limit)
        except Exception as exc:
            failures += 1
            print("  {}: build failed: {}".format(rel, exc))
            continue
        with tempfile.NamedTemporaryFile(delete=False, dir=os.path.join(ROOT, "build")) as handle:
            handle.write(elf_bytes)
            exe_path = handle.name
        try:
            os.chmod(exe_path, os.stat(exe_path).st_mode | stat.S_IEXEC)
            result = subprocess.run([exe_path], capture_output=True, timeout=10)
        finally:
            os.remove(exe_path)
        actual = result.stdout.decode("utf-8", "replace") + "exit: {}\n".format(result.returncode)
        if not os.path.isfile(expected_path):
            failures += 1
            print("  {}: missing {}".format(rel, os.path.relpath(expected_path, ROOT)))
            continue
        with open(expected_path, encoding="utf-8") as handle:
            expected = handle.read()
        if actual.rstrip("\n") != expected.rstrip("\n"):
            failures += 1
            print("  {}: native output does not match {}".format(rel, os.path.relpath(expected_path, ROOT)))
            print("    expected: {!r}".format(expected))
            print("    actual:   {!r}".format(actual))
    return failures, count


def stage_native():
    failures, count = _run_native_fixtures()
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


def stage_regalloc_stress():
    """Re-runs every tests/run/*.axp fixture with the register-
    allocated tier's pools forced down to just a few entries each
    (PLAN's M5 risk notes: ordinary fixtures rarely have more than
    5-6 values live at once, so without this, spilling, the
    cycle-break path in `parallel_copy.py`, and fixed-register
    contention around `div`/`shift`/`syscall`/`call` go almost
    entirely unexercised)."""
    total_failures = 0
    total_count = 0
    for limit in (1, 2, 3, 4):
        failures, count = _run_native_fixtures(regalloc_limit=limit)
        print("  --regalloc-limit={}: {} fixture(s) checked, {} failure(s)".format(limit, count, failures))
        total_failures += failures
        total_count += count
    print("  {} total run(s) checked across {} limits".format(total_count, 4))
    return FAIL if total_failures else PASS


def stage_repro():
    """Two in-process builds of the same tests/run/*.axp must produce
    byte-identical ELF files (determinism.md): no `set` iteration, no
    `id()`-ordered maps and no timestamps anywhere in `codegen.py`/
    `link.py`/`elf/writer.py`. The `repro-x86_64` CI job runs this
    stage under two different `PYTHONHASHSEED` values, which is the
    half of this check an in-process double-build cannot cover by
    itself."""
    failures = 0
    count = 0
    for path in _fixture_pairs("run", ".axp"):
        count += 1
        rel = os.path.relpath(path, ROOT)
        try:
            first = _build_native(path)
            second = _build_native(path)
        except Exception as exc:
            failures += 1
            print("  {}: build failed: {}".format(rel, exc))
            continue
        if first != second:
            failures += 1
            print("  {}: two builds produced different bytes ({} vs {} bytes)".format(
                rel, len(first), len(second)))
    print("  {} fixture(s) checked".format(count))
    return FAIL if failures else PASS


HANDLERS = {
    "repo": stage_repo,
    "determinism": stage_determinism,
    "spec-examples": stage_spec_examples,
    "machine-model": stage_machine_model,
    "parse": stage_parse,
    "parse-examples": stage_parse_examples,
    "fmt": stage_fmt,
    "diag": stage_diag,
    "sema": stage_sema,
    "layout": stage_layout,
    "ir-interp": stage_ir_interp,
    "encode": stage_encode,
    "native": stage_native,
    "repro": stage_repro,
    "regalloc-stress": stage_regalloc_stress,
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
