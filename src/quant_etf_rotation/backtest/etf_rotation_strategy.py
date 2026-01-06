#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 轮动策略 - Backtrader 版本

尽量对齐 JoinQuant 原始策略（research/joinquant/etf.py）的“默认启用逻辑”：
- 动量得分 = 年化收益率 * R2（对 log(price) 做加权线性回归，权重 1..2）
- 近 3 日单日跌幅过滤（g.loss，默认 0.97）
- 短期动量过滤（默认启用）
- 固定百分比止损 + ATR 止损（默认启用）

说明：
- 日线回测无法完全复刻 JoinQuant 的“14:20 盘中价格”口径；
  分钟/逐笔回测会更接近 JoinQuant 的实现。
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Optional

import backtrader as bt

from .etf_rotation_engine import MomentumMetrics, compute_momentum_metrics_from_closes

# ETF 代码到名称的映射
ETF_NAMES = {
    "159915.XSHE": "创业板ETF",
    "518880.XSHG": "黄金ETF",
    "513100.XSHG": "纳指ETF",
    "511220.XSHG": "城投债ETF",
    "511880.XSHG": "银华日利",
    "510300.XSHG": "沪深300ETF",
    "510500.XSHG": "中证500ETF",
}


def _get_etf_name(code: str) -> str:
    """获取 ETF 名称"""
    return ETF_NAMES.get(code, code.split(".")[0])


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
        ("no_rebuy_after_stop", False),  # 止损卖出后，当天不再买回（用于对齐/增强风控）
        ("benchmark", "513100.XSHG"),
        ("defensive_etf", None),  # 例如 "511880.XSHG"，需要同时在数据源中存在
        ("min_trade_value", 0.0),  # JoinQuant: g.min_money = 5000
        ("lot_size", 100),  # A 股 ETF 通常按 100 份一手
        ("cash_buffer", 0.02),  # 预留现金防止手续费/隔夜跳空导致的 Margin/Rejected
        ("trade_time", "14:20"),  # 分钟级别回测：每天首次 >= trade_time 时调仓
        ("trade_start_date", None),  # "YYYY-MM-DD"，用于 warmup 但不提前交易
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

        self.use_intraday = bool(self.daily_data) and bool(self.minute_data)
        self.trade_data = self.minute_data

        self.current_holding: Optional[str] = None
        self.entry_price: float = 0.0
        self.pending_buy: Optional[str] = None
        self.open_orders = set()
        self.last_rebalance_date = None
        self.last_atr_check_date = None
        self.last_fixed_stop_check_date = None

        self._trade_start_date = None
        if self.p.trade_start_date:
            try:
                self._trade_start_date = datetime.strptime(str(self.p.trade_start_date), "%Y-%m-%d").date()
            except Exception:
                self._trade_start_date = None

        if self.use_intraday:
            self.atrs = {code: bt.indicators.ATR(d, period=self.p.atr_period) for code, d in self.daily_data.items()}
        else:
            self.atrs = {code: bt.indicators.ATR(d, period=self.p.atr_period) for code, d in self.minute_data.items()}

        self.exec_records: list[dict] = []
        self.total_commission: float = 0.0
        self.stopout_date = None

    def log(self, txt: str, dt=None) -> None:
        if not self.p.printlog:
            return
        dt = dt or self.datas[0].datetime.date(0)
        print(f"{dt.isoformat()} {txt}")

    def _previous_bar_close(self, data: bt.LineSeries) -> float:
        try:
            if len(data) >= 2:
                return float(data.close[-1])
            return float(data.close[0])
        except Exception:
            return 0.0

    def _mark_stopout_today(self, reason: str) -> None:
        if not bool(self.p.no_rebuy_after_stop):
            return
        try:
            today = self.datas[0].datetime.datetime(0).date()
        except Exception:
            today = None
        self.stopout_date = today
        if self.pending_buy:
            self.log(f"止损触发({reason})，取消当日买入计划：{self.pending_buy}")
            self.pending_buy = None

    def _daily_end_shift(self, daily: bt.LineSeries, today) -> int:
        """
        intraday 模式下：对齐 JoinQuant 的 attribute_history('1d')（只拿到已完成日线，通常到昨日）。
        若 daily feed 当前已推进到“今天”的日K，则用 -1 跳过今天，避免使用未完成日K。
        """
        try:
            d = daily.datetime.date(0)
        except Exception:
            return -1
        return -1 if d >= today else 0

    def _calculate_metrics_intraday(self, code: str, today) -> Optional[MomentumMetrics]:
        """
        对齐 JoinQuant：
        - 日线序列（到昨日）
        - 盘中“前一根 bar 收盘价”作为今天 close
        """
        daily = self.daily_data.get(code)
        trade = self.trade_data.get(code)
        if daily is None or trade is None:
            return None

        end_shift = self._daily_end_shift(daily, today=today)
        effective_len = len(daily) + end_shift if end_shift < 0 else len(daily)
        if effective_len <= 0:
            return None

        need_daily = int(self.p.lookback_days)
        if self.p.use_short_momentum:
            need_daily = max(need_daily, int(self.p.short_lookback_days))
        need_daily = max(need_daily, 3)
        if effective_len < need_daily:
            return None

        daily_closes = [float(daily.close[end_shift - i]) for i in range(need_daily - 1, -1, -1)]
        current_price = self._previous_bar_close(trade)
        if current_price <= 0:
            current_price = float(daily_closes[-1]) if daily_closes else 0.0
        if current_price <= 0:
            return None

        closes = list(daily_closes) + [float(current_price)]
        return compute_momentum_metrics_from_closes(
            closes,
            lookback_days=int(self.p.lookback_days),
            loss=float(self.p.loss),
            use_short_momentum=bool(self.p.use_short_momentum),
            short_lookback_days=int(self.p.short_lookback_days),
            short_momentum_threshold=float(self.p.short_momentum_threshold),
            end_offset=0,
        )

    def _calculate_metrics(self, data: bt.LineSeries, end_shift: int = 0) -> Optional[MomentumMetrics]:
        """
        end_shift:
        - 0  : 用当前 bar 作为“最新值”（日线回测）
        - -1 : 用上一根完整 bar 作为“最新值”（分钟回测，用昨日收盘避免未来函数）
        """
        effective_len = len(data) + end_shift if end_shift < 0 else len(data)
        if effective_len <= 0:
            return None

        recent_days = min(int(self.p.lookback_days), int(effective_len) - 1)
        if recent_days < 10:
            return None

        need = max(int(recent_days) + 1, 4)
        if self.p.use_short_momentum:
            need = max(need, int(self.p.short_lookback_days) + 1)
        need = min(need, int(effective_len))

        closes = [float(data.close[end_shift - i]) for i in range(need - 1, -1, -1)]
        return compute_momentum_metrics_from_closes(
            closes,
            lookback_days=int(self.p.lookback_days),
            loss=float(self.p.loss),
            use_short_momentum=bool(self.p.use_short_momentum),
            short_lookback_days=int(self.p.short_lookback_days),
            short_momentum_threshold=float(self.p.short_momentum_threshold),
            end_offset=0,
        )

    def _is_defensive_available(self) -> bool:
        code = self.p.defensive_etf
        if not code:
            return False
        if self.use_intraday:
            return code in self.trade_data and code in self.daily_data
        return code in self.trade_data

    def next(self):
        if self.use_intraday:
            return
        if self.open_orders:
            return

        now = self.datas[0].datetime.datetime(0)
        today = now.date()
        if self._trade_start_date and today < self._trade_start_date:
            return

        if self.current_holding:
            data = self.trade_data[self.current_holding]
            px = float(data.close[0])
            self._check_fixed_stop_loss(price=px)
            if self.open_orders:
                return
            self._check_atr_stop_loss(price=px)
            if self.open_orders:
                return

        if self.pending_buy:
            return

        scored: dict[str, MomentumMetrics] = {}
        for name, data in self.minute_data.items():
            m = self._calculate_metrics(data, end_shift=0)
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

    def next_open(self):
        if not self.use_intraday:
            return
        if self.open_orders:
            return

        now = self.datas[0].datetime.datetime(0)
        today = now.date()
        if self._trade_start_date and today < self._trade_start_date:
            return

        # JoinQuant: 09:30 仅做 ATR 止损检查（使用前一分钟价格）
        if self.current_holding and now.time() >= time(hour=9, minute=30):
            if self.last_atr_check_date != today:
                self._check_atr_stop_loss(price=self._previous_bar_close(self.trade_data[self.current_holding]))
                self.last_atr_check_date = today
                if self.open_orders:
                    return

        # 14:20 调仓（在 next_open 下单，配合 cheat-on-open 以当前分钟开盘价成交）
        hh, mm = (int(x) for x in str(self.p.trade_time).split(":"))
        trade_t = time(hour=hh, minute=mm)
        if now.time() < trade_t:
            return

        # JoinQuant: 14:20 主逻辑（选基/固定止损/调仓）每天只跑一次
        if self.last_rebalance_date == today:
            return

        # 标记已执行当天的 14:20 逻辑：即便后续触发止损并提前 return，也不应在同一天重复执行。
        self.last_rebalance_date = today

        if self.pending_buy:
            return

        # 止损卖出后，当天不再买回（避免 09:30 止损 -> 14:20 又买入）
        if bool(self.p.no_rebuy_after_stop) and self.stopout_date == today:
            return

        # 1) 先计算目标（对齐 JoinQuant：用日线到昨日 + 盘中前1分钟价作为“今天 close”）
        scored: dict[str, MomentumMetrics] = {}
        for code in self.trade_data.keys():
            m = self._calculate_metrics_intraday(code, today=today)
            if m is None:
                continue
            if not m.short_momentum_pass:
                continue
            if not (self.p.min_score_threshold <= m.score <= self.p.max_score_threshold):
                continue
            if m.score <= 0:
                continue
            scored[code] = m

        target = None
        if scored:
            target = max(scored, key=lambda k: scored[k].score)
        else:
            if self._is_defensive_available():
                target = str(self.p.defensive_etf)

        # 2) 固定止损（JoinQuant 在 etf_trade 内执行）
        if self.current_holding and self.last_fixed_stop_check_date != today:
            self.last_fixed_stop_check_date = today
            self._check_fixed_stop_loss(price=self._previous_bar_close(self.trade_data[self.current_holding]))
            if self.open_orders:
                # 原 JoinQuant 可能会在止损卖出成交后继续按目标买入；
                # 这里允许通过参数控制（no_rebuy_after_stop=True 时不再设置 pending_buy）。
                if target and not (bool(self.p.no_rebuy_after_stop) and self.stopout_date == today):
                    self.pending_buy = str(target)
                return

        # 3) 调仓/清仓
        if target is None:
            self._close_all()
            return

        self._rebalance_to(target)

    def _check_fixed_stop_loss(self, *, price: float) -> None:
        if not self.current_holding:
            return
        if self.entry_price > 0 and price <= self.entry_price * float(self.p.stop_loss):
            self.log(f"固定止损触发：{self.current_holding} price={price:.3f} entry={self.entry_price:.3f}")
            self._mark_stopout_today("fixed")
            self._close_position(self.current_holding)

    def _check_atr_stop_loss(self, *, price: float) -> None:
        if not self.current_holding:
            return
        if not self.p.use_atr_stop:
            return
        if self.p.atr_exclude_defensive and self.current_holding == self.p.defensive_etf:
            return

        # 检查 ATR 是否存在
        if self.current_holding not in self.atrs:
            return

        atr_shift = -1 if self.use_intraday else 0
        try:
            atr = float(self.atrs[self.current_holding][atr_shift])
        except (IndexError, KeyError):
            return

        # ATR 必须为正数才有效
        if atr <= 0:
            return

        stop_price = float(self.entry_price - float(self.p.atr_multiplier) * atr)
        if self.entry_price > 0 and price <= stop_price:
            self.log(f"ATR止损触发：{self.current_holding} price={price:.3f} stop={stop_price:.3f}")
            self._mark_stopout_today("atr")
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
        if code not in self.trade_data:
            self.log(f"警告：{code} 不在交易数据中，跳过卖出")
            return
        data = self.trade_data[code]
        o = self.close(data=data)
        if o is not None:
            self.open_orders.add(o.ref)
        px = self._previous_bar_close(data) if self.use_intraday else float(data.close[0])
        self.log(f"卖出下单：{code} {_get_etf_name(code)} px={px:.3f}")

    def _buy_target(self, code: str):
        if code not in self.trade_data:
            self.log(f"警告：{code} 不在交易数据中，跳过买入")
            return

        if bool(self.p.no_rebuy_after_stop):
            try:
                today = self.datas[0].datetime.datetime(0).date()
            except Exception:
                today = None
            if self.stopout_date == today:
                self.log(f"止损后当日禁买：{code} {_get_etf_name(code)}")
                return

        data = self.trade_data[code]
        cash = float(self.broker.getcash())
        if cash < self.p.min_trade_value:
            self.log(f"跳过买入：{code} cash={cash:.2f} < min_trade_value={self.p.min_trade_value:.2f}")
            return

        # JoinQuant 在 14:20 调仓时使用“前一分钟价格”（避免未来函数），这里 intraday 模式保持一致口径。
        price = self._previous_bar_close(data) if self.use_intraday else float(data.close[0])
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
        while size > 0:
            comm = float(comminfo.getcommission(size, price))
            total = size * price + comm
            if total <= cash:
                break
            # 使用 max(0, ...) 防止 size 变成负数导致无限循环
            size = max(0, ((size - lot) // lot) * lot)

        if size <= 0:
            self.log(f"跳过买入：{code} cash={cash:.2f} price={price:.3f}（手续费导致资金不足）")
            return

        o = self.buy(data=data, size=size)
        if o is not None:
            self.open_orders.add(o.ref)
        self.log(f"买入下单：{code} {_get_etf_name(code)} size={size} price={price:.3f} cash={cash:.2f}")

    def _close_all(self):
        if self.current_holding:
            self._close_position(self.current_holding)

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return

        try:
            self.open_orders.discard(order.ref)
        except Exception:
            pass

        if order.status == order.Completed:
            # 以实际成交时间为准（Backtrader 可能在下一根 bar 才回调 notify，但 executed.dt 是真实成交bar）
            try:
                dt = bt.num2date(order.executed.dt).date().isoformat()
            except Exception:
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
                self.log(f"买入成交：{order.data._name} {_get_etf_name(order.data._name)} price={order.executed.price:.3f} size={order.executed.size}")
            else:
                self.log(f"卖出成交：{order.data._name} {_get_etf_name(order.data._name)} price={order.executed.price:.3f} size={order.executed.size}")
                self.current_holding = None
                self.entry_price = 0.0
                if self.pending_buy:
                    to_buy = self.pending_buy
                    self.pending_buy = None
                    self._buy_target(to_buy)
            return

        if order.status in (order.Canceled, order.Margin, order.Rejected):
            self.log(f"订单失败：{order.data._name} status={order.status}")
            if order.isbuy():
                # 买入失败，清空 pending_buy
                if self.pending_buy:
                    self.pending_buy = None
            else:
                # 卖出失败，保持 current_holding 状态，清空 pending_buy
                # 因为卖出失败意味着仍然持有原标的
                if self.pending_buy:
                    self.log(f"卖出失败，取消买入计划：{self.pending_buy}")
                    self.pending_buy = None
