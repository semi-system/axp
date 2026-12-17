"""ELF64 static executable writer (elf.md).

Links the whole program's already-encoded function bytes (from
`target/x86_64/codegen.py`) and string-literal data into one
`ET_EXEC` file: no external linker, matching elf.md §1 ("the compiler
writes the executable itself"). The file uses one flat mapping --
file offset `X` is always loaded at virtual address `ELF_BASE + X` --
which trivially satisfies elf.md §2's "file offset == virtual
address (mod page size)" rule since `ELF_BASE` is itself page-aligned.

**M4 scope, extended in M6.** `.text` (R-X) and a combined R segment
holding `.rodata` + `.note.axp.abi` existed since M4. M6 adds the
third, R-W segment elf.md §2 always listed: `.data` (non-zero-
initialized `static` globals, real file bytes) and `.bss` (zero-
initialized ones, reserved address space only -- `memsz` exceeds
`filesz` by exactly `bss_size`, the kernel zero-fills the rest). Both
live in *one* PT_LOAD segment, as elf.md §2 requires. When a program
declares no `static` globals at all (`data_entries` empty and
`bss_size == 0`), the segment/sections are omitted entirely rather
than written empty -- byte-for-byte identical to the M4-only output
for every such program, old or new. Separate `.text.cold`/altinstr/
init-fini sections are still future work (M8/M11/M6's own
constructors, in that order)."""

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


def rodata_segment_size(rodata_entries):
    """The exact size of the combined `.rodata` + `.note.axp.abi`
    segment `build_elf` writes -- exposed so `link.py` can compute
    where the *next* page-aligned segment (M6's `.data`/`.bss`) starts
    before `build_elf` itself runs, since RIP-relative fixups must be
    patched into `text` first."""
    return sum(len(data) for _label, data in rodata_entries) + len(_note_axp_abi())


