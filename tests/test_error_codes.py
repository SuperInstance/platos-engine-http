"""Every core error code reaches a client as a status this server chose.

The core owns the vocabulary. This server owns the translation from a code
to a status, and a client is entitled to predict the status from the code
alone. A code the core gains and this server does not know would fall back
to 500, which is a wrong answer delivered confidently, so the two lists are
checked against each other here.
"""

from __future__ import annotations

from pathlib import Path

from platos_engine.protocol import ErrorCode

from platos_engine_http.envelope import STATUS_BY_CODE, status_for_code

README = Path(__file__).resolve().parents[1] / "README.md"


def test_every_core_error_code_has_a_status() -> None:
    """No code the core defines may fall through to the 500 fallback."""
    missing = sorted(code.value for code in ErrorCode if code.value not in STATUS_BY_CODE)
    assert not missing, f"the core's codes without a status: {missing}"


def test_no_status_is_mapped_without_a_core_code() -> None:
    """The map does not invent codes the core does not define."""
    unknown = sorted(code for code in STATUS_BY_CODE if code not in {c.value for c in ErrorCode})
    assert not unknown, f"statuses mapped for codes the core does not define: {unknown}"


def test_the_readme_documents_every_status() -> None:
    """The table a client reads is the table this server uses."""
    readme = README.read_text(encoding="utf-8")
    undocumented = sorted(code for code in STATUS_BY_CODE if f"`{code}`" not in readme)
    assert not undocumented, f"codes mapped but not documented: {undocumented}"


def test_an_unknown_code_is_an_internal_error() -> None:
    """A code nobody knows is a 500, and it says so."""
    assert status_for_code("not_a_code_the_core_defines") == 500
