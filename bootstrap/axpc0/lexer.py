"""Lexer: source text to tokens.

Implements docs/spec/syntax.md §2 (lexical structure): source encoding,
whitespace and comments, identifiers and variables, keywords (reserved
and contextual), literals, and operators and punctuation -- including
the forbidden tokens from other languages (`->`, `::`, `&&`, `||`, `!`,
`..`, `#[`, `\\`), each recovered into a valid token so the parser can
keep going and report one clear diagnostic instead of a cascade.

Design notes (implementation choices, not language rules):
  * Identifiers accept the common superset [A-Za-z_][A-Za-z0-9_]*, a
    harmless relaxation of the stricter EBNF ("_" must be followed by a
    letter); a lone "_" is still the wildcard.
  * `.` is lexed as part of a number only when a digit follows it
    immediately (so `5.foo()` tokenizes as INT_LIT "5", DOT, IDENT "foo";
    a trailing "1." with nothing valid after it is diagnosed by the
    parser's postfix-dot handling, since only there do we know whether an
    identifier follows, docs/spec/syntax.md §7.2).
  * A bare "." immediately followed by a digit (`.5`) is unambiguous: no
    valid token in this grammar has that shape, so the lexer corrects it
    in place into a FLOAT_LIT with an implicit leading zero.
"""

from dataclasses import dataclass
from enum import Enum, auto

from bootstrap.axpc0.diag import Position, Span

ENCODING_ERROR = "E0003"
BOM_ERROR = "E0004"
UNTERMINATED_ERROR = "E0001"
UNTERMINATED_COMMENT = "E0002"
BAD_ESCAPE = "E0005"
BAD_NUMBER = "E0006"
DOUBLE_UNDERSCORE = "E0018"
BAD_CHAR_CONTENT = "E0007"

FORBIDDEN_ARROW = "E0010"
FORBIDDEN_SCOPE = "E0011"
FORBIDDEN_BACKSLASH = "E0012"
FORBIDDEN_AND = "E0013"
FORBIDDEN_OR = "E0014"
FORBIDDEN_NOT = "E0015"
FORBIDDEN_RANGE_DOTS = "E0016"
FORBIDDEN_ATTR_HASH = "E0017"

STRING_INTERPOLATION_HABIT = "W0001"

UTF8_BOM = b"\xef\xbb\xbf"


class TokenKind(Enum):
    EOF = auto()
    IDENT = auto()
    VAR_NAME = auto()
    UNDERSCORE = auto()
    INT_LIT = auto()
    FLOAT_LIT = auto()
    CHAR_LIT = auto()
    STRING_LIT = auto()

    # Reserved keywords (docs/spec/syntax.md §2.4) -- each its own kind, so
    # a grammar rule expecting a plain identifier naturally rejects one of
    # these (its kind is not IDENT) with a clear "reserved word" message.
    KW_MODULE = auto()
    KW_USE = auto()
    KW_FUNCTION = auto()
    KW_RETURN = auto()
    KW_LET = auto()
    KW_VAR = auto()
    KW_CONST = auto()
    KW_STATIC = auto()
    KW_STRUCT = auto()
    KW_ENUM = auto()
    KW_INTERFACE = auto()
    KW_PRIVATE = auto()
    KW_IF = auto()
    KW_ELSE = auto()
    KW_WHILE = auto()
    KW_LOOP = auto()
    KW_FOR = auto()
    KW_IN = auto()
    KW_BREAK = auto()
    KW_CONTINUE = auto()
    KW_MATCH = auto()
    KW_IS = auto()
    KW_AS = auto()
    KW_AND = auto()
    KW_OR = auto()
    KW_NOT = auto()
    KW_DEFER = auto()
    KW_ERRDEFER = auto()
    KW_USING = auto()
    KW_TRY = auto()
    KW_CATCH = auto()
    KW_NULL = auto()
    KW_TRUE = auto()
    KW_FALSE = auto()
    KW_ASM = auto()

    # Punctuation and operators (docs/spec/syntax.md §2.6).
    DOT = auto()
    QUESTION = auto()     # ?
    QDOT = auto()        # ?.
    QQ = auto()           # ??
    COLON = auto()
    SEMI = auto()
    COMMA = auto()
    AT = auto()
    LPAREN = auto()
    RPAREN = auto()
    LBRACKET = auto()
    RBRACKET = auto()
    LBRACE = auto()
    RBRACE = auto()
    LANGLE = auto()        # <
    RANGLE = auto()        # >
    LE = auto()
    GE = auto()
    EQ = auto()            # =
    EQEQ = auto()          # ==
    NE = auto()            # !=
    FAT_ARROW = auto()     # =>
    PLUS = auto()
    MINUS = auto()
    STAR = auto()
    SLASH = auto()
    PERCENT = auto()
    PLUS_WRAP = auto()     # +%
    MINUS_WRAP = auto()    # -%
    STAR_WRAP = auto()     # *%
    PLUS_SAT = auto()      # +|
    MINUS_SAT = auto()     # -|
    AMP = auto()
    PIPE = auto()
    CARET = auto()
    TILDE = auto()
    SHL = auto()
    SHR = auto()
    PLUS_EQ = auto()
    MINUS_EQ = auto()
    STAR_EQ = auto()
    SLASH_EQ = auto()
    PERCENT_EQ = auto()
    AMP_EQ = auto()
    PIPE_EQ = auto()
    CARET_EQ = auto()
    SHL_EQ = auto()
    SHR_EQ = auto()
    PLUS_WRAP_EQ = auto()
    MINUS_WRAP_EQ = auto()
    STAR_WRAP_EQ = auto()
    ELLIPSIS = auto()      # ... (only valid in @extern("C") parameter lists; the parser checks that)


