#!/usr/bin/env python3
"""Test libaxp through ctypes: every opcode, errors, leaks, FFI, async I/O, speed.

Usage: test_vm.py <build dir> <bytecode dir>
"""
import ctypes as C
import math
import os
import pathlib
import platform
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

sys.stdout.reconfigure(encoding="utf-8")  # the Windows console defaults to cp1252

BUILD = pathlib.Path(sys.argv[1]).resolve()
BYTECODE = pathlib.Path(sys.argv[2]).resolve()
ARM64 = platform.machine().lower() in ("aarch64", "arm64")
WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
LIB, FFILIB, LIBM = (("libaxp.dll", "ffitest.dll", "ucrtbase") if WINDOWS else
                     ("libaxp.dylib", "libffitest.dylib", "libm.dylib") if MACOS else
                     ("libaxp.so", "libffitest.so", "libm.so.6"))
# machine code of add(a, b) for the code cache test
NATIVE_ADD = (struct.pack("<II", 0x8B010000, 0xD65F03C0) if ARM64
              else bytes.fromhex("488d0411c3" if WINDOWS else "488d0437c3"))

(HALT, NOP, LOADI, LOADK, MOV, ADD, SUB, MUL, DIV, FADD, FSUB, FMUL, FDIV,
 EQ, LT, LE, JMP, JF, CALL, RET, ANEW, AALLOC, ARESET, LOAD, STORE, FIBER,
 SYSCALL, FFI, MOD, AND, OR, XOR, SHL, SHR, SAR, I2F, F2I,
 ALOAD, ASTORE, CAS, TAG, GLOBAL) = range(42)
SPAWN, SWAP, SELF, FREE = range(4)
T_NULL, T_BOOL, T_INT, T_FLOAT, T_STR = range(5)
T_PTR = 9
ERR_FORMAT, ERR_VERIFY, ERR_NOMEM, ERR_DIV0, ERR_STACK, ERR_TYPE, ERR_FIBER, ERR_ALIGN = range(-1, -9, -1)


class Zval(C.Structure):
    _fields_ = [("v", C.c_uint64), ("t", C.c_uint32), ("aux", C.c_uint32)]

    @property
    def i(self):
        return C.c_int64(self.v).value

    @property
    def f(self):
        return struct.unpack("<d", struct.pack("<Q", self.v))[0]


lib = C.CDLL(str(BUILD / LIB))


def api(name, res, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = res, list(args)
    return fn


P, U, I = C.c_void_p, C.c_uint64, C.c_int64
run_ex = api("axp_vm_run_ex", I, P, U, C.POINTER(Zval), U)
uring_init = api("axp_uring_init", I, P, C.c_uint32, C.c_uint32)
uring_submit = api("axp_uring_submit", I, P, P)
uring_wait = api("axp_uring_wait", I, P, P, U)
uring_close = api("axp_uring_close", None, P)
code_alloc = api("axp_code_alloc", P, U)
code_seal = api("axp_code_seal", I, P, U)
code_free = api("axp_code_free", I, P, U)
arena_create = api("axp_arena_create", P, U)
arena_alloc = api("axp_arena_alloc", P, P, U)
arena_reset = api("axp_arena_reset", None, P)
arena_destroy = api("axp_arena_destroy", I, P)

failures = []


def check(name, got, expected):
    ok = got == expected
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f": {got!r} != {expected!r}"))
    if not ok:
        failures.append(name)


def ins(op, a=0, b=0, c=0, imm=0):
    return struct.pack("<BBBBi", op, a, b, c, imm)


def image(code, consts=()):
    """consts: int, float or bytes."""
    pool, data = b"", b""
    for k in consts:
        if isinstance(k, bytes):
            pool += struct.pack("<QII", len(data), T_STR, len(k))
            data += k
        elif isinstance(k, float):
            pool += struct.pack("<dII", k, T_FLOAT, 0)
        else:
            pool += struct.pack("<qII", k, T_INT, 0)
    body = b"".join(code)
    code_off = 32 + len(pool)
    return struct.pack("<IHHIIIIII", 0x43425841, 1, 0, len(consts), len(code),
                       32, code_off, code_off + len(body), len(data)) + pool + body + data


def run(code, consts=(), regs=(), out=8):
    blob = image(code, consts)
    buf = C.create_string_buffer(blob, len(blob))
    io = (Zval * max(out, len(regs), 1))()
    for n, r in enumerate(regs):
        io[n] = r
    return run_ex(buf, len(blob), io, len(io)), io


END = ins(HALT, 0)


def li(r, v):
    return ins(LOADI, r, imm=v)


