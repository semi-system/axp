# Layer 2: the AXP language

`axpc` compiles `.axp` source to `.axbc` bytecode, which the Layer 1 runtime executes. The compiler is **written in AXP and compiles itself**. Nothing but the Layer 1 runtime is needed: the repository carries a compiled copy of the compiler, `seed/axpc.axbc`.

```bash
make                                       # build Layer 1 once (see the root README)
stdlib/axp run stdlib/examples/fib.axp     # compile and run
stdlib/axp build program.axp -o program.axbc
sh stdlib/tests/run.sh                     # all tests
```

On Windows use `stdlib\axp.cmd`. Release bundles embed the standard library source in `axpc.axbc`, so no editable library source directory is shipped. They intentionally omit sample programs. In the repository, the `axp` script is short for:

```bash
build/x86_64/axp-runner stdlib/seed/axpc.axbc --root stdlib run program.axp [arguments]
```

After editing a module under `stdlib/lib/`, run `make seed` to refresh the embedded library and compiler bytecode.

On Linux, build a self-contained executable from one or more source files in the repository:

```bash
stdlib/axp build --single stdlib/examples/http_server.axp -o http-server
./http-server
```

The target defaults to the current Linux architecture. To specify it explicitly, use `--os linux --arch x86_64` or `--os linux --arch arm64`. A cross-target build needs a matching standalone runner in `build/<arch>/`. The generated ELF embeds the assembly VM and bytecode and maps the bytecode from its own file; no C compiler or other AXP bundle files are needed to run it.

## Layout

| Path | Content |
|---|---|
| `compiler/*.axp` | the compiler: lexer, parser, code generator, command line |
| `seed/axpc.axbc` | the compiled compiler (the bootstrap) |
| `lib/*.axp`, `lib/MANIFEST` | built-in functions, written in AXP |
| `tests/cases/` | `name.axp` with the expected `name.out` |
| `examples/` | sample programs (also run as tests) |

In the source tree, opcode and syscall definitions are read from `../spec/*.inc`. Release compiler images embed these definitions, so the release bundle does not need a `spec/` directory.

## Language

```php
// typed code compiles to unboxed opcodes; untyped values are checked at run time
function fib(int $n): int {
    if ($n < 2) { return $n; }
    return fib($n - 1) + fib($n - 2);
}

$name = "AXP";
for (int $i = 0; $i < 3; $i++) {
    echo $name . " " . fib($i), "\n";
}
```

- Types: `int`, `float`, `bool`, `string`, `buf`, `array`. Variables without a type are dynamic. Functions may annotate a `void` return.
- Trailing function parameters can have default values, for example `function greet(string $name, string $suffix = "!")`. Required parameters must come before optional ones.
- Arrays are ordered maps with `int` or `string` keys, passed by reference (unlike PHP, they are not copied on assignment).
- Statements: assignment (`= += -= *= /= %= .= <<= >>= ++ --`), `echo`, `if` / `elseif` / `else`, `while`, `for` (both optionally with `carry`), `break`, `continue`, `return`, `arena { }`.
- Operators, lowest first: `||`, `&&`, `|`, `^`, `&`, `== !=`, `< <= > >=`, `.`, `<< >>`, `+ -`, `* / %`, then unary `- ! ~`.
- `int / int` is an integer division (truncated). Dividing an integer by zero stops the program.
- Comments: `//`, `#`, `/* */`.

### Two kinds of functions

| | `function` | `function_raw` |
|---|---|---|
| Raw operations (`__axp_*`, `AXP_*` constants) | no | yes |
| Typed parameters | checked at the call | checked at the call |
| Used for | application code | the bridge to Layer 1 |

`function_asm` is not implemented yet.

## Arenas and promote()

Strings created inside `arena { }` are freed when the block ends. A value can only leave through an assignment to a variable outside the block, or through `return`, and a string must then be wrapped in `promote()`, which copies it into the arena that was current before the block. The compiler rejects the program otherwise. Numbers and string literals need nothing.

```php
$summary = "";
arena {
    $report = str_repeat("=", 40);          // freed at the end of the block
    $summary = promote(substr($report, 0, 8));
}
```

Promotion goes up one scope and nothing is freed there until that scope ends. In a long-running loop, give each iteration its own outer block, so that what was promoted dies with it. Promoting straight into the default heap inside such a loop ends in "out of memory".

### carry: state that changes every iteration

Promoting a new version of the same variable on every iteration also piles up, because the old versions stay in the parent arena. `carry` solves this with two arenas that take turns:

```php
$state = "";
while ($running) carry ($state) {
    $state = substr($state . read_chunk(), -64, 64);   // no promote() needed
}
```

Each iteration allocates in one arena. At its end the carried variables are copied to the other, empty arena, the first one is reset, and the two swap. Memory stays flat however long the loop runs. When the loop ends (condition or `break`), the carried values are copied to the surrounding scope.

- Works on `while` and `for`; list several variables as `carry ($a, $b)`. They must exist before the loop.
- Variables used only inside the loop (or inside an `arena` block) start as `null` on every entry.
- Assigning any other outer variable, or `return`ing a string, still needs `promote()`.
- A `buf` or an array cannot be carried: create it outside the loop.

### Four memory patterns

| Pattern | How |
|---|---|
| Return a number | `return` an `int`, `float` or `bool`: it is copied by value, then the arena is freed |
| Caller-owned output | create a `buf` outside, `buf_append` into it from the inner block |
| Keep part of the work | `promote()` copies the wanted string to the parent scope |
| Send it straight out | `echo` inside the block: nothing leaves the arena, nothing is copied |

Each `arena { }` block maps and unmaps its own memory (two system calls), so avoid very small blocks in hot loops.

