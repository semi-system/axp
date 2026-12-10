"""Recursive descent parser. A node is a tuple: (kind, line, ...)."""
from .errors import CompileError
from .lexer import tokenize

TYPES = ("int", "float", "bool", "string", "buf", "array")

# lowest precedence first, as in PHP 8
BINARY = (("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", "<=", ">", ">="),
          (".",), ("<<", ">>"), ("+", "-"), ("*", "/", "%"))

ASSIGN = ("=", "+=", "-=", "*=", "/=", "%=", ".=", "<<=", ">>=")


class Function:
    def __init__(self, name, params, return_type, body, raw, line, source):
        self.name, self.params, self.return_type = name, params, return_type
        self.body, self.raw, self.line, self.source = body, raw, line, source


class Parser:
    def __init__(self, text, source):
        self.source = source
        self.tokens = tokenize(text, source)
        self.index = 0

    # --- token helpers -------------------------------------------------------
    def peek(self, ahead=0):
        return self.tokens[min(self.index + ahead, len(self.tokens) - 1)]

    def next(self):
        token = self.peek()
        self.index += 1
        return token

    def error(self, message):
        raise CompileError(message, self.peek()[2], self.source)

    def at(self, value):
        kind, text, _ = self.peek()
        return kind in ("punct", "name") and text == value

    def accept(self, value):
        if self.at(value):
            return self.next()
        return None

    def expect(self, value):
        if not self.at(value):
            self.error(f"expected '{value}', found {self.peek()[1]!r}")
        return self.next()

    def expect_kind(self, kind):
        if self.peek()[0] != kind:
            self.error(f"expected {kind}, found {self.peek()[1]!r}")
        return self.next()

    # --- declarations --------------------------------------------------------
    def program(self):
        functions, statements = [], []
        while self.peek()[0] != "eof":
            if self.at("function") or self.at("function_raw"):
                functions.append(self.function())
            elif self.at("function_asm"):
                self.error("function_asm is not implemented yet")
            else:
                statements.append(self.statement())
        return functions, statements

    def type_name(self):
        if self.peek()[1] not in TYPES:
            self.error(f"unknown type {self.peek()[1]!r}")
        return self.next()[1]

    def function(self):
        keyword = self.next()
        name = self.expect_kind("name")[1]
        self.expect("(")
        params = []
        while not self.at(")"):
            declared = self.type_name() if self.peek()[0] == "name" else None
            params.append((self.expect_kind("var")[1], declared))
            if not self.accept(","):
                break
        self.expect(")")
        return_type = self.type_name() if self.accept(":") else None
        body = self.block()
        return Function(name, params, return_type, body, keyword[1] == "function_raw",
                        keyword[2], self.source)

    # --- statements ----------------------------------------------------------
    def block(self):
        if not self.at("{"):
            return [self.statement()]
        self.expect("{")
        statements = []
        while not self.accept("}"):
            if self.peek()[0] == "eof":
                self.error("missing '}'")
            statements.append(self.statement())
        return statements

    def condition(self):
        self.expect("(")
        node = self.expression()
        self.expect(")")
        return node

    def carry_clause(self):
        """`carry ($a, $b)` after a loop header, or None."""
        if not self.accept("carry"):
            return None
        self.expect("(")
        names = []
        while True:
            token = self.expect_kind("var")
            names.append(("var", token[2], token[1]))
            if not self.accept(","):
                break
        self.expect(")")
        return names

    def statement(self):
        kind, value, line = self.peek()
        if kind == "name":
            if value == "if":
                return self.if_statement()
            if value == "while":
                self.next()
                condition = self.condition()
                carried = self.carry_clause()
                if carried:
                    return ("carry", line, carried, None, condition, None, self.block())
                return ("while", line, condition, self.block())
            if value == "for":
                return self.for_statement()
            if value == "arena":
                self.next()
                name = self.next()[1] if self.peek()[0] == "var" else None
                return ("arena", line, name, self.block())
            if value in ("return", "break", "continue", "echo"):
                self.next()
                if value == "echo":
                    values = [self.expression()]
                    while self.accept(","):
                        values.append(self.expression())
                    node = ("echo", line, values)
                elif value == "return":
                    node = ("return", line, None if self.at(";") else self.expression())
                else:
                    node = (value, line)
                self.expect(";")
                return node
        if self.at("{"):
            return ("block", line, self.block())
        node = self.simple_statement()
        self.expect(";")
        return node

    def simple_statement(self):
        """Assignment, typed declaration, ++/-- or expression (no ';')."""
        kind, value, line = self.peek()
        declared = None
        if kind == "name" and value in TYPES and self.peek(1)[0] == "var":
            declared = self.next()[1]
            kind, value, _ = self.peek()
        if kind == "var" and self.peek(1)[1] in ASSIGN and self.peek(1)[0] == "punct":
            self.next()
            operator = self.next()[1]
            expression = self.expression()
            if operator != "=":
                expression = ("binary", line, operator[:-1], ("var", line, value), expression)
            return ("assign", line, value, expression, declared)
        if declared:
            self.error("a typed variable needs a value")
        if kind == "var" and self.peek(1)[1] in ("++", "--"):
            self.next()
            operator = self.next()[1][0]
            step = ("binary", line, operator, ("var", line, value), ("literal", line, 1))
            return ("assign", line, value, step, None)
        node = self.expression()
        if node[0] == "index":
            if self.peek()[0] == "punct" and self.peek()[1] in ASSIGN:
                operator = self.next()[1]
                value = self.expression()
                if operator != "=":
                    if node[3] is None:
                        self.error(f"cannot use {operator} with []")
                    value = ("binary", line, operator[:-1], node, value)
                return ("set", line, node[2], node[3], value)
            if node[3] is None:
                self.error("[] can only be assigned to")
        return ("expression", line, node)

    def if_statement(self):
        line = self.next()[2]
        condition = self.condition()
        then = self.block()
        otherwise = []
        if self.at("elseif"):
            otherwise = [self.if_statement()]
        elif self.accept("else"):
            otherwise = self.block()
        return ("if", line, condition, then, otherwise)

    def for_statement(self):
        line = self.next()[2]
        self.expect("(")
        initial = None if self.at(";") else self.simple_statement()
        self.expect(";")
        condition = None if self.at(";") else self.expression()
        self.expect(";")
        step = None if self.at(")") else self.simple_statement()
        self.expect(")")
        carried = self.carry_clause()
        if carried:
            return ("carry", line, carried, initial, condition, step, self.block())
        return ("for", line, initial, condition, step, self.block())

    # --- expressions ---------------------------------------------------------
    def expression(self, level=0):
        if level == len(BINARY):
            return self.unary()
        node = self.expression(level + 1)
        while self.peek()[0] == "punct" and self.peek()[1] in BINARY[level]:
            _, operator, line = self.next()
            node = ("binary", line, operator, node, self.expression(level + 1))
        return node

    def unary(self):
        kind, value, line = self.peek()
        if kind == "punct" and value in ("-", "!", "~"):
            self.next()
            return ("unary", line, value, self.unary())
        return self.primary()

    def primary(self):
        node = self.atom()
        while self.at("["):
            line = self.next()[2]
            key = None if self.at("]") else self.expression()
            self.expect("]")
            node = ("index", line, node, key)
        return node

    def atom(self):
        kind, value, line = self.next()
        if kind in ("int", "float", "string"):
            return ("literal", line, value)
        if kind == "var":
            return ("var", line, value)
        if kind == "name":
            if value in ("true", "false", "null"):
                return ("literal", line, {"true": True, "false": False, "null": None}[value])
            if not self.accept("("):
                return ("constant", line, value)
            arguments = []
            while not self.at(")"):
                arguments.append(self.expression())
                if not self.accept(","):
                    break
            self.expect(")")
            return ("call", line, value, arguments)
        if value == "[":
            items = []
            while not self.at("]"):
                key, item = None, self.expression()
                if self.accept("=>"):
                    key, item = item, self.expression()
                items.append((key, item))
                if not self.accept(","):
                    break
            self.expect("]")
            return ("array", line, items)
        if value == "(":
            node = self.expression()
            self.expect(")")
            return node
        self.index -= 1
        self.error(f"unexpected {value!r}")


def parse(text, source="<input>"):
    return Parser(text, source).program()
