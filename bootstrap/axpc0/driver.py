"""`axp` command-line driver (PLAN.md §9 verification commands, M1/M2 subset).

Usage:
    python3 -m bootstrap.axpc0.driver parse FILE [--snippet]
    python3 -m bootstrap.axpc0.driver ast FILE [--snippet]
    python3 -m bootstrap.axpc0.driver diag FILE [--snippet]
    python3 -m bootstrap.axpc0.driver fmt FILE [--check] [--snippet]
    python3 -m bootstrap.axpc0.driver sema FILE          (M2: runs all six passes)
    python3 -m bootstrap.axpc0.driver layout FILE        (M2: prints struct/enum layouts)
    python3 -m bootstrap.axpc0.driver ir FILE            (M3: lowers to AXP-IR, prints the text format)
    python3 -m bootstrap.axpc0.driver run FILE           (M3: lowers and interprets; exit code is main()'s)
    python3 -m bootstrap.axpc0.driver build FILE -o OUT   (not yet: lands in M4)

Every subcommand exits 0 when there are no error-severity diagnostics
(warnings are fine) and 1 otherwise; a missing feature such as `build`
says so plainly and exits 2, never crashing or guessing
(RULE.md §5.1). `sema`, `layout`, `ir` and `run` do not accept
`--snippet`: Sema needs a real module (the six passes have nothing to
collect from a bag of loose statements). `run`'s own exit code *is*
the interpreted program's exit status, not a diagnostic status, so a
clean run can exit with any byte value -- that is the point of it.
"""

import argparse
import sys

from bootstrap.axpc0.ast import dump
from bootstrap.axpc0.diag import Diagnostics, Severity, Span
from bootstrap.axpc0.fmt import format_module
from bootstrap.axpc0.lexer import read_source
from bootstrap.axpc0.parser import parse as parse_source
from bootstrap.axpc0.sema import check_module
from bootstrap.axpc0.ir import interp as ir_interp
from bootstrap.axpc0.ir import textfmt as ir_textfmt
from bootstrap.axpc0.ir import verify as ir_verify
from bootstrap.axpc0.ir.lower import Lower, LowerError
from bootstrap.axpc0.ir.passes import const_fold, dce, simplify_cfg


def _parse_file(path, snippet_mode):
    diags = Diagnostics()
    text = read_source(path, diags)
    module = parse_source(text, path, diags, snippet_mode=snippet_mode)
    return module, diags


def _report(diags):
    for d in diags:
        print(d.render())
    return 1 if diags.has_errors() else 0


def cmd_parse(args):
    _, diags = _parse_file(args.file, args.snippet)
    status = _report(diags)
    if status == 0:
        print("{}: parsed cleanly".format(args.file))
    return status


def cmd_ast(args):
    module, diags = _parse_file(args.file, args.snippet)
    print(dump(module))
    return _report(diags)


def cmd_diag(args):
    _, diags = _parse_file(args.file, args.snippet)
    return _report(diags)


