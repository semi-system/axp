"""Sequentializes a set of moves that must all appear to happen at
once (SSA block-argument resolution: every target param reads its
*old* sources simultaneously, not one after another) into a safe,
ordered list of real moves -- the one place a from-scratch allocator
most easily goes silently wrong (Rideau-Serpette-Leroy's own
"Tilting at windmills" is about exactly this).

**The algorithm.** A move `dst := src` is safe to emit immediately
once nothing *else* still needs `dst`'s old value as a source (a
simple worklist: keep emitting whatever is currently safe; emitting
one move can make others safe, since the thing that depended on its
destination's old value has now been satisfied by an earlier move in
the list). What's left when nothing more is safe is, by construction,
one or more pure cycles (`d1 := d2, d2 := d3, ..., dn := d1`): break
each by saving `d1`'s original value to a temporary first, walking the
rest of the chain normally, and sourcing the final move from the
temporary instead of the now-overwritten `d1`.

**Locations, not registers.** A "location" here is a register *or* a
spill slot (`regalloc.InReg`/`regalloc.Spilled`): the same
sequentialization applies whether the moves are register-to-register,
spill-to-register, or spill-to-spill (`codegen_ssa.py` turns a
location pair into real instructions -- `xchg` when both ends are
GPRs, a scratch register when either end is memory, since x86 has no
`xchg` between two memory operands worth using).
"""

from bootstrap.axpc0.target.x86_64.regalloc import InReg, Spilled


def loc_key(loc):
    if isinstance(loc, InReg):
        return ("reg", loc.reg)
    if isinstance(loc, Spilled):
        return ("spill", loc.slot)
    # Anything else (e.g. codegen_ssa.py's immediate-value source
    # wrapper) is unique by its own identity: it can never be anyone's
    # destination, so it never needs a *stable* key shared across
    # calls -- it only has to not collide with a real location or
    # with another such wrapper.
    return ("other", id(loc))


def sequentialize(moves, temp_loc):
    """`moves`: `[(dst_loc, src_loc, width)]`, every `dst_loc` distinct
    (two different values can never be told to land in the very same
    location at once; that would be a bug upstream, not something
    this function could sensibly "resolve"). Returns the same shape,
    in an order safe to execute one at a time, using `temp_loc` (a
    location this call's own moves never otherwise write to) to break
    any cycle."""
    moves = [(d, s, w) for d, s, w in moves if loc_key(d) != loc_key(s)]  # a:=a is a no-op
    pending = {}
    src_count = {}
    for dst, src, w in moves:
        pending[loc_key(dst)] = (dst, src, w)
    for dst, src, w in moves:
        sk = loc_key(src)
        src_count[sk] = src_count.get(sk, 0) + 1

    result = []
    progress = True
    while pending and progress:
        progress = False
        for dst_key in sorted(pending.keys()):
            if dst_key not in pending:
                continue  # already consumed earlier in this same sweep
            if src_count.get(dst_key, 0) == 0:
                dst, src, w = pending.pop(dst_key)
                result.append((dst, src, w))
                sk = loc_key(src)
                if sk in src_count:
                    src_count[sk] -= 1
                progress = True

    # Whatever is left is a disjoint union of cycles.
    while pending:
        start_key = min(pending.keys())
        cycle = []
        k = start_key
        while True:
            dst, src, w = pending.pop(k)
            cycle.append((dst, src, w))
            nk = loc_key(src)
            if nk == start_key:
                break
            k = nk
        first_dst, _first_src, first_w = cycle[0]
        result.append((temp_loc, first_dst, first_w))
        for i, (dst, src, w) in enumerate(cycle):
            if i == len(cycle) - 1:
                result.append((dst, temp_loc, w))
            else:
                result.append((dst, src, w))

    return result
