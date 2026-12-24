"""Entry point for `python -m platos_engine_http`.

The same server is available as the `platos-engine-http` console script. This
module only exists so the package can be run with `python -m`.
"""

from __future__ import annotations

from .app import main

if __name__ == "__main__":
    raise SystemExit(main())