KEYWORDS = {
    "module": TokenKind.KW_MODULE,
    "use": TokenKind.KW_USE,
    "function": TokenKind.KW_FUNCTION,
    "return": TokenKind.KW_RETURN,
    "let": TokenKind.KW_LET,
    "var": TokenKind.KW_VAR,
    "const": TokenKind.KW_CONST,
    "static": TokenKind.KW_STATIC,
    "struct": TokenKind.KW_STRUCT,
    "enum": TokenKind.KW_ENUM,
    "interface": TokenKind.KW_INTERFACE,
    "private": TokenKind.KW_PRIVATE,
    "if": TokenKind.KW_IF,
    "else": TokenKind.KW_ELSE,
    "while": TokenKind.KW_WHILE,
    "loop": TokenKind.KW_LOOP,
    "for": TokenKind.KW_FOR,
    "in": TokenKind.KW_IN,
    "break": TokenKind.KW_BREAK,
    "continue": TokenKind.KW_CONTINUE,
    "match": TokenKind.KW_MATCH,
    "is": TokenKind.KW_IS,
    "as": TokenKind.KW_AS,
    "and": TokenKind.KW_AND,
    "or": TokenKind.KW_OR,
    "not": TokenKind.KW_NOT,
    "defer": TokenKind.KW_DEFER,
    "errdefer": TokenKind.KW_ERRDEFER,
    "using": TokenKind.KW_USING,
    "try": TokenKind.KW_TRY,
    "catch": TokenKind.KW_CATCH,
    "null": TokenKind.KW_NULL,
    "true": TokenKind.KW_TRUE,
    "false": TokenKind.KW_FALSE,
    "asm": TokenKind.KW_ASM,
}

# Contextual keywords (docs/spec/syntax.md §2.4) are lexed as plain IDENT;
# the parser checks token.text at the specific grammar points listed there.
CONTEXTUAL_KEYWORDS = frozenset(
    ["to", "until", "step", "temp", "become", "volatile", "parallel", "never"]
)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"', "'": "'"}

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_BIN_DIGITS = frozenset("01")
_OCT_DIGITS = frozenset("01234567")

