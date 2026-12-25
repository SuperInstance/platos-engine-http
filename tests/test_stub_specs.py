"""The fallback contract is the core's contract.

The stub stands in for the core when the core is not installed, so the
specifications it publishes are the core's. They are generated from the core
rather than written by hand, and these tests hold the two together: the file
against the installed core, and the stub against the file when the core is
not there.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from platos_engine.sdk import core_tool_specs

from platos_engine_http import stub
from platos_engine_http.stub import StubSDK

SPECS_FILE = Path(stub.__file__).parent / "stub_specs.json"


def test_the_checked_in_specifications_are_the_core_specifications() -> None:
    """The fallback is current: it is the core's contract, not a copy of it."""
    assert stub.fallback_tool_specs() == core_tool_specs()


def test_the_file_is_canonical() -> None:
    """The file is generated, so regenerating it produces no diff."""
    assert SPECS_FILE.read_text(encoding="utf-8") == (
        json.dumps(core_tool_specs(), indent=2, sort_keys=True) + "\n"
    )


def test_the_stub_publishes_the_core_contract_without_the_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the core unavailable, the stub still answers the core's contract."""
    monkeypatch.setattr(stub, "core_tool_specs", lambda: None)
    assert StubSDK().tool_specs() == core_tool_specs()