def test_math():
    rc, r = run([li(1, 20), li(2, -6), ins(ADD, 3, 1, 2), ins(SUB, 4, 1, 2),
                 ins(MUL, 5, 1, 2), ins(DIV, 6, 1, 2), END])
    check("i64 add/sub/mul/div", [rc] + [r[n].i for n in (3, 4, 5, 6)], [0, 14, 26, -120, -3])
    rc, r = run([ins(LOADK, 1, imm=0), li(2, -1), ins(DIV, 3, 1, 2), END], [-2**63])
    check("INT64_MIN / -1 does not crash", (rc, r[3].i), (0, -2**63))
    check("chia 0", run([li(1, 1), li(2, 0), ins(DIV, 3, 1, 2), END])[0], ERR_DIV0)
    rc, r = run([ins(LOADK, 1, imm=0), ins(LOADK, 2, imm=1), ins(FADD, 3, 1, 2),
                 ins(FSUB, 4, 1, 2), ins(FMUL, 5, 1, 2), ins(FDIV, 6, 1, 2), END], [7.5, 2.5])
    check("f64 add/sub/mul/div", [r[n].f for n in (3, 4, 5, 6)], [10.0, 5.0, 18.75, 3.0])


def test_integer_extensions():
    values = [0, 1, -1, 7, -7, 63, 64, 2**62, -2**63, 2**63 - 1]

    def signed(v):
        return (v + 2**63) % 2**64 - 2**63

    def rem(a, b):  # C semantics: the sign follows the dividend
        r = abs(a) % abs(b)
        return -r if a < 0 else r

    wrong = []
    for x in values:
        for y in values:
            ops = [AND, OR, XOR, SHL, SHR, SAR] + ([MOD] if y else [])
            code = [ins(LOADK, 1, imm=0), ins(LOADK, 2, imm=1)]
            code += [ins(op, 3 + n, 1, 2) for n, op in enumerate(ops)]
            rc, r = run(code + [END], [x, y], out=10)
            expected = [x & y, x | y, x ^ y, signed(x << (y & 63)),
                        signed((x % 2**64) >> (y & 63)), x >> (y & 63)]
            expected += [rem(x, y)] if y else []
            if rc or [r[3 + n].i for n in range(len(ops))] != expected:
                wrong.append((x, y))
    check("MOD / AND / OR / XOR / SHL / SHR / SAR", wrong, [])
    check("mod by zero", run([li(1, 1), li(2, 0), ins(MOD, 3, 1, 2), END])[0], ERR_DIV0)


def test_conversions():
    rc, r = run([li(1, -5), ins(I2F, 2, 1), END])
    check("I2F", (r[2].f, r[2].t), (-5.0, T_FLOAT))
    cases = [(2.9, 2), (-2.9, -2), (math.nan, 0), (math.inf, 2**63 - 1),
             (-math.inf, -2**63), (1e300, 2**63 - 1), (-1e300, -2**63), (-2.0**63, -2**63)]
    wrong = []
    for value, expected in cases:
        rc, r = run([ins(LOADK, 1, imm=0), ins(F2I, 2, 1), END], [value])
        if (r[2].i, r[2].t) != (expected, T_INT):
            wrong.append((value, r[2].i))
    check("F2I truncates, saturates, NaN -> 0", wrong, [])


def test_atomics():
    code = [li(1, 4096), ins(ANEW, 2, 1), li(3, 16), ins(AALLOC, 4, 2, 3),
            li(5, 10), ins(ASTORE, 4, 5, 0, 8), ins(ALOAD, 10, 4, 0, 8),
            li(11, 10), li(6, 20), ins(CAS, 11, 4, 6, 8),     # succeeds
            li(12, 10), li(7, 30), ins(CAS, 12, 4, 7, 8),     # fails
            ins(ALOAD, 13, 4, 0, 8), END]
    rc, r = run(code, out=16)
    check("atomic load/store/CAS", (rc, r[10].i, r[11].i, r[12].i, r[13].i), (0, 10, 10, 20, 20))
    for name, instruction in [("load", ins(ALOAD, 5, 4, 0, 4)), ("store", ins(ASTORE, 4, 5, 0, 4)),
                              ("CAS", ins(CAS, 5, 4, 5, 4))]:
        check(f"unaligned atomic {name} traps",
              run(code[:4] + [instruction, END])[0], ERR_ALIGN)


def test_tag_and_globals():
    rc, r = run([ins(LOADK, 1, imm=0), ins(TAG, 2, 1, 0), ins(TAG, 3, 1, 1),
                 ins(GLOBAL, 0, 1, 1, 255), ins(CALL, 5, imm=2), END,
                 ins(GLOBAL, 4, 0, 0, 255), ins(TAG, 0, 4, 1), ins(RET, 0)], [b"hello"])
    check("TAG type and length", (r[2].i, r[3].i), (T_STR, 5))
    check("GLOBAL is visible in a callee", (rc, r[5].i), (0, 5))


