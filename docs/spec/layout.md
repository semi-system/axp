# AXP Data Layout

Status: **normative**, frozen at M0. This document derives from PLAN.md §2, §11.10 and `types.md`.

The rules here are implemented once, in a frontend-independent `layout` module. Golden tests in `tests/layout/` pin every rule. The Python bootstrap and the self-hosted compiler must produce identical layouts.

## 1. Primitive layout
Sizes and alignments are listed in `types.md` §1–§2. `vec<T, N>` has size `N × sizeof(T)` and alignment equal to its size (at most 64).

## 2. Structs
```
offset = 0; align = 1
for each field f in declaration order:
    a = alignof(f)            (1 if the struct is @packed)
    offset = align_up(offset, a)
    f.offset = offset
    offset += sizeof(f)
    align = max(align, a)
if @align(N): align = max(align, N)
size = align_up(offset, align)
```
- **No reordering.** The compiler never reorders fields.
- **Zero-sized structs** (no fields) have size 0 and alignment 1. Their addresses carry no meaning.
- **`@packed`:**
  - all field alignments become 1;
  - loads and stores of misaligned fields use unaligned instructions;
  - taking `&$s.f` of a packed field yields a `*T` only when `f` happens to be naturally aligned; otherwise it is an error.
- **`@align(N)`** on a struct raises its alignment. `N` must be a power of two ≤ 4096.

## 3. Arrays and slices
- `[N]T` has size `N × stride(T)` and alignment `alignof(T)`, with `stride(T) = sizeof(T)`. Sizes are already multiples of the alignment.
- A slice is the struct `{ ptr: *T @ 0, len: uint @ 8 }` (size 16, alignment 8).

## 4. Enums
- **Integer enums** (`enum E: uintN`) have exactly the layout of `uintN`.
- **Payload enums:**
  ```
  tag type   = smallest of uint8/uint16/uint32 holding the variant count
  payload    = for each variant, a struct of its fields (§2)
  palign     = max alignof(payload_i), at least 1
  psize      = max sizeof(payload_i)
  tag at offset 0
  payload at offset align_up(sizeof(tag), palign)
  align      = max(alignof(tag), palign)
  size       = align_up(payload_offset + psize, align)
  ```
  - Tag values are assigned in declaration order, starting at 0.
  - Payload bytes that the active variant does not use are unspecified. They are zeroed in debug builds.

## 5. SoA (`@soa`)
- **Scope:** an `@soa struct S` keeps its normal layout as a single value. Only `[N]S` and `[]S` are laid out by column.
- **Fixed arrays `[N]S`:** column `i` holds `N` values of field `F_i`.
  - Column 0 is at offset 0.
  - Column `i` starts at `align_up(end_{i-1}, max(alignof(F_i), 64))`, where `end_i = start_i + round_up(N × sizeof(F_i), 64)`.
  - The whole array is aligned to 64 bytes.
- **Slices `[]S`:** the header is `{ *F_1, *F_2, ..., *F_k, len: uint }`.
  - `alloc_slice<S>($n)` makes one 64-byte-aligned allocation laid out like `[n]S`.
  - The header pointers point at the columns, and freeing the slice frees through `*F_1`.
- **Padding:** each column is padded to a multiple of 64 bytes, so vector loads of the tail never fault.
- **`@soa(align: A)`** replaces 64 with `A` (a power of two ≤ 4096).
- **Restrictions:** `&$soa[$i]` is an error, and `&` bindings into SoA elements are errors (PLAN §1.4, §11.11).

## 6. Optionals and error unions in memory
| Type | Layout |
|---|---|
| `?*T`, `?function(...)` | 8 bytes; `null` = 0 |
| `?T` (other `T`) | `struct { value: T, present: bool }` (§2 rules) |
| `T\|E` | `struct { union { ok: T, err: E }, is_err: bool }`: the union is aligned to `max(alignof(T), alignof(E))` and `is_err` follows it |

In registers these types use the flag convention instead (`abi.md` §3).

## 7. Context and runtime structs
The offsets of `Context` fields used by generated code (`CTX_TEMP_COMMIT_END` and others) come from the same layout module. Generated code never hard-codes them.

## 8. Golden tests
`tests/layout/*.axp` declare types, and their `.expected` files list `size`, `align` and every field offset. The tests cover:
- primitives and aliases;
- padding between and after fields;
- `@packed` and `@align`;
- payload enums with mixed alignments;
- SoA arrays and slices (including `@soa(align: 4096)`);
- optionals and error unions;
- nested structs.
