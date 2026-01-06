#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
用 miniQMT/xtquant 拉取数据并对单个标的做技术面分析（非投资建议）。

示例：
  python analyze_stock.py 000001.SZ
  python analyze_stock.py 600519.SH --cost 1600
"""

from __future__ import annotations

import argparse
import math

from .data_fetcher import DataFetcher
from .stock_analysis import analyze_ohlcv


def _fmt(v: float) -> str:
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "-"
    return f"{v:.4f}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("code", help="标的代码，如 000001.SZ / 600519.SH / 161226.OF")
    parser.add_argument("--period", default="1d", help="周期：tick/1m/5m/15m/1d 等")
    parser.add_argument("--count", type=int, default=300, help="读取K线条数")
    parser.add_argument("--start", default="", help="下载开始时间：YYYYMMDD 或 YYYYMMDDhhmmss；空字符串表示增量下载")
    parser.add_argument("--no-download", action="store_true", help="不触发历史数据下载")
    parser.add_argument("--cost", type=float, default=None, help="可选：持仓成本价（用于浮盈/浮亏提醒）")
    args = parser.parse_args()

    fetcher = DataFetcher()
    fetcher.connect()
    if not args.no_download:
        fetcher.download_history(args.code, period=args.period, start_time=args.start)

    df = fetcher.get_kline_data(args.code, period=args.period, count=args.count)
    result = analyze_ohlcv(df, cost_price=args.cost)

    print(f"\n=== {args.code} ({args.period}) ===")
    print(f"AsOf: {result.as_of}  Close: {result.close:.4f}  Score: {result.score}")
    print(f"Signal: {result.signal}")
    print(f"Summary: {result.summary}")
    print("\n关键价位（仅供参考）：")
    levels = result.levels
    print(f"  支撑(20日低):  {_fmt(levels.get('support_20d_low', float('nan')))}")
    print(f"  压力(20日高):  {_fmt(levels.get('resistance_20d_high', float('nan')))}")
    print(f"  MA20/MA60:     {_fmt(levels.get('ma20', float('nan')))} / {_fmt(levels.get('ma60', float('nan')))}")
    print(f"  ATR14:         {_fmt(levels.get('atr14', float('nan')))}")
    print(f"  参考加仓区(MA20): {_fmt(levels.get('add_zone_ma20', float('nan')))}")
    print(f"  参考止损位(关键):  {_fmt(levels.get('stop_loss_key', float('nan')))}")
    print(f"  参考止盈位(2ATR):  {_fmt(levels.get('take_profit_atr2', float('nan')))}")

    print("\n提示：这是一套基于均线/MACD/RSI/ATR的规则化解读，不构成投资建议。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