def test_compare():
    values = [-2, 0, 3, -1.5, 0.0, 3.0, math.nan]
    wrong = []
    for x in values:
        for y in values:
            rc, r = run([ins(LOADK, 1, imm=0), ins(LOADK, 2, imm=1), ins(EQ, 3, 1, 2),
                         ins(LT, 4, 1, 2), ins(LE, 5, 1, 2), END], [x, y])
            got = [r[n].v for n in (3, 4, 5)]
            if got != [int(x == y), int(x < y), int(x <= y)] or r[3].t != T_BOOL:
                wrong.append((x, y, got))
    check("CMP_* int/float/NaN", wrong, [])


def test_branch_truthiness():
    wrong = []
    for value, truth in [(0, False), (5, True), (0.0, False), (-0.0, False),
                         (0.5, True), (b"", False), (b"a", True)]:
        rc, _ = run([ins(LOADK, 1, imm=0), ins(JF, 1, imm=3), li(2, 1), ins(HALT, 2),
                     li(2, 0), ins(HALT, 2)], [value])
        if rc != int(truth):
            wrong.append(value)
    check("JMP_IF_FALSE", wrong, [])


def test_calls():
    # a function that recurses forever -> out of frames
    for step, what in [(1, "out of call frames"), (255, "out of register stack")]:
        code = [ins(CALL, 1, imm=2), END, ins(CALL, step, imm=0), ins(RET)]
        check(f"infinite recursion: {what}", run(code)[0], ERR_STACK)
    check("RET at the bottom = HALT", run([li(1, 9), ins(RET, 1)])[0], 9)


def test_memory():
    code = [li(1, 4096), ins(ANEW, 2, 1), li(3, 64), ins(AALLOC, 4, 2, 3),
            ins(LOADK, 5, imm=0),
            ins(STORE, 4, 5, 8, 0), ins(LOAD, 10, 4, 1, 0), ins(LOAD, 11, 4, 2, 0),
            ins(LOAD, 12, 4, 4, 0), ins(LOAD, 13, 4, 8, 0),
            ins(STORE, 4, 5, 16, 16), ins(LOAD, 14, 4, 16, 16),
            ins(ARESET, 2, 0), ins(AALLOC, 6, 2, 3), ins(EQ, 15, 4, 6),
            li(3, 1 << 20), ins(AALLOC, 7, 2, 3),
            ins(ARESET, 2, 1), END]
    rc, r = run(code, [0x1122334455667788], out=16)
    check("MEM_LOAD 8/16/32/64", [r[n].v for n in (10, 11, 12, 13)],
          [0x88, 0x7788, 0x55667788, 0x1122334455667788])
    check("zval store/load", (r[14].v, r[14].t), (0x1122334455667788, T_INT))
    check("ARENA_RESET reuses space", (rc, r[15].v), (0, 1))
    check("oversized ALLOC -> null", r[7].t, T_NULL)
    check("destroying RESET -> null handle", r[2].t, T_NULL)
    check("ALLOC on a non-arena", run([li(2, 5), li(3, 8), ins(AALLOC, 4, 2, 3), END])[0],
          ERR_TYPE)


def test_fibers():
    # a child fiber ends with RET: the value reaches the root fiber; switching back fails
    code = [li(1, 40), ins(FIBER, 2, 1, SPAWN, 4), ins(FIBER, 3, 2, SWAP),
            ins(FIBER, 0, 2, FREE), ins(HALT, 3),
            li(1, 2), ins(ADD, 2, 0, 1), ins(RET, 2)]
    check("fiber RET returns a value", run(code)[0], 42)
    code = [li(1, 0), ins(FIBER, 2, 1, SPAWN, 3), ins(FIBER, 3, 2, SWAP),
            ins(FIBER, 3, 2, SWAP), ins(RET, 1)]
    check("switch to a finished fiber", run(code)[0], ERR_FIBER)
    code = [ins(FIBER, 1, 0, SELF), ins(FIBER, 0, 1, FREE), END]
    check("free the running fiber", run(code)[0], ERR_FIBER)


def memory_use():
    """Virtual / committed memory of this process, in bytes."""
    if WINDOWS:
        class Counters(C.Structure):
            _fields_ = [("cb", C.c_uint32), ("faults", C.c_uint32)] + [
                (f"f{i}", C.c_size_t) for i in range(8)]
        info = Counters(cb=C.sizeof(Counters))
        query = C.WinDLL("kernel32").K32GetProcessMemoryInfo
        query.argtypes = [C.c_void_p, C.c_void_p, C.c_uint32]
        assert query(C.c_void_p(-1), C.byref(info), info.cb)
        return info.f6  # PagefileUsage
    if MACOS:
        return int(subprocess.check_output(["ps", "-o", "vsz=", "-p", str(os.getpid())])) * 1024
    with open("/proc/self/statm") as f:
        return int(f.read().split()[0]) * os.sysconf("SC_PAGE_SIZE")


# each leaking run would lose more than 1 MiB, so 500 runs far exceed these limits
LEAK_LIMIT = (64 if MACOS else 16 if WINDOWS else 1) << 20