def cmd_fmt(args):
    module, diags = _parse_file(args.file, args.snippet)
    if diags.has_errors():
        _report(diags)
        return 1
    formatted = format_module(module)
    if args.check:
        with open(args.file, encoding="utf-8") as handle:
            current = handle.read()
        if current == formatted:
            return 0
        print("{}: not formatted; run `axp fmt {}` to fix".format(args.file, args.file))
        return 1
    with open(args.file, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(formatted)
    return 0


def cmd_sema(args):
    module, diags = _parse_file(args.file, snippet_mode=False)
    if diags.has_errors():
        return _report(diags)
    check_module(module, diags, args.file)
    status = _report(diags)
    if status == 0:
        print("{}: checked cleanly".format(args.file))
    return status


def format_layout_report(program):
    """Deterministic text report of every struct/enum layout (docs/spec
    layout.md), shared between `axp layout` and the `layout` test stage
    (tools/run_tests.py) so the two can never drift apart."""
    from bootstrap.axpc0 import layout as lay

    diags_sink = Diagnostics()
    lines = []
    for name in sorted(program.structs):
        s = program.structs[name]
        offsets = ", ".join("{}@{}".format(f.name, s.layout.offsets[f.name]) for f in s.fields)
        lines.append("struct {}: size={} align={} fields=[{}]".format(name, s.layout.size, s.layout.align, offsets))
        if s.is_soa:
            # A representative element count (4), printed to pin the
            # column layout (docs/spec/layout.md §5) in a golden test.
            soa = lay.soa_layout(s, 4, diags_sink, None)
            cols = ", ".join("{}@{}(x4)".format(f.name, soa.column_offset[f.name]) for f in s.fields)
            lines.append("  @soa[4]: align={} total_size={} columns=[{}]".format(soa.align, soa.total_size, cols))
    for name in sorted(program.enums):
        e = program.enums[name]
        if e.is_integer_enum:
            lines.append("enum {}: size={} align={} (integer enum)".format(name, e.layout.size, e.layout.align))
            continue
        variants = []
        for v in e.variants:
            voffsets = e.layout.variant_offsets.get(v.name, {})
            variants.append("{}[{}]".format(
                v.name, ", ".join("{}@{}".format(k, off) for k, off in sorted(voffsets.items()))))
        lines.append("enum {}: size={} align={} tag_size={} payload_offset={} payload_size={} variants=[{}]".format(
            name, e.layout.size, e.layout.align, e.layout.tag_size, e.layout.payload_offset,
            e.layout.payload_size, ", ".join(variants)))
    return "\n".join(lines)


def cmd_layout(args):
    module, diags = _parse_file(args.file, snippet_mode=False)
    if diags.has_errors():
        return _report(diags)
    program = check_module(module, diags, args.file)
    if diags.has_errors():
        return _report(diags)
    print(format_layout_report(program))
    return 0


def _lower_file(path):
    """Shared by `ir`/`run` and the `ir-interp` test stage: parse,
    check, and lower to IR. Returns `(module_or_None, diags)`; a
    `LowerError` (an unsupported M3 construct, RULE §5.1) is reported
    as a single error diagnostic rather than a traceback."""
    module, diags = _parse_file(path, snippet_mode=False)
    if diags.has_errors():
        return None, diags
    program = check_module(module, diags, path)
    if diags.has_errors():
        return None, diags
    try:
        ir_module = Lower(program).lower_module()
    except LowerError as exc:
        # M3's lowerer does not thread source spans through every
        # construct it rejects (RULE §5.1 just asks that it say so
        # plainly, not crash); point at the top of the file instead.
        diags.error("E0900", Span.point(path, 1, 1), str(exc))
        return None, diags
    for func in ir_module.functions:
        ir_verify.verify_function(func)  # after construction (ir.md §6)
        for pass_module in (simplify_cfg, const_fold, dce):
            if pass_module.run(func):
                ir_verify.verify_function(func)  # ... and after every pass that changed anything
    return ir_module, diags


def cmd_ir(args):
    module, diags = _lower_file(args.file)
    if module is None:
        return _report(diags)
    print(ir_textfmt.print_module(module), end="")
    return 0


def cmd_run(args):
    module, diags = _lower_file(args.file)
    if module is None:
        return _report(diags)
    stdout, code = ir_interp.run_program(module, "main")
    sys.stdout.buffer.write(stdout)
    return code


def cmd_build(args):
    print("'build' is not implemented yet; the native pipeline lands in M4 (PLAN.md §7)")
    return 2


def main(argv=None):
    parser = argparse.ArgumentParser(prog="axp", description="AXP bootstrap compiler driver")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_file_cmd(name, func, extra=None):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("--snippet", action="store_true",
                        help="parse in snippet mode (docs/spec/syntax.md §10)")
        if extra:
            extra(p)
        p.set_defaults(func=func)

    add_file_cmd("parse", cmd_parse)
    add_file_cmd("ast", cmd_ast)
    add_file_cmd("diag", cmd_diag)
    add_file_cmd("fmt", cmd_fmt, lambda p: p.add_argument("--check", action="store_true"))

    for name, func in (("sema", cmd_sema), ("layout", cmd_layout), ("ir", cmd_ir), ("run", cmd_run)):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.set_defaults(func=func)

    build = sub.add_parser("build")
    build.add_argument("file")
    build.add_argument("-o", "--out", required=False)
    build.set_defaults(func=cmd_build)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
