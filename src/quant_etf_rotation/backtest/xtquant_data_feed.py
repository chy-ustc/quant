#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Backtrader 数据源适配：xtquant / miniQMT
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional

import backtrader as bt
import pandas as pd

from ..miniqmt.xtquant_env import import_xtdata

_XT_CONNECTED = False
_DOWNLOAD_ONCE = set()
_XTDATA = None


def _xt():
    global _XTDATA
    if _XTDATA is None:
        _XTDATA = import_xtdata()
    return _XTDATA


def _ensure_connected() -> None:
    global _XT_CONNECTED
    if _XT_CONNECTED:
        return
    api = _xt()
    api.enable_hello = False
    # xtquant 新版本使用 reconnect，旧版本为 connect
    if hasattr(api, "reconnect"):
        api.reconnect()
    else:
        api.connect()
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

    # 对日线/分钟线统一按“日期覆盖”判断，但需容忍节假日/周末导致的自然空档。
    # 例如：请求 start=20240101（元旦休市），首条数据为 20240102 仍应视为覆盖成功。
    max_gap_days = 10
    if start_day:
        try:
            sd = datetime.strptime(start_day, "%Y%m%d").date()
            fd = datetime.strptime(first_day, "%Y%m%d").date()
            if (fd - sd).days > max_gap_days:
                return False
        except Exception:
            pass
    if end_day:
        try:
            ed = datetime.strptime(end_day, "%Y%m%d").date()
            ld = datetime.strptime(last_day, "%Y%m%d").date()
            if (ed - ld).days > max_gap_days:
                return False
        except Exception:
            pass
    return True


def _unique_days_from_series_index(series: pd.Series) -> set[str]:
    out: set[str] = set()
    try:
        for k in series.index:
            d = _as_day_str(k)
            if d:
                out.add(d)
    except Exception:
        return set()
    return out


