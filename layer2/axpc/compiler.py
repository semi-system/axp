"""AST -> .axbc image.

Calling convention (the VM's register window): the caller evaluates arguments
into consecutive free registers R[w], R[w+1], ...; CALL w makes them the
callee's R0, R1, ...; RET puts the result back into R[w].

Static types are "int", "float", "bool", "string" or None (dynamic). Typed
operands compile to single unboxed opcodes; dynamic operands call the helpers
written in AXP (stdlib/core.axp).
"""
import pathlib
import struct

from . import spec
from .errors import CompileError
from .parser import Function, parse

STDLIB = pathlib.Path(__file__).resolve().parents[1] / "stdlib"
HEAP_BYTES = 64 << 20       # default heap for strings and arrays
BLOCK_BYTES = 4 << 20       # one `arena { }` block
HEAP_SLOT = 0               # global slot holding the current arena

TAG_OF = {"int": spec.AXP_T_INT, "float": spec.AXP_T_FLOAT, "bool": spec.AXP_T_BOOL,
          "string": spec.AXP_T_STR, "buf": spec.AXP_T_PTR, "array": spec.AXP_T_ARRAY}

INT_OPS = {"+": spec.OP_ADD_I64, "-": spec.OP_SUB_I64, "*": spec.OP_MUL_I64,
           "/": spec.OP_DIV_I64, "%": spec.OP_MOD_I64}
FLOAT_OPS = {"+": spec.OP_ADD_F64, "-": spec.OP_SUB_F64, "*": spec.OP_MUL_F64,
             "/": spec.OP_DIV_F64}
BIT_OPS = {"&": spec.OP_AND_I64, "|": spec.OP_OR_I64, "^": spec.OP_XOR_I64,
           "<<": spec.OP_SHL_I64, ">>": spec.OP_SAR_I64}
DYNAMIC = {"+": "__add", "-": "__sub", "*": "__mul", "/": "__div", "%": "__mod"}

# raw intrinsics: name -> (argument count, result type); function_raw only
INTRINSICS = {
    "__axp_tag": (1, "int"), "__axp_len": (1, "int"),
    "__axp_as_int": (1, "int"), "__axp_as_float": (1, "float"),
    "__axp_i2f": (1, "float"), "__axp_f2i": (1, "int"),
    "__axp_fadd": (2, "float"), "__axp_fsub": (2, "float"),
    "__axp_fmul": (2, "float"), "__axp_fdiv": (2, "float"),
    "__axp_iadd": (2, "int"), "__axp_isub": (2, "int"), "__axp_imul": (2, "int"),
    "__axp_idiv": (2, "int"), "__axp_imod": (2, "int"),
    "__axp_eq": (2, "bool"), "__axp_lt": (2, "bool"), "__axp_le": (2, "bool"),
    "__axp_mem_load": (2, "int"), "__axp_mem_store": (3, "null"),
    "__axp_mem_load_zval": (1, None),
    "__axp_arena_alloc": (2, None), "__axp_global_get": (1, None),
    "__axp_global_set": (2, "null"),
}
SIMPLE_INTRINSICS = {
    "__axp_fadd": spec.OP_ADD_F64, "__axp_fsub": spec.OP_SUB_F64,
    "__axp_fmul": spec.OP_MUL_F64, "__axp_fdiv": spec.OP_DIV_F64,
    "__axp_iadd": spec.OP_ADD_I64, "__axp_isub": spec.OP_SUB_I64,
    "__axp_imul": spec.OP_MUL_I64, "__axp_idiv": spec.OP_DIV_I64,
    "__axp_imod": spec.OP_MOD_I64, "__axp_eq": spec.OP_CMP_EQ,
    "__axp_lt": spec.OP_CMP_LT, "__axp_le": spec.OP_CMP_LE,
}


