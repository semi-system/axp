# AXP

Ngôn ngữ lập trình đa năng theo kiến trúc 3 tầng. **Tầng 1** là runtime kernel `libaxp.so` viết bằng Assembly (FASM), không dùng libc.

## Trạng thái Tầng 1 (Linux x86-64 và ARM64)

| Milestone | Nội dung | Bài nghiệm thu |
|---|---|---|
| M1 | ABI, arena, vòng lặp VM, logical syscall | `hello.axbc` |
| M2 | Số học unboxed, so sánh, rẽ nhánh, call frame | `fib.axbc` |
| M3 | Arena opcode, raw memory, fiber | `fiber.axbc`, `native-fiber` |
| M4 | io_uring, FFI, code cache W^X | `jit.axbc`, `test_vm.py` |

**Hệ điều hành:** chỉ Linux. macOS và Windows chưa chạy được vì runtime gọi thẳng syscall Linux, dùng io_uring và định dạng ELF; cần tách thêm lớp OS (kqueue, IOCP, ABI và loader riêng).

Chưa có: Tầng 2 (compiler, stdlib), Tầng 3.

## Build và test

```bash
sudo apt install fasm make binutils python3   # fasm chỉ có trên x86-64
make test
./build/x86_64/axp-runner build/bytecode/fib.axbc
```

Giới hạn thời gian của bài fiber đổi được bằng `AXP_FIBER_MAX_MS` (mặc định 20).

Trên ARM64 không có fasm: build bytecode ở máy x86-64 (`make bytecode`), chép `build/bytecode/` sang rồi `make test`. Cross-build và chạy bằng QEMU: xem đầu `Makefile`.

## API của `libaxp.so`

| Hàm | Việc |
|---|---|
| `axp_vm_run(image, len)` | Chạy bytecode, trả mã thoát hoặc `AXP_ERR_*` |
| `axp_vm_run_ex(image, len, io, n)` | Như trên, nạp `io[0..n)` vào `R0..` và chép ngược khi HALT |
| `axp_sys(id, a1..a6)` | Logical syscall |
| `axp_arena_create/alloc/reset/destroy` | Bump arena |
| `axp_fiber_make/switch` | Fiber native |
| `__axp_ffi(fn, args, n, ret)` | Gọi hàm System V |
| `axp_code_alloc/seal/free` | Code cache (RW rồi RX) |
| `axp_uring_init/submit/wait/close` | io_uring hybrid: poll rồi ngủ |

## Lưu ý an toàn

Verifier chỉ chặn bytecode sai cấu trúc. Đây **không phải sandbox**: `MEM_*`, `SYSCALL`, `FFI_CALL` cho bytecode toàn quyền trong process, nên chỉ chạy bytecode tin cậy.

## Cấu trúc

- `spec/`: layout ABI, 28 opcode (kèm ngữ nghĩa), ID logical syscall
- `runtime/arch/x86_64/` (FASM), `runtime/arch/arm64/` (GNU `as`): phần phụ thuộc CPU
- `tests/layer1/`: runner, bytecode viết tay, test qua ctypes
