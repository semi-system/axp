"""Deterministic name mangling (elf.md §6), M4 subset.

**Scope.** Only what M4's lowering path actually produces: a plain
free function in a single module, named by joining the module's
`module a.b;` path and the function name with `__`. Generic-instance
suffixes (`$int64`, ...), type-argument canonicalisation and alias
normalisation (`int -> int64`, ...) are real elf.md §6 rules but have
nothing to mangle yet -- M4's `lower.py` only lowers non-generic free
functions (PROGRESS.md's M3 checklist), so there is no generic
instance or struct/enum method to name here. Reserved names
(`_start`, `__axp_str$<n>`, ...) are spelled out directly wherever
they are used instead of going through this module, since they are
not derived from any AXP source name.
"""


def mangle_function(module_path, name):
    return "__".join(list(module_path) + [name])
