"""HTTP API and static console for Plato's Engine.

This package is a sibling of `platos-engine`: it depends on the core and adds
the web framework to it. The core stays dependency-light and offline-CI
friendly; the web framework lives only in `platos_engine_http.app`.

The core owns the contract. This package translates HTTP requests into core
envelopes, dispatches them, and translates the answers back. It never decides
routing, never validates a proposal of its own, and never writes to the board.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"
