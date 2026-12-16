"""axpc0: the Python bootstrap compiler for AXP (PLAN.md §5, RULE.md §5.1).

axpc0 implements AXP-core and is stdlib-only. It is used to build the
self-hosted compiler under compiler/; after that fixpoint is reached
(axpc2 == axpc3, M9), axpc0 remains the reference bootstrap path.
"""

__all__ = []
