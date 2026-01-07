#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 常量定义（backtest 模块）

注：名称映射已迁移到 core/instrument_names.py，使用 xtquant 动态获取并缓存
"""

from __future__ import annotations

from ..core.instrument_names import get_instrument_name as get_etf_name

__all__ = ["get_etf_name"]
