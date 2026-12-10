"""Constants read from spec/*.inc, the single source of truth shared with Layer 1."""
import pathlib
import re

SPEC_DIR = pathlib.Path(__file__).resolve().parents[2] / "spec"
_LINE = re.compile(r"^(\w+)\s*=\s*(-?(?:0x[0-9A-Fa-f]+|\d+))\b")


def _load():
    values = {}
    for name in ("abi_layout.inc", "isa.inc", "sys_ids.inc"):
        for line in (SPEC_DIR / name).read_text(encoding="utf-8").splitlines():
            match = _LINE.match(line)
            if match:
                values[match.group(1)] = int(match.group(2), 0)
    return values


CONSTANTS = _load()
globals().update(CONSTANTS)