## Built-in functions

| Area | Functions |
|---|---|
| Strings | `strlen`, `substr`, `strpos`, `str_repeat`, `strtoupper`, `strtolower`, `ord`, `chr`, `strval`, `intval`, `byte_at` |
| Buffers | `buf_new`, `buf_append`, `buf_str`, `buf_len`, `buf_clear`; PHP-style aliases `buf_alloc`, `buf_append_byte`, `buf_append_str`, `buf_to_string` |
| Arrays | `count`, `has`, `keys`, `array_pop`; syntax `[1, 2]`, `["k" => v]`, `$a[$i]`, `$a[] = v` |
| Types | `is_int`, `is_float`, `is_bool`, `is_string`, `is_array`, `is_null` |
| Math | `abs`, `min`, `max`, `pow` |
| System | `args`, `println`, `exit`, `time_ns`, `getcwd`, `chdir`, `isatty`, `fd_read`, `fd_write`, `fd_close`, `pipe_create`, `process_start`, `process_wait`, `process_kill`, `random_int`, `file_get_contents`, `file_put_contents`, `unlink` |
| PHP-compatible utilities | string/array helpers, JSON, base64/SHA-256/CRC32, BCMath, UTF-8 helpers, and simple XML parsing |
| Network / HTTP | `tcp_listen`, `tcp_accept`, `tcp_read`, `tcp_write`, `http_parse_request`, `http_response`, `http_json` |

`args()` returns `[runner, image, argument...]`.

`getcwd()` returns the current directory or `null` on failure, growing its
buffer for paths up to 128 KiB.

`fd_read(fd, limit)` returns an empty string at EOF and `null` on error;
`fd_read` and `fd_write` retry interrupted operations, and `fd_write` also
retries partial writes before returning the byte count or `-1`.
`pipe_create()` returns `[read_fd, write_fd]`. `process_start(argv, env)` expects
the executable path in `argv[0]` and returns a PID or negative error. `env` may
be a list of `KEY=value` strings; keys use ASCII letters, digits and underscore,
are sorted case-insensitively, and duplicates are rejected. Supplying it gives
the child exactly that environment. If omitted or `null`, the target's native
default applies (which is not portable); use an explicit list for portability.
Use `process_wait(pid, true)` for a nonblocking check and
`process_kill(pid, signal)` to terminate it.

`file_get_contents(path)` reads regular files and returns `null` on open,
metadata, or read errors; it may return a shorter string if the file is
truncated while being read.
`random_int(low, high)` is uniform over its inclusive range and returns `null`
for reversed ranges or spans wider than `2^63`, except the complete signed
64-bit range.

## HTTP server quick start

From the repository root:

```bash
stdlib/axp run stdlib/examples/http_server.axp
curl 'http://127.0.0.1:8080/?name=AXP'
curl http://127.0.0.1:8080/api/health
```

Release bundles do not include these examples. They can still run or compile an `.axp` file supplied separately.

The clustered example listens on port 8081 and starts four workers:

```bash
stdlib/axp run stdlib/examples/cluster_server.axp
```

Both server examples are compiled by the test suite but not launched there because they keep listening for requests. They demonstrate basic HTTP/1.1 only; use a reverse proxy for TLS and production hardening. Example Nginx configuration:

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

## Changing the standard library or the compiler

1. **A built-in function:** write it in a file of `lib/` (add new files to `lib/MANIFEST`). Use `function` if plain AXP is enough, `function_raw` if it needs memory or a syscall. Only functions a program uses end up in its bytecode.
2. Add a case in `tests/cases/`: `my_feature.axp` and `my_feature.out`. A first-line comment `// error: text` or `// exit: 3` expects a failure.
3. Run `make seed`, then `sh stdlib/tests/run.sh`. The tests require the committed seed to be exactly what the current sources produce.

**In `lib/core.axp`, always give locals a type.** An operator on an untyped value is compiled into a call to those very helpers.

**Changing the language** (new syntax or code generation) needs two steps, because the seed must be able to compile the compiler: first teach the compiler the feature without using it in its own sources and run `make seed`; only then may the compiler or the standard library use it.

### Raw operations

| Intrinsic | Meaning |
|---|---|
| `__axp_sys(AXP_SYS_X, ...)` | logical syscall (see `spec/sys_ids.inc`) |
| `__axp_mem_load(address, width)` | load; width is `AXP_W8`, `AXP_W16`, `AXP_W32`, `AXP_W64` |
| `__axp_mem_store(address, width, value)` | store |
| `__axp_mem_load_zval(address)` | load a whole value |
| `__axp_tag($v)`, `__axp_len($v)` | type (`AXP_T_*`) and string length |
| `__axp_as_int($v)`, `__axp_as_float($v)` | reinterpret, no conversion |
| `__axp_i2f`, `__axp_f2i` | convert |
| `__axp_iadd` ... `__axp_fdiv`, `__axp_eq`, `__axp_lt`, `__axp_le` | single opcodes |
| `__axp_arena_alloc($arena, bytes)`, `__axp_global_get(slot)`, `__axp_global_set(slot, $v)` | memory and globals |
| `__axp_ffi(function, AXP_FFI_RET_*, ...)` | call a native function |

Global slot 0 holds the current arena, slots 1 and 2 the command line, slot 3 the table of a test host; do not reuse them.

## Not there yet

- `struct` / `class`, `match`, `spawn`, closures, `foreach`, string interpolation, global variables.
- The static method JIT and `function_asm`.
- `function_raw` is not inlined.
- Dynamic operators are function calls, so typed code is much faster.
- On Windows the runner opens the `.axbc` image through the ANSI API, so that one path must be plain ASCII.
