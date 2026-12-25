"""Write the fallback tool specifications from the core's own contract.

The stub stands in for the core when the core is not installed, so its tool
specifications are the core's. They are written here rather than kept by
hand: a hand-written copy drifts, and a client that read the drifted copy
would learn a contract the core does not have.

Run this after the core pin moves. The test suite then says whether the file
and the pinned core still agree.

    python tools/generate_stub_specs.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from platos_engine.sdk import core_tool_specs

TARGET = Path(__file__).resolve().parents[1] / "src" / "platos_engine_http" / "stub_specs.json"


def render(specs: list[dict[str, Any]]) -> str:
    """Return the file's contents for a set of specifications.

    The form is canonical, so regenerating the file produces no diff when the
    contract has not moved, and a reviewable one when it has.
    """
    return json.dumps(specs, indent=2, sort_keys=True) + "\n"


def main() -> int:
    """Write the specifications and say how many were written."""
    specs = core_tool_specs()
    TARGET.write_text(render(specs), encoding="utf-8")
    print(f"wrote {len(specs)} specifications to {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
