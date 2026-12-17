"""Whole-program linking: turns every function's already-encoded
bytes plus the shared string-literal pool into one `.text` blob and
resolves the fixups the per-function codegen could not (calls to
other functions, RIP-relative loads of `.rodata` data) now that every
function's address within `.text` -- and, once `.text`'s total size
is known, `.rodata`'s own base address -- is fixed (elf.md §3:
"addresses are assigned... internal relocations are applied only
after").

No external linker is involved (elf.md §1): this *is* the linker,
just one that only ever has to resolve references within a single
whole-program compilation (PLAN §4.1: "whole program is one
compilation unit").

**M4's naive tier vs. M5's real RegAlloc tier.** `codegen_ssa.py`'s
register-allocated `compile_function` is the real backend from here
on (`regalloc_limit=None`); `codegen.py`'s one-stack-slot-per-value
tier survives only as `--regalloc-limit`'s and the fuzzer's
reference/comparison path, since both tiers implement the same
`compile_function(func, mangled_name, rodata, name_map) -> (bytes,
fixups)` contract and `assemble_function`/`Rodata`/fixup resolution
below are tier-agnostic either way."""

import struct

from bootstrap.axpc0.elf import mangle, writer
from bootstrap.axpc0.target.x86_64 import codegen, codegen_ssa, regs as R

START_NAME = "_start"


def _start_ops(main_mangled):
    return [
        # The kernel hands `_start` control with rsp%16==8 (as if it
        # had itself just been `call`ed), one byte short of the
        # alignment `call` requires -- abi.md §1.
        ("alu_imm", "sub", 8, R.RSP, 8),
        ("call", main_mangled),
        ("mov_rr", 4, R.RDI, R.RETURN_REG),  # exit status = main()'s own return value
        ("mov_imm", R.RAX, 231),              # sys_exit_group
        ("syscall",),
    ]


def link_module(ir_module, module_path, regalloc_limit=None, naive=False):
    """Returns the finished ELF file as `bytes`. `regalloc_limit`
    forces the real tier's register pools down to N entries each
    (`axp build --regalloc-limit=N`, `tools/regalloc_stress.py`);
    `naive=True` instead builds with M4's old tier entirely (the
    `repro`/differential-fuzzing reference path -- the two tiers must
    agree on every program, since both are checked against the same
    `ir/interp.py` oracle)."""
    rodata = codegen.Rodata()
    mangled = {f.name: mangle.mangle_function(module_path, f.name) for f in ir_module.functions}
    if any(name == START_NAME for name in mangled.values()):
        raise codegen.CodegenError("a user function mangled to the reserved name '_start'")
    if ir_module.function("main") is None:
        # Collect's own qualified-name scheme is not module-prefixed
        # yet (PROGRESS.md's M3 notes), so "main" is still the bare
        # IR function name to look for.
        raise codegen.CodegenError("no 'main' function to call from _start")
    main_mangled = mangled["main"]

    if naive:
        compiled = {mangled[f.name]: codegen.compile_function(f, mangled[f.name], rodata, mangled)
                    for f in ir_module.functions}
    else:
        compiled = {mangled[f.name]: codegen_ssa.compile_function(
                        f, mangled[f.name], rodata, mangled, regalloc_limit=regalloc_limit)
                    for f in ir_module.functions}
    start_bytes, start_fixups = codegen.assemble_function(_start_ops(main_mangled))

    text = bytearray(start_bytes)
    func_offset = {START_NAME: 0}
    global_fixups = [(off, kind, target) for off, kind, target in start_fixups]
    for name in sorted(compiled):  # elf.md §3: sorted mangled-name order
        func_offset[name] = len(text)
        body, fixups = compiled[name]
        for local_off, kind, target in fixups:
            global_fixups.append((len(text) + local_off, kind, target))
        text += body

    text_vaddr = writer.TEXT_VADDR
    rodata_vaddr = writer.align_up(text_vaddr + len(text), writer.PAGE)
    rodata_offset = {}
    cursor = 0
    rodata_entries = []
    for label, data in rodata.entries:
        rodata_offset[label] = cursor
        terminated = data + b"\x00"  # elf.md §4: one literal, one trailing NUL
        rodata_entries.append((label, terminated))
        cursor += len(terminated)
    rodata_size = writer.rodata_segment_size(rodata_entries)

    # M6: `.data` (non-zero `static` globals, real bytes) + `.bss`
    # (zero ones, address space only) start right after `.rodata`,
    # one page-aligned RW segment (elf.md §2). Every entry is padded
    # up to a multiple of 8 bytes before being placed, which is enough
    # to satisfy any alignment this scope ever hands out (scalars,
    # <=8 bytes) without `writer.py` needing to know per-global
    # alignment at all -- see `codegen.global_label` for the matching
    # `lea_rip` fixup label each `global_addr` instruction emits.
    data_vaddr = writer.align_up(rodata_vaddr + rodata_size, writer.PAGE)
    global_addr = {}
    data_entries = []
    data_cursor = 0
    for g in ir_module.globals:
        if g.init is None:
            continue
        label = codegen.global_label(g.name)
        padded = g.init + b"\x00" * ((-len(g.init)) % 8)
        global_addr[g.name] = data_vaddr + data_cursor
        data_entries.append((label, padded))
        data_cursor += len(padded)
    bss_cursor = 0
    for g in ir_module.globals:
        if g.init is not None:
            continue
        padded_size = g.size + ((-g.size) % 8)
        global_addr[g.name] = data_vaddr + data_cursor + bss_cursor
        bss_cursor += padded_size
    bss_size = bss_cursor

    for patch_off, kind, target in global_fixups:
        if kind == "call":
            if target not in func_offset:
                raise codegen.CodegenError("call to undefined function '{}'".format(target))
            target_addr = text_vaddr + func_offset[target]
        elif kind == "rip":
            if target in rodata_offset:
                target_addr = rodata_vaddr + rodata_offset[target]
            elif target.startswith("__axp_global$") and target[len("__axp_global$"):] in global_addr:
                target_addr = global_addr[target[len("__axp_global$"):]]
            else:
                raise codegen.CodegenError("reference to undefined rodata/global label '{}'".format(target))
        else:
            raise codegen.CodegenError("unknown fixup kind '{}'".format(kind))
        insn_end = text_vaddr + patch_off + 4
        rel = target_addr - insn_end
        text[patch_off:patch_off + 4] = struct.pack("<i", rel)

    symbols = [(START_NAME, func_offset[START_NAME], len(start_bytes), True)]
    for name, (body, _fixups) in compiled.items():
        symbols.append((name, func_offset[name], len(body), False))

    return writer.build_elf(bytes(text), symbols, rodata_entries, text_vaddr + func_offset[START_NAME],
                             data_entries=data_entries, bss_size=bss_size)
