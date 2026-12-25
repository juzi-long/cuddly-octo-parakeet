#!/usr/bin/env python3
"""Compatibility entrypoint for the academic presentation Skill.

The canonical implementation lives in ``run_presentation.py``. This wrapper
keeps the original ``scripts/run.py`` invocation working with the same
arguments and output contract.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from run_presentation import main


if __name__ == "__main__":
    raise SystemExit(main())
