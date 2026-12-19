#!/usr/bin/env python3
"""Deprecated: the project is now Undertone. Use ``python undertone.py`` (removed in 1.2)."""
import runpy
import sys
from pathlib import Path

print("warning: moodlist.py is now undertone.py; this alias will be removed in 1.2.", file=sys.stderr)
runpy.run_path(str(Path(__file__).resolve().parent / "undertone.py"), run_name="__main__")
