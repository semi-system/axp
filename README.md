# AXP

Ngôn ngữ lập trình đa năng theo kiến trúc 3 tầng. Đang làm **Tầng 1**: runtime kernel `libaxp.so` viết bằng Assembly (FASM), không dùng libc.

## Trạng thái

| Milestone | Nội dung | Trạng thái |
|---|---|---|
| M1 | ABI, arena, vòng lặp VM, logical syscall | Xong |
| M2 | Số học, rẽ nhánh, call frame | Chưa |
| M3 | Arena opcode, raw memory, fiber | Chưa |
| M4 | io_uring, FFI, JIT code cache | Chưa |

## Build và test (Linux x86-64)

```bash
sudo apt install fasm make binutils python3
make test
./build/axp-runner build/hello.axbc
```

## Cấu trúc

- `spec/`: layout ABI, 28 opcode, ID logical syscall
- `runtime/arch/x86_64/`: phần phụ thuộc CPU
- `tests/layer1/`: runner, bytecode viết tay, test lỗi