# Three-character tokens, checked before anything shorter.
_PUNCT_3 = [
    ("<<=", TokenKind.SHL_EQ), (">>=", TokenKind.SHR_EQ),
    ("+%=", TokenKind.PLUS_WRAP_EQ), ("-%=", TokenKind.MINUS_WRAP_EQ), ("*%=", TokenKind.STAR_WRAP_EQ),
    ("...", TokenKind.ELLIPSIS),
]
# Two-character tokens that are valid AXP operators. The forbidden ones
# (`->`, `::`, `&&`, `||`) and `#[` are handled separately in `_lex_punct`,
# before this table is consulted.
_PUNCT_2 = [
    ("+%", TokenKind.PLUS_WRAP), ("-%", TokenKind.MINUS_WRAP), ("*%", TokenKind.STAR_WRAP),
    ("+|", TokenKind.PLUS_SAT), ("-|", TokenKind.MINUS_SAT),
    ("==", TokenKind.EQEQ), ("!=", TokenKind.NE), ("<=", TokenKind.LE), (">=", TokenKind.GE),
    ("<<", TokenKind.SHL), (">>", TokenKind.SHR),
    ("+=", TokenKind.PLUS_EQ), ("-=", TokenKind.MINUS_EQ), ("*=", TokenKind.STAR_EQ),
    ("/=", TokenKind.SLASH_EQ), ("%=", TokenKind.PERCENT_EQ),
    ("&=", TokenKind.AMP_EQ), ("|=", TokenKind.PIPE_EQ), ("^=", TokenKind.CARET_EQ),
    ("?.", TokenKind.QDOT), ("??", TokenKind.QQ), ("=>", TokenKind.FAT_ARROW),
]
_PUNCT_1 = {
    "+": TokenKind.PLUS, "-": TokenKind.MINUS, "*": TokenKind.STAR, "/": TokenKind.SLASH,
    "%": TokenKind.PERCENT, "&": TokenKind.AMP, "|": TokenKind.PIPE, "^": TokenKind.CARET,
    "~": TokenKind.TILDE, "<": TokenKind.LANGLE, ">": TokenKind.RANGLE, "=": TokenKind.EQ,
    ".": TokenKind.DOT, ":": TokenKind.COLON, ";": TokenKind.SEMI, ",": TokenKind.COMMA,
    "@": TokenKind.AT, "?": TokenKind.QUESTION, "(": TokenKind.LPAREN, ")": TokenKind.RPAREN,
    "[": TokenKind.LBRACKET, "]": TokenKind.RBRACKET, "{": TokenKind.LBRACE, "}": TokenKind.RBRACE,
}

# Two-character habits from other languages, each mapped to the AXP token
# that keeps parsing on track after the diagnostic is reported.
_FORBIDDEN_TWO = {
    "->": (FORBIDDEN_ARROW, TokenKind.DOT, ".", "use '.' for field and method access"),
    "::": (FORBIDDEN_SCOPE, TokenKind.DOT, ".", "use '.' for namespaced access, e.g. Shape.Circle"),
    "&&": (FORBIDDEN_AND, TokenKind.KW_AND, "and", "use 'and'"),
    "||": (FORBIDDEN_OR, TokenKind.KW_OR, "or", "use 'or'"),
}


@dataclass
class Token:
    kind: TokenKind
    text: str
    span: Span
    int_value: int = None
    float_value: float = None
    # Decoded literal content for CHAR_LIT (one byte) and STRING_LIT (a
    # byte string); string content is the AXP `zstring` payload.
    bytes_value: bytes = None


