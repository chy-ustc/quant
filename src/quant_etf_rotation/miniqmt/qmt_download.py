#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
批量下载 miniQMT 历史行情（并做一次简单校验）。

示例：
  qmt-download 000001.SZ 600519.SH --period 1d --start 20200101
"""

from __future__ import annotations

import argparse
from typing import Iterable, Optional

from .data_fetcher import DataFetcher
from .xtquant_env import import_xtdata


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("codes", nargs="+", help="标的代码，如 000001.SZ / 600519.SH / 161226.OF")
    parser.add_argument("--period", default="1d", help="周期：tick/1m/5m/15m/1d 等")
    parser.add_argument("--start", default="", help="开始时间：YYYYMMDD 或 YYYYMMDDhhmmss；空字符串表示增量下载")
    parser.add_argument("--check-count", type=int, default=5, help="下载后校验取多少条K线")
    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)

    fetcher = DataFetcher()
    fetcher.connect()

    xtdata = import_xtdata()
    try:
        xtdata.enable_hello = False
    except Exception:
        pass
    print(f"[INFO] 数据目录: {xtdata.get_data_dir()}")

    for code in args.codes:
        print(f"\n=== {code} ===")
        try:
            fetcher.download_history(code, period=args.period, start_time=args.start)
            data = xtdata.get_market_data(
                stock_list=[code],
                period=args.period,
                count=args.check_count,
                field_list=["close"],
            )
            if not data or "close" not in data or code not in data["close"].index:
                print("[ERROR] 下载后仍然无法读取行情（可能无权限/代码不正确/该品种不支持该周期）")
                continue

            closes = data["close"].loc[code]
            last_date = str(closes.index[-1])
            last_close = float(closes.iloc[-1])
            print(f"[OK] 可读取K线: {len(closes)} 条；最新({last_date})收盘: {last_close:.4f}")
        except Exception as exc:
            print(f"[ERROR] {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