def test_no_leak():
    # arenas and fibers not freed by the bytecode: the VM must clean them up
    code = [li(1, 1 << 20), ins(ANEW, 2, 1), ins(FIBER, 3, 1, SPAWN, 2), END, ins(RET, 0)]
    for _ in range(20):
        run(code)
    before = memory_use()
    for _ in range(500):
        run(code)
    first = memory_use() - before
    for _ in range(1000):
        run(code)
    total = memory_use() - before
    print(f"     memory growth: {first} bytes after 500 runs, {total} bytes after 1500 runs")
    # a real leak grows in both windows; Python's allocator only jumps once
    check("no leak after 1500 runs", min(first, total - first) < LEAK_LIMIT, True)


def test_verifier():
    cases = {
        "unknown opcode": [ins(42), END],
        "tag selector": [ins(TAG, 0, 0, 2), END],
        "global slot out of range": [ins(GLOBAL, 0, 0, 0, 256), END],
        "global mode": [ins(GLOBAL, 0, 0, 2), END],
        "LOADK out of pool": [ins(LOADK), END],
        "jump past the end": [ins(JMP, imm=2), END],
        "jump before the start": [ins(JMP, imm=-1), END],
        "spawn out of range": [ins(FIBER, 1, 0, SPAWN, 99), END],
        "unknown fiber mode": [ins(FIBER, 0, 0, 4), END],
        "unknown width": [ins(LOAD, 0, 0, 3), END],
        "store f64": [ins(STORE, 0, 0, 9), END],
        "syscall register overflow": [ins(SYSCALL, 0, 255, 2, 1), END],
        "too many ffi arguments": [ins(FFI, 0, 0, 13), END],
        "missing terminator": [ins(NOP)],
    }
    for name, code in cases.items():
        check(f"verifier: {name}", run(code)[0], ERR_VERIFY)


def test_verifier_boundaries():
    # verify.inc exists once per architecture: these cases keep the copies identical
    def run_image(blob, n=8):
        buf = C.create_string_buffer(blob, len(blob))
        return run_ex(buf, len(blob), (Zval * n)(), n)

    good = image([li(0, 0), END], [b"ab"])
    code_off = struct.unpack_from("<I", good, 20)[0]

    def patched(offset, fmt, value):
        blob = bytearray(good)
        struct.pack_into(fmt, blob, offset, value)
        return bytes(blob)

    check("boundary: unpatched image runs", run_image(good), 0)
    bad_format = {
        "shorter than the header": good[:31],
        "version": patched(4, "<H", 2),
        "constant count past the end": patched(8, "<I", 0xFFFFFFFF),
        "no instructions": patched(12, "<I", 0),
        "code count past the end": patched(12, "<I", 0xFFFFFFFF),
        "misaligned constant offset": patched(16, "<I", 36),
        "misaligned code offset": patched(20, "<I", code_off + 4),
        "data offset past the end": patched(24, "<I", 0xFFFFFFFF),
        "data size past the end": patched(28, "<I", 3),
    }
    for name, blob in bad_format.items():
        check(f"format: {name}", run_image(blob), ERR_FORMAT)
    check("format: more than 256 host registers", run_image(good, 257), ERR_FORMAT)

    # constant 0 starts at byte 32: payload (offset), type, aux (length)
    bad_const = {
        "pointer constant": patched(40, "<I", T_PTR),
        "string offset out of data": patched(32, "<Q", 3),
        "string offset wraps around": patched(32, "<Q", 2**64 - 1),
        "string length out of data": patched(44, "<I", 3),
    }
    for name, blob in bad_const.items():
        check(f"verifier: {name}", run_image(blob), ERR_VERIFY)

    rejected = {
        "jump to one past the end": [ins(JMP, imm=2), END],
        "reset mode 2": [ins(ARESET, 0, 2), END],
        "syscall id out of range": [ins(SYSCALL, 0, 0, 0, 28), END],
        "syscall with 7 arguments": [ins(SYSCALL, 0, 0, 7, 1), END],
        "ffi return kind 3": [ins(FFI, 0, 0, 0, 3), END],
        "ffi register overflow": [ins(FFI, 0, 245, 12), END],
    }
    for name, code in rejected.items():
        check(f"verifier: {name}", run(code)[0], ERR_VERIFY)

    # the largest legal values, placed after HALT so they are verified but not run
    accepted = {
        "syscall using the last registers": ins(SYSCALL, 0, 250, 6, 13),
        "ffi using the last registers": ins(FFI, 0, 244, 12, 2),
        "jump to the last instruction": ins(JMP, imm=1),
    }
    for name, instruction in accepted.items():
        check(f"verifier accepts: {name}", run([END, instruction, END])[0], 0)


