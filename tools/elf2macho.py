#!/usr/bin/env python3
"""Chuyển object ELF64 x86-64 (do FASM sinh) thành assembly cho clang trên macOS.

FASM không xuất được Mach-O. Công cụ build này phát lại từng section dưới dạng
byte, còn mỗi relocation được viết lại thành biểu thức symbol để trình
assembler của clang tự tạo relocation Mach-O tương ứng. Symbol thêm "_".

Dùng: elf2macho.py <vào.o> <ra.s>
"""
import struct
import sys

SHT_SYMTAB, SHT_RELA = 2, 4
R_64, R_PC32, R_PLT32 = 1, 2, 4
SECTIONS = {".text": ".section __TEXT,__text,regular,pure_instructions",
            ".data": ".section __DATA,__data"}


def parse(blob):
    if blob[:6] != b"\x7fELF\x02\x01":
        raise SystemExit("không phải ELF64 little-endian")
    shoff, = struct.unpack_from("<Q", blob, 40)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", blob, 58)
    headers = [struct.unpack_from("<IIQQQQIIQQ", blob, shoff + i * shentsize)
               for i in range(shnum)]

    def text(table, offset):
        start = headers[table][4] + offset
        return blob[start:blob.index(b"\0", start)].decode()

    names = [text(shstrndx, h[0]) for h in headers]
    symbols, relocs = [], {}
    for h in headers:
        if h[1] == SHT_SYMTAB:
            for off in range(h[4], h[4] + h[5], 24):
                name, info, _, shndx, value, _ = struct.unpack_from("<IBBHQQ", blob, off)
                symbols.append((text(h[6], name), info >> 4, info & 15, shndx, value))
    for h in headers:
        if h[1] == SHT_RELA:
            entries = relocs.setdefault(h[7], {})
            for off in range(h[4], h[4] + h[5], 24):
                where, info, addend = struct.unpack_from("<QQq", blob, off)
                entries[where] = (info >> 32, info & 0xFFFFFFFF, addend)
    return headers, names, symbols, relocs


def convert(blob):
    headers, names, symbols, relocs = parse(blob)
    # FASM tạo một section mới mỗi lần khai báo, nên có thể trùng tên
    wanted = [(i, n) for i, n in enumerate(names) if n in SECTIONS]

    def target(symbol):
        """(biểu thức, là symbol bên ngoài?)"""
        name, _, kind, shndx, value = symbols[symbol]
        if shndx == 0:
            return "_" + name, True
        base = "axp_sec%d" % shndx
        return (base if kind == 3 else "%s + %d" % (base, value)), False

    out = []
    for i, section in wanted:
        directive = SECTIONS[section]
        data = blob[headers[i][4]:headers[i][4] + headers[i][5]]
        labels = {}
        for name, bind, _, shndx, value in symbols:
            if shndx == i and bind == 1:
                labels.setdefault(value, []).append("_" + name)
        out += [directive, ".p2align 4", "axp_sec%d:" % i]

        pos, pending = 0, []

        def flush():
            for n in range(0, len(pending), 16):
                out.append(".byte " + ",".join(map(str, pending[n:n + 16])))
            pending.clear()

        entries = relocs.get(i, {})
        while pos < len(data):
            if pos in labels:
                flush()
                for label in labels[pos]:
                    out += [".globl " + label, label + ":"]
            # call/jmp ra ngoài: phát thành lệnh thật để có relocation BRANCH
            follow = entries.get(pos + 1)
            if follow and data[pos] in (0xE8, 0xE9) and target(follow[0])[1]:
                flush()
                mnemonic = "callq" if data[pos] == 0xE8 else "jmp"
                out.append("%s %s" % (mnemonic, target(follow[0])[0]))
                pos += 5
                continue
            if pos in entries:
                flush()
                symbol, kind, addend = entries[pos]
                expr, external = target(symbol)
                if external:
                    raise SystemExit("relocation dữ liệu ra ngoài chưa hỗ trợ tại %#x" % pos)
                if kind == R_64:
                    out.append(".quad %s + %d" % (expr, addend))
                    pos += 8
                elif kind in (R_PC32, R_PLT32):
                    out.append(".long %s + %d - ." % (expr, addend))
                    pos += 4
                else:
                    raise SystemExit("kiểu relocation %d chưa hỗ trợ" % kind)
                continue
            pending.append(data[pos])
            pos += 1
        flush()
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    with open(sys.argv[1], "rb") as f:
        result = convert(f.read())
    with open(sys.argv[2], "w", newline="\n") as f:
        f.write(result)
