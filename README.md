# AXP

A general-purpose programming language built as three layers. **Layer 1** is the runtime kernel `libaxp`, written entirely in assembly.

## Layer 1 status

| Milestone | Scope | Acceptance test |
|---|---|---|
| M1 | ABI, arena, VM loop, logical syscalls | `hello.axbc` |
| M2 | Unboxed arithmetic, comparisons, branches, call frames | `fib.axbc` |
| M3 | Arena opcodes, raw memory, fibers | `fiber.axbc`, `native-fiber` |
| M4 | Async I/O, FFI, W^X code cache | `jit.axbc`, `test_vm.axp` |

**Layer 2** (the language) has started: a self-hosting compiler written in AXP (no Python needed) and a first standard library, see [stdlib/README.md](stdlib/README.md). Layer 3 has not been started.

## Platforms

| Platform | Assembler | OS interface | Async I/O |
|---|---|---|---|
| Linux x86-64 | FASM | raw syscalls, no libc | io_uring |
| Linux ARM64 | GNU `as` | raw syscalls, no libc | io_uring |
| Windows x64 | FASM (emits PE directly) | kernel32, ws2_32 | IOCP |
| Windows ARM64 | clang + lld | kernel32, ws2_32 | IOCP |
| macOS ARM64 | clang | libSystem | kqueue |
| macOS x86-64 | FASM + `tools/elf2macho.axp` | libSystem | kqueue |

**macOS ARM64 is currently not tested in CI.** GitHub-hosted `macos-15` runners are capacity constrained and jobs stayed queued; QEMU cannot replace them (user mode runs Linux binaries only). The port last passed CI at commit `8882e75`; later changes to it only touched comments. Run the macOS ARM64 commands below on a real Mac to verify.

32-bit x86 is not supported (the design is 64-bit). The `CLONE3`, `WAITID` and `URING_*` logical syscalls exist only on Linux (use `SPAWN`, `WAIT` and `axp_uring_*` for portable code); elsewhere they return `-ENOSYS`.

## Portable system interface

Bytecode sees one ABI on every OS: syscall IDs, flag values, `errno` numbers, `sockaddr` layout and the `FSTAT` result follow `spec/sys_ids.inc` (Linux values).

- **Files:** `OPENAT`, `READ`, `WRITE`, `CLOSE`, `PIPE`, `LSEEK`, `FSTAT`, `UNLINK`, `MKDIR`, `GETCWD`, `CHDIR`
- **Network:** `SOCKET`, `BIND`, `LISTEN`, `ACCEPT`, `CONNECT`, `SETSOCKOPT`, `SHUTDOWN`
- **Processes:** `SPAWN`, `WAIT`, `KILL`, `EXIT`
- **Other:** `MMAP`, `MUNMAP`, `MPROTECT`, `CLOCK_MONOTONIC`, `GETRANDOM`, `ISATTY`
- **Async ring operations** (`axp_uring_*`, io_uring opcode numbers): `READ`, `WRITE`, `ACCEPT`, `CONNECT`, `TIMEOUT`

`GETCWD(buffer, capacity)` writes the current directory, NUL-terminates it, and returns the byte length excluding the NUL. POSIX targets return native path bytes; Windows converts the path to UTF-8. It returns `-ERANGE` when the output buffer is too small and `-ENAMETOOLONG` if a Windows working directory exceeds the runtime's conversion scratch capacity.

`PIPE(handles)` creates a blocking byte pipe and stores its read and write handles as two 64-bit values. Close both handles with `CLOSE`; writes become available to reads on the same pipe.

Platform differences: `SPAWN` with `envp` 0 gives an empty environment on Linux and macOS, and inherits the parent environment on Windows (which rejects a custom one). `IPv6` socket addresses are translated but not tested.

## Build and test

On Linux:

```bash
sudo apt install fasm make binutils           # fasm exists only for x86-64
make test
./build/x86_64/axp-runner build/bytecode/fib.axbc
```

ARM64 has no fasm: build the bytecode on an x86-64 machine (`make bytecode`), copy `build/bytecode/` over, then run `make test`. For cross-building and running under QEMU, see the top of the `Makefile`.

Other platforms:

| Platform | Build | Test |
|---|---|---|
| Windows x64 | `make windows` (on Linux) | `sh tests/layer1/run.sh build/windows-x86_64 build/bytecode jit_win64.axbc` |
| Windows ARM64 | `sh tools/build_windows_arm64.sh` | `sh tests/layer1/run.sh build/windows-arm64 build/bytecode jit_arm64.axbc` |
| macOS ARM64 | `sh tools/build_macos.sh arm64` | `sh tests/layer1/run.sh build/macos-arm64 build/bytecode jit_arm64.axbc` |
| macOS x86-64 | `make macos-obj` (on Linux), then `sh tools/build_macos.sh x86_64` | `sh tests/layer1/run.sh build/macos-x86_64 build/bytecode jit.axbc` |

The test suite is itself an AXP program (`tests/layer1/test_vm.axp`), run by `testhost`, a build of the runner that hands it the addresses of the `libaxp` functions. No Python is needed anywhere.