def test_ffi():
    ext = C.CDLL(str(BUILD / FFILIB))
    libm = C.CDLL(LIBM)

    def ptr(lib_, name):
        return Zval(C.cast(getattr(lib_, name), C.c_void_p).value, T_PTR, 0)

    code = [li(n, n) for n in range(1, 9)] + [ins(FFI, 0, 1, 8), END]
    rc, r = run(code, regs=[ptr(ext, "ffi_sum8")], out=9)
    check("FFI 8 arguments", r[0].i, sum(n * n for n in range(1, 9)))
    code = [li(n, n) for n in range(1, 11)] + [ins(FFI, 0, 1, 10), END]
    rc, r = run(code, regs=[ptr(ext, "ffi_sum10")], out=11)
    check("FFI 10 arguments (stack spill)", r[0].i, sum(n * n for n in range(1, 11)))
    rc, r = run([li(1, 3), ins(LOADK, 2, imm=0), li(3, 4), ins(LOADK, 4, imm=1),
                 ins(FFI, 0, 1, 4, 1), END], [1.5, 0.25], [ptr(ext, "ffi_mix")])
    check("FFI interleaved int + double", (r[0].f, r[0].t), (5.5, T_FLOAT))
    rc, r = run([ins(FFI, 0, 0, 0, 2), END], regs=[ptr(ext, "ffi_neg32")])
    check("FFI int32 return", r[0].i, -5)
    rc, r = run([ins(FFI, 0, 0, 0), END], regs=[ptr(ext, "ffi_aligned")])
    check("FFI 16-byte stack alignment", r[0].v, 1)
    rc, r = run([ins(LOADK, 1, imm=0), ins(FFI, 0, 1, 1, 1), END], [2.0], [ptr(libm, "sqrt")])
    check("FFI libm sqrt(2.0)", r[0].f, math.sqrt(2.0))


def test_code_cache_api():
    page = code_alloc(4096)
    C.memmove(page, NATIVE_ADD, len(NATIVE_ADD))
    check("code_seal", code_seal(page, 4096), 0)
    add = C.CFUNCTYPE(I, I, I)(page)
    check("call code in the code cache", add(40, 2), 42)
    if WINDOWS:
        class Region(C.Structure):
            _fields_ = [("base", C.c_void_p), ("alloc", C.c_void_p), ("aprot", C.c_uint32),
                        ("partition", C.c_uint16), ("size", C.c_size_t),
                        ("state", C.c_uint32), ("protect", C.c_uint32), ("type", C.c_uint32)]
        region = Region()
        query = C.WinDLL("kernel32").VirtualQuery
        query.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t]
        query(page, C.byref(region), C.sizeof(region))
        check("W^X: sealed page is read + execute only", region.protect, 0x20)
    elif not MACOS:
        perms = next((line.split()[1] for line in open("/proc/self/maps")
                      if int(line.split("-")[0], 16) <= page
                      < int(line.split()[0].split("-")[1], 16)), "")
        check("W^X: sealed page is not writable", perms[:3], "r-x")
    code_free(page, 4096)


def test_syscalls():
    # IDs, flags and errno follow the AXP convention: one script is right on every OS
    READ, WRITE, OPENAT, CLOSE, SOCKET, KILL = 0, 1, 2, 3, 8, 13
    AT_FDCWD, CREATE_TRUNC_WRITE = -100, 1 | 0x40 | 0x200
    call = api("axp_sys", I, U, I, I, I, I, I, I)

    def sys_(number, *args):
        return call(number, *args, *[0] * (6 - len(args)))

    with tempfile.TemporaryDirectory() as tmp:
        path = C.create_string_buffer(os.path.join(tmp, "unicode-ü.txt").encode())
        text = C.create_string_buffer(b"axp syscall", 11)
        got = C.create_string_buffer(64)
        fd = sys_(OPENAT, AT_FDCWD, C.addressof(path), CREATE_TRUNC_WRITE, 0o644)
        check("sys openat creates a file", fd > 2, True)
        check("sys write file", sys_(WRITE, fd, C.addressof(text), 11), 11)
        check("sys close", sys_(CLOSE, fd), 0)
        fd = sys_(OPENAT, AT_FDCWD, C.addressof(path), 0)
        check("sys read file", (sys_(READ, fd, C.addressof(got), 64), got.value),
              (11, b"axp syscall"))
        check("sys read at end of file", sys_(READ, fd, C.addressof(got), 64), 0)
        sys_(CLOSE, fd)
        missing = C.create_string_buffer(os.path.join(tmp, "khong-co").encode())
        check("sys openat missing file -> -ENOENT",
              sys_(OPENAT, AT_FDCWD, C.addressof(missing), 0), -2)
    sock = sys_(SOCKET, 2, 1, 0)
    check("sys socket", sock > 2, True)
    check("sys close socket", sys_(CLOSE, sock), 0)
    check("sys kill 0 (process is alive)", sys_(KILL, os.getpid(), 0), 0)
    check("sys unknown id -> -ENOSYS", sys_(99), -38)


