#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Data Fetcher - 通过 miniQMT/xtquant 获取行情数据（历史K线 + 实时Tick）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import pandas as pd

from xtquant_env import ensure_xtquant

ensure_xtquant()
from xtquant import xtdata


@dataclass(frozen=True)
class RealtimeTick:
    code: str
    price: float
    open: float
    high: float
    low: float
    volume: float
    amount: float
    time: str


class DataFetcher:
    def __init__(self, quiet: bool = True) -> None:
        ensure_xtquant()
        if quiet:
            try:
                xtdata.enable_hello = False
            except Exception:
                pass

    def connect(self) -> None:
        xtdata.connect()

    def download_history(self, code: str, period: str = "1d", start_time: str = "") -> None:
        self.connect()
        xtdata.download_history_data(code, period, start_time=start_time)

    def get_kline_data(self, code: str, period: str = "1d", count: int = 300) -> pd.DataFrame:
        self.connect()
        data = xtdata.get_market_data(
            stock_list=[code],
            period=period,
            count=count,
            field_list=["time", "open", "high", "low", "close", "volume", "amount"],
        )
        if not data:
            raise RuntimeError(f"get_market_data 返回空结果：{code} {period} {count=}")
        if "close" not in data or code not in data["close"].index:
            raise RuntimeError(f"未找到标的行情：{code}（可能未下载/无权限/代码不正确）")

        time_row = data["time"].loc[code]
        time_labels = [str(x) for x in time_row.index.tolist()]
        if period.endswith("d") and time_labels and len(time_labels[0]) == 8:
            index = pd.to_datetime(time_labels, format="%Y%m%d")
        else:
            index = pd.to_datetime(pd.Series(time_row.values), unit="ms", utc=False)

        df = pd.DataFrame(
            {
                "open": pd.Series(data["open"].loc[code].values, index=index, dtype="float64"),
                "high": pd.Series(data["high"].loc[code].values, index=index, dtype="float64"),
                "low": pd.Series(data["low"].loc[code].values, index=index, dtype="float64"),
                "close": pd.Series(data["close"].loc[code].values, index=index, dtype="float64"),
                "volume": pd.Series(data["volume"].loc[code].values, index=index, dtype="float64"),
                "amount": pd.Series(data["amount"].loc[code].values, index=index, dtype="float64"),
            }
        )
        df.index.name = "time"
        return df.sort_index()

    def get_realtime_tick(self, code: str) -> Optional[RealtimeTick]:
        self.connect()
        data = xtdata.get_full_tick([code])
        if not data or code not in data:
            return None
        tick = data[code] or {}
        return RealtimeTick(
            code=code,
            price=float(tick.get("lastPrice", 0.0) or 0.0),
            open=float(tick.get("open", 0.0) or 0.0),
            high=float(tick.get("high", 0.0) or 0.0),
            low=float(tick.get("low", 0.0) or 0.0),
            volume=float(tick.get("volume", 0.0) or 0.0),
            amount=float(tick.get("amount", 0.0) or 0.0),
            time=str(tick.get("time", "") or ""),
        )
