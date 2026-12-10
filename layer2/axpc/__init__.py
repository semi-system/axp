"""axpc: the bootstrap AXP compiler (Layer 2), written in Python."""
from .compiler import compile_source
from .errors import CompileError

__all__ = ["compile_source", "CompileError"]