def count_names(node, counts=None):
    """How often each variable is read or assigned inside `node`."""
    counts = {} if counts is None else counts
    if isinstance(node, tuple) and node and node[0] in ("var", "assign"):
        counts[node[2]] = counts.get(node[2], 0) + 1
    if isinstance(node, (tuple, list)):
        for child in node:
            count_names(child, counts)
    return counts


def is_promote(node):
    return node[0] == "call" and node[2] == "promote"


class Label:
    position = None


class Program:
    def __init__(self):
        self.code, self.constants, self.constant_index = [], [], {}
        self.functions, self.entries, self.needed = {}, {}, []

    def constant(self, value):
        key = (type(value).__name__, repr(value))
        if key not in self.constant_index:
            self.constant_index[key] = len(self.constants)
            self.constants.append(value)
        return self.constant_index[key]

    def reference(self, name):
        entry = self.entries.get(name)
        if entry is None:
            entry = self.entries[name] = Label()
            self.needed.append(name)
        return entry

    def image(self):
        pool, data = b"", b""
        for value in self.constants:
            if isinstance(value, str):
                text = value.encode("utf-8")
                pool += struct.pack("<QII", len(data), spec.AXP_T_STR, len(text))
                data += text + b"\0"
            elif isinstance(value, bool) or value is None:
                tag = spec.AXP_T_NULL if value is None else spec.AXP_T_BOOL
                pool += struct.pack("<qII", int(bool(value)), tag, 0)
            elif isinstance(value, float):
                pool += struct.pack("<dII", value, spec.AXP_T_FLOAT, 0)
            else:
                pool += struct.pack("<qII", value, spec.AXP_T_INT, 0)
        body = b""
        for position, (op, a, b, c, imm) in enumerate(self.code):
            if isinstance(imm, Label):
                imm = imm.position - position
            body += struct.pack("<BBBBi", op, a, b, c, imm)
        code_offset = spec.AXBC_HEADER_SIZE + len(pool)
        header = struct.pack("<IHHIIIIII", spec.AXBC_MAGIC, spec.AXBC_VERSION, 0,
                             len(self.constants), len(self.code), spec.AXBC_HEADER_SIZE,
                             code_offset, code_offset + len(body), len(data))
        return header + pool + body + data


