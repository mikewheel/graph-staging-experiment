"""`python -m graphstage` — the container-friendly spelling of `gse`."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
