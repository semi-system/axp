"""ELF64 static executable writer (elf.md), M4 subset.

Links the whole program's already-encoded function bytes (from
`target/x86_64/codegen.py`) and string-literal data into one
`ET_EXEC` file: no external linker, matching elf.md §1 ("the compiler
writes the executable itself"). The file uses one flat mapping --
file offset `X` is always loaded at virtual address `ELF_BASE + X` --
which trivially satisfies elf.md §2's "file offset == virtual
address (mod page size)" rule since `ELF_BASE` is itself page-aligned.

**M4 scope.** Two `PT_LOAD` segments only: `.text` (R-X, holding
every function plus `_start`) and a combined R segment holding
`.rodata` and `.note.axp.abi`. elf.md §2 also lists a third, R-W
segment for `.data`/`.bss` and separate `.text.cold`/altinstr/init-
fini sections -- none of those have any content yet (no `static`
globals are lowered until M6's runtime exists, and `.altinstructions`
is M8), so that segment is simply omitted rather than written empty;
PLAN's own milestone table does not ask for it before then.
"""

import struct

ELF_BASE = 0x400000
PAGE = 0x1000
TEXT_VADDR = ELF_BASE + PAGE

EM_X86_64 = 62
PT_LOAD = 1
PT_NOTE = 4
PF_X, PF_W, PF_R = 1, 2, 4

SHT_NULL, SHT_PROGBITS, SHT_SYMTAB, SHT_STRTAB, SHT_NOTE = 0, 1, 2, 3, 7
SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR = 1, 2, 4

STB_LOCAL, STB_GLOBAL = 0, 1
STT_FUNC, STT_OBJECT = 2, 1


def align_up(x, a):
    return (x + a - 1) // a * a


class StrTab:
    def __init__(self):
        self.data = bytearray(b"\x00")
        self._offset = {}

    def add(self, name):
        if name not in self._offset:
            self._offset[name] = len(self.data)
            self.data += name.encode("utf-8") + b"\x00"
        return self._offset[name]


def _note_axp_abi(frame_pointers=True):
    flags = (1 if False else 0) | (2 if frame_pointers else 0)  # bit0=CET (never, see mitigations.md), bit1=frame ptrs
    name = b"AXP\x00"
    desc = struct.pack("<HHI", 1, 0, flags)
    return struct.pack("<III", len(name), len(desc), 1) + name + desc


