#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Data Fetcher - 通过 miniQMT/xtquant 获取行情数据（历史K线 + 实时Tick）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import pandas as pd

from ..core.instrument_names import update_instrument_name
from .xtquant_env import import_xtdata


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
        self._xtdata = import_xtdata()
        if quiet:
            try:
                self._xtdata.enable_hello = False
            except Exception:
                pass

    def connect(self) -> None:
        # xtquant 新版本用 reconnect 替代 connect；行情服务刚启动时可能短暂不可用，这里做轻量重试。
        last_exc: Optional[BaseException] = None
        for _ in range(3):
            try:
                if hasattr(self._xtdata, "reconnect"):
                    self._xtdata.reconnect()
                elif hasattr(self._xtdata, "connect"):
                    self._xtdata.connect()
                return
            except BaseException as exc:  # noqa: BLE001 - 连接异常类型不稳定
                last_exc = exc
                time.sleep(2.0)
        if last_exc is not None:
            raise last_exc

    def download_history(self, code: str, period: str = "1d", start_time: str = "") -> None:
        self.connect()
        self._xtdata.download_history_data(code, period, start_time=start_time)
        # 自动更新名称缓存
        self._update_name_cache(code)

    def get_kline_data(self, code: str, period: str = "1d", count: int = 300) -> pd.DataFrame:
        self.connect()
        data = self._xtdata.get_market_data(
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
        data = self._xtdata.get_full_tick([code])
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

    def get_instrument_name(self, code: str) -> Optional[str]:
        """获取合约名称（股票/ETF名称）"""
        self.connect()
        try:
            detail = self._xtdata.get_instrument_detail(code)
            if detail:
                return str(detail.get("InstrumentName", "") or "")
        except Exception:
            pass
        return None

    def _update_name_cache(self, code: str) -> None:
        """更新合约名称到缓存"""
        try:
            name = self.get_instrument_name(code)
            if name:
                update_instrument_name(code, name)
        except Exception:
            pass