def read_source(path, diags):
    """Read a source file: detect a BOM, decode UTF-8, normalise newlines.

    Returns the decoded text (BOM stripped, CRLF/CR normalised to LF),
    pushing diagnostics into `diags` for a BOM or invalid UTF-8 rather
    than raising (docs/spec/syntax.md §2.1).
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw.startswith(UTF8_BOM):
        diags.error(BOM_ERROR, Span.point(path, 1, 1),
                    "a UTF-8 byte-order mark is not allowed at the start of a source file")
        raw = raw[len(UTF8_BOM):]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        diags.error(ENCODING_ERROR, Span.point(path, 1, 1),
                    "source file is not valid UTF-8: " + str(exc))
        text = raw.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def _is_ident_start(ch):
    return bool(ch) and ch.isascii() and (ch.isalpha() or ch == "_")


def _is_ident_continue(ch):
    return bool(ch) and ch.isascii() and (ch.isalnum() or ch == "_")


class Lexer:
    def __init__(self, text, filename, diags):
        self.text = text
        self.filename = filename
        self.diags = diags
        self.pos = 0
        self.line = 1
        self.col = 1
        self.length = len(text)

    # -- low-level cursor helpers -----------------------------------
    def _peek(self, offset=0):
        i = self.pos + offset
        return self.text[i] if i < self.length else ""

    def _here(self):
        return Position(self.line, self.col)

    def _advance(self):
        ch = self.text[self.pos]
        self.pos += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    def _span_from(self, start):
        return Span(self.filename, start, self._here())

    # -- whitespace and comments -------------------------------------
    def _skip_trivia(self):
        while self.pos < self.length:
            ch = self._peek()
            if ch in " \t\n":
                self._advance()
            elif ch == "/" and self._peek(1) == "/":
                while self.pos < self.length and self._peek() != "\n":
                    self._advance()
            elif ch == "/" and self._peek(1) == "*":
                self._skip_block_comment()
            else:
                return

    def _skip_block_comment(self):
        start = self._here()
        self._advance()
        self._advance()
        depth = 1
        while self.pos < self.length and depth > 0:
            if self._peek() == "/" and self._peek(1) == "*":
                self._advance()
                self._advance()
                depth += 1
            elif self._peek() == "*" and self._peek(1) == "/":
                self._advance()
                self._advance()
                depth -= 1
            else:
                self._advance()
        if depth > 0:
            self.diags.error(UNTERMINATED_COMMENT, self._span_from(start),
                              "unterminated block comment (nesting is allowed, but every "
                              "/* needs a matching */)")

    # -- public entry point -------------------------------------------
    def tokenize(self):
        """Tokenize the whole input; always ends with one EOF token."""
        tokens = []
        while True:
            tok = self._next_token()
            tokens.append(tok)
            if tok.kind is TokenKind.EOF:
                return tokens

    def _next_token(self):
        self._skip_trivia()
        if self.pos >= self.length:
            here = self._here()
            return Token(TokenKind.EOF, "", Span(self.filename, here, here))
        ch = self._peek()
        start = self._here()
        if ch == "$":
            return self._lex_var_name(start)
        if _is_ident_start(ch):
            return self._lex_ident(start)
        if ch.isdigit():
            return self._lex_number(start)
        if ch == ".":
            return self._lex_dot(start)
        if ch == "'":
            return self._lex_char(start)
        if ch == '"':
            return self._lex_string(start)
        return self._lex_punct(start)

    # -- identifiers and variables -------------------------------------
    def _scan_ident_text(self):
        chars = []
        while self.pos < self.length and _is_ident_continue(self._peek()):
            chars.append(self._advance())
        return "".join(chars)

    def _lex_ident(self, start):
        text = self._scan_ident_text()
        if text == "_":
            return Token(TokenKind.UNDERSCORE, text, self._span_from(start))
        if "__" in text:
            self.diags.error(
                DOUBLE_UNDERSCORE, self._span_from(start),
                "identifier '{}' contains '__', which is reserved for name mangling".format(text),
                "pick a name without two consecutive underscores")
        kind = KEYWORDS.get(text)
        if kind is not None:
            return Token(kind, text, self._span_from(start))
        return Token(TokenKind.IDENT, text, self._span_from(start))

    def _lex_var_name(self, start):
        self._advance()  # '$'
        if not _is_ident_start(self._peek()):
            self.diags.error(ENCODING_ERROR, self._span_from(start),
                              "expected an identifier after '$'")
            return self._next_token()
        name = self._scan_ident_text()
        if "__" in name:
            self.diags.error(
                DOUBLE_UNDERSCORE, self._span_from(start),
                "variable '${}' contains '__', which is reserved for name mangling".format(name),
                "pick a name without two consecutive underscores")
        return Token(TokenKind.VAR_NAME, "$" + name, self._span_from(start))

    # -- numbers ---------------------------------------------------------
    def _scan_digit_run(self):
        """Scan decimal digits and '_' separators; flags a leading/trailing '_'."""
        chars = []
        while self._peek().isdigit() or self._peek() == "_":
            chars.append(self._advance())
        text = "".join(chars)
        if text.startswith("_") or text.endswith("_"):
            self.diags.error(BAD_NUMBER, self._span_from(self._here()),
                              "a numeric literal cannot start or end with '_'")
        return text

    def _has_exponent_ahead(self):
        if self._peek() not in "eE":
            return False
        if self._peek(1).isdigit():
            return True
        return self._peek(1) in "+-" and self._peek(2).isdigit()

    def _scan_exponent(self):
        text = self._advance()  # 'e' / 'E'
        if self._peek() in "+-":
            text += self._advance()
        text += self._scan_digit_run()
        return text

    def _lex_number(self, start):
        start_offset = self.pos
        if self._peek() == "0" and self._peek(1) in "xXbBoO":
            return self._lex_prefixed_int(start, start_offset)
        int_text = self._scan_digit_run()
        is_float = False
        frac_text = ""
        exp_text = ""
        if self._peek() == "." and self._peek(1).isdigit():
            self._advance()
            frac_text = self._scan_digit_run()
            is_float = True
        if self._has_exponent_ahead():
            exp_text = self._scan_exponent()
            is_float = True
        span = self._span_from(start)
        text = self.text[start_offset:self.pos]
        clean_int = int_text.replace("_", "") or "0"
        if is_float:
            clean_frac = frac_text.replace("_", "")
            clean_exp = exp_text.replace("_", "")
            literal = clean_int + ("." + clean_frac if clean_frac else "") + clean_exp
            return Token(TokenKind.FLOAT_LIT, text, span, float_value=float(literal))
        return Token(TokenKind.INT_LIT, text, span, int_value=int(clean_int))

    def _lex_prefixed_int(self, start, start_offset):
        self._advance()  # '0'
        marker = self._advance().lower()  # 'x' / 'b' / 'o'
        digit_set = {"x": _HEX_DIGITS, "b": _BIN_DIGITS, "o": _OCT_DIGITS}[marker]
        chars = []
        while self._peek() in digit_set or self._peek() == "_":
            chars.append(self._advance())
        digits = "".join(chars)
        span = self._span_from(start)
        digits_only = digits.replace("_", "")
        if not digits_only:
            self.diags.error(BAD_NUMBER, span, "'0{}' needs at least one digit after it".format(marker))
            return Token(TokenKind.INT_LIT, self.text[start_offset:self.pos], span, int_value=0)
        if digits.startswith("_") or digits.endswith("_"):
            self.diags.error(BAD_NUMBER, span, "a numeric literal cannot start or end with '_'")
        base = {"x": 16, "b": 2, "o": 8}[marker]
        text = "0" + marker + digits  # normalise the prefix letter to lower case
        return Token(TokenKind.INT_LIT, text, span, int_value=int(digits_only, base))

    # -- dot, ranges and the leading-dot float fix-up ---------------------
    def _lex_dot(self, start):
        start_offset = self.pos
        if self._peek(1) == "." and self._peek(2) == ".":
            self._advance()
            self._advance()
            self._advance()
            return Token(TokenKind.ELLIPSIS, "...", self._span_from(start))
        if self._peek(1) == ".":
            self._advance()
            self._advance()
            self.diags.error(
                FORBIDDEN_RANGE_DOTS, self._span_from(start),
                "'..' is not an AXP operator",
                "write 'a until b' (b excluded) or 'a to b' (b included), with an optional 'step'")
            # Recover as the keyword the fix-it suggests, so parsing continues.
            return Token(TokenKind.IDENT, "until", self._span_from(start))
        if self._peek(1).isdigit():
            self._advance()  # '.'
            digits = self._scan_digit_run()
            exp = self._scan_exponent() if self._has_exponent_ahead() else ""
            span = self._span_from(start)
            clean = digits.replace("_", "")
            self.diags.error(BAD_NUMBER, span, "a float literal must start with a digit",
                              "write 0.{} instead of .{}".format(clean, clean))
            value = float("0." + clean + exp.replace("_", ""))
            return Token(TokenKind.FLOAT_LIT, self.text[start_offset:self.pos], span, float_value=value)
        self._advance()
        return Token(TokenKind.DOT, ".", self._span_from(start))

    # -- char and string literals -----------------------------------------
    def _read_escape(self, start, in_char):
        self._advance()  # backslash
        ch = self._peek()
        if ch in _ESCAPES:
            self._advance()
            return _ESCAPES[ch].encode("latin-1")
        if ch == "x":
            self._advance()
            hexits = ""
            for _ in range(2):
                if self._peek() in _HEX_DIGITS:
                    hexits += self._advance()
            if len(hexits) != 2:
                self.diags.error(BAD_ESCAPE, self._span_from(start), "\\x needs exactly two hex digits")
                return b""
            return bytes([int(hexits, 16)])
        if ch == "u":
            if in_char:
                self.diags.error(BAD_ESCAPE, self._span_from(start),
                                  "\\u{...} is not allowed in a byte literal (char_lit is one ASCII byte)")
                self._advance()
                return b""
            self._advance()
            if self._peek() != "{":
                self.diags.error(BAD_ESCAPE, self._span_from(start), "expected '{' after \\u")
                return b""
            self._advance()
            hexits = ""
            while self._peek() in _HEX_DIGITS:
                hexits += self._advance()
            if self._peek() != "}":
                self.diags.error(BAD_ESCAPE, self._span_from(start),
                                  "unterminated \\u{...} escape, expected '}'")
                return b""
            self._advance()
            if not hexits:
                self.diags.error(BAD_ESCAPE, self._span_from(start), "\\u{} needs at least one hex digit")
                return b""
            codepoint = int(hexits, 16)
            if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                self.diags.error(BAD_ESCAPE, self._span_from(start),
                                  "\\u{{{}}} is not a valid Unicode scalar value".format(hexits))
                return b""
            return chr(codepoint).encode("utf-8")
        bad = self._advance() if ch else ""
        self.diags.error(BAD_ESCAPE, self._span_from(start), "unknown escape sequence '\\{}'".format(bad))
        return b""

    def _lex_char(self, start):
        start_offset = self.pos
        self._advance()  # opening '
        content = b""
        got_content = False
        if self.pos < self.length and self._peek() not in ("'", "\n"):
            got_content = True
            if self._peek() == "\\":
                content = self._read_escape(self._here(), in_char=True)
            else:
                ch = self._advance()
                if not ch.isascii():
                    self.diags.error(BAD_CHAR_CONTENT, self._span_from(start),
                                      "a byte literal ('c') must be ASCII")
                content = ch.encode("latin-1", errors="replace")
        extra = 0
        while self.pos < self.length and self._peek() not in ("'", "\n"):
            self._advance()
            extra += 1
        if not got_content:
            self.diags.error(BAD_CHAR_CONTENT, self._span_from(start), "a byte literal cannot be empty")
        elif extra:
            self.diags.error(BAD_CHAR_CONTENT, self._span_from(start), "a byte literal holds exactly one byte")
        if self.pos < self.length and self._peek() == "'":
            self._advance()
        else:
            self.diags.error(UNTERMINATED_ERROR, self._span_from(start), "unterminated byte literal")
        text = self.text[start_offset:self.pos]
        return Token(TokenKind.CHAR_LIT, text, self._span_from(start), bytes_value=content[:1] or b"\0")

    def _lex_string(self, start):
        start_offset = self.pos
        self._advance()  # opening "
        parts = []
        saw_dollar_interp = False
        while self.pos < self.length and self._peek() != '"' and self._peek() != "\n":
            if self._peek() == "\\":
                parts.append(self._read_escape(self._here(), in_char=False))
            else:
                if self._peek() == "$" and _is_ident_start(self._peek(1)):
                    saw_dollar_interp = True
                parts.append(self._advance().encode("utf-8"))
        if self.pos < self.length and self._peek() == '"':
            self._advance()
        else:
            self.diags.error(UNTERMINATED_ERROR, self._span_from(start),
                              "unterminated string literal (strings cannot span lines)")
        span = self._span_from(start)
        if saw_dollar_interp:
            self.diags.warning(
                STRING_INTERPOLATION_HABIT, span,
                "AXP strings do not interpolate; '$name' here is just text",
                'use print("...", $name, ...) or fmt.cat(...) to build the text at runtime')
        text = self.text[start_offset:self.pos]
        return Token(TokenKind.STRING_LIT, text, span, bytes_value=b"".join(parts))

    # -- punctuation, including forbidden tokens ------------------------
    def _lex_punct(self, start):
        three = self.text[self.pos:self.pos + 3]
        for spelling, kind in _PUNCT_3:
            if three == spelling:
                self._advance()
                self._advance()
                self._advance()
                return Token(kind, spelling, self._span_from(start))
        two = self.text[self.pos:self.pos + 2]
        if two in _FORBIDDEN_TWO:
            code, kind, spelling, fix = _FORBIDDEN_TWO[two]
            self._advance()
            self._advance()
            self.diags.error(code, self._span_from(start), "'{}' is not an AXP operator".format(two), fix)
            return Token(kind, spelling, self._span_from(start))
        if two == "#[":
            self._advance()
            self._advance()
            self.diags.error(FORBIDDEN_ATTR_HASH, self._span_from(start),
                              "'#[' is not AXP attribute syntax",
                              "write '@name' or '@name(args)' instead of '#[name]'")
            return self._next_token()
        for spelling, kind in _PUNCT_2:
            if two == spelling:
                self._advance()
                self._advance()
                return Token(kind, spelling, self._span_from(start))
        ch = self._peek()
        if ch == "!":
            self._advance()
            self.diags.error(FORBIDDEN_NOT, self._span_from(start), "'!' is not an AXP operator", "use 'not'")
            return Token(TokenKind.KW_NOT, "not", self._span_from(start))
        if ch == "\\":
            self._advance()
            self.diags.error(FORBIDDEN_BACKSLASH, self._span_from(start), "'\\' is not an AXP operator",
                              "use '.' for namespaced access")
            return Token(TokenKind.DOT, ".", self._span_from(start))
        if ch in _PUNCT_1:
            self._advance()
            return Token(_PUNCT_1[ch], ch, self._span_from(start))
        self._advance()
        self.diags.error(ENCODING_ERROR, self._span_from(start), "unexpected character {!r}".format(ch))
        return self._next_token()
