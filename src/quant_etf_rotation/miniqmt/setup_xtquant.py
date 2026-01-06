# -*- coding: utf-8 -*-
"""
Setup xtquant library for Python environment
"""
import sys

from .xtquant_env import ensure_xtquant


def _stdout_utf8() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


# Test import
try:
    _stdout_utf8()
    xtquant_path = ensure_xtquant()
    import xtquant
    print("[OK] xtquant library configured successfully!")
    print(f"xtquant path: {xtquant.__file__}")
    print(f"sys.path injected: {xtquant_path}")
except Exception as exc:
    print(f"[ERROR] Failed to import xtquant: {exc}")
    sys.exit(1)
