"""Module entry point for ``python -m sm_search``."""

from __future__ import annotations

import sys

from sm_search.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
