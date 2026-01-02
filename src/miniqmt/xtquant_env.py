#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
xtquant 环境引导：
- 优先使用环境变量 XTQUANT_PATH（指向包含 xtquant/ 的目录）
- 否则使用 DEFAULT_XTQUANT_PATH（按需修改，或用环境变量覆盖）
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


DEFAULT_XTQUANT_PATH = r"C:\Users\34685\Downloads\xtquant_250807"


def ensure_xtquant() -> str:
    xtquant_path = os.environ.get("XTQUANT_PATH", DEFAULT_XTQUANT_PATH)
    path = str(Path(xtquant_path))
    if path and path not in sys.path:
        sys.path.insert(0, path)
    return path

