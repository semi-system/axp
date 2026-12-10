#!/usr/bin/env python3
"""OP_HALT, opcode chưa cài và các trường hợp verifier phải từ chối.

Dùng: test_edges.py <đường dẫn axp-runner>
"""
import pathlib
import struct
import subprocess
import sys
import tempfile

HALT, NOP, LOADI, LOADK, MOV, ADD_I64, SYSCALL = 0, 1, 2, 3, 4, 5, 26
REJECTED = 70


def image(instructions):
    code = b"".join(struct.pack("<BBBBi", *ins) for ins in instructions)
    header = struct.pack("<IHHIIIIII", 0x43425841, 1, 0, 0,
                         len(instructions), 32, 32, 32 + len(code), 0)
    return header + code


END = (HALT, 0, 0, 0, 0)
CASES = {
    "halt trả mã 7": ([(LOADI, 0, 0, 0, 7), (MOV, 1, 0, 0, 0), (HALT, 1, 0, 0, 0)], 7),
    "opcode chưa cài": ([(ADD_I64, 0, 0, 0, 0), END], REJECTED),
    "opcode ngoài bảng": ([(28, 0, 0, 0, 0), END], REJECTED),
    "LOADK ngoài pool": ([(LOADK, 0, 0, 0, 0), END], REJECTED),
    "SYSCALL tràn thanh ghi": ([(SYSCALL, 0, 255, 2, 1), END], REJECTED),
    "thiếu lệnh kết thúc": ([(NOP, 0, 0, 0, 0)], REJECTED),
}


def main():
    runner = sys.argv[1]
    failed = False
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "case.axbc"
        for name, (instructions, expected) in CASES.items():
            path.write_bytes(image(instructions))
            code = subprocess.run([runner, str(path)], capture_output=True).returncode
            ok = code == expected
            failed |= not ok
            print(f"{'PASS' if ok else 'FAIL'} {name} (rc={code})")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
