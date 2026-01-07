#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
合约名称缓存管理器

从 xtquant 获取合约名称并缓存到本地 JSON 文件，避免重复查询。
"""

from __future__ import annotations

import json
from pathlib import Path
from threading import Lock

# 缓存文件路径：项目根目录/.instrument_names.json
_CACHE_FILE = Path(__file__).resolve().parents[3] / ".instrument_names.json"

# 内存缓存 + 线程锁
_cache: dict[str, str] = {}
_lock = Lock()
_loaded = False


def _load_cache() -> None:
    """从文件加载缓存"""
    global _cache, _loaded
    if _loaded:
        return
    if _CACHE_FILE.exists():
        try:
            with open(_CACHE_FILE, encoding="utf-8") as f:
                _cache = json.load(f)
        except Exception:
            _cache = {}
    _loaded = True


def _save_cache() -> None:
    """保存缓存到文件"""
    try:
        with open(_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_instrument_name(code: str) -> str:
    """
    获取合约名称，优先从缓存读取。

    Args:
        code: 合约代码，如 "513100.SH" 或 "513100.XSHG"

    Returns:
        合约名称，未知则返回代码的数字部分
    """
    # 处理 __D 后缀
    clean_code = code.replace("__D", "") if code.endswith("__D") else code

    with _lock:
        _load_cache()
        if clean_code in _cache:
            return _cache[clean_code]

    # 兜底：返回代码数字部分
    return clean_code.split(".")[0]


def update_instrument_name(code: str, name: str) -> None:
    """
    更新合约名称缓存。

    Args:
        code: 合约代码
        name: 合约名称
    """
    if not code or not name:
        return

    # 处理 __D 后缀
    clean_code = code.replace("__D", "") if code.endswith("__D") else code

    with _lock:
        _load_cache()
        if _cache.get(clean_code) != name:
            _cache[clean_code] = name
            _save_cache()
