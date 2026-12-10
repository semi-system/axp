# Layer 2: the AXP language

`axpc` compiles `.axp` source to `.axbc` bytecode, which the Layer 1 runtime executes. There are two implementations that produce **identical bytes**:

- `compiler/*.axp`: the compiler written in AXP itself (**self-hosting**);
- `axpc/*.py`: the bootstrap in Python (3.9+, no packages), used to build the first one.

`tests/selfhost.py` compiles the AXP compiler with Python, lets it compile itself twice, requires all three images to be equal, and then checks that it matches Python on every test program. **A language change has to be made in both compilers.**

```bash
make                                           # build Layer 1 once (see the root README)
python3 layer2/axp.py run layer2/examples/fib.axp
python3 layer2/axp.py build layer2/examples/fib.axp -o fib.axbc
python3 layer2/tests/run.py                    # all tests
python3 layer2/tests/selfhost.py               # bootstrap check
```

## Layout

| Path | Content |
|---|---|
| `compiler/*.axp` | the self-hosted compiler: lexer, parser, code generator, driver |
| `axpc/lexer.py`, `axpc/parser.py` | source to syntax tree |
| `axpc/compiler.py` | syntax tree to bytecode |
| `axpc/spec.py` | reads `../spec/*.inc`, so opcodes are defined in one place |
| `stdlib/*.axp` | built-in functions, written in AXP |
| `tests/cases/` | `name.axp` with the expected `name.out` |
| `examples/` | sample programs (also run as tests) |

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

- Types: `int`, `float`, `bool`, `string`, `buf`, `array`. Variables without a type are dynamic.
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

Promotion goes up one scope and nothing is freed there until that scope ends. In a long-running loop, give each iteration its own outer block, so that what was promoted dies with it:

```php
while (true) {
    arena {                       // one request
        $parsed = "";
        arena {                   // scratch space
            $parsed = promote(substr($line, 0, 80));
        }
    }
}
```

Promoting straight into the default heap inside such a loop ends in "out of memory".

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
- A `buf` cannot be carried: create it outside the loop.

### Four memory patterns

| Pattern | How |
|---|---|
| Return a number | `return` an `int`, `float` or `bool`: it is copied by value, then the arena is freed |
| Caller-owned output | create a `buf` outside, `buf_append` into it from the inner block |
| Keep part of the work | `promote()` copies the wanted string to the parent scope |
| Send it straight out | `echo` inside the block: nothing leaves the arena, nothing is copied |

Currently each `arena { }` block maps and unmaps its own memory (two system calls), so avoid very small blocks in hot loops.

## Built-in functions

| Area | Functions |
|---|---|
| Strings | `strlen`, `substr`, `strpos`, `str_repeat`, `strtoupper`, `strtolower`, `ord`, `chr`, `strval`, `intval` |
| Buffers | `buf_new`, `buf_append`, `buf_str`, `buf_len`, `buf_clear` |
| Math | `abs`, `min`, `max`, `pow` |
| System | `println`, `exit`, `time_ns`, `random_int`, `file_get_contents`, `file_put_contents`, `unlink` |
| Arrays | `count`, `has`, `keys`, `array_pop`; syntax `[1, 2]`, `["k" => v]`, `$a[$i]`, `$a[] = v` |
| Types | `is_int`, `is_float`, `is_bool`, `is_string`, `is_array`, `is_null`, `byte_at` |

## Adding a built-in function

1. Write it in the matching file of `stdlib/` (or add a new `.axp` file there). Every file is loaded automatically; only functions a program uses end up in the bytecode.
2. Use `function` if plain AXP is enough, `function_raw` if it needs memory or a syscall.
3. Add a case in `tests/cases/`: `my_feature.axp` and `my_feature.out`.
4. Run `python3 layer2/tests/run.py`.

A test can expect a failure with a first-line comment: `// error: text of the message` or `// exit: 3`.

**In `stdlib/core.axp`, always give locals a type.** An operator on an untyped value is compiled into a call to those very helpers.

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

Global slot 0 holds the current arena; do not reuse it.

## Not there yet

- `struct` / `class`, `match`, `spawn`, closures, `foreach`, string interpolation, global variables, default parameter values.
- The self-hosted compiler reads its input on stdin (the runner passes no command line yet), so `axp.py` still uses the Python compiler.
- The static method JIT and `function_asm`.
- `function_raw` is not inlined.
- Dynamic operators are function calls, so typed code is much faster.
- A loop that promotes keeps filling the outer arena (see below).