def _completeness_ok(series: pd.Series, start_time: str, end_time: str, period: str) -> bool:
    """
    xtquant 可能返回“首尾覆盖但中间缺大量日期”的缓存数据；仅用首尾日期判断会误判为完整。
    这里按交易日数量做一个轻量完整性校验，避免用部分数据回测。
    """
    start_day = _as_day_str(start_time) if start_time else None
    end_day = _as_day_str(end_time) if end_time else None
    if not start_day or not end_day:
        return True
    try:
        span_days = (
            datetime.strptime(end_day, "%Y%m%d").date() - datetime.strptime(start_day, "%Y%m%d").date()
        ).days + 1
    except Exception:
        return True
    if span_days < 20:
        return True

    uniq_days = len(_unique_days_from_series_index(series))
    if uniq_days <= 0:
        return False

    est_trading_days = int(span_days * 0.7)

    # JoinQuant 复刻优先：宁可失败也不要用缺失过多的数据跑回测
    min_ok = int(est_trading_days * 0.85)
    min_ok = max(5, min_ok)
    return uniq_days >= min_ok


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
        data = _xt().get_market_data(stock_list=[c], period=period, count=-1, field_list=["close"])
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
        ("dividend_type", "front"),  # JoinQuant fq='pre' 对应前复权
        ("fill_data", False),  # 避免用前值填充缺失bar导致“看起来完整但实际缺数据”
        ("force_download", False),  # 强制触发 download_history_data
        ("intraday_chunk_days", 30),  # 分钟级别：分段下载，避免一次请求过大导致数据不全
        ("download_chunk_days", 180),  # 日线/长区间：分段下载，避免一次请求过大导致数据不全
        ("fill_missing_with_daily", False),  # JoinQuant 复刻：默认不做“日线补分钟”，避免引入失真
        ("fill_time", "14:20"),  # 补齐时使用的时间点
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
            return _xt().get_market_data(
                stock_list=[self.xt_code],
                period=self.p.period,
                start_time=start_time,
                end_time=end_time,
                count=-1,
                field_list=["open", "high", "low", "close", "volume"],
                dividend_type=str(self.p.dividend_type),
                fill_data=bool(self.p.fill_data),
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
                if not _coverage_ok(closes, start_time=start_time, end_time=end_time, period=str(self.p.period)):
                    return False
                return _completeness_ok(closes, start_time=start_time, end_time=end_time, period=str(self.p.period))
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
                        _xt().download_history_data(self.xt_code, self.p.period, start_time=cst, end_time=cet)
                        _DOWNLOAD_ONCE.add(ck)
                elif start_date and end_date:
                    chunks = _chunk_date_ranges(start_date, end_date, int(self.p.download_chunk_days))
                    if len(chunks) <= 1:
                        print(f"缓存缺失/刷新下载: {self.xt_code} {self.p.period} {start_time}-{end_time}")
                        _xt().download_history_data(
                            self.xt_code, self.p.period, start_time=start_time, end_time=end_time
                        )
                    else:
                        print(
                            f"缓存缺失/刷新下载: {self.xt_code} {self.p.period} {start_time}-{end_time} (chunks={len(chunks)})"
                        )
                        for cs, ce in chunks:
                            ck = (self.xt_code, self.p.period, cs, ce)
                            if ck in _DOWNLOAD_ONCE:
                                continue
                            _xt().download_history_data(self.xt_code, self.p.period, start_time=cs, end_time=ce)
                            _DOWNLOAD_ONCE.add(ck)
                else:
                    print(f"缓存缺失/刷新下载: {self.xt_code} {self.p.period} {start_time}-{end_time}")
                    _xt().download_history_data(self.xt_code, self.p.period, start_time=start_time, end_time=end_time)
                _DOWNLOAD_ONCE.add(key)
            data = fetch()
            if not has_data(data):
                raise RuntimeError(f"{self.xt_code} {self.p.period} 数据不完整：{start_time}-{end_time}")

        self.data_df = self._convert_to_dataframe(data)
        if self.data_df.empty:
            raise RuntimeError(f"{self.xt_code} {self.p.period} 无数据：{start_time}-{end_time}")

        # 分钟级别：用日线数据补齐缺失的交易日
        if _is_intraday_period(self.p.period) and self.p.fill_missing_with_daily and start_date and end_date:
            self.data_df = self._fill_missing_with_daily(self.data_df, start_date, end_date)

        # 分钟级别回测：检查覆盖范围（仅警告，不阻断）
        if _is_intraday_period(self.p.period) and start_date and end_date:
            df_min_day = self.data_df.index.min().strftime("%Y%m%d")
            df_max_day = self.data_df.index.max().strftime("%Y%m%d")
            if df_min_day > start_date or df_max_day < end_date:
                print(
                    f"[警告] {self.xt_code} {self.p.period} 数据区间：请求 {start_date}~{end_date}，"
                    f"实际 {df_min_day}~{df_max_day}（可能因周末/节假日/数据延迟导致差异）"
                )

            # 额外检查：覆盖范围可能"首尾对得上，但中间缺大量日期"
            span_days = (datetime.strptime(end_date, "%Y%m%d").date() - datetime.strptime(start_date, "%Y%m%d").date()).days + 1
            if span_days >= 60:
                uniq_days = int(self.data_df.index.normalize().nunique())
                est_trading_days = int(span_days * 0.7)
                if uniq_days < max(5, int(est_trading_days * 0.5)):
                    print(
                        f"[警告] {self.xt_code} {self.p.period} 数据可能不完整：请求跨度{span_days}天，"
                        f"实际只有{uniq_days}个交易日数据"
                    )
        self._idx = 0

    def _fill_missing_with_daily(self, minute_df: pd.DataFrame, start_date: str, end_date: str) -> pd.DataFrame:
        """用日线数据补齐缺失的分钟数据，确保数据完整性"""

        # 获取日线数据（作为基准）
        daily_data = _xt().get_market_data(
            stock_list=[self.xt_code],
            period="1d",
            start_time=start_date,
            end_time=end_date,
            count=-1,
            field_list=["open", "high", "low", "close", "volume"],
            dividend_type=str(self.p.dividend_type),
            fill_data=bool(self.p.fill_data),
        )

        if not daily_data or "close" not in daily_data or self.xt_code not in daily_data["close"].index:
            print(f"[错误] {self.xt_code} 无法获取日线数据，无法补齐")
            return minute_df

        # 构建日线 DataFrame
        daily_dict = {}
        for field in ["open", "high", "low", "close", "volume"]:
            if field in daily_data and self.xt_code in daily_data[field].index:
                daily_dict[field] = daily_data[field].loc[self.xt_code]

        if not daily_dict:
            print(f"[错误] {self.xt_code} 日线数据为空")
            return minute_df

        daily_df = pd.DataFrame(daily_dict)
        daily_df.index = pd.to_datetime(daily_df.index.astype(str))
        daily_df = daily_df.sort_index()

        # 日线数据的交易日集合（作为完整基准）
        daily_days = set(daily_df.index.normalize().unique())

        # 分钟数据的交易日集合
        if minute_df.empty:
            minute_days = set()
        else:
            minute_days = set(minute_df.index.normalize().unique())

        # 找出缺失的交易日（日线有但分钟没有的）
        missing_days = daily_days - minute_days

        # 解析补齐时间
        hh, mm = (int(x) for x in str(self.p.fill_time).split(":"))

        # 用日线数据补齐所有缺失的交易日
        fill_rows = []
        for day in sorted(missing_days):
            if day in daily_df.index:
                row = daily_df.loc[day].copy()
                fill_time = day.replace(hour=hh, minute=mm)
                fill_rows.append((fill_time, row))

        if fill_rows:
            fill_df = pd.DataFrame([r[1] for r in fill_rows], index=[r[0] for r in fill_rows])
            if minute_df.empty:
                minute_df = fill_df
            else:
                minute_df = pd.concat([minute_df, fill_df]).sort_index()

        # 打印详细的数据来源信息
        filled_dates = sorted([r[0].strftime("%Y-%m-%d") for r in fill_rows])
        minute_dates_list = sorted([d.strftime("%Y-%m-%d") for d in minute_days]) if minute_days else []

        print(f"[数据] {self.xt_code} 数据来源说明：")
        print(f"  - 日线基准:   {len(daily_days)}个交易日")
        if minute_dates_list:
            print(f"  - 1分钟数据: {len(minute_days)}天 ({minute_dates_list[0]} ~ {minute_dates_list[-1]})")
        else:
            print("  - 1分钟数据: 0天 (全部用日线补齐)")

        if fill_rows:
            print(f"  - 日线补齐:  {len(fill_rows)}天 (用{self.p.fill_time}收盘价)")
            if len(filled_dates) <= 5:
                print(f"  - 补齐日期:  {', '.join(filled_dates)}")
            else:
                print(f"  - 补齐日期:  {filled_dates[0]} ~ {filled_dates[-1]}")
        else:
            print("  - 日线补齐:  0天 (分钟数据完整)")

        return minute_df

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
