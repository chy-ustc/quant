#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 常量定义（backtest 模块）

注：后续可迁移到 core/constants.py 实现跨模块共享
"""

from __future__ import annotations

# ETF 代码到名称的映射（支持 JQ 码和 xt 码）
ETF_NAMES: dict[str, str] = {
    # JoinQuant 格式 (.XSHG/.XSHE)
    "159915.XSHE": "创业板ETF",
    "518880.XSHG": "黄金ETF",
    "513100.XSHG": "纳指ETF",
    "511220.XSHG": "城投债ETF",
    "511880.XSHG": "银华日利",
    "510300.XSHG": "沪深300ETF",
    "510500.XSHG": "中证500ETF",
    "510050.XSHG": "上证50ETF",
    "513500.XSHG": "标普500ETF",
    "159920.XSHE": "恒生ETF",
    "588000.XSHG": "科创50ETF",
    # xtquant 格式 (.SH/.SZ)
    "159915.SZ": "创业板ETF",
    "518880.SH": "黄金ETF",
    "513100.SH": "纳指ETF",
    "511220.SH": "城投债ETF",
    "511880.SH": "银华日利",
    "510300.SH": "沪深300ETF",
    "510500.SH": "中证500ETF",
    "510050.SH": "上证50ETF",
    "513500.SH": "标普500ETF",
    "159920.SZ": "恒生ETF",
    "588000.SH": "科创50ETF",
}


def get_etf_name(code: str) -> str:
    """
    获取 ETF 名称。

    Args:
        code: ETF 代码，如 "513100.XSHG" 或 "513100.XSHG__D"

    Returns:
        ETF 名称，未知代码返回 ticker 部分（如 "513100"）
    """
    # 处理 __D 后缀（日线数据标识）
    clean_code = code.replace("__D", "") if code.endswith("__D") else code
    if clean_code in ETF_NAMES:
        return ETF_NAMES[clean_code]
    # 兜底：返回 ticker 部分
    return clean_code.split(".")[0]
