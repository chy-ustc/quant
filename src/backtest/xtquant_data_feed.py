#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtrader 数据源适配：xtquant / miniQMT
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from typing import Optional

import backtrader as bt
import pandas as pd
import re
from datetime import date, timedelta

# 加入 miniqmt 目录到路径（允许直接运行 src/backtest 下脚本）
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "miniqmt"))

from xtquant_env import ensure_xtquant  # noqa: E402

ensure_xtquant()
from xtquant import xtdata  # noqa: E402

_XT_CONNECTED = False
_DOWNLOAD_ONCE = set()


def _ensure_connected() -> None:
    global _XT_CONNECTED
    if _XT_CONNECTED:
        return
    xtdata.enable_hello = False
    xtdata.connect()
    _XT_CONNECTED = True


def convert_jq_to_xt(code: str) -> str:
    """
    JoinQuant: 513100.XSHG -> xtquant: 513100.SH
    JoinQuant: 159915.XSHE -> xtquant: 159915.SZ
    """
    if code.endswith(".XSHG"):
        return code.replace(".XSHG", ".SH")
    if code.endswith(".XSHE"):
        return code.replace(".XSHE", ".SZ")
    return code


def _is_intraday_period(period: str) -> bool:
    p = str(period).lower().strip()
    return p.endswith("m") or p.endswith("h") or p == "tick"

_DIGITS_RE = re.compile(r"^\d+$")


def _as_day_str(x) -> Optional[str]:
    if x is None:
        return None
    s = str(x).strip()
    if not s:
        return None
    # pandas/xtquant 可能是 int 或 numpy 标量
    s = re.sub(r"\D", "", s)
    if len(s) < 8:
        return None
    return s[:8]


def _coverage_ok(series: pd.Series, start_time: str, end_time: str, period: str) -> bool:
    if series is None or series.empty:
        return False

    try:
        first_key = series.index[0]
        last_key = series.index[-1]
    except Exception:
        return False

    start_day = _as_day_str(start_time) if start_time else None
    end_day = _as_day_str(end_time) if end_time else None
    first_day = _as_day_str(first_key)
    last_day = _as_day_str(last_key)
    if first_day is None or last_day is None:
        return False

    # 对日线/分钟线统一按“日期覆盖”判断，避免 intraday end_time=235959 导致误判
    if start_day and first_day > start_day:
        return False
    if end_day and last_day < end_day:
        return False
    return True


def _chunk_date_ranges(start_yyyymmdd: str, end_yyyymmdd: str, chunk_days: int) -> list[tuple[str, str]]:
    if not start_yyyymmdd or not end_yyyymmdd:
        return []
    start_d = datetime.strptime(start_yyyymmdd, "%Y%m%d").date()
    end_d = datetime.strptime(end_yyyymmdd, "%Y%m%d").date()
    if end_d < start_d:
        return []
    if chunk_days <= 0:
        return [(start_yyyymmdd, end_yyyymmdd)]

    out: list[tuple[str, str]] = []
    cur = start_d
    while cur <= end_d:
        ce = min(end_d, cur + timedelta(days=chunk_days - 1))
        out.append((cur.strftime("%Y%m%d"), ce.strftime("%Y%m%d")))
        cur = ce + timedelta(days=1)
    return out


def probe_available_range(code: str, period: str) -> Optional[tuple[str, str]]:
    """
    探测当前 xtquant 环境下，该标的/周期“可读”的数据范围（不保证能扩展到更早历史，通常受权限/客户端限制）。
    返回 (first_col, last_col) 的字符串形式（可能是 YYYYMMDD 或 YYYYMMDDhhmmss）。
    """
    _ensure_connected()
    c = convert_jq_to_xt(code)
    try:
        data = xtdata.get_market_data(stock_list=[c], period=period, count=-1, field_list=["close"])
    except Exception:
        return None
    if (not data) or ("close" not in data) or (c not in data["close"].index):
        return None
    df = data["close"]
    cols = list(df.columns)
    if not cols:
        return None
    return str(cols[0]), str(cols[-1])


