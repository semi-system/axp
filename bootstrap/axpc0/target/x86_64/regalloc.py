"""Linear-scan register allocation on SSA-computed intervals (PLAN
§4's "Linear Scan RegAlloc (SSA, Wimmer-Franz)"; `liveness.py` builds
the intervals this consumes).

**The register budget, and why it looks smaller than the machine's.**
`rax`, `rcx`, `rdx` and `r10` are never handed to an ordinary value --
they stay permanently reserved as the *instruction-local* scratch
`div`/`shift`/`cmpxchg`/`syscall` already needed on the naive tier
(codegen.py's `_emit_div`/shift/cmpxchg/`_emit_syscall`), so those
operations don't have to fight the allocator for a hardware-mandated
register at all; `r14`/`r15` stay reserved for the Context/temp-arena
pointers abi.md §1 never allows anywhere else. What's left splits in
two by whether a value's live range crosses a `call`/`call.err`/
`syscall`/`musttail`: those calls clobber every caller-saved register
(abi.md §1), so a value live across one may only live in a
callee-saved register (`rbx`, `r12`, `r13`) for that whole span; a
value that never crosses one may use any of the eight general
registers (`rsi`, `rdi`, `r8`, `r9`, `r11` plus those same three).
Nothing here reuses `rbp`/`rsp` (the frame) either.

**Spilling.** When a value can't get a register at all, it gets a
dedicated stack slot (via the same `Frame` class the naive tier
already uses) instead -- `codegen_ssa.py` emits a reload right before
each use and a store right after the defining instruction, the
classic spill-everywhere-it's-needed approach; this is not as tight
as live-range splitting around just the uses that matter, but it is
correct regardless of how conservative `liveness.py`'s own intervals
already are.
"""

from bootstrap.axpc0.target.x86_64 import regs as R

GENERAL_POOL = (R.RSI, R.RDI, R.R8, R.R9, R.R11, R.RBX, R.R12, R.R13)
CALLEE_SAVED_POOL = (R.RBX, R.R12, R.R13)


class InReg:
    __slots__ = ("reg",)

    def __init__(self, reg):
        self.reg = reg

    def __repr__(self):
        return "InReg({})".format(R.name(self.reg, 8))


class Spilled:
    __slots__ = ("slot",)

    def __init__(self, slot):
        self.slot = slot

    def __repr__(self):
        return "Spilled({})".format(self.slot)


def allocate(intervals, general_pool=GENERAL_POOL, callee_pool=CALLEE_SAVED_POOL):
    """`{id(value): InReg|Spilled}`. Intervals are walked in start
    order (already deterministic: `liveness.py` builds them in
    definition order, and Python's `sorted` is stable, so any tie
    keeps that order) -- the classic linear-scan sweep: expire
    anything whose interval has ended, try to hand out a free
    register from the interval's own eligible pool, and if no eligible
    register is free, spill whichever of (this interval, the active
    interval that ends furthest in the future) is *not* the one
    ending soonest -- Poletto & Sarkar's own heuristic, chosen only
    for callee-saved-restricted intervals vs. the other active ones in
    the *same* pool, so a call-crossing value is never compared
    against -- and can never evict -- a register it was never
    eligible for.

    `general_pool`/`callee_pool` default to the real machine's pools;
    tests pass deliberately-shrunk ones (e.g. `tools/regalloc_stress.py`'s
    `--regalloc-limit`) to force spills and fixed-register contention
    that a handful of concurrently-live values would otherwise never
    exercise -- every other positive int is still a legal x86-64 GPR,
    so this never needs its own separate code path to stay correct."""
    order = sorted(intervals, key=lambda iv: iv.start)
    result = {}
    next_slot = [0]

    def new_slot():
        s = next_slot[0]
        next_slot[0] += 1
        return s

    # A SINGLE unified active list, not one per pool: `callee_pool` is
    # a *subset* of `general_pool`'s physical registers (rbx/r12/r13
    # are eligible homes for an ordinary, non-call-crossing value too,
    # not only for one that crosses a call), so two independent
    # "active"/"free" trackers -- one per pool -- would let a
    # general-pool allocation and a callee-saved-pool allocation each
    # believe a shared register is free at the same time, handing the
    # very same physical register to two simultaneously-live values.
    # Register preference favours the caller-saved-only registers
    # first, saving the callee-saved ones for intervals that actually
    # need them as long as possible -- a heuristic, not a correctness
    # requirement: the eligibility check below is what keeps this
    # correct no matter the preference order.
    preferred = [r for r in general_pool if r not in callee_pool] + list(callee_pool)
    active = []  # [(end, reg, interval)], unified across both pools

    def expire(pos):
        active[:] = [(end, reg, a_iv) for end, reg, a_iv in active if end >= pos]

    def is_busy(reg):
        return any(r == reg for _, r, _ in active)

    for iv in order:
        expire(iv.start)
        eligible = callee_pool if iv.crosses_call else general_pool

        free_reg = None
        for reg in preferred:
            if reg in eligible and not is_busy(reg):
                free_reg = reg
                break
        if free_reg is not None:
            result[id(iv.value)] = InReg(free_reg)
            active.append((iv.end, free_reg, iv))
            continue

        # No free eligible register: spill either this interval or
        # whichever currently-active interval *in this interval's own
        # eligible set* ends furthest in the future (Poletto & Sarkar).
        # An active interval sitting in a register outside `eligible`
        # (e.g. a caller-saved register busy with a general-pool value,
        # as seen by a callee-saved-only interval) can never be evicted
        # here -- it was never eligible for that register to begin with.
        candidates = [(end, reg, a_iv) for end, reg, a_iv in active if reg in eligible]
        if not candidates:
            result[id(iv.value)] = Spilled(new_slot())
            continue
        worst_end, worst_reg, worst_iv = max(candidates, key=lambda t: t[0])
        if worst_end > iv.end:
            active[:] = [(end, reg, a_iv) for end, reg, a_iv in active
                         if not (reg == worst_reg and a_iv is worst_iv)]
            active.append((iv.end, worst_reg, iv))
            result[id(iv.value)] = InReg(worst_reg)
            result[id(worst_iv.value)] = Spilled(new_slot())
        else:
            result[id(iv.value)] = Spilled(new_slot())

    return result, next_slot[0]