(S_READ, S_WRITE, S_OPENAT, S_CLOSE, S_SOCKET, S_KILL, S_BIND, S_LISTEN, S_ACCEPT, S_CONNECT,
 S_SETSOCKOPT, S_SHUTDOWN, S_CLOCK, S_RANDOM, S_SPAWN, S_WAIT, S_LSEEK, S_FSTAT, S_UNLINK,
 S_MKDIR) = (0, 1, 2, 3, 8, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27)
_axp_sys = api("axp_sys", I, U, I, I, I, I, I, I)


def sys_call(number, *args):
    """Call a logical syscall; ctypes buffers are passed by address."""
    values = [C.addressof(a) if isinstance(a, (C.Array, C.Structure, C.c_uint32)) else a
              for a in args]
    return _axp_sys(number, *values, *[0] * (6 - len(values)))


def text(value):
    return C.create_string_buffer(value.encode())


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def sockaddr(port):
    # the Linux struct sockaddr_in layout, on every OS
    return C.create_string_buffer(
        struct.pack("<H", 2) + struct.pack(">H", port) + bytes([127, 0, 0, 1]) + bytes(8), 16)


def test_time_and_random():
    first = sys_call(S_CLOCK)
    time.sleep(0.05)
    elapsed = sys_call(S_CLOCK) - first
    check("sys monotonic clock in nanoseconds", 40e6 < elapsed < 5e9, True)
    a, b = C.create_string_buffer(600), C.create_string_buffer(600)
    check("sys getrandom length", (sys_call(S_RANDOM, a, 600), sys_call(S_RANDOM, b, 600)),
          (600, 600))
    check("sys getrandom is random", a.raw != b.raw and any(a.raw[-64:]), True)


def test_filesystem():
    with tempfile.TemporaryDirectory() as tmp:
        folder, path = text(os.path.join(tmp, "dir")), text(os.path.join(tmp, "dir", "f"))
        check("sys mkdir", sys_call(S_MKDIR, folder, 0o755), 0)
        check("sys mkdir existing -> -EEXIST", sys_call(S_MKDIR, folder, 0o755), -17)
        fd = sys_call(S_OPENAT, -100, path, 2 | 0x40, 0o644)
        sys_call(S_WRITE, fd, text("hello world"), 11)
        check("sys lseek to the end", sys_call(S_LSEEK, fd, 0, 2), 11)
        sys_call(S_LSEEK, fd, 6, 0)
        got = C.create_string_buffer(16)
        check("sys read after seek", (sys_call(S_READ, fd, got, 16), got.value), (5, b"world"))
        stat = (C.c_uint64 * 3)()
        check("sys fstat", sys_call(S_FSTAT, fd, stat), 0)
        check("sys fstat size and type", (stat[0], stat[1] & 0xF000), (11, 0x8000))
        check("sys fstat mtime", abs(stat[2] / 1e9 - time.time()) < 60, True)
        sys_call(S_CLOSE, fd)
        check("sys unlink file", sys_call(S_UNLINK, path, 0), 0)
        check("sys unlink missing -> -ENOENT", sys_call(S_UNLINK, path, 0), -2)
        check("sys remove directory", sys_call(S_UNLINK, folder, 0x200), 0)
        check("sys directory is gone", os.path.exists(folder.value.decode()), False)


def test_sockets():
    port = free_port()
    address = sockaddr(port)
    server, client = sys_call(S_SOCKET, 2, 1, 0), sys_call(S_SOCKET, 2, 1, 0)
    one = C.c_uint32(1)
    check("sys setsockopt SO_REUSEADDR", sys_call(S_SETSOCKOPT, server, 1, 2, one, 4), 0)
    check("sys bind", sys_call(S_BIND, server, address, 16), 0)
    check("sys listen", sys_call(S_LISTEN, server, 8), 0)
    check("sys connect", sys_call(S_CONNECT, client, address, 16), 0)
    check("sys setsockopt TCP_NODELAY", sys_call(S_SETSOCKOPT, client, 6, 1, one, 4), 0)
    peer, length = C.create_string_buffer(16), C.c_uint32(16)
    conn = sys_call(S_ACCEPT, server, peer, length, 0)
    check("sys accept", conn > 2, True)
    check("sys accept reports the peer in Linux layout",
          (struct.unpack_from("<H", peer.raw)[0], peer.raw[4:8]), (2, bytes([127, 0, 0, 1])))
    got = C.create_string_buffer(16)
    check("sys write socket", sys_call(S_WRITE, client, text("ping"), 4), 4)
    check("sys read socket", (sys_call(S_READ, conn, got, 16), got.value), (4, b"ping"))
    check("sys shutdown", sys_call(S_SHUTDOWN, client, 1), 0)
    check("sys read after shutdown = end", sys_call(S_READ, conn, got, 16), 0)
    for fd in (conn, client, server):
        sys_call(S_CLOSE, fd)
    refused = sys_call(S_SOCKET, 2, 1, 0)
    check("sys connect refused -> -ECONNREFUSED",
          sys_call(S_CONNECT, refused, sockaddr(free_port()), 16), -111)
    sys_call(S_CLOSE, refused)


