# AXP

Ngôn ngữ lập trình đa năng theo kiến trúc 3 tầng. **Tầng 1** là runtime kernel `libaxp.so` viết bằng Assembly (FASM), không dùng libc.

## Trạng thái Tầng 1

| Milestone | Nội dung | Bài nghiệm thu |
|---|---|---|
| M1 | ABI, arena, vòng lặp VM, logical syscall | `hello.axbc` |
| M2 | Số học unboxed, so sánh, rẽ nhánh, call frame | `fib.axbc` |
| M3 | Arena opcode, raw memory, fiber | `fiber.axbc`, `native-fiber` |
| M4 | io_uring, FFI, code cache W^X | `jit.axbc`, `test_vm.py` |

## Nền tảng

Tầng 1 viết 100% Assembly trên mọi nền tảng.

| Nền tảng | Assembler | Giao tiếp OS | I/O bất đồng bộ |
|---|---|---|---|
| Linux x86-64 | FASM | syscall thô, không libc | io_uring |
| Linux ARM64 | GNU `as` | syscall thô, không libc | io_uring |
| Windows x64 | FASM (xuất thẳng PE) | kernel32, ws2_32 | IOCP |
| Windows ARM64 | clang + lld | kernel32, ws2_32 | IOCP |
| macOS ARM64 | clang | libSystem | kqueue |
| macOS x86-64 | FASM + `tools/elf2macho.py` | libSystem | kqueue |

Không hỗ trợ x86 32-bit (spec yêu cầu 64-bit). `CLONE3`, `WAITID`, `URING_*` (logical syscall) chỉ có trên Linux; nơi khác trả `-ENOSYS`.

Chưa có: Tầng 2 (compiler, stdlib), Tầng 3.

## Build và test

```bash
sudo apt install fasm make binutils python3   # fasm chỉ có trên x86-64
make test
./build/x86_64/axp-runner build/bytecode/fib.axbc
```

Bài fiber chạy 2.000.000 lần switch, giới hạn đổi được bằng `AXP_FIBER_MAX_MS` (mặc định 40).

Trên ARM64 không có fasm: build bytecode ở máy x86-64 (`make bytecode`), chép `build/bytecode/` sang rồi `make test`. Cross-build và chạy bằng QEMU: xem đầu `Makefile`.

Windows: `make windows` (chạy trên Linux), rồi `python tests/layer1/run_tests.py build/windows-x86_64 build/bytecode jit_win64.axbc`. macOS: `sh tools/build_macos.sh arm64`. Windows ARM64: `sh tools/build_windows_arm64.sh`.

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
- `runtime/arch/x86_64/` (FASM), `runtime/arch/arm64/` (GNU `as`): phần phụ thuộc CPU và OS (`sys_*`, `io_*`, `fiber_*`, `ffi_*`)
- `tests/layer1/`: runner, bytecode viết tay, test qua ctypes
