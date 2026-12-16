"""`axp` command-line driver (PLAN.md §9 verification commands, M1 subset).

Usage:
    python3 -m bootstrap.axpc0.driver parse FILE [--snippet]
    python3 -m bootstrap.axpc0.driver ast FILE [--snippet]
    python3 -m bootstrap.axpc0.driver diag FILE [--snippet]
    python3 -m bootstrap.axpc0.driver fmt FILE [--check] [--snippet]
    python3 -m bootstrap.axpc0.driver build FILE -o OUT   (not yet: lands in M4)

Every subcommand exits 0 when there are no error-severity diagnostics
(warnings are fine) and 1 otherwise; a missing feature such as `build`
says so plainly and exits 2, never crashing or guessing
(RULE.md §5.1).
"""

import argparse
import sys

from bootstrap.axpc0.ast import dump
from bootstrap.axpc0.diag import Diagnostics, Severity
from bootstrap.axpc0.fmt import format_module
from bootstrap.axpc0.lexer import read_source
from bootstrap.axpc0.parser import parse as parse_source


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

    build = sub.add_parser("build")
    build.add_argument("file")
    build.add_argument("-o", "--out", required=False)
    build.set_defaults(func=cmd_build)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
