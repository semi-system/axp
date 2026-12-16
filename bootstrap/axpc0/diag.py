"""Diagnostics: errors and warnings with fix-its.

Implements docs/spec/syntax.md §9 (diagnostics for common habits) and the
general diagnostic format used throughout M1 (PLAN.md §12.7). A Diagnostic
carries a stable code, a severity, a message, the source span it points
at, and an optional one-line fix-it.

Diagnostics are always rendered in a fixed order -- sorted by
(file, line, column, code) -- so output is deterministic
(docs/spec/determinism.md §1, rule 7).
"""

from dataclasses import dataclass
from enum import Enum


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, order=True)
class Position:
    """A 1-based source position."""
    line: int
    column: int

    def __str__(self):
        return "{}:{}".format(self.line, self.column)


@dataclass(frozen=True)
class Span:
    """A half-open source range, inclusive of `start`, exclusive of `end`."""
    file: str
    start: Position
    end: Position

    @staticmethod
    def point(file, line, column):
        pos = Position(line, column)
        return Span(file, pos, pos)


@dataclass(frozen=True)
class Diagnostic:
    code: str
    severity: Severity
    span: Span
    message: str
    fix_it: str = ""

    def sort_key(self):
        return (self.span.file, self.span.start.line, self.span.start.column, self.code)

    def render(self):
        loc = "{}:{}:{}".format(self.span.file, self.span.start.line, self.span.start.column)
        text = "{}: {}: {}: {}".format(loc, self.severity.value, self.code, self.message)
        if self.fix_it:
            text += "\n  fix-it: " + self.fix_it
        return text


class Diagnostics:
    """Collects diagnostics for one compilation unit.

    The lexer and parser keep going after an error (error recovery), so a
    single run usually reports several diagnostics; collecting them lets
    tests and the CLI see the whole list, sorted deterministically.
    """

    def __init__(self):
        self._items = []

    def error(self, code, span, message, fix_it=""):
        self._items.append(Diagnostic(code, Severity.ERROR, span, message, fix_it))

    def warning(self, code, span, message, fix_it=""):
        self._items.append(Diagnostic(code, Severity.WARNING, span, message, fix_it))

    def extend(self, other):
        self._items.extend(other._items)

    def has_errors(self):
        return any(d.severity is Severity.ERROR for d in self._items)

    def sorted(self):
        return sorted(self._items, key=Diagnostic.sort_key)

    def render_all(self):
        return "\n".join(d.render() for d in self.sorted())

    def __len__(self):
        return len(self._items)

    def __bool__(self):
        return bool(self._items)

    def __iter__(self):
        return iter(self.sorted())