def spawn(*args):
    strings = [a.encode() for a in args]
    argv = (C.c_char_p * (len(strings) + 1))(*strings, None)
    return sys_call(S_SPAWN, text(args[0]), C.addressof(argv))


def test_processes():
    python = sys.executable
    pid = spawn(python, "-c", "import sys; sys.exit(7)")
    check("sys spawn", pid > 0, True)
    check("sys wait returns the exit code", sys_call(S_WAIT, pid, 0), 7)
    check("sys wait twice -> -ECHILD", sys_call(S_WAIT, pid, 0), -10)
    tricky = ["a b", 'q"x', "tail\\", "", 'both\\"']
    script = f"import sys; sys.exit(0 if sys.argv[1:] == {tricky!r} else 3)"
    check("sys spawn keeps arguments intact", sys_call(S_WAIT, spawn(python, "-c", script, *tricky), 0), 0)
    pid = spawn(python, "-c", "import time; time.sleep(30)")
    check("sys wait without hanging -> -EAGAIN", sys_call(S_WAIT, pid, 1), -11)
    check("sys kill", sys_call(S_KILL, pid, 9), 0)
    check("sys wait after kill", sys_call(S_WAIT, pid, 0), 137)
    check("sys spawn missing program -> -ENOENT", spawn("/no/such/program"), -2)


def test_arena_api():
    a = arena_create(8192)
    p = arena_alloc(a, 100)
    q = arena_alloc(a, 1)
    check("arena 16-byte alignment", (p % 16, q - p), (0, 112))
    arena_reset(a)
    check("arena reset", arena_alloc(a, 1), p)
    check("oversized arena allocation", arena_alloc(a, 2**63), None)
    arena_destroy(a)


def sqe(opcode, fd, addr, length, user_data, off=0, flags=0):
    s = struct.pack("<BBHiQQIIQ", opcode, 0, 0, fd, off, addr, length, flags, user_data)
    return C.create_string_buffer(s.ljust(64, b"\0"), 64)


class Pipe:
    """A pipe: `ring` is the end given to axp_uring, the other belongs to the test."""

    count = 0

    def __init__(self, ring_writes):
        if WINDOWS:
            import _winapi
            Pipe.count += 1
            name = rf"\\.\pipe\axp-{os.getpid()}-{Pipe.count}"
            self.ring = _winapi.CreateNamedPipe(name, 3 | 0x40000000, 0, 1,
                                                65536, 65536, 0, 0)
            self.peer = _winapi.CreateFile(name, 0xC0000000, 0, 0, 3, 0, 0)
            self.send = lambda data: _winapi.WriteFile(self.peer, data)
            self.recv = lambda n: _winapi.ReadFile(self.peer, n)[0]
            self.ends, self.shut = (self.ring, self.peer), _winapi.CloseHandle
        else:
            rd, wr = os.pipe()
            self.ring, self.peer = (wr, rd) if ring_writes else (rd, wr)
            self.send = lambda data: os.write(self.peer, data)
            self.recv = lambda n: os.read(self.peer, n)
            self.ends, self.shut = (rd, wr), os.close

    def close(self):
        for end in self.ends:
            self.shut(end)


def test_uring():
    IORING_OP_READ, IORING_OP_WRITE = 22, 23
    ring = C.create_string_buffer(144)
    rc = uring_init(ring, 8, 0)
    check("io_uring setup", rc, 0)
    if rc:
        return
    cqe = C.create_string_buffer(16)
    out, inp = Pipe(ring_writes=True), Pipe(ring_writes=False)

    msg = C.create_string_buffer(b"ring!", 5)
    check("uring submit", uring_submit(ring, sqe(IORING_OP_WRITE, out.ring, C.addressof(msg), 5, 7)), 1)
    check("uring wait (poll)", uring_wait(ring, cqe, 1_000_000), 0)
    check("uring cqe", struct.unpack("<QiI", cqe.raw)[:2], (7, 5))
    check("uring data", out.recv(16), b"ring!")

    # idle: once the spins run out it must sleep in the kernel without burning CPU
    got = C.create_string_buffer(4)
    uring_submit(ring, sqe(IORING_OP_READ, inp.ring, C.addressof(got), 4, 8))
    timer = threading.Timer(0.3, inp.send, (b"late",))
    cpu, wall = time.process_time(), time.monotonic()
    timer.start()
    check("uring wait (sleep)", uring_wait(ring, cqe, 100), 0)
    cpu, wall = time.process_time() - cpu, time.monotonic() - wall
    check("sleeping costs no CPU", (wall >= 0.25, cpu < 0.1), (True, True))
    check("late data", got.raw, b"late")

    # more rounds than slots, so the ring indices wrap around
    bad = 0
    for n in range(40):
        uring_submit(ring, sqe(IORING_OP_WRITE, out.ring, C.addressof(msg), 1, n))
        uring_wait(ring, cqe, 1000)
        bad += struct.unpack("<QiI", cqe.raw)[:2] != (n, 1)
        out.recv(1)
    check("uring wraps around 40 times", bad, 0)
    uring_close(ring)
    out.close()
    inp.close()


