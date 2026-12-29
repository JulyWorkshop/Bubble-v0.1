"""PyInstaller entry point for the Bubble v0.1 simulation-only desktop build."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from bubble.stage5.app import main


def _write_startup_traceback() -> None:
    """Write any unhandled startup traceback into BubbleData/logs/bubble.log."""
    try:
        root_env = os.environ.get("BUBBLE_V01_ROOT")
        if root_env:
            base = Path(root_env)
        elif getattr(sys, "frozen", False):
            base = Path(sys.executable).resolve().parent / "BubbleData"
        else:
            base = Path(__file__).resolve().parent / "BubbleData"
        log_dir = base / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "bubble.log", "a", encoding="utf-8") as fh:
            fh.write("\n[unhandled] startup/main exception (uncaught):\n")
            fh.write(traceback.format_exc())
            fh.write("\n")
    except Exception:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        _write_startup_traceback()
        raise