class XtQuantDataFeed(bt.DataBase):
    params = (
        ("period", "1d"),
        ("fromdate", None),
        ("todate", None),
        ("force_download", False),  # 强制触发 download_history_data
        ("intraday_chunk_days", 30),  # 分钟级别：分段下载，避免一次请求过大导致数据不全
    )

    def __init__(self):
        super().__init__()
        self.data_df: Optional[pd.DataFrame] = None
        self._idx = 0
        self.xt_code: Optional[str] = None

    def start(self):
        super().start()

        self.xt_code = convert_jq_to_xt(self._dataname)
        _ensure_connected()

        start_date = self.p.fromdate.strftime("%Y%m%d") if self.p.fromdate else ""
        end_date = self.p.todate.strftime("%Y%m%d") if self.p.todate else ""
        if _is_intraday_period(self.p.period):
            # xtquant 的分钟/逐笔接口通常要求 YYYYMMDDhhmmss
            start_time = f"{start_date}093000" if start_date else ""
            end_time = f"{end_date}235959" if end_date else ""
        else:
            start_time = start_date
            end_time = end_date

        def fetch():
            return xtdata.get_market_data(
                stock_list=[self.xt_code],
                period=self.p.period,
                start_time=start_time,
                end_time=end_time,
                count=-1,
                field_list=["open", "high", "low", "close", "volume"],
            )

        print(f"加载数据: {self.xt_code}, 周期: {self.p.period}, 时间: {start_time} - {end_time}")
        key = (self.xt_code, self.p.period, start_time, end_time)
        data = fetch()

        def has_data(d) -> bool:
            if not d or "close" not in d:
                return False
            try:
                if self.xt_code not in d["close"].index:
                    return False
                closes = d["close"].loc[self.xt_code]
                if closes is None or len(closes) <= 0:
                    return False
                # 关键：缓存可能有“部分区间”，必须校验覆盖 requested start/end
                return _coverage_ok(closes, start_time=start_time, end_time=end_time, period=str(self.p.period))
            except Exception:
                return False

        if self.p.force_download or not has_data(data):
            if key not in _DOWNLOAD_ONCE:
                # 分钟级别大区间下载经常会被服务端/客户端截断，分段下载更稳
                if _is_intraday_period(self.p.period) and start_date and end_date:
                    chunks = _chunk_date_ranges(start_date, end_date, int(self.p.intraday_chunk_days))
                    print(
                        f"缓存缺失/刷新下载: {self.xt_code} {self.p.period} {start_time}-{end_time} (chunks={len(chunks)})"
                    )
                    for cs, ce in chunks:
                        cst = f"{cs}093000"
                        cet = f"{ce}235959"
                        ck = (self.xt_code, self.p.period, cst, cet)
                        if ck in _DOWNLOAD_ONCE:
                            continue
                        xtdata.download_history_data(self.xt_code, self.p.period, start_time=cst, end_time=cet)
                        _DOWNLOAD_ONCE.add(ck)
                else:
                    print(f"缓存缺失/刷新下载: {self.xt_code} {self.p.period} {start_time}-{end_time}")
                    xtdata.download_history_data(self.xt_code, self.p.period, start_time=start_time, end_time=end_time)
                _DOWNLOAD_ONCE.add(key)
            data = fetch()

        self.data_df = self._convert_to_dataframe(data)
        if self.data_df.empty:
            raise RuntimeError(f"{self.xt_code} {self.p.period} 无数据：{start_time}-{end_time}")

        # 分钟级别回测：强约束覆盖范围，否则回测会“看起来无效”
        if _is_intraday_period(self.p.period) and start_date and end_date:
            df_min_day = self.data_df.index.min().strftime("%Y%m%d")
            df_max_day = self.data_df.index.max().strftime("%Y%m%d")
            if df_min_day > start_date or df_max_day < end_date:
                raise RuntimeError(
                    f"{self.xt_code} {self.p.period} 数据区间不足：需要 {start_date}~{end_date}，实际 {df_min_day}~{df_max_day}"
                )

            # 额外检查：覆盖范围可能“首尾对得上，但中间缺大量日期”（一次大请求被截断的常见症状）
            span_days = (datetime.strptime(end_date, "%Y%m%d").date() - datetime.strptime(start_date, "%Y%m%d").date()).days + 1
            if span_days >= 60:
                uniq_days = int(self.data_df.index.normalize().nunique())
                est_trading_days = int(span_days * 0.7)
                if uniq_days < max(5, int(est_trading_days * 0.5)):
                    raise RuntimeError(
                        f"{self.xt_code} {self.p.period} 数据疑似不完整：请求跨度{span_days}天，实际只有{uniq_days}个交易日数据；"
                        f"建议缩短区间或改用 5m/15m，或先分段下载缓存。"
                    )
        self._idx = 0

    def _convert_to_dataframe(self, data) -> pd.DataFrame:
        if not data or "close" not in data:
            print(f"警告: {self.xt_code} 无数据")
            return pd.DataFrame()

        df_dict = {}
        for field in ["open", "high", "low", "close", "volume"]:
            if field in data and self.xt_code in data[field].index:
                df_dict[field] = data[field].loc[self.xt_code]

        if not df_dict:
            print(f"警告: {self.xt_code} 数据为空")
            return pd.DataFrame()

        df = pd.DataFrame(df_dict)
        df.index = pd.to_datetime(df.index.astype(str))
        df = df.sort_index()
        print(f"数据加载完成: {self.xt_code} {len(df)} 条记录")
        return df

    def _load(self):
        if self.data_df is None or self.data_df.empty:
            return False
        if self._idx >= len(self.data_df):
            return False

        row = self.data_df.iloc[self._idx]
        dt = self.data_df.index[self._idx].to_pydatetime()

        self.lines.datetime[0] = bt.date2num(dt)
        self.lines.open[0] = float(row["open"])
        self.lines.high[0] = float(row["high"])
        self.lines.low[0] = float(row["low"])
        self.lines.close[0] = float(row["close"])
        self.lines.volume[0] = float(row["volume"])
        self.lines.openinterest[0] = 0.0

        self._idx += 1
        return True
