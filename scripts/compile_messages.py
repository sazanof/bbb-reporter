from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.cli import compile_translations  # noqa: E402

if __name__ == "__main__":
    count = compile_translations(str(ROOT / "locale"))
    if count == 0:
        raise SystemExit("No .po files found")
    print(f"Compiled {count} translation catalog(s)")