def build_elf(text, text_symbols, rodata_entries, entry_vaddr):
    """`text`: bytes for the whole .text section (already relocated).
    `text_symbols`: `[(name, offset, size, is_global)]`, offsets
    relative to the start of `text`.
    `rodata_entries`: `[(label, bytes)]`, each NUL-terminated by the
    caller already (elf.md §4).
    `entry_vaddr`: absolute address of `_start`.
    Returns the full ELF file as `bytes`.
    """
    text_vaddr = TEXT_VADDR
    text_size = len(text)
    text_file_off = PAGE

    rodata_vaddr = align_up(text_vaddr + text_size, PAGE)
    rodata_file_off = rodata_vaddr - ELF_BASE

    rodata_blob = bytearray()
    rodata_offsets = {}
    for label, data in rodata_entries:
        rodata_offsets[label] = len(rodata_blob)
        rodata_blob += data
    note = _note_axp_abi()
    note_offset_in_segment = len(rodata_blob)
    rodata_blob += note
    rodata_size = len(rodata_blob)

    strtab = StrTab()
    syms = [(0, 0, 0, 0, 0, 0)]  # the mandatory null symbol
    sym_entries = []
    for name, off, size, is_global in text_symbols:
        sym_entries.append((name, text_vaddr + off, size,
                             (STB_GLOBAL if is_global else STB_LOCAL), STT_FUNC))
    for label, _data in rodata_entries:
        sym_entries.append((label, rodata_vaddr + rodata_offsets[label], 0, STB_LOCAL, STT_OBJECT))
    # elf.md §7: local symbols first, then global; sorted by address then name within each group.
    locals_ = sorted((s for s in sym_entries if s[3] == STB_LOCAL), key=lambda s: (s[1], s[0]))
    globals_ = sorted((s for s in sym_entries if s[3] == STB_GLOBAL), key=lambda s: (s[1], s[0]))
    ordered = locals_ + globals_
    first_global_index = 1 + len(locals_)
    for name, addr, size, bind, typ in ordered:
        name_off = strtab.add(name)
        info = (bind << 4) | typ
        shndx = 1 if typ == STT_FUNC else 2  # 1 = .text, 2 = .rodata (section order below)
        syms.append((name_off, info, 0, shndx, addr, size))

    # ---- section layout (symtab/strtab/shstrtab are not loaded) ----
    shstrtab = StrTab()
    sh_names = {}
    for nm in (".text", ".rodata", ".note.axp.abi", ".symtab", ".strtab", ".shstrtab"):
        sh_names[nm] = shstrtab.add(nm)

    symtab_bytes = b"".join(struct.pack("<IBBHQQ", *s) for s in syms)

    phdr_count = 3  # text, rodata, note
    body_start = align_up(64 + phdr_count * 56, 16)
    # everything up to and including rodata must land at file offsets
    # consistent with the vaddrs chosen above; the ELF/program headers
    # and padding before .text always fit in the first PAGE.
    assert body_start <= text_file_off

    strtab_file_off = rodata_file_off + rodata_size
    strtab_bytes = bytes(strtab.data)
    shstrtab_file_off = strtab_file_off + len(strtab_bytes)
    shstrtab_bytes = bytes(shstrtab.data)
    symtab_file_off = shstrtab_file_off + len(shstrtab_bytes)
    shoff = symtab_file_off + len(symtab_bytes)

    # ---- ELF header ----
    e_ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\x00" * 8
    shnum = 7  # null, .text, .rodata, .note.axp.abi, .symtab, .strtab, .shstrtab
    ehdr = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        2,          # e_type = ET_EXEC
        EM_X86_64,
        1,          # e_version
        entry_vaddr,
        64,         # e_phoff
        shoff,      # e_shoff
        0,          # e_flags
        64,         # e_ehsize
        56, phdr_count,  # e_phentsize, e_phnum
        64, shnum,       # e_shentsize, e_shnum
        6,               # e_shstrndx
    )

    def phdr(p_type, flags, offset, vaddr, filesz, memsz, align):
        return struct.pack("<IIQQQQQQ", p_type, flags, offset, vaddr, vaddr, filesz, memsz, align)

    phdrs = (
        phdr(PT_LOAD, PF_R | PF_X, text_file_off, text_vaddr, text_size, text_size, PAGE)
        + phdr(PT_LOAD, PF_R, rodata_file_off, rodata_vaddr, rodata_size, rodata_size, PAGE)
        + phdr(PT_NOTE, PF_R, rodata_file_off + note_offset_in_segment,
               rodata_vaddr + note_offset_in_segment, len(note), len(note), 4)
    )

    def shdr(name_off, typ, flags, addr, offset, size, link, info, align, entsize):
        return struct.pack("<IIQQQQIIQQ", name_off, typ, flags, addr, offset, size, link, info, align, entsize)

    shdrs = shdr(0, SHT_NULL, 0, 0, 0, 0, 0, 0, 0, 0)
    shdrs += shdr(sh_names[".text"], SHT_PROGBITS, SHF_ALLOC | SHF_EXECINSTR,
                   text_vaddr, text_file_off, text_size, 0, 0, 16, 0)
    shdrs += shdr(sh_names[".rodata"], SHT_PROGBITS, SHF_ALLOC,
                   rodata_vaddr, rodata_file_off, len(rodata_blob) - len(note), 0, 0, 8, 0)
    shdrs += shdr(sh_names[".note.axp.abi"], SHT_NOTE, SHF_ALLOC,
                   rodata_vaddr + note_offset_in_segment, rodata_file_off + note_offset_in_segment,
                   len(note), 0, 0, 4, 0)
    shdrs += shdr(sh_names[".symtab"], SHT_SYMTAB, 0, 0, symtab_file_off, len(symtab_bytes),
                   5, first_global_index, 8, 24)  # link -> .strtab (index 5)
    shdrs += shdr(sh_names[".strtab"], SHT_STRTAB, 0, 0, strtab_file_off, len(strtab_bytes), 0, 0, 1, 0)
    shdrs += shdr(sh_names[".shstrtab"], SHT_STRTAB, 0, 0, shstrtab_file_off, len(shstrtab_bytes), 0, 0, 1, 0)

    out = bytearray(ehdr + phdrs)
    out += b"\x00" * (text_file_off - len(out))
    out += text
    out += b"\x00" * (rodata_file_off - len(out))
    out += rodata_blob
    out += strtab_bytes
    out += shstrtab_bytes
    out += symtab_bytes
    out += shdrs
    return bytes(out)
