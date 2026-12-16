# Aliasing, Provenance and Escape

Status: **normative**, frozen at M0, used by the optimizer from M7. This document derives from PLAN.md §11.3.

## 1. Allocations
An **allocation** is a contiguous byte range created by one of:
- a local variable whose address is taken;
- a `static` global;
- a string or constant in `.rodata`;
- one call to an allocating function (`@malloc_like`);
- one `mmap`.

Two different allocations never overlap.

## 2. Based-on
A pointer `q` is **based on** a pointer `p` when `q` is computed from `p` by:
- pointer arithmetic (`$p + $n`);
- field access (`&$p.f`) or indexing (`&$p[$i]`);
- slicing;
- a pointer-to-pointer cast;
- a copy of any such value.

Pointers derived from a slice are based on that slice's `ptr`.

## 3. The `noalias` contract
By default, every pointer and slice parameter is `noalias`. For the duration of one call:
- if a byte is accessed through parameter `p` **and** that byte is written during the call by any means, every access to that byte during the call must use a pointer based on `p`;
- two parameters that are only read may overlap.

**Consequences:**
- **A violation is UB in release.** The optimizer may keep values in registers and reorder or vectorize as if the regions were disjoint.
- **Debug check:** at a call site passing two or more pointers or slices of the same element type, debug builds check that the ranges `[ptr, ptr + len × sizeof(T))` (or `sizeof(T)` for plain pointers) do not overlap whenever either parameter may be written. A violation traps.
- **Opting out:** `@may_alias` on a parameter removes the contract for that parameter.
- **`$self` is also `noalias`** with respect to the other parameters.

## 4. Type-based aliasing (TBAA)
Two memory accesses with types `T` and `U` are assumed **not** to alias, **unless** one of these holds:
1. `T` or `U` is `byte`, `uint8` or `int8` (byte access aliases everything);
2. `T` and `U` differ only in signedness (`int32` vs `uint32`);
3. one type contains the other, as a field, an array element or an enum payload, at any depth;
4. either access is through a type or parameter marked `@may_alias`.

- **Type punning** is done only by `bitcast<U>($v)` (values), `mem.copy` (memory) or byte access.
- **`--no-strict-aliasing`** turns TBAA off (useful for triage). TBAA violations are not checked at runtime.

## 5. Escape and provenance
The address of a local or of an allocation **escapes** when it is:
- stored into memory that is reachable from an escaped address or from a global;
- passed to a parameter that is not `nocapture`;
- returned from the function;
- converted to an integer (`$p as uint`);
- passed to an `asm` block without `nomem`;
- used in an atomic operation.

**Inference:** `nocapture` is inferred for every parameter by a whole-program fixpoint, and can be asserted with `@nocapture` (debug verifies the assertion where possible).

**Consequences:**
- **Non-escaping objects:** no call and no other thread can read or modify an object whose address has not escaped, so it can be promoted to registers (SROA).
- **Exposed provenance:** an integer converted to a pointer (`$n as *T`) may alias any allocation whose address was ever converted to an integer, and nothing else.

## 6. `@malloc_like`
A function with `@malloc_like` returns a pointer to a fresh allocation that aliases nothing live at the call. These carry it: `alloc`, `alloc_slice`, `Arena.alloc`, `Heap.alloc` and the inline `r14` fast path. Users may put it on their own allocators.

## 7. Volatile and atomic accesses
- `volatile` and `atomic` accesses are never merged or removed based on alias reasoning.
- Atomic accesses still take part in TBAA. Volatile accesses do not, and are treated as aliasing everything.
