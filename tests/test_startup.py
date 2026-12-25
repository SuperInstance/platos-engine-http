"""The server starts from a configuration file.

The core's loader reads the configuration through the path API, so the server
has to hand it a path and not a string. The sibling transport's server was
found crashing on startup this way by the type checker, and nothing had
exercised the startup path here either.
"""

from __future__ import annotations

from platos_engine_http.app import build_sdk

#: The smallest configuration the core's runtime accepts. No model is
#: contacted to build it.
CONFIG = """
local_inference:
  api_base: "http://127.0.0.1:8000/v1"
  model: "a-model"
"""


async def test_the_server_loads_its_configuration_from_a_path(tmp_path) -> None:
    """A configuration path is a path, and the server starts on it."""
    config = tmp_path / "engine.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    runtime, sdk = build_sdk(config_path=str(config), goal="a goal", session_id="default")
    assert sdk is not None
    await runtime.aclose()
