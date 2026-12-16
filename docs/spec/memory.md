# AXP Memory Management

Status: **normative**, frozen at M0. This document derives from PLAN.md §2.

## 1. Principles
- There is no garbage collector and no hidden reference counting.
- Memory is obtained explicitly:
  - `alloc(value)` returns `*T`, and `alloc_slice<T>($n)` returns `[]T`, both from `ctx.alloc`;
  - the temp arena is used by `to_z`, `fmt.cat` (when the caller passes `mem.temp`) and the `temp { }` scope.
- **Release:** `free($p)` returns memory to the allocator that produced it. Arenas release everything at once.
- **Cleanup scheduling:** `defer` and `errdefer` (`syntax.md` §6.7) are the tools for scheduling releases.

## 2. Context
```axp
struct Context {
    $alloc: *Allocator;                 // general allocator for alloc/free
    $temp: *Arena;                      // temp arena; its cursor lives in r14
    $thread_id: uint32;
    $panic: function(string): never;
    $user: *void;                       // free slot for programs
}
```
- **Context register:** `r15` (arm64: `x28`) always holds the current `*Context`.
- **Temp cursor register:** `r14` (arm64: `x27`) holds the temp arena's bump cursor. The copy in `ctx.temp.cursor` is stale while code runs and is synchronised only on scope switches and at FFI boundaries.
- **Who sets them:** `_start` and every new thread build a root Context (`runtime/ctx.axp`).
- **Interface types:** `Allocator` and `Arena` are interfaces with `alloc($size, $align): *void`, `free($p, $size)`, and (for arenas) `reset()` and `release()`.

## 3. The temp arena fast path
- **Alignment invariant:** `r14` is always 16-byte aligned.
  - Sizes are rounded up to 16, at compile time when the size is constant.
  - Alignments above 16 emit `add r14, A-1; and r14, -A` first.
- **The fast path** (registers are illustrative):
  ```
  mov  rax, r14
  lea  rdx, [r14 + SIZE]
  cmp  rdx, [r15 + CTX_TEMP_COMMIT_END]
  ja   .cold_commit
  .resume:
  mov  r14, rdx
  ```
- **`.cold_commit`** preserves every register except flags. It:
  1. calls `arena_grow(rdx)`, which rounds the target up to the next 2 MiB boundary and commits the missing range with a single `mprotect`;
  2. updates `commit_end`;
  3. jumps back.
- **Errors:** going past `reserve_end` calls `ctx.panic("out of memory")`.
- **Never SIGSEGV-driven:** returned memory is always committed, so it is safe to hand to syscalls and DMA.

## 4. Scopes
| Construct | Entry | Exit (every path, including `try`/`return`) |
|---|---|---|
| `using $a { }` | save `r14` to `ctx.temp.cursor`; push a stack copy of Context with `alloc = $a`; load `r15`; load `r14` from the new `ctx.temp.cursor` | the reverse |
| `using temp $arena { }` | like `using`, but replaces `temp` and keeps `alloc` | the reverse |
| `temp { }` | save `r14` | restore `r14`, which frees every temp allocation made in the block |
| `defer X` / `errdefer X` | register `X` | run in LIFO order (`errdefer` only on the error path) |

- **Checking:** scope balance is verified by the ScopeBalance pass (`ir.md` §6).
- **Restrictions:** `become` inside these scopes is an error. `panic` skips all cleanup.
- **Lifetime warning:** a pointer into a `temp { }` region must not outlive the block. This is not checked by the compiler; the debug allocator fills reset temp memory with `0xDD` to expose violations.

## 5. Virtual-memory arenas (`std.mem.Arena`)
- **`Arena.reserve($bytes)`:** `mmap(NULL, bytes, PROT_NONE, MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE)`.
- **Growth:** `mprotect(PROT_READ|PROT_WRITE)` in 2 MiB steps, followed by `madvise(MADV_HUGEPAGE)`.
- **`reset()`:** sets the cursor back to the base. When more than 64 MiB was committed, it also runs `madvise(MADV_DONTNEED)` on the tail beyond 64 MiB.
- **`release()`:** `munmap`.
- **Options:** `Arena.reserve($bytes, hugetlb: true)` uses `MAP_HUGETLB`. `prefault: true` touches pages at commit (`MAP_POPULATE`).

## 6. General-purpose heap (`std.mem.Heap`)
The mimalloc/tcmalloc style heap is the default `ctx.alloc` once threads exist.
- **Size classes:**
  - about 48 classes covering up to 32 KiB;
  - each class has pages of 64 KiB carved from 4 MiB segments;
  - larger requests go to the page allocator.
- **Fast path:**
  - pop from the calling thread's free list for that class;
  - no lock and no atomic;
  - the heap is reached through `ctx.alloc`.
- **Freeing:**
  - free by the owning thread pushes onto the page's local free list;
  - **free by another thread** pushes onto the page's *remote-free list* with one CAS. The owner moves remote frees into its local list when its local list runs empty.
- **Transfer cache:** threads hand full or empty page lists to a global pool in batches, so producer/consumer patterns do not hoard memory. Empty pages return to the page allocator after a delay (`MADV_DONTNEED`).
- **Milestones:** M6 ships the single-thread variant (no remote list, no atomics). M12 adds per-thread heaps, remote free and the transfer cache.

## 7. Other allocators
| Allocator | Use |
|---|---|
| `Pool<T>` | Fixed-size objects, O(1) alloc/free, no fragmentation |
| `Tlsf` | O(1) worst-case general allocation, for real-time code |
| `PageAllocator` | Raw `mmap`/`munmap` in page multiples |

## 8. Memory-safety scope
- **Release:** no checks for use-after-free, double-free, bounds or overlap. They cost nothing.
- **Debug:**
  - bounds checks on every index and slice;
  - noalias overlap checks;
  - integer overflow checks (`semantics.md` §7);
  - the **debug allocator**:
    - freed memory is filled with `0xDD`;
    - every heap block carries a generation counter in a side table, and `free` of a stale or duplicate pointer traps;
    - arenas end in a guard page;
    - reset temp memory is filled with `0xDD`;
  - scope-balance checks.
- **No borrow checker** in M0–M14. Lifetimes are the programmer's responsibility. Arenas and `temp { }` are the primary tools for avoiding lifetime bugs.

## 9. Defaults for `main`
- `ctx.alloc` is the `Heap` (from M6). Before M6, tests use an arena.
- `ctx.temp` is a 64 GiB reserved arena.
- A level-1 program (PLAN §12.6) makes no allocation calls at all.