def build_elf(text, text_symbols, rodata_entries, entry_vaddr, data_entries=(), bss_size=0):
    """`text`: bytes for the whole .text section (already relocated).
    `text_symbols`: `[(name, offset, size, is_global)]`, offsets
    relative to the start of `text`.
    `rodata_entries`: `[(label, bytes)]`, each NUL-terminated by the
    caller already (elf.md §4).
    `entry_vaddr`: absolute address of `_start`.
    `data_entries`: `[(label, bytes)]` for non-zero-initialized
    `static` globals (M6), each already padded by the caller
    (`link.py`) to a multiple of 8 bytes so every entry lands at an
    offset satisfying any alignment up to 8 without this function
    needing to know per-global alignment at all.
    `bss_size`: total bytes (already 8-byte-padded per global, same
    reasoning) reserved for zero-initialized globals -- contributes to
    `memsz` only, never to the file.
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

    has_data = bool(data_entries) or bss_size > 0
    data_vaddr = align_up(rodata_vaddr + rodata_size, PAGE)
    data_file_off = data_vaddr - ELF_BASE
    data_blob = bytearray()
    data_offsets = {}
    for label, data in data_entries:
        data_offsets[label] = len(data_blob)
        data_blob += data
    data_size = len(data_blob)
    # `.bss` globals get addresses right after `.data`'s own globals,
    # in the same segment (elf.md §2: one RW segment for both) -- the
    # caller (`link.py`) already names each `.bss` global's own offset
    # within `bss_size` starting from 0, so this just shifts them past
    # `.data`'s span.
    bss_vaddr = data_vaddr + data_size

    strtab = StrTab()
    syms = [(0, 0, 0, 0, 0, 0)]  # the mandatory null symbol
    sym_entries = []  # (name, addr, size, bind, typ, section)
    for name, off, size, is_global in text_symbols:
        sym_entries.append((name, text_vaddr + off, size,
                             (STB_GLOBAL if is_global else STB_LOCAL), STT_FUNC, "text"))
    for label, _data in rodata_entries:
        sym_entries.append((label, rodata_vaddr + rodata_offsets[label], 0, STB_LOCAL, STT_OBJECT, "rodata"))
    for label, data in data_entries:
        sym_entries.append((label, data_vaddr + data_offsets[label], len(data), STB_LOCAL, STT_OBJECT, "data"))
    # elf.md §7: local symbols first, then global; sorted by address then name within each group.
    locals_ = sorted((s for s in sym_entries if s[3] == STB_LOCAL), key=lambda s: (s[1], s[0]))
    globals_ = sorted((s for s in sym_entries if s[3] == STB_GLOBAL), key=lambda s: (s[1], s[0]))
    ordered = locals_ + globals_
    first_global_index = 1 + len(locals_)

    # ---- section layout (symtab/strtab/shstrtab are not loaded) ----
    shstrtab = StrTab()
    sh_names = {}
    section_names = [".text", ".rodata", ".note.axp.abi"]
    if has_data:
        section_names += [".data", ".bss"]
    section_names += [".symtab", ".strtab", ".shstrtab"]
    for nm in section_names:
        sh_names[nm] = shstrtab.add(nm)

    # 1 = .text, 2 = .rodata; .data/.bss only exist (indices 4/5) when has_data.
    shndx_of = {"text": 1, "rodata": 2, "data": 4 if has_data else None, "bss": 5 if has_data else None}
    for name, addr, size, bind, typ, section in ordered:
        name_off = strtab.add(name)
        info = (bind << 4) | typ
        syms.append((name_off, info, 0, shndx_of[section], addr, size))

    symtab_bytes = b"".join(struct.pack("<IBBHQQ", *s) for s in syms)

    phdr_count = 4 if has_data else 3  # text, rodata, note, (data/bss)
    body_start = align_up(64 + phdr_count * 56, 16)
    # everything up to and including rodata must land at file offsets
    # consistent with the vaddrs chosen above; the ELF/program headers
    # and padding before .text always fit in the first PAGE.
    assert body_start <= text_file_off

    tail_file_off = (data_file_off + data_size) if has_data else (rodata_file_off + rodata_size)
    strtab_file_off = tail_file_off
    strtab_bytes = bytes(strtab.data)
    shstrtab_file_off = strtab_file_off + len(strtab_bytes)
    shstrtab_bytes = bytes(shstrtab.data)
    symtab_file_off = shstrtab_file_off + len(shstrtab_bytes)
    shoff = symtab_file_off + len(symtab_bytes)

    # ---- ELF header ----
    e_ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\x00" * 8
    shnum = 9 if has_data else 7
    shstrndx = 8 if has_data else 6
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
        shstrndx,
    )

    def phdr(p_type, flags, offset, vaddr, filesz, memsz, align):
        return struct.pack("<IIQQQQQQ", p_type, flags, offset, vaddr, vaddr, filesz, memsz, align)

    phdrs = (
        phdr(PT_LOAD, PF_R | PF_X, text_file_off, text_vaddr, text_size, text_size, PAGE)
        + phdr(PT_LOAD, PF_R, rodata_file_off, rodata_vaddr, rodata_size, rodata_size, PAGE)
        + phdr(PT_NOTE, PF_R, rodata_file_off + note_offset_in_segment,
               rodata_vaddr + note_offset_in_segment, len(note), len(note), 4)
    )
    if has_data:
        phdrs += phdr(PT_LOAD, PF_R | PF_W, data_file_off, data_vaddr, data_size, data_size + bss_size, PAGE)

    def shdr(name_off, typ, flags, addr, offset, size, link, info, align, entsize):
        return struct.pack("<IIQQQQIIQQ", name_off, typ, flags, addr, offset, size, link, info, align, entsize)

    SHT_NOBITS = 8
    shdrs = shdr(0, SHT_NULL, 0, 0, 0, 0, 0, 0, 0, 0)
    shdrs += shdr(sh_names[".text"], SHT_PROGBITS, SHF_ALLOC | SHF_EXECINSTR,
                   text_vaddr, text_file_off, text_size, 0, 0, 16, 0)
    shdrs += shdr(sh_names[".rodata"], SHT_PROGBITS, SHF_ALLOC,
                   rodata_vaddr, rodata_file_off, len(rodata_blob) - len(note), 0, 0, 8, 0)
    shdrs += shdr(sh_names[".note.axp.abi"], SHT_NOTE, SHF_ALLOC,
                   rodata_vaddr + note_offset_in_segment, rodata_file_off + note_offset_in_segment,
                   len(note), 0, 0, 4, 0)
    if has_data:
        shdrs += shdr(sh_names[".data"], SHT_PROGBITS, SHF_ALLOC | SHF_WRITE,
                       data_vaddr, data_file_off, data_size, 0, 0, 8, 0)
        # SHT_NOBITS: no file bytes at all (`sh_offset` is still a
        # meaningful "would-be" position, same convention real ELFs use).
        shdrs += shdr(sh_names[".bss"], SHT_NOBITS, SHF_ALLOC | SHF_WRITE,
                       bss_vaddr, data_file_off + data_size, bss_size, 0, 0, 8, 0)
    shdrs += shdr(sh_names[".symtab"], SHT_SYMTAB, 0, 0, symtab_file_off, len(symtab_bytes),
                   (shnum - 2), first_global_index, 8, 24)  # link -> .strtab (second-to-last section)
    shdrs += shdr(sh_names[".strtab"], SHT_STRTAB, 0, 0, strtab_file_off, len(strtab_bytes), 0, 0, 1, 0)
    shdrs += shdr(sh_names[".shstrtab"], SHT_STRTAB, 0, 0, shstrtab_file_off, len(shstrtab_bytes), 0, 0, 1, 0)

    out = bytearray(ehdr + phdrs)
    out += b"\x00" * (text_file_off - len(out))
    out += text
    out += b"\x00" * (rodata_file_off - len(out))
    out += rodata_blob
    if has_data:
        out += b"\x00" * (data_file_off - len(out))
        out += data_blob
    out += strtab_bytes
    out += shstrtab_bytes
    out += symtab_bytes
    out += shdrs
    return bytes(out)
