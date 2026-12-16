# AXP Type System

Status: **normative**, frozen at M0. This document derives from PLAN.md §1.2, §1.3 and §12.3. Memory layout is defined in `layout.md`, and the runtime semantics of operations in `semantics.md`.

## 1. Built-in scalar types

| Type | Size | Align | Notes |
|---|---|---|---|
| `int8` `uint8` | 1 | 1 | `byte` is an alias of `uint8` |
| `int16` `uint16` | 2 | 2 | |
| `int32` `uint32` | 4 | 4 | |
| `int64` `uint64` | 8 | 8 | `int` = `int64`, `uint` = `uint64` |
| `float32` | 4 | 4 | IEEE 754 binary32 |
| `float64` | 8 | 8 | IEEE 754 binary64; `float` = `float64` |
| `bool` | 1 | 1 | Only `0` (false) and `1` (true) are valid representations |

- **Aliases** (`int`, `uint`, `float`, `byte`) are the same type as their target. They are normalised before mangling (`elf.md`).
- **`uint`** is pointer-sized. On both x86_64 and arm64 it is 64 bits.

## 2. Pointer and reference-like types

| Type | Size | Align | Meaning |
|---|---|---|---|
| `*T` | 8 | 8 | Address of a `T`. Never null unless wrapped in `?` |
| `*volatile T` | 8 | 8 | Every access is volatile (`semantics.md` §6) |
| `*void` | 8 | 8 | Untyped address. Must be cast before dereferencing; no arithmetic |
| `?*T` | 8 | 8 | Nullable pointer; `null` is the all-zero address (niche) |
| `function(A...): R` | 8 | 8 | Address of a non-capturing function |

- **Null pointers:** a `*T` that holds null is undefined behaviour in release builds and a trap in debug builds (§7). To represent "maybe no pointer", use `?*T`.

## 3. Aggregates

| Type | Layout (see `layout.md`) |
|---|---|
| `[N]T` | `N` consecutive `T`. `N` is a compile-time constant ≥ 0 |
| `[]T` | `{ ptr: *T, len: uint }` (16 bytes) |
| `string` | `[]byte` |
| `zstring` | Same layout as `string`, plus the guarantee `ptr[len] == 0` |
| `struct S { ... }` | Fields in declaration order, natural alignment (unless `@packed`/`@align`) |
| `enum E { A(...), B }` | Tag + payload union |
| `enum E: uintN { A = 1 }` | Exactly the integer type given |
| `@soa struct S` in `[N]S` / `[]S` | One column per field (`layout.md` §5) |

## 4. Optional and error union

| Type | Meaning |
|---|---|
| `?T` | A `T` or `null` |
| `T\|E` | A `T` (success) or an `E` (error); `sizeof(E) ≤ 8` |

- **In registers,** both forms use the CF/C-flag convention (`abi.md` §3).
- **In memory** they are laid out as in `layout.md` §6.
- **`T|E` has exactly two arms.** `E` is usually an integer enum or a pointer.
- **Nesting** of `?(T|E)` or `(T|E)|F` is an error. Use an explicit enum instead.

## 5. SIMD, atomic and special types

| Type | Meaning |
|---|---|
| `vec<T, N>` | `T` ∈ {int8…uint64, float32, float64}; `N × sizeof(T)` ∈ {8, 16, 32, 64} bytes |
| `mask<N>` | A lane mask for `N` lanes (`N` ∈ {2, 4, 8, 16, 32, 64}) |
| `atomic<T>` | Same layout as `T`; `T` is an integer, pointer or `bool` of 1, 2, 4 or 8 bytes (16 bytes with `cmpxchg16b` from M12) |
| `never` | The type of expressions that never complete (`return`, `panic`, `loop` without `break`). Converts to any type |
| `void` | The zero-size "no value" type. It is the implicit return type of a function without `: type`. `void\|E` is the error union of a function that only reports errors. `*void` is the untyped pointer |

- **Arithmetic on `vec`** is element-wise: `+ - * /`, bit operators, comparisons producing `mask<N>`. Shuffles and reductions are in `std.simd`.

## 6. Literals and inference

- **Integer literals are untyped.** They take the type required by context.
  - Without context the type is `int`.
  - A literal that does not fit its type is an error.
