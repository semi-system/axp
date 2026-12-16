"""Parser: tokens to an AST.

Implements docs/spec/syntax.md §3-§7 (files/modules, items, types,
statements, expressions) using recursive descent for statements/items and
a precedence-climbing Pratt parser for expressions that follows the
16-level table in §7.1 exactly, including the two non-obvious rules:

  * `try` binds looser than the postfix chain (its operand is parsed by
    the full postfix-capable sub-parser, so `try $dir.open("a")` is
    `try ($dir.open("a"))`);
  * a generic call `name<T>(...)` is told apart from a comparison by
    trying to parse a type-argument list after `<` and checking that the
    token right after the matching `>` is `(`, `.` or `{` (§7.2); this
    never changes the meaning of a valid program, since the only
    competing reading is a chained comparison, already an error.

Error recovery: on an unexpected token, the parser reports one
diagnostic and skips to the next likely statement/item boundary (`;`,
a matching closer, or a token that starts a new statement/item), so one
mistake does not usually hide the rest of the file.

Snippet mode (docs/spec/syntax.md §10) is a parser-only relaxation used
for examples extracted from the spec: items and statements may mix at
the top level, and `...` stands in for an expression, a statement, a
block body, or a field list.
"""

from bootstrap.axpc0 import ast
from bootstrap.axpc0.diag import Span
from bootstrap.axpc0.lexer import CONTEXTUAL_KEYWORDS, Token, TokenKind

EXPECTED = "E0100"
UNEXPECTED_EOF = "E0101"

ELSEIF_HABIT = "E0110"
FOREACH_HABIT = "E0111"
C_FOR_HABIT = "E0112"
CAST_HABIT = "E0113"
LEGACY_TYPE_NAME = "E0114"
NEW_HABIT = "E0115"
CLASS_HABIT = "E0116"
CHAINED_UNION_HABIT = "E0117"
THROW_HABIT = "E0118"
TRY_BLOCK_HABIT = "E0119"
ASSIGN_AS_CONDITION = "E0120"
DOLLAR_AFTER_DOT = "E0121"
MISSING_BRACES = "E0122"
INTERFACE_AS_VALUE_TYPE = "E0123"

# docs/spec/syntax.md §9: legacy fixed-width spellings -> the AXP name.
_LEGACY_TYPE_NAMES = {
    "i8": "int8", "i16": "int16", "i32": "int32", "i64": "int64",
    "u8": "uint8", "u16": "uint16", "u32": "uint32", "u64": "uint64",
    "f32": "float32", "f64": "float64",
    "usize": "uint", "isize": "int",
}
# A conservative set used only to recognise the `(Type)$x` C-cast habit, so
# we never misfire on an ordinary grouped expression like `(flag)`.
_CAST_LOOKING_NAMES = frozenset(
    ["int", "uint", "float", "bool", "byte", "string",
     "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64",
     "float32", "float64", "void"] + list(_LEGACY_TYPE_NAMES)
)

_ASSIGN_OPS = {
    TokenKind.EQ: "=", TokenKind.PLUS_EQ: "+=", TokenKind.MINUS_EQ: "-=",
    TokenKind.STAR_EQ: "*=", TokenKind.SLASH_EQ: "/=", TokenKind.PERCENT_EQ: "%=",
    TokenKind.AMP_EQ: "&=", TokenKind.PIPE_EQ: "|=", TokenKind.CARET_EQ: "^=",
    TokenKind.SHL_EQ: "<<=", TokenKind.SHR_EQ: ">>=",
    TokenKind.PLUS_WRAP_EQ: "+%=", TokenKind.MINUS_WRAP_EQ: "-%=", TokenKind.STAR_WRAP_EQ: "*%=",
}

_UNARY_OPS = {
    TokenKind.MINUS: "-", TokenKind.TILDE: "~", TokenKind.AMP: "&", TokenKind.STAR: "*",
}

# Binary operator tokens by precedence level (docs/spec/syntax.md §7.1).
# Level 3 ('as') and comparisons/logic are handled individually below,
# since they are not simple left-associative binary chains.
_MUL_OPS = {
    TokenKind.STAR: "*", TokenKind.SLASH: "/", TokenKind.PERCENT: "%", TokenKind.STAR_WRAP: "*%",
}
_ADD_OPS = {
    TokenKind.PLUS: "+", TokenKind.MINUS: "-", TokenKind.PLUS_WRAP: "+%", TokenKind.MINUS_WRAP: "-%",
    TokenKind.PLUS_SAT: "+|", TokenKind.MINUS_SAT: "-|",
}
_SHIFT_OPS = {TokenKind.SHL: "<<", TokenKind.SHR: ">>"}
_CMP_OPS = {
    TokenKind.EQEQ: "==", TokenKind.NE: "!=", TokenKind.LANGLE: "<", TokenKind.LE: "<=",
    TokenKind.RANGLE: ">", TokenKind.GE: ">=",
}

_ITEM_START_KINDS = frozenset([
    TokenKind.KW_FUNCTION, TokenKind.KW_STRUCT, TokenKind.KW_ENUM, TokenKind.KW_INTERFACE,
    TokenKind.KW_CONST, TokenKind.KW_STATIC, TokenKind.KW_PRIVATE, TokenKind.AT,
])

_STMT_SYNC = frozenset([
    TokenKind.SEMI, TokenKind.RBRACE, TokenKind.EOF,
    TokenKind.KW_LET, TokenKind.KW_VAR, TokenKind.KW_IF, TokenKind.KW_WHILE, TokenKind.KW_LOOP,
    TokenKind.KW_FOR, TokenKind.KW_RETURN, TokenKind.KW_BREAK, TokenKind.KW_CONTINUE,
    TokenKind.KW_DEFER, TokenKind.KW_ERRDEFER, TokenKind.KW_USING, TokenKind.KW_MATCH,
    TokenKind.LBRACE, TokenKind.VAR_NAME,
])

# A safe place to stop when a declaration/statement terminator is missing:
# the end of the enclosing block, end of file, the start of another
# statement, or the start of another item (so recovery at module level
# does not swallow the rest of the file looking for a ';' that never
# comes, e.g. after the stray ']' left by the '#[' habit, docs/spec
# syntax.md §9).
_DECL_SYNC = _STMT_SYNC | _ITEM_START_KINDS


class ParseError(Exception):
    """Internal control-flow signal for 'give up on this construct'."""


