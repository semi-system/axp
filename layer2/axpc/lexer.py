"""Source text -> list of (kind, value, line) tokens."""
import re

from .errors import CompileError

_TOKEN = re.compile(r"""
      (?P<space>[ \t\r\n]+)
    | (?P<comment>//[^\n]*|\#[^\n]*|/\*.*?\*/)
    | (?P<float>\d+\.\d+(?:[eE][+-]?\d+)?)
    | (?P<int>0x[0-9A-Fa-f]+|\d+)
    | (?P<var>\$[A-Za-z_]\w*)
    | (?P<name>[A-Za-z_]\w*)
    | (?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
    | (?P<punct><<=|>>=|=>|==|!=|<=|>=|&&|\|\||<<|>>|\+=|-=|\*=|/=|%=|\.=|\+\+|--
               |[-+*/%.<>=!&|^~(){},;:\[\]])
""", re.VERBOSE | re.DOTALL)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"', "'": "'", "$": "$"}


def _unquote(text):
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), "\\" + m.group(1)),
                  text[1:-1], flags=re.DOTALL)


def tokenize(text, source="<input>"):
    tokens, position, line = [], 0, 1
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            raise CompileError(f"unexpected character {text[position]!r}", line, source)
        kind, value = match.lastgroup, match.group()
        if kind == "int":
            tokens.append((kind, int(value, 0), line))
        elif kind == "float":
            tokens.append((kind, float(value), line))
        elif kind == "var":
            tokens.append((kind, value[1:], line))
        elif kind == "string":
            tokens.append((kind, _unquote(value), line))
        elif kind in ("name", "punct"):
            tokens.append((kind, value, line))
        line += value.count("\n")
        position = match.end()
    tokens.append(("eof", None, line))
    return tokens
