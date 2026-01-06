#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
下载全市场日线数据（沪深A股 + ETF + 指数）
"""

import sys
import time
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from quant_etf_rotation.miniqmt.xtquant_env import import_xtdata


def download_sector(xtdata, sector_name: str, period: str, years: int):
    """下载指定板块的数据"""
    start_time = (date.today() - timedelta(days=365 * years)).strftime("%Y%m%d")

    stocks = xtdata.get_stock_list_in_sector(sector_name)
    total = len(stocks)
    print(f"\n{'='*60}", flush=True)
    print(f"板块: {sector_name}", flush=True)
    print(f"标的数: {total}, 周期: {period}, 起始: {start_time}", flush=True)
    print(f"{'='*60}", flush=True)

    ok = 0
    fail = 0
    start_ts = time.time()

    for i, code in enumerate(stocks, 1):
        try:
            xtdata.download_history_data(code, period, start_time=start_time)
            ok += 1
        except Exception as e:
            fail += 1
            if fail <= 3:
                print(f"  [FAIL] {code}: {e}", flush=True)

        # 每50个或最后一个显示进度
        if i % 50 == 0 or i == total:
            elapsed = time.time() - start_ts
            speed = i / elapsed if elapsed > 0 else 0
            eta = (total - i) / speed if speed > 0 else 0
            print(f"  [{sector_name}] {i}/{total} ({i*100//total}%) | 成功:{ok} 失败:{fail} | 速度:{speed:.1f}/s | 剩余:{eta:.0f}s", flush=True)

    elapsed = time.time() - start_ts
    print(f"[完成] {sector_name}: 成功 {ok}, 失败 {fail}, 耗时 {elapsed:.1f}s", flush=True)
    return ok, fail


def main():
    xtdata = import_xtdata()
    xtdata.enable_hello = False
    xtdata.connect()
    print(f"数据目录: {xtdata.get_data_dir()}", flush=True)

    years = 10
    period = "1d"

    sectors = [
        "沪深A股",
        "上证ETF",
        "深证ETF",
        "上证指数",
        "深证指数",
    ]

    total_ok = 0
    total_fail = 0
    global_start = time.time()

    for idx, sector in enumerate(sectors, 1):
        print(f"\n>>> 正在处理 [{idx}/{len(sectors)}]: {sector}", flush=True)
        ok, fail = download_sector(xtdata, sector, period, years)
        total_ok += ok
        total_fail += fail

    total_time = time.time() - global_start
    print(f"\n{'='*60}", flush=True)
    print("全部完成!", flush=True)
    print(f"总计: 成功 {total_ok}, 失败 {total_fail}", flush=True)
    print(f"总耗时: {total_time:.1f}s ({total_time/60:.1f}分钟)", flush=True)
    print(f"{'='*60}", flush=True)


if __name__ == "__main__":
    main()