The fiber benchmark performs 2,000,000 switches. Its limit can be changed with `AXP_FIBER_MAX_MS` (default 40). On GitHub's Intel macOS runner it takes about 50-65 ms, so CI uses 100 there.

## HTTP server examples

The server demos live in `stdlib/examples/` in the source repository. They are intentionally omitted from release bundles to keep them focused on the runtime, compiler, and standard library. Run the standalone server from the repository root:

```bash
stdlib/axp run stdlib/examples/http_server.axp
curl 'http://127.0.0.1:8080/?name=AXP'
curl http://127.0.0.1:8080/api/health
```

On Linux, build a self-contained executable from the source repository:

```bash
stdlib/axp build --single stdlib/examples/http_server.axp -o http-server
./http-server
```

The generated Linux ELF embeds the assembly VM and compiled bytecode. It maps the bytecode from its own file; no AXP bundle files or C compiler are needed to run it. The target defaults to the current Linux architecture; specify it with `--os linux --arch x86_64` or `--os linux --arch arm64`. Cross-target builds require a matching standalone runner in `build/<arch>/`. A release bundle can build a single-file executable from a `.axp` source file you provide.

The demo serves `/` and `/api/health`, and reads the `name` query parameter. Stop it with Ctrl+C. The clustered example starts four workers sharing port 8081 through `SO_REUSEPORT`:

```bash
stdlib/axp run stdlib/examples/cluster_server.axp
curl http://127.0.0.1:8081/api/health
```

To terminate the cluster, stop the supervisor and its worker processes. These examples are small HTTP/1.1 demonstrations, not production servers; put TLS and production request limits in a reverse proxy such as Nginx. Example Nginx location:

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

Pushes to `main` automatically build the portable bundles and publish a GitHub Release. The workflow creates a UTC timestamp tag with the run number appended for uniqueness; no manual tag is required. You can also start the `Release AXP` workflow with `workflow_dispatch`.

## `libaxp` API

| Function | Purpose |
|---|---|
| `axp_vm_run(image, len)` | Run bytecode; returns the exit code or `AXP_ERR_*` |
| `axp_vm_run_ex(image, len, io, n)` | Same, loading `io[0..n)` into `R0..` and copying it back on HALT |
| `axp_vm_run_at(image, len, io, n, entry)` | Same, starting at an aligned instruction inside the verified code section |
| `axp_vm_run_func(image, len, args, n, entry, result)` | Run an entry as a function; copies NULL/BOOL/INT/FLOAT arguments and its root `RET` result as zvals; rejects reference values with `AXP_ERR_TYPE`; requires non-null `result`; returns 0 or `AXP_ERR_*` |
| `axp_sys(id, a1..a6)` | Logical syscall |
| `axp_arena_create/alloc/reset/destroy` | Bump arena |
| `axp_fiber_make/switch` | Native fibers |
| `__axp_ffi(fn, args, n, ret)` | Call a function using the platform calling convention |
| `axp_code_alloc/seal/free` | Code cache (RW, then RX) |
| `axp_uring_init/submit/wait/close` | Hybrid async I/O: poll, then sleep. On Linux, `submit` and `wait` return `-EBADF` for a ring whose setup failed (for example where a container blocks `io_uring`) or that was closed |

## Threads

`THREAD_START` runs a bytecode function on a native thread and `THREAD_JOIN` collects its result.

- Each worker is a separate VM over the same image: its own registers, globals, arenas and fibers. Only `NULL`, `BOOL`, `INT` and `FLOAT` values cross in either direction.
- `THREAD_JOIN` stores the value the function returned. A worker that fails stores the `INT` status instead (an `AXP_ERR_*` code, or the exit code of a non-zero `HALT`).
- A handle can be joined once, and only by the VM that started it; anything else fails with `AXP_ERR_THREAD`.
- A VM joins its remaining workers before it returns, so a worker that never finishes keeps the VM from returning. `EXIT` in any thread ends the process.
- Linux workers are raw `clone` threads with a 1 MiB stack and no thread-local storage of their own. A host that links a C library must not call into it from a worker.

## Safety

The verifier only rejects structurally invalid bytecode. It is **not a sandbox**: `MEM_*`, `SYSCALL` and `FFI_CALL` give bytecode full control of the process, so run trusted bytecode only.

## Layout

- `spec/`: ABI layout, the 45 opcodes (with semantics), logical syscall IDs
- `runtime/arch/x86_64/` (FASM), `runtime/arch/arm64/` (GNU/clang assembler): CPU and OS specific code (`sys_*`, `io_*`, `fiber_*`, `ffi_*`)
- The two architecture directories are separate implementations of the same behavior (`verify.inc`, `io_iocp.inc`, `io_kqueue.inc`, `uring.inc`, ...). Change both together and add a case to the shared `tests/layer1/test_vm.axp`.
- `tests/layer1/`: runners, hand-written bytecode, the test suite in AXP
- `tools/`: build scripts for macOS and Windows ARM64
