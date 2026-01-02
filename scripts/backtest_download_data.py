#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
把 xtquant 历史数据下载为 CSV（用于离线回测/复现）
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd

# 允许直接从仓库根目录运行
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src" / "backtest"))
sys.path.insert(0, str(REPO_ROOT / "src" / "miniqmt"))

from xtquant_env import ensure_xtquant  # noqa: E402

ensure_xtquant()
from xtquant import xtdata  # noqa: E402

from xtquant_data_feed import convert_jq_to_xt  # noqa: E402


def download_and_save_data(
    code: str,
    start_date: str,
    end_date: str,
    period: str = "1d",
    out_dir: Path | None = None,
) -> Path:
    out_dir = out_dir or (REPO_ROOT / "data")
    out_dir.mkdir(parents=True, exist_ok=True)

    xt_code = convert_jq_to_xt(code)
    xtdata.enable_hello = False
    xtdata.connect()

    print(f"开始下载: {xt_code} {period} {start_date}-{end_date}")
    xtdata.download_history_data(xt_code, period, start_time=start_date, end_time=end_date)

    data = xtdata.get_market_data(
        stock_list=[xt_code],
        period=period,
        start_time=start_date,
        end_time=end_date,
        count=-1,
        field_list=["open", "high", "low", "close", "volume"],
    )
    if not data or "close" not in data:
        raise RuntimeError(f"无法获取 {xt_code} 的数据")

    df_dict = {}
    for field in ["open", "high", "low", "close", "volume"]:
        if field in data and xt_code in data[field].index:
            df_dict[field] = data[field].loc[xt_code]

    df = pd.DataFrame(df_dict)
    df.index.name = "datetime"

    filename = f"{code.replace('.', '_')}_{period}_{start_date}_{end_date}.csv"
    out = out_dir / filename
    df.to_csv(out)
    print(f"已保存: {out} (rows={len(df)})")
    return out


def main() -> int:
    etf_pool = [
        "159915.XSHE",
        "518880.XSHG",
        "513100.XSHG",
        "511220.XSHG",
    ]

    for code in etf_pool:
        try:
            download_and_save_data(code, "20240101", "20241231", period="1d")
            print()
        except Exception as e:
            print(f"下载失败 {code}: {e}")
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

