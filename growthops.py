#!/usr/bin/env python3
"""让 `python -m growthops.cli` 可用（无需安装）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from growthops.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
