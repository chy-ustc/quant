# -*- coding: utf-8 -*-
"""
Setup xtquant library for Python environment
"""
import sys

from xtquant_env import ensure_xtquant

# Test import
try:
    xtquant_path = ensure_xtquant()
    import xtquant
    from xtquant import xtdata
    print("[OK] xtquant library configured successfully!")
    print(f"xtquant path: {xtquant.__file__}")
    print(f"sys.path injected: {xtquant_path}")
except Exception as e:
    print(f"[ERROR] Failed to import xtquant: {e}")
    sys.exit(1)