class FunctionCompiler:
    def __init__(self, program, function, is_main=False):
        self.program, self.function, self.is_main = program, function, is_main
        self.slots, self.types = {}, {}
        self.loops, self.arenas = [], []
        self.line = function.line
        for name, declared in function.params:
            if name in self.slots:
                self.fail(f"duplicate parameter ${name}")
            self.slots[name] = len(self.slots)
            self.types[name] = declared
        self.collect(function.body)
        self.references = count_names(function.body)
        for name, _ in function.params:           # parameters always live outside
            self.references[name] = float("inf")
        self.top = len(self.slots)

    def fail(self, message):
        raise CompileError(message, self.line, self.function.source)

    def collect(self, node):
        """Give every local variable (and arena block) a register up front."""
        if isinstance(node, list):
            for child in node:
                self.collect(child)
        elif isinstance(node, tuple):
            if node[0] == "assign":
                self.slots.setdefault(node[2], len(self.slots))
                if node[4]:
                    if self.types.get(node[2], node[4]) != node[4]:
                        self.line = node[1]
                        self.fail(f"${node[2]} is declared with two types")
                    self.types[node[2]] = node[4]
            elif node[0] == "carry":
                for part in ("saved", "current", "other"):
                    self.slots[f"#{part}{id(node)}"] = len(self.slots)
            elif node[0] == "arena":
                self.slots[f"#saved{id(node)}"] = len(self.slots)
                self.slots[f"#arena{id(node)}"] = len(self.slots)
                if node[2]:
                    self.slots.setdefault(node[2], len(self.slots))
            for child in node[2:]:
                self.collect(child)

    # --- low level -----------------------------------------------------------
    def emit(self, op, a=0, b=0, c=0, imm=0):
        self.program.code.append([op, a, b, c, imm])

    def label(self):
        return Label()

    def place(self, label):
        label.position = len(self.program.code)

    def allocate(self, count=1):
        first = self.top
        self.top += count
        if self.top > spec.AXP_REG_COUNT:
            self.fail("function needs more than 256 registers")
        return first

    def load(self, register, value):
        if type(value) is int and -2**31 <= value < 2**31:
            self.emit(spec.OP_LOADI, register, imm=value)
        else:
            if type(value) is int and not -2**63 <= value < 2**64:
                self.fail("integer literal out of range")
            if type(value) is int and value >= 2**63:
                value -= 2**64
            self.emit(spec.OP_LOADK, register, imm=self.program.constant(value))

    def call_helper(self, name, destination, arguments):
        """Call a function by name with registers `arguments` as its parameters."""
        saved = self.top
        window = self.allocate(max(len(arguments), 1))
        for offset, register in enumerate(arguments):
            self.emit(spec.OP_MOV, window + offset, register)
        self.emit(spec.OP_CALL, window, imm=self.program.reference(name))
        self.emit(spec.OP_MOV, destination, window)
        self.top = saved

    def panic(self, message):
        saved = self.top
        register = self.allocate()
        self.load(register, message)
        self.call_helper("__panic", register, [register])
        self.top = saved

    def require_type(self, register, expected, what):
        """Run-time check that a dynamic value has the declared type."""
        saved = self.top
        tag, want = self.allocate(), self.allocate()
        self.emit(spec.OP_TAG, tag, register, 0)
        self.load(want, TAG_OF[expected])
        self.emit(spec.OP_CMP_EQ, tag, tag, want)
        bad, done = self.label(), self.label()
        self.emit(spec.OP_JMP_IF_FALSE, tag, imm=bad)
        self.emit(spec.OP_JMP, imm=done)
        self.place(bad)
        self.panic(f"{what} must be {expected}")
        self.place(done)
        self.top = saved

    def convert(self, register, actual, expected, what):
        """Make `register` (static type `actual`) fit a declaration of `expected`."""
        if expected is None or actual == expected:
            return
        if expected == "float" and actual == "int":
            self.emit(spec.OP_I2F, register, register)
        elif actual is None:
            self.require_type(register, expected, what)
        else:
            self.fail(f"{what} must be {expected}, got {actual}")

    # --- function ------------------------------------------------------------
    def compile(self):
        parameters = len(self.function.params)
        if self.is_main:
            heap = self.allocate(2)
            self.load(heap + 1, HEAP_BYTES)
            self.emit(spec.OP_ARENA_NEW, heap, heap + 1)
            self.emit(spec.OP_GLOBAL, 0, heap, 1, HEAP_SLOT)
            self.top = heap
        for register in sorted(self.slots.values()):
            if register >= parameters:
                self.load(register, None)
        self.block(self.function.body)
        register = self.allocate()
        self.load(register, 0 if self.is_main else None)
        if self.is_main:
            self.emit(spec.OP_HALT, register)
        else:
            self.emit(spec.OP_RET, register)

    # --- statements ----------------------------------------------------------
    def block(self, statements):
        for statement in statements:
            saved = self.top
            self.statement(statement)
            self.top = saved

    def statement(self, node):
        kind, self.line = node[0], node[1]
        if kind == "expression":
            self.expression(node[2], self.allocate())
        elif kind == "assign":
            self.assign(node[2], node[3])
        elif kind == "set":
            self.set_element(node[2], node[3], node[4])
        elif kind == "echo":
            for value in node[2]:
                register = self.allocate()
                self.expression(value, register)
                self.call_helper("__echo", register, [register])
        elif kind == "block":
            self.block(node[2])
        elif kind == "if":
            self.if_statement(node)
        elif kind == "while":
            self.loop(None, node[2], None, node[3])
        elif kind == "for":
            self.loop(node[2], node[3], node[4], node[5])
        elif kind in ("break", "continue"):
            if not self.loops:
                self.fail(f"'{kind}' outside a loop")
            depth, continue_label, break_label = self.loops[-1]
            self.leave_arenas(depth)
            self.emit(spec.OP_JMP, imm=break_label if kind == "break" else continue_label)
        elif kind == "return":
            self.return_statement(node)
        elif kind == "carry":
            self.carry_loop(node)
        elif kind == "arena":
            self.arena(node)
        else:
            self.fail(f"unsupported statement {kind}")

    def leaving_block(self, name):
        """Index of the outermost arena block that `$name` outlives, or None."""
        for level, (_, _, node, carried) in enumerate(self.arenas):
            if name in carried:           # copied by the loop itself
                continue
            if self.references.get(name, 0) > count_names(node).get(name, 0):
                return level
        return None

    def escaping(self, expression, register, level, what):
        """Evaluate a value that is assigned or returned.

        `level` is the outermost arena block it leaves (None: it stays). Strings
        live in the block's arena, so leaving requires an explicit promote(),
        which copies the value into the arena that was current before the block.
        """
        promoted = is_promote(expression)
        if promoted:
            if len(expression[3]) != 1:
                self.fail("promote() takes 1 argument")
            expression = expression[3][0]
        actual = self.expression(expression, register)
        if level is None or actual in ("int", "float", "bool") or expression[0] == "literal":
            return actual
        if not promoted:
            self.fail(f"{what} leaves an arena block: write promote(...) around the value "
                      "(or declare a number type)")
        self.call_helper("__promote", register, [register, self.arenas[level][0]])
        return actual

    def assign(self, name, expression):
        register = self.allocate()
        level = self.leaving_block(name)
        if self.types.get(name) in ("int", "float", "bool"):
            level = None                    # converted to a number below
        actual = self.escaping(expression, register, level, f"${name}")
        self.convert(register, actual, self.types.get(name), f"${name}")
        self.emit(spec.OP_MOV, self.slots[name], register)

    def set_element(self, base, key, value):
        """base[key] = value, or base[] = value when key is None."""
        root = base
        while root[0] == "index":
            root = root[2]
        level = self.leaving_block(root[2]) if root[0] == "var" else None
        array = self.allocate()
        self.expression(base, array)
        registers = [array]
        if key is not None:
            registers.append(self.allocate())
            self.expression(key, registers[-1])
        registers.append(self.allocate())
        self.escaping(value, registers[-1], level, "array element")
        self.call_helper("__push" if key is None else "__set", array, registers)

    def jump_unless(self, condition, target):
        register = self.allocate()
        self.expression(condition, register)
        self.emit(spec.OP_JMP_IF_FALSE, register, imm=target)
        self.top = register

    def if_statement(self, node):
        _, _, condition, then, otherwise = node
        else_label, end = self.label(), self.label()
        self.jump_unless(condition, else_label)
        self.block(then)
        self.emit(spec.OP_JMP, imm=end)
        self.place(else_label)
        self.block(otherwise)
        self.place(end)

    def loop(self, initial, condition, step, body):
        if initial:
            self.block([initial])
        start, next_label, end = self.label(), self.label(), self.label()
        self.place(start)
        if condition:
            self.jump_unless(condition, end)
        self.loops.append((len(self.arenas), next_label, end))
        self.block(body)
        self.loops.pop()
        self.place(next_label)
        if step:
            self.block([step])
        self.emit(spec.OP_JMP, imm=start)
        self.place(end)

    def return_statement(self, node):
        register = self.allocate()
        expected = self.function.return_type
        if node[2] is None:
            if expected:
                self.fail(f"'{self.function.name}' must return {expected}")
            self.load(register, 0 if self.is_main else None)
        else:
            level = 0 if self.arenas else None
            if expected in ("int", "float", "bool"):
                level = None
            actual = self.escaping(node[2], register, level, "return value")
            self.convert(register, actual, expected, "return value")
        self.leave_arenas(0)
        self.emit(spec.OP_HALT if self.is_main else spec.OP_RET, register)

    def arena(self, node):
        saved = self.slots[f"#saved{id(node)}"]
        arena = self.slots[f"#arena{id(node)}"]
        size = self.allocate()
        self.emit(spec.OP_GLOBAL, saved, 0, 0, HEAP_SLOT)
        self.load(size, BLOCK_BYTES)
        self.emit(spec.OP_ARENA_NEW, arena, size)
        self.emit(spec.OP_GLOBAL, 0, arena, 1, HEAP_SLOT)
        if node[2]:
            self.emit(spec.OP_MOV, self.slots[node[2]], arena)
        self.reset_locals(node[3])
        self.arenas.append((saved, [arena], node, ()))
        self.block(node[3])
        self.leave_arenas(len(self.arenas) - 1)
        self.arenas.pop()

    def leave_arenas(self, depth):
        for saved, registers, _, _ in reversed(self.arenas[depth:]):
            self.emit(spec.OP_GLOBAL, 0, saved, 1, HEAP_SLOT)
            for register in registers:
                self.reset_arena(register, destroy=True)

    def reset_arena(self, register, destroy=False):
        temporary = self.allocate()
        self.emit(spec.OP_MOV, temporary, register)
        self.emit(spec.OP_ARENA_RESET, temporary, int(destroy))
        self.top = temporary

    def new_arena(self, register):
        size = self.allocate()
        self.load(size, BLOCK_BYTES)
        self.emit(spec.OP_ARENA_NEW, register, size)
        self.top = size

    def reset_locals(self, body):
        """Variables used only inside an arena body start each entry as null, so
        that none of them can still point into memory that was freed."""
        for name, uses in count_names(body).items():
            if uses == self.references.get(name) and self.types.get(name) is None:
                self.load(self.slots[name], None)

    def copy_carried(self, names, target):
        for name in names:
            if self.types.get(name) not in ("int", "float", "bool"):
                register = self.slots[name]
                self.call_helper("__promote", register, [register, target])

    def carry_loop(self, node):
        """A loop with two arenas: each iteration allocates in one, then the
        carried variables move to the other and the first one is emptied."""
        _, _, carried_nodes, initial, condition, step, body = node
        names = [name for _, _, name in carried_nodes]
        for name in names:
            inside = count_names(node).get(name, 0)
            if name not in self.slots or self.references.get(name, 0) <= inside:
                self.fail(f"carry (${name}): the variable must exist before the loop")
            if names.count(name) > 1:
                self.fail(f"${name} is carried twice")
        saved, current, other = (self.slots[f"#{part}{id(node)}"]
                                 for part in ("saved", "current", "other"))
        if initial:
            self.block([initial])
        self.emit(spec.OP_GLOBAL, saved, 0, 0, HEAP_SLOT)
        self.new_arena(current)
        self.new_arena(other)
        self.emit(spec.OP_GLOBAL, 0, current, 1, HEAP_SLOT)
        start, rotate, end = self.label(), self.label(), self.label()
        self.place(start)
        self.reset_locals(body)
        if condition:
            self.jump_unless(condition, end)
        self.arenas.append((saved, [current, other], node, tuple(names)))
        self.loops.append((len(self.arenas), rotate, end))
        self.block(body)
        self.place(rotate)
        if step:
            self.block([step])
        self.loops.pop()
        self.arenas.pop()
        self.copy_carried(names, other)
        self.reset_arena(current)
        temporary = self.allocate()
        self.emit(spec.OP_MOV, temporary, current)
        self.emit(spec.OP_MOV, current, other)
        self.emit(spec.OP_MOV, other, temporary)
        self.top = temporary
        self.emit(spec.OP_GLOBAL, 0, current, 1, HEAP_SLOT)
        self.emit(spec.OP_JMP, imm=start)
        self.place(end)                 # also the target of `break`
        self.copy_carried(names, saved)
        self.emit(spec.OP_GLOBAL, 0, saved, 1, HEAP_SLOT)
        self.reset_arena(current, destroy=True)
        self.reset_arena(other, destroy=True)

    # --- expressions ---------------------------------------------------------
    def expression(self, node, destination):
        """Emit code leaving the value in `destination`; return its static type."""
        kind, self.line = node[0], node[1]
        if kind == "literal":
            value = node[2]
            self.load(destination, value)
            return {bool: "bool", int: "int", float: "float", str: "string",
                    type(None): None}[type(value)]
        if kind == "var":
            if node[2] not in self.slots:
                self.fail(f"undefined variable ${node[2]}")
            self.emit(spec.OP_MOV, destination, self.slots[node[2]])
            return self.types.get(node[2])
        if kind == "constant":
            if not (self.function.raw and node[2].startswith("AXP_")
                    and node[2] in spec.CONSTANTS):
                self.fail(f"unknown constant {node[2]}")
            self.load(destination, spec.CONSTANTS[node[2]])
            return "int"
        saved = self.top
        if kind == "index":
            if node[3] is None:
                self.fail("[] can only be assigned to")
            base, key = self.allocate(), self.allocate()
            self.expression(node[2], base)
            self.expression(node[3], key)
            self.call_helper("__get", destination, [base, key])
            self.top = saved
            return None
        if kind == "array":
            array = self.allocate()
            self.call_helper("__array_new", array, [])
            for key, item in node[2]:
                top = self.top
                registers = [array]
                if key is not None:
                    registers.append(self.allocate())
                    self.expression(key, registers[-1])
                registers.append(self.allocate())
                self.expression(item, registers[-1])
                ignored = self.allocate()
                self.call_helper("__push" if key is None else "__set", ignored, registers)
                self.top = top
            self.emit(spec.OP_MOV, destination, array)
            self.top = saved
            return "array"
        if kind == "unary":
            result = self.unary(node[2], node[3], destination)
        elif kind == "binary":
            result = self.binary(node[2], node[3], node[4], destination)
        else:
            result = self.call(node[2], node[3], destination)
        self.top = saved
        return result

    def boolean(self, destination, source, negate):
        """destination = truthiness of source (optionally negated)."""
        false_label, end = self.label(), self.label()
        self.emit(spec.OP_JMP_IF_FALSE, source, imm=false_label)
        self.load(destination, not negate)
        self.emit(spec.OP_JMP, imm=end)
        self.place(false_label)
        self.load(destination, negate)
        self.place(end)
        return "bool"

    def unary(self, operator, operand, destination):
        register = self.allocate()
        actual = self.expression(operand, register)
        if operator == "!":
            return self.boolean(destination, register, True)
        other = self.allocate()
        if operator == "~":
            self.convert(register, actual, "int", "operand of ~")
            self.load(other, -1)
            self.emit(spec.OP_XOR_I64, destination, register, other)
            return "int"
        if actual == "int":
            self.load(other, 0)
            self.emit(spec.OP_SUB_I64, destination, other, register)
        elif actual == "float":
            self.load(other, -1.0)
            self.emit(spec.OP_MUL_F64, destination, register, other)
        elif actual is None:
            self.call_helper("__neg", destination, [register])
        else:
            self.fail(f"cannot negate {actual}")
        return actual

    def binary(self, operator, left, right, destination):
        if operator in ("&&", "||"):
            return self.logical(operator, left, right, destination)
        a, b = self.allocate(), self.allocate()
        type_a = self.expression(left, a)
        type_b = self.expression(right, b)
        if operator == ".":
            self.call_helper("__concat", destination, [a, b])
            return "string"
        if operator in BIT_OPS:
            self.convert(a, type_a, "int", f"left side of {operator}")
            self.convert(b, type_b, "int", f"right side of {operator}")
            self.emit(BIT_OPS[operator], destination, a, b)
            return "int"
        if operator in ("==", "!=", "<", "<=", ">", ">="):
            return self.comparison(operator, a, type_a, b, type_b, destination)

        numbers = ("int", "float")
        if type_a is None or type_b is None:
            self.call_helper(DYNAMIC[operator], destination, [a, b])
            return None
        if type_a not in numbers or type_b not in numbers:
            self.fail(f"'{operator}' needs numbers, got {type_a} and {type_b}")
        if type_a == type_b == "int":
            self.emit(INT_OPS[operator], destination, a, b)
            return "int"
        if operator == "%":
            self.fail("'%' needs integers")
        for register, actual in ((a, type_a), (b, type_b)):
            if actual == "int":
                self.emit(spec.OP_I2F, register, register)
        self.emit(FLOAT_OPS[operator], destination, a, b)
        return "float"

    def comparison(self, operator, a, type_a, b, type_b, destination):
        if operator in (">", ">="):     # a > b  <=>  b < a
            a, b, type_a, type_b = b, a, type_b, type_a
            operator = operator.replace(">", "<")
        numbers = ("int", "float")
        direct = (type_a in numbers and type_b in numbers) or type_a == type_b == "bool"
        if operator in ("==", "!="):
            if direct:
                self.emit(spec.OP_CMP_EQ, destination, a, b)
            else:
                self.call_helper("__eq", destination, [a, b])
            if operator == "!=":
                self.boolean(destination, destination, True)
        elif direct:
            self.emit(spec.OP_CMP_LT if operator == "<" else spec.OP_CMP_LE, destination, a, b)
        else:
            self.call_helper("__lt" if operator == "<" else "__le", destination, [a, b])
        return "bool"

    def logical(self, operator, left, right, destination):
        register = self.allocate()
        end, short = self.label(), self.label()
        self.expression(left, register)
        if operator == "&&":
            self.emit(spec.OP_JMP_IF_FALSE, register, imm=short)
            self.expression(right, register)
            self.boolean(destination, register, False)
            self.emit(spec.OP_JMP, imm=end)
            self.place(short)
            self.load(destination, False)
        else:
            self.emit(spec.OP_JMP_IF_FALSE, register, imm=short)
            self.load(destination, True)
            self.emit(spec.OP_JMP, imm=end)
            self.place(short)
            self.expression(right, register)
            self.boolean(destination, register, False)
        self.place(end)
        return "bool"

    # --- calls ---------------------------------------------------------------
    def call(self, name, arguments, destination):
        if name.startswith("__axp_"):
            if not self.function.raw:
                self.fail(f"{name} is only available inside function_raw")
            return self.intrinsic(name, arguments, destination)
        if name == "promote":
            self.fail("promote() can only wrap an assigned or returned value")
        target = self.program.functions.get(name)
        if target is None:
            self.fail(f"undefined function {name}()")
        if len(arguments) != len(target.params):
            self.fail(f"{name}() takes {len(target.params)} arguments, got {len(arguments)}")
        window = self.allocate(max(len(arguments), 1))
        for offset, (argument, (_, declared)) in enumerate(zip(arguments, target.params)):
            self.top = window + max(offset + 1, 1)
            actual = self.expression(argument, window + offset)
            if declared:
                self.convert(window + offset, actual, declared, f"argument {offset + 1} of {name}()")
        self.emit(spec.OP_CALL, window, imm=self.program.reference(name))
        self.emit(spec.OP_MOV, destination, window)
        return target.return_type

    def constant_argument(self, node, name):
        if node[0] == "literal" and type(node[2]) is int:
            return node[2]
        if node[0] == "constant" and node[2] in spec.CONSTANTS:
            return spec.CONSTANTS[node[2]]
        self.fail(f"{name} needs a constant here")

    def intrinsic(self, name, arguments, destination):
        if name == "__axp_sys":
            return self.system_call(arguments, destination)
        if name not in INTRINSICS:
            self.fail(f"unknown intrinsic {name}")
        count, result = INTRINSICS[name]
        if len(arguments) != count:
            self.fail(f"{name} takes {count} arguments")
        if name == "__axp_global_get":
            slot = self.constant_argument(arguments[0], name)
            self.emit(spec.OP_GLOBAL, destination, 0, 0, slot)
            return result
        constant = {"__axp_mem_load": 1, "__axp_mem_store": 1, "__axp_global_set": 0}.get(name)
        immediate = None if constant is None else self.constant_argument(arguments[constant], name)
        registers = []
        for position, argument in enumerate(arguments):
            if position != constant:
                registers.append(self.allocate())
                self.expression(argument, registers[-1])
        if name in SIMPLE_INTRINSICS:
            self.emit(SIMPLE_INTRINSICS[name], destination, *registers)
        elif name in ("__axp_tag", "__axp_len"):
            self.emit(spec.OP_TAG, destination, registers[0], int(name == "__axp_len"))
        elif name in ("__axp_as_int", "__axp_as_float"):
            self.emit(spec.OP_MOV, destination, registers[0])
        elif name == "__axp_i2f":
            self.emit(spec.OP_I2F, destination, registers[0])
        elif name == "__axp_f2i":
            self.emit(spec.OP_F2I, destination, registers[0])
        elif name == "__axp_mem_load":
            self.emit(spec.OP_MEM_LOAD, destination, registers[0], immediate)
        elif name == "__axp_mem_load_zval":
            self.emit(spec.OP_MEM_LOAD, destination, registers[0], spec.AXP_WZVAL)
        elif name == "__axp_mem_store":      # (address, width, value)
            self.emit(spec.OP_MEM_STORE, registers[0], registers[1], immediate)
            self.load(destination, None)
        elif name == "__axp_arena_alloc":
            self.emit(spec.OP_ARENA_ALLOC, destination, registers[0], registers[1])
        else:                                # __axp_global_set(slot, value)
            self.emit(spec.OP_GLOBAL, 0, registers[0], 1, immediate)
            self.load(destination, None)
        return result

    def system_call(self, arguments, destination):
        if not 1 <= len(arguments) <= 1 + spec.AXP_SYS_MAX_ARGS:
            self.fail("__axp_sys takes an id and up to 6 arguments")
        number = self.constant_argument(arguments[0], "__axp_sys")
        first = self.allocate(len(arguments) - 1)
        for offset, argument in enumerate(arguments[1:]):
            self.top = first + offset + 1
            self.expression(argument, first + offset)
        self.emit(spec.OP_SYSCALL, destination, first if len(arguments) > 1 else 0,
                  len(arguments) - 1, number)
        return "int"


def compile_source(text, source="<input>"):
    """Compile one program (plus the standard library) into .axbc bytes."""
    program = Program()
    for path in sorted(STDLIB.glob("*.axp")):
        functions, statements = parse(path.read_text(encoding="utf-8"), f"stdlib/{path.name}")
        if statements:
            raise CompileError("the standard library may only declare functions",
                               statements[0][1], path.name)
        add_functions(program, functions)
    functions, statements = parse(text, source)
    for function in functions:
        if function.name.startswith("__") or function.name == "promote":
            raise CompileError("this function name is reserved", function.line, source)
    add_functions(program, functions)

    main = Function("main", [], None, statements, False, 1, source)
    FunctionCompiler(program, main, is_main=True).compile()
    position = 0
    while position < len(program.needed):       # only functions that are reachable
        name = program.needed[position]
        position += 1
        if name not in program.functions:
            raise CompileError(f"undefined function {name}()", source=source)
        program.entries[name].position = len(program.code)
        FunctionCompiler(program, program.functions[name]).compile()
    return program.image()


def add_functions(program, functions):
    for function in functions:
        if function.name in program.functions:
            raise CompileError(f"{function.name}() is already defined",
                               function.line, function.source)
        program.functions[function.name] = function
