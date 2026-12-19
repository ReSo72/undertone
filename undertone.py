#!/usr/bin/env python3
"""Source-checkout shim: ``python undertone.py <cmd>`` (used by the Claude Code skill).

Runs the packaged CLI from ./src without installing, and keeps the cache in
./data unless UNDERTONE_DATA says otherwise. Installed users run ``undertone``.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("UNDERTONE_DATA", str(ROOT / "data"))

from undertone.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
