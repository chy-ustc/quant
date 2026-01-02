#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 轮动策略 - Backtrader 版本

尽量对齐 JoinQuant 原始策略（src/joinquant/etf.py）的“默认启用逻辑”：
- 动量得分 = 年化收益率 * R²（对 log(price) 做加权线性回归，权重 1..2）
- 近 3 日单日跌幅过滤（g.loss，默认 0.97）
- 短期动量过滤（默认启用）
- 固定百分比止损 + ATR 止损（默认启用）

说明：
- JoinQuant 版的“交易时间点/分钟价防未来函数”在本地用日线回测时无法完全复刻；
  Backtrader 默认在下一根 bar 执行订单，因此不会在同一根 bar 上使用收盘价成交。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import time
from typing import Optional

import backtrader as bt
import numpy as np


@dataclass(frozen=True)
class MomentumMetrics:
    annualized_returns: float
    r_squared: float
    score: float
    short_return: float
    short_momentum_pass: bool
    loss_filter_pass: bool


class ETFRotationStrategy(bt.Strategy):
    params = (
        ("lookback_days", 25),
        ("holdings_num", 1),
        ("min_score_threshold", 0.0),
        ("max_score_threshold", 6.0),
        ("loss", 0.97),  # 近 3 日单日跌幅过滤：min(ratio) < loss 则排除
        ("use_short_momentum", True),
        ("short_lookback_days", 12),
        ("short_momentum_threshold", 0.0),
        ("stop_loss", 0.95),
        ("use_atr_stop", True),
        ("atr_period", 14),
        ("atr_multiplier", 2.0),
        ("atr_exclude_defensive", True),
        ("benchmark", "513100.XSHG"),
        ("defensive_etf", None),  # 例如 "511880.XSHG"，需要同时在数据源中存在
        ("min_trade_value", 0.0),  # JoinQuant: g.min_money = 5000
        ("lot_size", 100),  # A 股 ETF 通常按 100 份一手
        ("cash_buffer", 0.02),  # 预留现金防止手续费/隔夜跳空导致的 Margin/Rejected
        ("trade_time", "14:20"),  # 分钟级别回测：每天首次 >= trade_time 时调仓（用日线信号）
        ("printlog", True),
    )

    def __init__(self):
        self.minute_data = {}
        self.daily_data = {}
        for d in self.datas:
            name = d._name
            if name.endswith("__D"):
                self.daily_data[name[: -len("__D")]] = d
            else:
                self.minute_data[name] = d

        # 分钟级别：用 resample 得到的日线做信号（对齐 JoinQuant attribute_history('1d')）
        self.use_intraday = bool(self.daily_data) and bool(self.minute_data)
        self.trade_data = self.minute_data

        self.current_holding: Optional[str] = None
        self.entry_price: float = 0.0
        self.pending_buy: Optional[str] = None
        self.open_orders = set()
        self.last_rebalance_date = None

        if self.use_intraday:
            self.atrs = {code: bt.indicators.ATR(d, period=self.p.atr_period) for code, d in self.daily_data.items()}
        else:
            self.atrs = {code: bt.indicators.ATR(d, period=self.p.atr_period) for code, d in self.minute_data.items()}

        self.exec_records: list[dict] = []
        self.total_commission: float = 0.0

    def log(self, txt: str, dt=None) -> None:
        if not self.p.printlog:
            return
        dt = dt or self.datas[0].datetime.date(0)
        print(f"{dt.isoformat()} {txt}")

    def _calculate_metrics(self, data: bt.LineSeries, end_shift: int = 0) -> Optional[MomentumMetrics]:
        """
        end_shift:
        - 0  : 用当前 bar 作为“最新值”（日线回测）
        - -1 : 用上一根完整 bar 作为“最新值”（分钟回测，用昨日收盘避免未来函数）
        """
        # === 短期动量 ===
        short_return = 0.0
        short_pass = True
        effective_len = len(data) + end_shift if end_shift < 0 else len(data)
        if self.p.use_short_momentum and effective_len >= self.p.short_lookback_days + 1:
            short_return = float(
                data.close[end_shift] / data.close[end_shift - self.p.short_lookback_days] - 1.0
            )
            short_pass = short_return >= self.p.short_momentum_threshold

        # === 长期动量得分 ===
        recent_days = min(self.p.lookback_days, effective_len - 1)
        if recent_days < 10:
            return None

        prices = np.array(
            [float(data.close[end_shift - i]) for i in range(recent_days, -1, -1)],
            dtype=float,
        )
        y = np.log(prices)
        x = np.arange(len(y), dtype=float)
        weights = np.linspace(1.0, 2.0, len(y), dtype=float)

        slope, intercept = np.polyfit(x, y, 1, w=weights)
        annualized = float(math.exp(slope * 250.0) - 1.0)

        ss_res = float(np.sum(weights * (y - (slope * x + intercept)) ** 2))
        ss_tot = float(np.sum(weights * (y - float(np.mean(y))) ** 2))
        r2 = float(1.0 - ss_res / ss_tot) if ss_tot else 0.0

        score = float(annualized * r2)

        # === 近 3 日单日跌幅过滤（JoinQuant: g.loss） ===
        loss_pass = True
        if effective_len >= 4:
            day1 = float(data.close[end_shift] / data.close[end_shift - 1])
            day2 = float(data.close[end_shift - 1] / data.close[end_shift - 2])
            day3 = float(data.close[end_shift - 2] / data.close[end_shift - 3])
            if min(day1, day2, day3) < self.p.loss:
                score = 0.0
                loss_pass = False

        return MomentumMetrics(
            annualized_returns=annualized,
            r_squared=r2,
            score=score,
            short_return=short_return,
            short_momentum_pass=short_pass,
            loss_filter_pass=loss_pass,
        )

    def _is_defensive_available(self) -> bool:
        code = self.p.defensive_etf
        if not code:
            return False
        return code in self.minute_data

    def next(self):
        # 有未完成订单时，不做新决策，避免重复下单/资金占用导致的 Margin
        if self.open_orders:
            return

        # 先检查止损
        if self.current_holding:
            self._check_stop_loss()

        # 有挂单（通常是卖出等待成交后再买入），不再做新决策
        if self.pending_buy:
            return

        now = self.datas[0].datetime.datetime(0)
        today = now.date()

        # 分钟级别：每天首次 >= trade_time 时调仓一次（信号用昨日收盘的日线序列）
        if self.use_intraday:
            hh, mm = (int(x) for x in str(self.p.trade_time).split(":"))
            trade_t = time(hour=hh, minute=mm)
            if now.time() < trade_t:
                return
            if self.last_rebalance_date == today:
                return

        scored: dict[str, MomentumMetrics] = {}
        signal_data = self.daily_data if self.use_intraday else self.minute_data
        end_shift = -1 if self.use_intraday else 0
        for name, data in signal_data.items():
            m = self._calculate_metrics(data, end_shift=end_shift)
            if m is None:
                continue
            if not m.short_momentum_pass:
                continue
            if not (self.p.min_score_threshold <= m.score <= self.p.max_score_threshold):
                continue
            if m.score <= 0:
                continue
            scored[name] = m

        target = None
        if scored:
            target = max(scored, key=lambda k: scored[k].score)
        else:
            if self._is_defensive_available():
                target = str(self.p.defensive_etf)

        if target is None:
            self._close_all()
            return

        self._rebalance_to(target)
        self.last_rebalance_date = today

    def _check_stop_loss(self):
        if not self.current_holding:
            return

        data = self.trade_data[self.current_holding]
        price = float(data.close[0])

        # 固定止损
        if self.entry_price > 0 and price <= self.entry_price * float(self.p.stop_loss):
            self.log(f"固定止损触发：{self.current_holding} price={price:.3f} entry={self.entry_price:.3f}")
            self._close_position(self.current_holding)
            return

        # ATR 止损
        if self.p.use_atr_stop:
            if self.p.atr_exclude_defensive and self.current_holding == self.p.defensive_etf:
                return
            atr_shift = -1 if self.use_intraday else 0
            atr = float(self.atrs[self.current_holding][atr_shift])
            stop_price = float(self.entry_price - float(self.p.atr_multiplier) * atr)
            if self.entry_price > 0 and price <= stop_price:
                self.log(f"ATR止损触发：{self.current_holding} price={price:.3f} stop={stop_price:.3f}")
                self._close_position(self.current_holding)

    def _rebalance_to(self, target: str):
        if self.current_holding == target:
            return

        if self.current_holding:
            self.pending_buy = target
            self._close_position(self.current_holding)
        else:
            self._buy_target(target)

    def _close_position(self, code: str):
        data = self.trade_data[code]
        o = self.close(data=data)
        if o is not None:
            self.open_orders.add(o.ref)
        self.log(f"卖出下单：{code} close={float(data.close[0]):.3f}")

    def _buy_target(self, code: str):
        data = self.trade_data[code]
        cash = float(self.broker.getcash())
        if cash < self.p.min_trade_value:
            self.log(f"跳过买入：{code} cash={cash:.2f} < min_trade_value={self.p.min_trade_value:.2f}")
            return

        price = float(data.close[0])
        if price <= 0:
            return

        usable_cash = cash * (1.0 - float(self.p.cash_buffer))
        lot = int(self.p.lot_size) if int(self.p.lot_size) > 0 else 1
        size = int(usable_cash / price)
        size = (size // lot) * lot
        if size <= 0:
            self.log(f"跳过买入：{code} cash={cash:.2f} price={price:.3f} lot={lot}")
            return

        comminfo = self.broker.getcommissioninfo(data)
        # 缩小 size 直到包含手续费后可买入
        while size > 0:
            comm = float(comminfo.getcommission(size, price))
            total = size * price + comm
            if total <= cash:
                break
            size = ((size - lot) // lot) * lot

        if size <= 0:
            self.log(f"跳过买入：{code} cash={cash:.2f} price={price:.3f}（手续费导致资金不足）")
            return

        o = self.buy(data=data, size=size)
        if o is not None:
            self.open_orders.add(o.ref)
        self.log(f"买入下单：{code} size={size} price={price:.3f} cash={cash:.2f}")

    def _close_all(self):
        if self.current_holding:
            self._close_position(self.current_holding)

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return

        # 订单终态：移除 open_orders
        try:
            self.open_orders.discard(order.ref)
        except Exception:
            pass

        if order.status == order.Completed:
            dt = self.datas[0].datetime.date(0).isoformat()
            side = "BUY" if order.isbuy() else "SELL"
            rec = {
                "date": dt,
                "side": side,
                "code": order.data._name,
                "price": float(order.executed.price),
                "size": float(order.executed.size),
                "value": float(order.executed.value),
                "comm": float(order.executed.comm),
            }
            self.exec_records.append(rec)
            self.total_commission += float(order.executed.comm)

            if order.isbuy():
                self.current_holding = order.data._name
                self.entry_price = float(order.executed.price)
                self.log(f"买入成交：{order.data._name} price={order.executed.price:.3f} size={order.executed.size}")
            else:
                self.log(f"卖出成交：{order.data._name} price={order.executed.price:.3f} size={order.executed.size}")
                self.current_holding = None
                self.entry_price = 0.0
                if self.pending_buy:
                    to_buy = self.pending_buy
                    self.pending_buy = None
                    self._buy_target(to_buy)
            return

        if order.status in (order.Canceled, order.Margin, order.Rejected):
            self.log(f"订单失败：{order.data._name} status={order.status}")
            if self.pending_buy:
                # 卖出失败时，放弃后续买入，避免状态机卡死
                self.pending_buy = None