class Parser:
    def __init__(self, tokens, filename, diags, snippet_mode=False):
        self.tokens = tokens
        self.filename = filename
        self.diags = diags
        self.pos = 0
        self.last = len(tokens) - 1  # index of the EOF token
        self.snippet_mode = snippet_mode

    # -- token stream helpers ------------------------------------------
    def _cur(self):
        return self.tokens[self.pos]

    def _peek_at(self, index):
        return self.tokens[index] if index <= self.last else self.tokens[self.last]

    def _peek(self, k=1):
        return self._peek_at(self.pos + k)

    def _at(self, kind):
        return self._cur().kind is kind

    def _at_any(self, kinds):
        return self._cur().kind in kinds

    def _at_ident(self, text):
        return self._cur().kind is TokenKind.IDENT and self._cur().text == text

    def _advance(self):
        tok = self._cur()
        if self.pos < self.last:
            self.pos += 1
        return tok

    def _span(self, start_tok):
        end_tok = self.tokens[max(self.pos - 1, 0)]
        return Span(self.filename, start_tok.span.start, end_tok.span.end)

    def _error(self, code, span, message, fix_it=""):
        self.diags.error(code, span, message, fix_it)

    def _error_here(self, code, message, fix_it=""):
        self._error(code, self._cur().span, message, fix_it)

    def _expected(self, what):
        self._error_here(EXPECTED, "expected {}, found '{}'".format(what, self._cur().text or "<eof>"))

    def _eat(self, kind, what):
        if self._at(kind):
            return self._advance()
        self._expected(what)
        return None

    def _sync(self, stop_kinds):
        while not self._at_any(stop_kinds):
            self._advance()

    def _skip_balanced_braces(self):
        """Consume a '{ ... }' group with correctly nested braces, used to
        discard a whole malformed block during error recovery instead of
        just its opening brace (which would leave the block's contents
        and closing brace to derail whatever comes next)."""
        if not self._at(TokenKind.LBRACE):
            return
        depth = 0
        while not self._at(TokenKind.EOF):
            if self._at(TokenKind.LBRACE):
                depth += 1
            elif self._at(TokenKind.RBRACE):
                depth -= 1
                if depth == 0:
                    self._advance()
                    return
            self._advance()

    def _eat_semi(self):
        """Eat ';'; on failure, report once and resynchronise instead of
        leaving the bad token for the caller's caller to trip over again
        (the cause of duplicate cascades for things like a stray ']')."""
        if self._at(TokenKind.SEMI):
            self._advance()
            return
        self._expected("';'")
        self._sync(_DECL_SYNC)
        if self._at(TokenKind.SEMI):
            self._advance()

    # ======================================================= top level ==
    def parse_module(self):
        start = self._cur()
        if self.snippet_mode:
            return self._parse_snippet(start)
        mod_tok = self._eat(TokenKind.KW_MODULE, "'module'")
        path = []
        if mod_tok is not None:
            path = self._parse_path_segments()
            self._eat_semi()
        uses = []
        while self._at(TokenKind.KW_USE):
            uses.append(self._parse_use())
        items = []
        while not self._at(TokenKind.EOF):
            items.append(self._parse_item())
        return ast.Module(self._span(start), path, uses, items)

    def _parse_snippet(self, start):
        path = []
        uses = []
        items = []
        statements = []
        if self._at(TokenKind.KW_MODULE):
            self._advance()
            path = self._parse_path_segments()
            self._eat_semi()
        while self._at(TokenKind.KW_USE):
            uses.append(self._parse_use())
        while not self._at(TokenKind.EOF):
            if self._looks_like_item_start():
                items.append(self._parse_item())
            else:
                statements.append(self._parse_statement())
        if statements:
            # Represented as a synthetic function so a snippet of loose
            # statements still has somewhere to live in the module tree.
            body = ast.Block(self._span(start), statements)
            main = ast.Function(self._span(start), [], False, False, "__snippet__", [], [], None, body)
            items.append(main)
        return ast.Module(self._span(start), path, uses, items)

    def _looks_like_item_start(self):
        if self._at_any(_ITEM_START_KINDS):
            return True
        return False

    def _parse_path_segments(self):
        segments = [self._parse_plain_ident("a name")]
        while self._at(TokenKind.DOT) and self._peek().kind is TokenKind.IDENT:
            self._advance()
            segments.append(self._parse_plain_ident("a name"))
        return segments

    def _parse_plain_ident(self, what):
        if self._at(TokenKind.IDENT):
            return self._advance().text
        self._expected(what)
        return "<error>"

    def _parse_use(self):
        start = self._advance()  # 'use'
        segments = [self._parse_plain_ident("a module or symbol name")]
        while self._at(TokenKind.DOT):
            self._advance()
            if self._at(TokenKind.LBRACE):
                self._advance()
                group = []
                while not self._at(TokenKind.RBRACE) and not self._at(TokenKind.EOF):
                    name = self._parse_plain_ident("a name")
                    alias = None
                    if self._at(TokenKind.KW_AS):
                        self._advance()
                        alias = self._parse_plain_ident("an alias")
                    group.append(ast.UseItem(self._span(start), name, alias))
                    if self._at(TokenKind.COMMA):
                        self._advance()
                    else:
                        break
                self._eat(TokenKind.RBRACE, "'}'")
                self._eat_semi()
                return ast.Use(self._span(start), segments, None, group)
            segments.append(self._parse_plain_ident("a name"))
        alias = None
        if self._at(TokenKind.KW_AS):
            self._advance()
            alias = self._parse_plain_ident("an alias")
        self._eat_semi()
        return ast.Use(self._span(start), segments, alias, None)

    # ============================================================ items ==
    def _parse_item(self):
        start = self._cur()
        attrs = self._parse_attributes()
        is_private = False
        if self._at(TokenKind.KW_PRIVATE):
            self._advance()
            is_private = True
        if self._at(TokenKind.KW_FUNCTION):
            return self._parse_function(start, attrs, is_private, is_static=False)
        if self._at(TokenKind.KW_STATIC) and self._peek().kind is TokenKind.KW_FUNCTION:
            self._advance()
            return self._parse_function(start, attrs, is_private, is_static=True)
        if self._at(TokenKind.KW_STRUCT):
            return self._parse_struct(start, attrs, is_private)
        if self._at(TokenKind.KW_ENUM):
            return self._parse_enum(start, attrs, is_private)
        if self._at(TokenKind.KW_INTERFACE):
            return self._parse_interface(start, is_private)
        if self._at(TokenKind.KW_CONST):
            return self._parse_const(start, is_private)
        if self._at(TokenKind.KW_STATIC):
            return self._parse_static(start, is_private)
        if self._at_ident("global_asm"):
            return self._parse_global_asm(start)
        if self._at_ident("class"):
            name_tok = self._peek()
            self._error(CLASS_HABIT, self._span(start),
                        "AXP has no 'class'", "use 'struct {}'".format(name_tok.text))
            self._advance()
            if self._at(TokenKind.IDENT):
                self._advance()
            self._sync(_ITEM_START_KINDS | {TokenKind.EOF})
            return ast.ErrorItem(self._span(start), "class habit")
        self._expected("an item (function, struct, enum, interface, const, static)")
        self._sync(_ITEM_START_KINDS | {TokenKind.EOF})
        return ast.ErrorItem(self._span(start), "unexpected token at item position")

    def _parse_attributes(self):
        attrs = []
        while self._at(TokenKind.AT):
            start = self._advance()
            name = self._parse_plain_ident("an attribute name")
            args = []
            if self._at(TokenKind.LPAREN):
                self._advance()
                while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
                    arg_start = self._cur()
                    arg_name = None
                    if self._at(TokenKind.IDENT) and self._peek().kind is TokenKind.COLON:
                        arg_name = self._advance().text
                        self._advance()
                    value = self._parse_expr()
                    args.append(ast.AttrArg(self._span(arg_start), arg_name, value))
                    if self._at(TokenKind.COMMA):
                        self._advance()
                    else:
                        break
                self._eat(TokenKind.RPAREN, "')'")
            attrs.append(ast.Attribute(self._span(start), name, args))
        return attrs

    def _parse_generics(self):
        if not self._at(TokenKind.LANGLE):
            return []
        self._advance()
        params = []
        while not self._at(TokenKind.RANGLE) and not self._at(TokenKind.EOF):
            start = self._cur()
            is_const = False
            const_type = None
            if self._at_ident("const"):
                self._advance()
                is_const = True
                name = self._parse_plain_ident("a constant parameter name")
                self._eat(TokenKind.COLON, "':'")
                const_type = self._parse_type()
                params.append(ast.GenericParam(self._span(start), name, [], True, const_type))
            else:
                name = self._parse_plain_ident("a type parameter name")
                bounds = []
                if self._at(TokenKind.COLON):
                    self._advance()
                    bounds.append(self._parse_type_path())
                    while self._at(TokenKind.KW_AND):
                        self._advance()
                        bounds.append(self._parse_type_path())
                params.append(ast.GenericParam(self._span(start), name, bounds, False, None))
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        self._eat(TokenKind.RANGLE, "'>'")
        return params

    def _parse_params(self):
        self._eat(TokenKind.LPAREN, "'('")
        params = []
        while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
            start = self._cur()
            if self._at(TokenKind.ELLIPSIS):
                self._advance()
                params.append(ast.Param(self._span(start), None, None, None, True))
            else:
                name = self._eat(TokenKind.VAR_NAME, "a parameter name ('$name')")
                name_text = name.text if name is not None else "$<error>"
                self._eat(TokenKind.COLON, "':'")
                ptype = self._parse_type()
                default = None
                if self._at(TokenKind.EQ):
                    self._advance()
                    default = self._parse_expr()
                params.append(ast.Param(self._span(start), name_text, ptype, default))
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        self._eat(TokenKind.RPAREN, "')'")
        return params

    def _parse_function(self, start, attrs, is_private, is_static):
        self._advance()  # 'function'
        name = self._parse_plain_ident("a function name")
        generics = self._parse_generics()
        params = self._parse_params()
        return_type = None
        if self._at(TokenKind.COLON):
            self._advance()
            return_type = self._parse_type()
        body = None
        if self._at(TokenKind.SEMI):
            self._advance()
        elif self._at(TokenKind.LBRACE):
            body = self._parse_block()
        else:
            self._expected("a function body '{' or ';'")
        return ast.Function(self._span(start), attrs, is_private, is_static, name, generics, params,
                             return_type, body)

    def _parse_bound_list(self):
        bounds = [self._parse_type_path()]
        while self._at(TokenKind.COMMA):
            self._advance()
            bounds.append(self._parse_type_path())
        return bounds

    def _parse_struct(self, start, attrs, is_private):
        self._advance()  # 'struct'
        name = self._parse_plain_ident("a struct name")
        generics = self._parse_generics()
        bounds = []
        if self._at(TokenKind.COLON):
            self._advance()
            bounds = self._parse_bound_list()
        self._eat(TokenKind.LBRACE, "'{'")
        if self._at(TokenKind.ELLIPSIS):
            self._advance()
            self._skip_optional_semi_or_comma()
            self._eat(TokenKind.RBRACE, "'}'")
            return ast.Struct(self._span(start), attrs, is_private, name, generics, bounds, [], [])
        fields = []
        methods = []
        while not self._at(TokenKind.RBRACE) and not self._at(TokenKind.EOF):
            member_start = self._cur()
            member_attrs = self._parse_attributes()
            if self._at(TokenKind.KW_FUNCTION):
                methods.append(self._parse_function(member_start, member_attrs, False, is_static=False))
            elif self._at(TokenKind.KW_STATIC) and self._peek().kind is TokenKind.KW_FUNCTION:
                self._advance()
                methods.append(self._parse_function(member_start, member_attrs, False, is_static=True))
            elif self._at(TokenKind.VAR_NAME):
                fields.append(self._parse_field(member_start, member_attrs))
            else:
                self._expected("a field ('$name: Type;') or a method")
                self._sync({TokenKind.SEMI, TokenKind.RBRACE, TokenKind.EOF})
                if self._at(TokenKind.SEMI):
                    self._advance()
        self._eat(TokenKind.RBRACE, "'}'")
        return ast.Struct(self._span(start), attrs, is_private, name, generics, bounds, fields, methods)

    def _parse_field(self, start, attrs):
        name = self._advance().text
        self._eat(TokenKind.COLON, "':'")
        ftype = self._parse_type()
        default = None
        if self._at(TokenKind.EQ):
            self._advance()
            default = self._parse_expr()
        self._eat_semi()
        return ast.Field(self._span(start), attrs, name, ftype, default)

    def _skip_optional_semi_or_comma(self):
        if self._at(TokenKind.SEMI) or self._at(TokenKind.COMMA):
            self._advance()

    def _parse_enum(self, start, attrs, is_private):
        self._advance()  # 'enum'
        name = self._parse_plain_ident("an enum name")
        generics = self._parse_generics()
        repr_type = None
        if self._at(TokenKind.COLON):
            self._advance()
            repr_type = self._parse_type()
        self._eat(TokenKind.LBRACE, "'{'")
        if self._at(TokenKind.ELLIPSIS):
            self._advance()
            self._skip_optional_semi_or_comma()
            self._eat(TokenKind.RBRACE, "'}'")
            return ast.Enum(self._span(start), attrs, is_private, name, generics, repr_type, [])
        variants = []
        while not self._at(TokenKind.RBRACE) and not self._at(TokenKind.EOF):
            variants.append(self._parse_enum_variant())
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        self._eat(TokenKind.RBRACE, "'}'")
        return ast.Enum(self._span(start), attrs, is_private, name, generics, repr_type, variants)

    def _parse_enum_variant(self):
        start = self._cur()
        name = self._parse_plain_ident("a variant name")
        fields = []
        if self._at(TokenKind.LPAREN):
            self._advance()
            while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
                fstart = self._cur()
                fname = self._eat(TokenKind.VAR_NAME, "a field name ('$name')")
                fname_text = fname.text if fname is not None else "$<error>"
                self._eat(TokenKind.COLON, "':'")
                ftype = self._parse_type()
                fields.append(ast.Field(self._span(fstart), [], fname_text, ftype, None))
                if self._at(TokenKind.COMMA):
                    self._advance()
                else:
                    break
            self._eat(TokenKind.RPAREN, "')'")
        value = None
        if self._at(TokenKind.EQ):
            self._advance()
            value = self._parse_expr()
        return ast.EnumVariant(self._span(start), name, fields, value)

    def _parse_interface(self, start, is_private):
        self._advance()  # 'interface'
        name = self._parse_plain_ident("an interface name")
        generics = self._parse_generics()
        self._eat(TokenKind.LBRACE, "'{'")
        methods = []
        while not self._at(TokenKind.RBRACE) and not self._at(TokenKind.EOF):
            member_start = self._cur()
            member_attrs = self._parse_attributes()
            is_static = False
            if self._at(TokenKind.KW_STATIC):
                self._advance()
                is_static = True
            if not self._at(TokenKind.KW_FUNCTION):
                self._expected("a method signature")
                self._sync({TokenKind.SEMI, TokenKind.RBRACE, TokenKind.EOF})
                if self._at(TokenKind.SEMI):
                    self._advance()
                continue
            self._advance()
            fname = self._parse_plain_ident("a method name")
            fgenerics = self._parse_generics()
            params = self._parse_params()
            return_type = None
            if self._at(TokenKind.COLON):
                self._advance()
                return_type = self._parse_type()
            self._eat_semi()
            methods.append(ast.Function(self._span(member_start), member_attrs, False, is_static, fname,
                                         fgenerics, params, return_type, None))
        self._eat(TokenKind.RBRACE, "'}'")
        return ast.Interface(self._span(start), is_private, name, generics, methods)

    def _parse_const(self, start, is_private):
        self._advance()  # 'const'
        name = self._parse_plain_ident("a constant name")
        ctype = None
        if self._at(TokenKind.COLON):
            self._advance()
            ctype = self._parse_type()
        self._eat(TokenKind.EQ, "'='")
        value = self._parse_expr()
        self._eat_semi()
        return ast.ConstDecl(self._span(start), is_private, name, ctype, value)

    def _parse_static(self, start, is_private):
        self._advance()  # 'static'
        name_tok = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
        name = name_tok.text if name_tok is not None else "$<error>"
        self._eat(TokenKind.COLON, "':'")
        stype = self._parse_type()
        value = None
        if self._at(TokenKind.EQ):
            self._advance()
            value = self._parse_expr()
        self._eat_semi()
        return ast.StaticDecl(self._span(start), is_private, name, stype, value)

    def _parse_global_asm(self, start):
        self._advance()  # 'global_asm'
        self._eat(TokenKind.LPAREN, "'('")
        code = self._parse_string_lit()
        self._eat(TokenKind.RPAREN, "')'")
        self._eat_semi()
        return ast.GlobalAsm(self._span(start), code)

    def _parse_string_lit(self):
        tok = self._eat(TokenKind.STRING_LIT, "a string literal")
        if tok is None:
            return ast.StringLit(self._cur().span, "", b"")
        return ast.StringLit(tok.span, tok.text, tok.bytes_value)

    # ============================================================ types ==
    def _parse_type_path(self):
        start = self._cur()
        if self._at(TokenKind.IDENT) and self._cur().text in _LEGACY_TYPE_NAMES:
            bad = self._advance()
            fixed = _LEGACY_TYPE_NAMES[bad.text]
            self._error(LEGACY_TYPE_NAME, bad.span,
                        "'{}' is not an AXP type name".format(bad.text), "use '{}'".format(fixed))
            return ast.TypePath(self._span(start), [fixed], [])
        segments = [self._parse_plain_ident("a type name")]
        while self._at(TokenKind.DOT) and self._peek().kind is TokenKind.IDENT:
            self._advance()
            segments.append(self._parse_plain_ident("a type name"))
        type_args = []
        if self._at(TokenKind.LANGLE):
            self._advance()
            type_args = self._parse_type_arg_list()
            self._eat(TokenKind.RANGLE, "'>'")
        return ast.TypePath(self._span(start), segments, type_args)

    def _parse_type_arg_list(self):
        args = []
        while not self._at(TokenKind.RANGLE) and not self._at(TokenKind.EOF):
            args.append(self._parse_type_arg())
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        return args

    def _parse_type_arg(self):
        # A type argument is either a type or a compile-time expression
        # (const generics, e.g. `vec<float32, 8>`); an integer literal is
        # unambiguous, so we dispatch on that, otherwise parse a type.
        if self._at(TokenKind.INT_LIT):
            return self._parse_primary()
        return self._parse_type()

    def _parse_prefix_type(self):
        start = self._cur()
        if self._at(TokenKind.QUESTION):
            self._advance()
            return ast.OptionalType(self._span(start), self._parse_prefix_type())
        if self._at(TokenKind.STAR):
            self._advance()
            is_volatile = False
            if self._at_ident("volatile"):
                self._advance()
                is_volatile = True
            return ast.PointerType(self._span(start), self._parse_prefix_type(), is_volatile)
        if self._at(TokenKind.LBRACKET):
            self._advance()
            size = None
            if not self._at(TokenKind.RBRACKET):
                size = self._parse_expr()
            self._eat(TokenKind.RBRACKET, "']'")
            return ast.ArrayType(self._span(start), size, self._parse_prefix_type())
        if self._at(TokenKind.KW_FUNCTION):
            self._advance()
            self._eat(TokenKind.LPAREN, "'('")
            params = []
            while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
                params.append(self._parse_type())
                if self._at(TokenKind.COMMA):
                    self._advance()
                else:
                    break
            self._eat(TokenKind.RPAREN, "')'")
            return_type = None
            if self._at(TokenKind.COLON):
                self._advance()
                return_type = self._parse_type()
            return ast.FunctionType(self._span(start), params, return_type)
        if self._at_ident("never"):
            self._advance()
            return ast.NeverType(self._span(start))
        if self._at_ident("class"):
            self._error(CLASS_HABIT, self._cur().span, "AXP has no 'class'", "use 'struct'")
        path = self._parse_type_path()
        return path

    def _parse_type(self):
        start = self._cur()
        ok = self._parse_prefix_type()
        if self._at(TokenKind.PIPE):
            self._advance()
            err = self._parse_prefix_type()
            if self._at(TokenKind.PIPE):
                self._error(CHAINED_UNION_HABIT, self._span(start),
                             "an error union has exactly two arms",
                             "use a payload enum for more than one error case")
                while self._at(TokenKind.PIPE):
                    self._advance()
                    self._parse_prefix_type()
            return ast.ErrorUnionType(self._span(start), ok, err)
        return ok

    # ======================================================= statements ==
    def _parse_block(self):
        start = self._eat(TokenKind.LBRACE, "'{'")
        if start is None:
            start = self._cur()
        statements = []
        while not self._at(TokenKind.RBRACE) and not self._at(TokenKind.EOF):
            statements.append(self._parse_statement())
        self._eat(TokenKind.RBRACE, "'}'")
        return ast.Block(self._span(start), statements)

    def _require_block(self, what):
        if self._at(TokenKind.LBRACE):
            return self._parse_block()
        self._error_here(MISSING_BRACES, "{} needs '{{' '}}' around it; braces are mandatory".format(what))
        start = self._cur()
        stmt = self._parse_statement()
        return ast.Block(self._span(start), [stmt])

    def _parse_statement(self):
        start = self._cur()
        if self._at(TokenKind.ELLIPSIS):
            self._advance()
            if self._at(TokenKind.SEMI):
                self._advance()
            return ast.ExprStmt(self._span(start), ast.EllipsisPlaceholder(start.span))
        if self._at(TokenKind.LBRACE):
            return self._parse_block()
        if self._at(TokenKind.KW_LET):
            return self._parse_let()
        if self._at(TokenKind.KW_VAR):
            return self._parse_var()
        if self._at(TokenKind.KW_RETURN):
            return self._parse_return()
        if self._at(TokenKind.KW_IF):
            return self._parse_if()
        if self._at(TokenKind.KW_WHILE) or (self._at(TokenKind.IDENT) and self._is_label_ahead_of(TokenKind.KW_WHILE)):
            return self._parse_while()
        if self._at(TokenKind.KW_LOOP) or self._is_label_ahead_of(TokenKind.KW_LOOP):
            return self._parse_loop()
        if self._at(TokenKind.KW_FOR) or self._at_ident("parallel") or self._is_label_ahead_of(TokenKind.KW_FOR):
            return self._parse_for()
        if self._at(TokenKind.KW_BREAK):
            return self._parse_break()
        if self._at(TokenKind.KW_CONTINUE):
            return self._parse_continue()
        if self._at(TokenKind.KW_DEFER) or self._at(TokenKind.KW_ERRDEFER):
            return self._parse_defer()
        if self._at(TokenKind.KW_USING):
            return self._parse_using()
        if self._at(TokenKind.KW_MATCH):
            # match_stmt = match_expr ; -- no trailing ';' needed, the closing
            # '}' of the match already ends it (docs/spec/syntax.md §6.5).
            expr = self._parse_match()
            return ast.ExprStmt(self._span(start), expr)
        if self._at_ident("temp"):
            return self._parse_temp()
        if self._at_ident("throw"):
            self._error(THROW_HABIT, self._cur().span, "AXP has no exceptions ('throw')",
                        "return an error value, e.g. 'return Err.X;', or propagate with 'try'")
            self._advance()
            if not self._at(TokenKind.SEMI):
                self._parse_expr()
            self._eat_semi()
            return ast.ErrorStmt(self._span(start), "throw habit")
        if self._at_ident("foreach"):
            return self._parse_foreach_habit()
        return self._parse_assign_or_expr_stmt()

    def _is_label_ahead_of(self, kind):
        return self._at(TokenKind.IDENT) and self._peek().kind is TokenKind.COLON and \
            self._peek(2).kind is kind

    def _parse_optional_label(self):
        if self._at(TokenKind.IDENT) and self._peek().kind is TokenKind.COLON:
            label = self._advance().text
            self._advance()  # ':'
            return label
        return None

    def _parse_let(self):
        start = self._advance()  # 'let'
        name_tok = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
        name = name_tok.text if name_tok is not None else "$<error>"
        vtype = None
        if self._at(TokenKind.COLON):
            self._advance()
            vtype = self._parse_type()
        self._eat(TokenKind.EQ, "'=' (every 'let' needs an initialiser)")
        value = self._parse_expr()
        self._eat_semi()
        return ast.LetStmt(self._span(start), name, vtype, value)

    def _parse_var(self):
        start = self._advance()  # 'var'
        name_tok = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
        name = name_tok.text if name_tok is not None else "$<error>"
        vtype = None
        if self._at(TokenKind.COLON):
            self._advance()
            vtype = self._parse_type()
        value = None
        if self._at(TokenKind.EQ):
            self._advance()
            value = self._parse_expr()
        self._eat_semi()
        return ast.VarStmt(self._span(start), name, vtype, value)

    def _parse_return(self):
        start = self._advance()  # 'return'
        is_become = False
        if self._at_ident("become"):
            self._advance()
            is_become = True
        value = None
        if not self._at(TokenKind.SEMI):
            value = self._parse_expr()
        self._eat_semi()
        return ast.ReturnStmt(self._span(start), is_become, value)

    def _parse_condition(self):
        cond = self._parse_expr()
        if self._at(TokenKind.EQ):
            self._error_here(ASSIGN_AS_CONDITION, "'=' cannot be used as a condition", "use '=='")
            self._advance()
            self._parse_expr()
        return cond

    def _parse_if(self):
        start = self._advance()  # 'if'
        branches = []
        cond = self._parse_condition()
        body = self._require_block("an 'if' body")
        branches.append((cond, body))
        else_block = None
        while self._at(TokenKind.KW_ELSE):
            self._advance()
            if self._at(TokenKind.KW_IF):
                self._advance()
                cond2 = self._parse_condition()
                body2 = self._require_block("an 'else if' body")
                branches.append((cond2, body2))
            else:
                else_block = self._require_block("an 'else' body")
                break
        if self._at(TokenKind.IDENT) and self._cur().text == "elseif":
            self._error(ELSEIF_HABIT, self._cur().span, "AXP has no 'elseif'", "write 'else if'")
            self._advance()
            cond2 = self._parse_condition()
            body2 = self._require_block("an 'else if' body")
            branches.append((cond2, body2))
        return ast.IfStmt(self._span(start), branches, else_block)

    def _parse_while(self):
        label = self._parse_optional_label()
        start = self._advance()  # 'while'
        cond = self._parse_condition()
        body = self._require_block("a 'while' body")
        return ast.WhileStmt(self._span(start), label, cond, body)

    def _parse_loop(self):
        label = self._parse_optional_label()
        start = self._advance()  # 'loop'
        body = self._require_block("a 'loop' body")
        return ast.LoopStmt(self._span(start), label, body)

    def _parse_for(self):
        label = self._parse_optional_label()
        start = self._cur()
        is_parallel = False
        if self._at_ident("parallel"):
            self._advance()
            is_parallel = True
        self._eat(TokenKind.KW_FOR, "'for'")
        if self._at(TokenKind.LPAREN):
            self._error(C_FOR_HABIT, self._cur().span,
                        "AXP has no C-style 'for (;;)'",
                        "use 'for $i in 0 until n { }' or 'loop { }'")
            self._advance()
            depth = 1
            while depth > 0 and not self._at(TokenKind.EOF):
                if self._at(TokenKind.LPAREN):
                    depth += 1
                elif self._at(TokenKind.RPAREN):
                    depth -= 1
                self._advance()
            body = self._require_block("the loop body")
            return ast.ForStmt(self._span(start), label, is_parallel, None, "$<error>",
                                ast.ErrorExpr(self._span(start)), body)
        first = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
        first_text = first.text if first is not None else "$<error>"
        index_name = None
        value_name = first_text
        if self._at(TokenKind.COMMA):
            self._advance()
            second = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
            index_name = first_text
            value_name = second.text if second is not None else "$<error>"
        self._eat(TokenKind.KW_IN, "'in'")
        iterable = self._parse_for_iterable()
        body = self._require_block("the loop body")
        return ast.ForStmt(self._span(start), label, is_parallel, index_name, value_name, iterable, body)

    def _parse_for_iterable(self):
        # Either a range ('0 until n [step s]') or a plain iterable value;
        # _parse_range (precedence level 10) produces either on its own.
        return self._parse_range(no_brace=True)

    def _parse_break(self):
        start = self._advance()  # 'break'
        label = None
        if self._at(TokenKind.IDENT):
            label = self._advance().text
        self._eat_semi()
        return ast.BreakStmt(self._span(start), label)

    def _parse_continue(self):
        start = self._advance()  # 'continue'
        label = None
        if self._at(TokenKind.IDENT):
            label = self._advance().text
        self._eat_semi()
        return ast.ContinueStmt(self._span(start), label)

    def _parse_defer(self):
        start = self._advance()  # 'defer' / 'errdefer'
        is_err = start.kind is TokenKind.KW_ERRDEFER
        if self._at(TokenKind.LBRACE):
            body = self._parse_block()
        else:
            expr = self._parse_expr()
            self._eat_semi()
            body = ast.ExprStmt(expr.span, expr)
        return ast.DeferStmt(self._span(start), is_err, body)

    def _parse_using(self):
        start = self._advance()  # 'using'
        is_temp = False
        if self._at_ident("temp"):
            self._advance()
            is_temp = True
        target = self._parse_expr_no_brace()
        body = self._require_block("a 'using' body")
        return ast.UsingStmt(self._span(start), is_temp, target, body)

    def _parse_temp(self):
        start = self._advance()  # 'temp'
        body = self._require_block("a 'temp' body")
        return ast.TempStmt(self._span(start), body)

    def _parse_foreach_habit(self):
        start = self._advance()  # 'foreach'
        self._error(FOREACH_HABIT, start.span, "AXP has no 'foreach'", "write 'for $v in $a { }'")
        if self._at(TokenKind.LPAREN):
            self._advance()
            depth = 1
            while depth > 0 and not self._at(TokenKind.EOF):
                if self._at(TokenKind.LPAREN):
                    depth += 1
                elif self._at(TokenKind.RPAREN):
                    depth -= 1
                self._advance()
        body = self._require_block("the loop body")
        return ast.ForStmt(self._span(start), None, False, None, "$<error>",
                            ast.ErrorExpr(self._span(start)), body)

    def _parse_assign_or_expr_stmt(self):
        start = self._cur()
        expr = self._parse_expr_no_brace()
        if self._cur().kind in _ASSIGN_OPS:
            op_tok = self._advance()
            value = self._parse_expr()
            self._eat_semi()
            return ast.AssignStmt(self._span(start), _ASSIGN_OPS[op_tok.kind], expr, value)
        self._eat_semi()
        return ast.ExprStmt(self._span(start), expr)

    # ===================================================== match + arms ==
    def _parse_match(self):
        start = self._advance()  # 'match'
        scrutinee = self._parse_expr_no_brace()
        self._eat(TokenKind.LBRACE, "'{'")
        arms = []
        saw_else = False
        while not self._at(TokenKind.RBRACE) and not self._at(TokenKind.EOF):
            arm_start = self._cur()
            if self._at(TokenKind.KW_ELSE):
                self._advance()
                saw_else = True
                self._eat(TokenKind.FAT_ARROW, "'=>'")
                body = self._parse_arm_body()
                arms.append(ast.MatchArm(self._span(arm_start), None, True, body))
            else:
                pattern = self._parse_pattern()
                self._eat(TokenKind.FAT_ARROW, "'=>'")
                body = self._parse_arm_body()
                arms.append(ast.MatchArm(self._span(arm_start), pattern, False, body))
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        self._eat(TokenKind.RBRACE, "'}'")
        del saw_else  # exhaustiveness is checked in Sema (M2), not here
        return ast.MatchExpr(self._span(start), scrutinee, arms)

    def _parse_arm_body(self):
        if self._at(TokenKind.LBRACE):
            return self._parse_block()
        return self._parse_expr()

    def _parse_pattern(self):
        first = self._parse_single_pattern()
        if self._at(TokenKind.PIPE):
            alts = [first]
            while self._at(TokenKind.PIPE):
                self._advance()
                alts.append(self._parse_single_pattern())
            return ast.OrPattern(first.span, alts)
        return first

    def _parse_single_pattern(self):
        start = self._cur()
        if self._at(TokenKind.UNDERSCORE):
            self._advance()
            return ast.WildcardPattern(self._span(start))
        if self._at(TokenKind.KW_NULL):
            self._advance()
            return ast.NullPattern(self._span(start))
        if self._at(TokenKind.AMP):
            self._advance()
            name_tok = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
            name = name_tok.text if name_tok is not None else "$<error>"
            return ast.BindPattern(self._span(start), name, by_ref=True)
        if self._at(TokenKind.VAR_NAME):
            name = self._advance().text
            return ast.BindPattern(self._span(start), name, by_ref=False)
        if self._at_any((TokenKind.INT_LIT, TokenKind.FLOAT_LIT, TokenKind.CHAR_LIT, TokenKind.STRING_LIT,
                          TokenKind.KW_TRUE, TokenKind.KW_FALSE)):
            value = self._parse_primary()
            if self._at_ident("until") or self._at_ident("to"):
                inclusive = self._advance().text == "to"
                end = self._parse_primary()
                return ast.RangePattern(self._span(start), value, end, inclusive)
            return ast.LiteralPattern(self._span(start), value)
        if self._at(TokenKind.IDENT):
            segments = [self._advance().text]
            while self._at(TokenKind.DOT) and self._peek().kind is TokenKind.IDENT:
                self._advance()
                segments.append(self._advance().text)
            args = []
            if self._at(TokenKind.LPAREN):
                self._advance()
                while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
                    args.append(self._parse_pattern())
                    if self._at(TokenKind.COMMA):
                        self._advance()
                    else:
                        break
                self._eat(TokenKind.RPAREN, "')'")
            return ast.CtorPattern(self._span(start), segments, args)
        self._expected("a pattern")
        self._advance()
        return ast.ErrorPattern(self._span(start), "unexpected token in pattern")

    # ======================================================= expressions ==
    # Entry points. `_parse_expr` is the normal entry point used almost
    # everywhere. `_parse_expr_no_brace` additionally stops a bare struct
    # literal / block ambiguity in condition-like positions (`if`, `for`
    # ... `in`, `using`, `match` scrutinee) by refusing to let a primary
    # path expression be immediately followed by '{' as if it opened a
    # struct literal there -- AXP has no brace-literal struct syntax
    # outside call syntax, so this only guards against swallowing the
    # block that follows the condition.
    def _parse_expr(self):
        return self._parse_catch(no_brace=False)

    def _parse_expr_no_brace(self):
        return self._parse_catch(no_brace=True)

    def _parse_catch(self, no_brace):
        left = self._parse_null_coalesce(no_brace)
        while self._at(TokenKind.KW_CATCH):
            start = self._advance()
            err_tok = self._eat(TokenKind.VAR_NAME, "a variable name ('$name')")
            err_name = err_tok.text if err_tok is not None else "$<error>"
            if self._at(TokenKind.LBRACE):
                block = self._parse_block()
                left = ast.CatchExpr(self._span(start), left, err_name, None, block)
            else:
                self._eat(TokenKind.FAT_ARROW, "'=>'")
                value = self._parse_null_coalesce(no_brace)
                left = ast.CatchExpr(self._span(start), left, err_name, value, None)
        return left

    def _parse_null_coalesce(self, no_brace):
        left = self._parse_or(no_brace)
        if self._at(TokenKind.QQ):
            start = self._advance()
            right = self._parse_null_coalesce(no_brace)  # right-associative
            return ast.NullCoalesceExpr(self._span(start), left, right)
        return left

    def _parse_or(self, no_brace):
        left = self._parse_and(no_brace)
        while self._at(TokenKind.KW_OR):
            start = self._advance()
            right = self._parse_and(no_brace)
            left = ast.BinaryExpr(self._span(start), "or", left, right)
        return left

    def _parse_and(self, no_brace):
        left = self._parse_not(no_brace)
        while self._at(TokenKind.KW_AND):
            start = self._advance()
            right = self._parse_not(no_brace)
            left = ast.BinaryExpr(self._span(start), "and", left, right)
        return left

    def _parse_not(self, no_brace):
        if self._at(TokenKind.KW_NOT):
            start = self._advance()
            operand = self._parse_not(no_brace)
            return ast.UnaryExpr(self._span(start), "not", operand)
        return self._parse_comparison(no_brace)

    def _parse_comparison(self, no_brace):
        left = self._parse_range(no_brace)
        if self._cur().kind in _CMP_OPS:
            start = self._advance()
            right = self._parse_range(no_brace)
            left = ast.BinaryExpr(self._span(start), _CMP_OPS[start.kind], left, right)
            if self._cur().kind in _CMP_OPS:
                self._error_here(EXPECTED, "comparisons do not chain; add parentheses to clarify")
        elif self._at(TokenKind.KW_IS):
            start = self._advance()
            pattern = self._parse_single_pattern()
            left = ast.IsExpr(self._span(start), left, pattern)
        elif self._at(TokenKind.KW_IN):
            start = self._advance()
            right = self._parse_range(no_brace)
            if isinstance(right, ast.RangeExpr):
                left = ast.InExpr(self._span(start), left, right)
            else:
                self._error(EXPECTED, right.span, "expected 'until' or 'to' after 'in' in a range check")
                rng = ast.RangeExpr(right.span, right, right, False, None)
                left = ast.InExpr(self._span(start), left, rng)
        return left

    def _parse_range(self, no_brace):
        """Level 10 (docs/spec/syntax.md §7.1): `a until b [step s]` / `a to b [step s]`.

        Sitting between level 9 ('|') and comparisons means a range is a
        normal expression wherever expressions are parsed -- inside
        `for ... in`, after `in` in a comparison, or anywhere else -- and
        it is Sema's job (M2), not the parser's, to reject a range value
        used somewhere one is not allowed.
        """
        left = self._parse_bitor(no_brace)
        if self._at_ident("until") or self._at_ident("to"):
            start = self._advance()
            inclusive = start.text == "to"
            end = self._parse_bitor(no_brace)
            step = None
            if self._at_ident("step"):
                self._advance()
                step = self._parse_bitor(no_brace)
            return ast.RangeExpr(self._span(start), left, end, inclusive, step)
        return left

    def _parse_bitor(self, no_brace):
        left = self._parse_bitxor(no_brace)
        while self._at(TokenKind.PIPE):
            start = self._advance()
            right = self._parse_bitxor(no_brace)
            left = ast.BinaryExpr(self._span(start), "|", left, right)
        return left

    def _parse_bitxor(self, no_brace):
        left = self._parse_bitand(no_brace)
        while self._at(TokenKind.CARET):
            start = self._advance()
            right = self._parse_bitand(no_brace)
            left = ast.BinaryExpr(self._span(start), "^", left, right)
        return left

    def _parse_bitand(self, no_brace):
        left = self._parse_shift(no_brace)
        while self._at(TokenKind.AMP):
            start = self._advance()
            right = self._parse_shift(no_brace)
            left = ast.BinaryExpr(self._span(start), "&", left, right)
        return left

    def _parse_shift(self, no_brace):
        left = self._parse_add(no_brace)
        while self._cur().kind in _SHIFT_OPS:
            start = self._advance()
            right = self._parse_add(no_brace)
            left = ast.BinaryExpr(self._span(start), _SHIFT_OPS[start.kind], left, right)
        return left

    def _parse_add(self, no_brace):
        left = self._parse_mul(no_brace)
        while self._cur().kind in _ADD_OPS:
            start = self._advance()
            right = self._parse_mul(no_brace)
            left = ast.BinaryExpr(self._span(start), _ADD_OPS[start.kind], left, right)
        return left

    def _parse_mul(self, no_brace):
        left = self._parse_cast(no_brace)
        while self._cur().kind in _MUL_OPS:
            start = self._advance()
            right = self._parse_cast(no_brace)
            left = ast.BinaryExpr(self._span(start), _MUL_OPS[start.kind], left, right)
        return left

    def _parse_cast(self, no_brace):
        left = self._parse_unary(no_brace)
        while self._at(TokenKind.KW_AS):
            start = self._advance()
            ty = self._parse_type()
            left = ast.CastExpr(self._span(start), left, ty)
        return left

    def _parse_unary(self, no_brace):
        start = self._cur()
        if self._at(TokenKind.KW_TRY):
            self._advance()
            if self._at(TokenKind.LBRACE):
                self._error(TRY_BLOCK_HABIT, start.span,
                             "'try' takes an expression, not a block",
                             "write 'let $x = try f();' and handle errors with 'catch'")
                self._skip_balanced_braces()
                return ast.ErrorExpr(self._span(start), "try-block habit")
            operand = self._parse_unary(no_brace)  # 'try' binds looser than postfix (§7.1 note)
            return ast.TryExpr(self._span(start), operand)
        if self._cur().kind in _UNARY_OPS:
            op = _UNARY_OPS[self._cur().kind]
            self._advance()
            operand = self._parse_unary(no_brace)
            return ast.UnaryExpr(self._span(start), op, operand)
        return self._parse_postfix(no_brace)

    def _parse_postfix(self, no_brace):
        expr = self._parse_primary(no_brace)
        while True:
            if self._at(TokenKind.DOT):
                dot = self._advance()
                expr = self._parse_dot_member(dot, expr)
            elif self._at(TokenKind.QDOT):
                self._advance()
                name = self._parse_member_name()
                expr = ast.OptFieldExpr(expr.span, expr, name)
            elif self._at(TokenKind.LPAREN):
                self._advance()
                args = self._parse_arg_list()
                self._eat(TokenKind.RPAREN, "')'")
                expr = ast.CallExpr(expr.span, expr, args)
            elif self._at(TokenKind.LBRACKET):
                self._advance()
                index = self._parse_expr()
                self._eat(TokenKind.RBRACKET, "']'")
                expr = ast.IndexExpr(expr.span, expr, index)
            else:
                break
        return expr

    def _parse_dot_member(self, dot, receiver):
        if self._at(TokenKind.VAR_NAME):
            bad = self._advance()
            self._error(DOLLAR_AFTER_DOT, dot.span,
                         "no '$' after '.'",
                         "for field/method access write '.{}'; to join strings at runtime use "
                         "fmt.cat(...)".format(bad.text[1:]))
            return ast.FieldExpr(receiver.span, receiver, bad.text[1:])
        if self._at(TokenKind.IDENT):
            name = self._advance().text
            return ast.FieldExpr(receiver.span, receiver, name)
        self._expected("a field or method name after '.'")
        return ast.FieldExpr(receiver.span, receiver, "<error>")

    def _parse_member_name(self):
        if self._at(TokenKind.VAR_NAME):
            bad = self._advance()
            self._error(DOLLAR_AFTER_DOT, bad.span, "no '$' after '.'",
                         "write '.{}' (no '$')".format(bad.text[1:]))
            return bad.text[1:]
        if self._at(TokenKind.IDENT):
            return self._advance().text
        self._expected("a field or method name")
        return "<error>"

    def _parse_arg_list(self):
        args = []
        while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
            start = self._cur()
            name = None
            if self._at(TokenKind.IDENT) and self._peek().kind is TokenKind.COLON:
                name = self._advance().text
                self._advance()
            value = self._parse_expr()
            args.append(ast.Arg(self._span(start), name, value))
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        return args

    def _parse_primary(self, no_brace=False):
        start = self._cur()
        if self._at(TokenKind.INT_LIT):
            tok = self._advance()
            return ast.IntLit(self._span(start), tok.text, tok.int_value)
        if self._at(TokenKind.FLOAT_LIT):
            tok = self._advance()
            return ast.FloatLit(self._span(start), tok.text, tok.float_value)
        if self._at(TokenKind.CHAR_LIT):
            tok = self._advance()
            return ast.CharLit(self._span(start), tok.text, tok.bytes_value)
        if self._at(TokenKind.STRING_LIT):
            tok = self._advance()
            return ast.StringLit(self._span(start), tok.text, tok.bytes_value)
        if self._at(TokenKind.KW_TRUE):
            self._advance()
            return ast.BoolLit(self._span(start), True)
        if self._at(TokenKind.KW_FALSE):
            self._advance()
            return ast.BoolLit(self._span(start), False)
        if self._at(TokenKind.KW_NULL):
            self._advance()
            return ast.NullLit(self._span(start))
        if self._at(TokenKind.VAR_NAME):
            tok = self._advance()
            return ast.VarRef(self._span(start), tok.text)
        if self._at(TokenKind.ELLIPSIS):
            # '...' as a bare expression placeholder is a documentation
            # convenience used throughout the spec (docs/spec/syntax.md
            # §10); real programs never need it since its only grammar
            # role elsewhere is the extern variadic marker.
            self._advance()
            return ast.EllipsisPlaceholder(self._span(start))
        if self._at(TokenKind.LPAREN):
            return self._parse_paren(start)
        if self._at(TokenKind.LBRACKET):
            return self._parse_array_lit(start)
        if self._at(TokenKind.KW_MATCH):
            return self._parse_match()
        if self._at(TokenKind.KW_ASM):
            return self._parse_asm()
        if self._at(TokenKind.KW_FUNCTION):
            return self._parse_anon_fn(start)
        if self._at(TokenKind.IDENT):
            return self._parse_ident_primary(start, no_brace)
        self._expected("an expression")
        self._advance()
        return ast.ErrorExpr(self._span(start), "unexpected token in expression")

    def _parse_paren(self, start):
        self._advance()  # '('
        # `(Type)$x` C-style cast habit: a single identifier that looks
        # like a type, immediately closed, immediately followed by a
        # value-starting token -- never a legitimate grouped expression,
        # since a bare type name alone is not a value in this grammar.
        if (self._at(TokenKind.IDENT) and self._cur().text in _CAST_LOOKING_NAMES and
                self._peek().kind is TokenKind.RPAREN and
                self._peek(2).kind in (TokenKind.VAR_NAME, TokenKind.LPAREN)):
            type_name = self._advance().text
            self._advance()  # ')'
            operand = self._parse_unary(no_brace=False)
            self._error(CAST_HABIT, self._span(start), "AXP has no C-style cast",
                        "write '$x as {}'".format(type_name))
            return ast.CastExpr(self._span(start), operand, ast.TypePath(self._span(start), [type_name], []))
        inner = self._parse_expr()
        self._eat(TokenKind.RPAREN, "')'")
        return ast.GroupExpr(self._span(start), inner)

    def _parse_array_lit(self, start):
        self._advance()  # '['
        elements = []
        while not self._at(TokenKind.RBRACKET) and not self._at(TokenKind.EOF):
            elements.append(self._parse_expr())
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        self._eat(TokenKind.RBRACKET, "']'")
        return ast.ArrayLit(self._span(start), elements)

    def _parse_ident_primary(self, start, no_brace):
        if self._cur().text == "new" and self._peek().kind is TokenKind.IDENT:
            self._advance()
            type_name = self._advance().text
            self._error(NEW_HABIT, self._span(start), "AXP has no 'new'",
                        "write '{0}(...)' for a value, or 'alloc({0}(...))' for a pointer".format(type_name))
            path = ast.PathExpr(self._span(start), [type_name])
            if self._at(TokenKind.LPAREN):
                self._advance()
                args = self._parse_arg_list()
                self._eat(TokenKind.RPAREN, "')'")
                return ast.CallExpr(self._span(start), path, args)
            return path
        segments = [self._advance().text]
        # Only a plain `a.b.c` dot-chain is folded in here; `a.$b` stops the
        # chain at "a" and lets _parse_postfix's _parse_dot_member raise the
        # "no '$' after '.'" diagnostic (E0121) on the next '.' instead.
        while self._at(TokenKind.DOT) and self._peek().kind is TokenKind.IDENT:
            self._advance()
            segments.append(self._advance().text)
        path = ast.PathExpr(self._span(start), segments)
        if self._at(TokenKind.LANGLE) and self._try_generic_call_ahead():
            return self._parse_generic_call(start, path)
        return path

    def _try_generic_call_ahead(self):
        """Lookahead for `name<T, ...>(` / `.` / `{` (§7.2), without consuming on failure."""
        save = self.pos
        self._advance()  # '<'
        ok = self._scan_type_args_for_lookahead()
        if ok and self._at(TokenKind.RANGLE):
            closer = self.pos
            self._advance()  # '>'
            follow_ok = self._at_any((TokenKind.LPAREN, TokenKind.DOT, TokenKind.LBRACE))
            self.pos = save
            return follow_ok
        self.pos = save
        return False

    def _scan_type_args_for_lookahead(self):
        depth = 0
        while True:
            if self._at(TokenKind.EOF) or self._at(TokenKind.SEMI):
                return False
            if self._at(TokenKind.RANGLE) and depth == 0:
                return True
            if self._at(TokenKind.LANGLE):
                depth += 1
            elif self._at(TokenKind.RANGLE):
                depth -= 1
            elif self._at_any((TokenKind.LBRACE, TokenKind.RBRACE)):
                return False
            self._advance()

    def _parse_generic_call(self, start, callee):
        self._advance()  # '<'
        type_args = []
        while not self._at(TokenKind.RANGLE):
            type_args.append(self._parse_type_arg())
            if self._at(TokenKind.COMMA):
                self._advance()
            else:
                break
        self._eat(TokenKind.RANGLE, "'>'")
        self._eat(TokenKind.LPAREN, "'('")
        args = self._parse_arg_list()
        self._eat(TokenKind.RPAREN, "')'")
        return ast.GenericCallExpr(self._span(start), callee, type_args, args)

    def _parse_anon_fn(self, start):
        self._advance()  # 'function'
        params = self._parse_params()
        return_type = None
        if self._at(TokenKind.COLON):
            self._advance()
            return_type = self._parse_type()
        if self._at(TokenKind.FAT_ARROW):
            self._advance()
            expr = self._parse_expr()
            return ast.AnonFn(self._span(start), params, return_type, expr_body=expr)
        block = self._require_block("an anonymous function body")
        return ast.AnonFn(self._span(start), params, return_type, block_body=block)

    # --------------------------------------------------------- inline asm --
    def _parse_asm(self):
        start = self._advance()  # 'asm'
        self._eat(TokenKind.LPAREN, "'('")
        template = self._parse_string_lit()
        operands = []
        while self._at(TokenKind.COMMA):
            self._advance()
            if self._at(TokenKind.RPAREN):
                break
            operands.append(self._parse_asm_operand())
        self._eat(TokenKind.RPAREN, "')'")
        return ast.AsmExpr(self._span(start), template, operands)

    def _parse_asm_operand(self):
        start = self._cur()
        if self._at_ident("clobber"):
            self._advance()
            self._eat(TokenKind.LPAREN, "'('")
            regs = []
            while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
                regs.append(self._parse_string_lit().value.decode("latin-1"))
                if self._at(TokenKind.COMMA):
                    self._advance()
                else:
                    break
            self._eat(TokenKind.RPAREN, "')'")
            return ast.AsmClobber(self._span(start), regs)
        if self._at_ident("options"):
            self._advance()
            self._eat(TokenKind.LPAREN, "'('")
            names = []
            while not self._at(TokenKind.RPAREN) and not self._at(TokenKind.EOF):
                names.append(self._parse_plain_ident("an option name"))
                if self._at(TokenKind.COMMA):
                    self._advance()
                else:
                    break
            self._eat(TokenKind.RPAREN, "')'")
            return ast.AsmOptions(self._span(start), names)
        if self._at_ident("const"):
            self._advance()
            return ast.AsmConst(self._span(start), self._parse_expr())
        if self._at_ident("sym"):
            self._advance()
            return ast.AsmSym(self._span(start), self._parse_path_segments())
        name = None
        if self._at(TokenKind.IDENT) and self._peek().kind is TokenKind.COLON:
            name = self._advance().text
            self._advance()
        # 'in' collides with the reserved keyword KW_IN (used by 'for ... in'
        # and range checks), so it needs its own check; the other asm
        # directions are not reserved words and stay plain IDENT tokens.
        direction = None
        if self._at(TokenKind.KW_IN):
            direction = self._advance().text
        else:
            for word in ("out", "lateout", "inout", "inlateout"):
                if self._at_ident(word):
                    direction = self._advance().text
                    break
        if direction is None:
            self._expected("an asm operand direction (in/out/lateout/inout/inlateout)")
            direction = "in"
        self._eat(TokenKind.LPAREN, "'('")
        reg = ""
        if self._at(TokenKind.STRING_LIT):
            reg = self._parse_string_lit().value.decode("latin-1")
        elif self._at(TokenKind.IDENT):
            reg = self._advance().text
        else:
            self._expected("a register or register class")
        self._eat(TokenKind.RPAREN, "')'")
        if self._at(TokenKind.VAR_NAME):
            value = self._parse_expr()
            return ast.AsmRegOperand(self._span(start), name, direction, reg, expr=value)
        ty = self._parse_type()
        return ast.AsmRegOperand(self._span(start), name, direction, reg, type=ty)


def parse(text, filename, diags, snippet_mode=False):
    """Parse one source string with its own lexer, returning a Module."""
    from bootstrap.axpc0.lexer import Lexer
    lexer = Lexer(text, filename, diags)
    tokens = lexer.tokenize()
    parser = Parser(tokens, filename, diags, snippet_mode=snippet_mode)
    return parser.parse_module()


def parse_file(path, diags, snippet_mode=False):
    from bootstrap.axpc0.lexer import read_source
    text = read_source(path, diags)
    return parse(text, path, diags, snippet_mode=snippet_mode)
