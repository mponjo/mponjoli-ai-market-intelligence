"""Validate the installation (called by SETUP.bat)."""
from __future__ import annotations

import importlib
import importlib.metadata as md
import struct
import sys

REQUIRED = ["fastapi", "uvicorn", "pydantic", "numpy", "pandas", "anthropic", "httpx"]
ok = True
print(f"Python {sys.version.split()[0]} ({struct.calcsize('P') * 8}-bit)")
for name in REQUIRED:
    try:
        importlib.import_module(name)
        print(f"  [OK] {name} {md.version(name)}")
    except Exception as exc:
        ok = False
        print(f"  [ERROR] {name}: {exc}")
try:
    import MetaTrader5 as mt5  # noqa: F401
    print(f"  [OK] MetaTrader5 {md.version('MetaTrader5')}")
except Exception as exc:
    if sys.platform == "win32":
        ok = False
        print(f"  [ERROR] MetaTrader5 package: {exc}")
    else:
        print(f"  [INFO] MetaTrader5 package is Windows-only ({exc})")
sys.exit(0 if ok else 1)