- **Float literals are untyped.** They take `float32` or `float64` from context and default to `float`. Converting a float literal to `float32` must be exact or round-to-nearest; there is no error for rounding.
- **Character literals** `'a'` are `byte` and must be ASCII.
- **String literals** have type `zstring`.
- **Array literals** `[a, b, c]` have type `[3]T`, where `T` is the unified element type. A `[N]T` converts implicitly to `[]T` when it is a place (array variable) or a literal bound to a variable.
- **Local inference:** `let`/`var` without a type infer from the initialiser. There is no inference across functions: function signatures are always explicit.

## 7. Conversions

### 7.1 Implicit conversions (the only ones)
1. **Lossless widening with the same signedness:** `int8 → int16 → int32 → int64`, `uint8 → … → uint64`, `float32 → float64`.
2. **Unsigned to a wider signed type:** `uint8 → int16`, `uint32 → int64`.
3. **String forms:** `zstring → string`.
4. **Arrays to slices:** `[N]T → []T` (place arrays and literals only).
5. **Optional wrapping:** `T → ?T` and `null → ?T`.
6. **Success values:** `T → T|E`, used when returning a success value.
7. **Error values:** `E → T|E` when returning a value whose type is exactly `E`.
8. **`never` → any type.**
9. **Non-capturing anonymous function → `function(...)`** with an identical signature.

Nothing else converts implicitly. In particular, `int` and `float` never mix without `as`, and signed never mixes with unsigned of the same width.

### 7.2 Explicit `as` conversions
| From → To | Rule |
|---|---|
| int → narrower int | Truncate (keep the low bits) |
| int → wider int | Sign-extend for signed sources, zero-extend for unsigned sources |
| int ↔ int, same width, different sign | Reinterpret the bits |
| int → float | Round to nearest-even |
| float → int | Truncate toward zero. Out-of-range or NaN: **trap in debug**; in release the result is an **unspecified value** of the target type (not UB) |
| float64 → float32 | Round per the current rounding mode (`semantics.md` §4) |
| `bool → int` | 0 or 1. `int → bool` is **not** allowed; write `$x != 0` |
| integer enum ↔ its integer type | Value-preserving. int → enum checks the tag in debug; an invalid tag in release is UB |
| `*T → *U`, `*T → *void`, `*void → *T` | Reinterpret the address. Aliasing rules apply (`aliasing.md`) |
| `*T → uint`, `uint → *T` | Address ↔ integer, with exposed provenance (`aliasing.md` §5) |
| `function(...) → *void` | Allowed (for FFI tables); the reverse also needs `as` |

`bitcast<U>($x)` reinterprets bits between types of equal `sizeof` (for example `float32 ↔ uint32`, or `vec` ↔ `vec`).

### 7.3 Error-type coercion for `try`
`try e` with `e: T|E` inside a function returning `U|F` requires one of:
- `E == F`;
- `F` is an integer enum and `E` is an integer enum declared with `@error_of(F)` (an error enum embedded into a wider error set; the values must be disjoint, checked at compile time);
- an explicit conversion with `catch $e => return convert($e)`.

## 8. Generics

- **Type parameters** are written `<T>`, `<T: Bound>` or `<T: A and B>`. Bounds are interfaces.
- **Constant parameters** are written `<const N: uint>`. They are usable in types (`[N]T`, `vec<T, N>`) and in expressions.
- **Monomorphisation:** every distinct instantiation is compiled separately (PLAN §1.7). There are no runtime generics and no boxing.
- **Type-checking happens on the generic body against its bounds.** Calling a method that no bound provides is an error at the definition, not at the instantiation.

## 9. Type identity and equality

- **Nominal types:** `struct` and `enum` are compared by name.
- **Structural types:** pointers, slices, arrays, function pointers, optionals, error unions, `vec`, `mask` and `atomic` are compared by structure.
- **`==` / `!=`** are defined for:
  - scalars;
  - pointers and function pointers;
  - integer enums and payload-free enums;
  - `?*T` against `null`;
  - `vec`, element-wise, yielding `mask<N>`.

  Structs, slices and payload enums have no `==`. Use `mem.eq`, a method, or `match`/`is`.
- **Ordering** (`< <= > >=`) is defined for integers, floats and pointers into the same allocation (debug checks the same-allocation condition).