def test_ring_network():
    OP_TIMEOUT, OP_ACCEPT, OP_CONNECT, OP_READ, OP_WRITE = 11, 13, 16, 22, 23
    ring, cqe = C.create_string_buffer(144), C.create_string_buffer(16)
    check("ring setup for sockets", uring_init(ring, 16, 0), 0)

    def reap(count):
        results = {}
        for _ in range(count):
            if uring_wait(ring, cqe, 100):
                break
            user_data, res = struct.unpack("<QiI", cqe.raw)[:2]
            results[user_data] = res
        return results

    def timespec(milliseconds):
        return (C.c_int64 * 2)(milliseconds // 1000, milliseconds % 1000 * 1_000_000)

    port = free_port()
    address = sockaddr(port)
    server, client = sys_call(S_SOCKET, 2, 1, 0), sys_call(S_SOCKET, 2, 1, 0)
    sys_call(S_BIND, server, address, 16)
    sys_call(S_LISTEN, server, 8)

    peer, length = C.create_string_buffer(16), C.c_uint32(16)
    uring_submit(ring, sqe(OP_ACCEPT, server, C.addressof(peer), 0, 1, off=C.addressof(length)))
    check("ring connect submit",
          uring_submit(ring, sqe(OP_CONNECT, client, C.addressof(address), 0, 2, off=16)), 1)
    done = reap(2)
    conn = done.get(1, -1)
    check("ring accept and connect", (conn > 2, done.get(2)), (True, 0))
    check("ring accept reports the peer", (struct.unpack_from("<H", peer.raw)[0], peer.raw[4:8]),
          (2, bytes([127, 0, 0, 1])))

    message, got = text("over the ring"), C.create_string_buffer(32)
    uring_submit(ring, sqe(OP_READ, conn, C.addressof(got), 32, 3))
    uring_submit(ring, sqe(OP_WRITE, client, C.addressof(message), 13, 4))
    done = reap(2)
    check("ring read/write on accepted socket", (done.get(3), done.get(4), got.value),
          (13, 13, b"over the ring"))

    delay = timespec(150)
    start = time.monotonic()
    uring_submit(ring, sqe(OP_TIMEOUT, -1, C.addressof(delay), 1, 5))
    done = reap(1)
    check("ring timeout expires with -ETIME", done.get(5), -62)
    check("ring timeout waits", time.monotonic() - start >= 0.12, True)

    # a timeout must fire while a read is still pending
    delay = timespec(50)
    uring_submit(ring, sqe(OP_READ, conn, C.addressof(got), 32, 6))
    uring_submit(ring, sqe(OP_TIMEOUT, -1, C.addressof(delay), 1, 7))
    check("ring timeout beats an idle read", reap(1), {7: -62})
    sys_call(S_WRITE, client, text("late"), 4)
    check("ring pending read completes later", reap(1), {6: 4})

    refused = sys_call(S_SOCKET, 2, 1, 0)
    nobody = sockaddr(free_port())
    uring_submit(ring, sqe(OP_CONNECT, refused, C.addressof(nobody), 0, 8, off=16))
    check("ring connect refused", reap(1), {8: -111})

    # closing with an accept and a timeout still pending must not hang or crash
    delay = timespec(30_000)
    uring_submit(ring, sqe(OP_ACCEPT, server, 0, 0, 9))
    uring_submit(ring, sqe(OP_TIMEOUT, -1, C.addressof(delay), 1, 10))
    uring_close(ring)
    check("ring close with pending operations", True, True)
    for fd in (refused, conn, client, server):
        sys_call(S_CLOSE, fd)


def test_fiber_speed():
    blob = (BYTECODE / "fiber.axbc").read_bytes()
    buf = C.create_string_buffer(blob, len(blob))
    best, rc = math.inf, None
    for _ in range(5):
        t = time.perf_counter()
        rc = run_ex(buf, len(blob), None, 0)
        best = min(best, (time.perf_counter() - t) * 1000)
    # criterion: 1,000,000 switches < 20 ms; this benchmark performs 2,000,000
    limit = float(os.environ.get("AXP_FIBER_MAX_MS", "40"))
    print(f"     2,000,000 switches: {best:.2f} ms (limit {limit:g} ms)")
    check("fiber ping-pong is correct", rc, 0)
    check("fiber ping-pong is fast enough", best < limit, True)


for test in [v for k, v in list(globals().items()) if k.startswith("test_")]:
    test()
print(f"\n{len(failures)} failures")
sys.exit(1 if failures else 0)
