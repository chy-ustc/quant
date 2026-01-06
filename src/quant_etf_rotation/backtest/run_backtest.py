#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 轮动策略回测（Backtrader）

目标：
- 输出 JoinQuant 风格的关键指标
- 生成权益/回撤对比图（策略 vs 基准）
- 默认使用 xtquant 数据源（miniQMT）
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Optional

import backtrader as bt

from .etf_rotation_strategy import ETFRotationStrategy
from .reporting import BacktestReporter, ReportConfig

# Load `.env` (mainly for `XTQUANT_PATH`) so backtest can run directly.
try:
    from dotenv import load_dotenv

    _env_file = Path(__file__).resolve().parents[3] / ".env"
    if _env_file.exists():
        load_dotenv(_env_file, override=False)
except ImportError:
    pass


def _stdout_utf8() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # py3.7+
    except Exception:
        pass


def _parse_date_ymd(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d")


@dataclass(frozen=True)
class BacktestConfig:
    start: datetime
    end: datetime
    cash: float
    etf_pool: tuple[str, ...]
    benchmark: str
    period: str
    trade_time: str
    warmup_days: int
    no_rebuy_after_stop: bool

    commission_rate: float
    min_commission: float


class JQMinCommission(bt.CommInfoBase):
    params = (
        ("commission", 0.0002),
        ("min_commission", 5.0),
        ("commtype", bt.CommInfoBase.COMM_PERC),
        ("stocklike", True),
    )

    def _getcommission(self, size, price, pseudoexec):  # noqa: D401
        value = abs(size) * price
        comm = value * float(self.p.commission)
        return max(float(self.p.min_commission), float(comm))


def _add_data_feeds(cerebro: bt.Cerebro, cfg: BacktestConfig) -> None:
    from .xtquant_data_feed import XtQuantDataFeed

    is_intraday = cfg.period.endswith("m") or cfg.period.endswith("h") or cfg.period == "tick"
    warmup_from = cfg.start - timedelta(days=max(0, int(cfg.warmup_days)))

    # Backtrader 以第一个 data 作为“时钟”，若第一个标的历史较短会导致策略实际回测区间被截断。
    # 这里优先把 benchmark 放到第一个，以保证尽可能覆盖完整的 start~end 区间。
    codes = list(cfg.etf_pool)
    if cfg.benchmark in codes:
        codes = [cfg.benchmark] + [c for c in codes if c != cfg.benchmark]

    for code in codes:
        cerebro.adddata(
            XtQuantDataFeed(
                dataname=code,
                fromdate=cfg.start if is_intraday else warmup_from,
                todate=cfg.end,
                period=cfg.period,
            ),
            name=code,
        )
        if is_intraday:
            cerebro.adddata(
                XtQuantDataFeed(
                    dataname=code,
                    fromdate=warmup_from,
                    todate=cfg.end,
                    period="1d",
                ),
                name=f"{code}__D",
            )


def _is_intraday(period: str) -> bool:
    p = str(period).lower().strip()
    return p.endswith("m") or p.endswith("h") or p == "tick"


def _preflight_intraday_range(cfg: BacktestConfig) -> None:
    """
    分钟级别：提前探测可用数据范围，仅作为警告提示（不阻断执行）。
    """
    from .xtquant_data_feed import probe_available_range

    req_start = cfg.start.strftime("%Y%m%d")
    req_end = cfg.end.strftime("%Y%m%d")

    ranges = {}
    for code in cfg.etf_pool:
        try:
            r = probe_available_range(code, cfg.period)
        except Exception as exc:
            r = None
            print(f"[警告] 探测 {code} {cfg.period} 缓存区间失败：{exc}")
        ranges[code] = r

    starts = []
    ends = []
    for r in ranges.values():
        if not r:
            continue
        starts.append(r[0])
        ends.append(r[1])

    if not starts or not ends:
        print(f"[警告] 未探测到 {cfg.period} 缓存数据，将尝试下载...")
        return

    # 字符串可能含 hhmmss，这里只比较日期部分
    def day8(x: str) -> str:
        return "".join([c for c in x if c.isdigit()])[:8]

    avail_start_day = day8(min(starts))
    avail_end_day = day8(max(ends))

    if req_start < avail_start_day or req_end > avail_end_day:
        detail = "\n".join([f"- {k}: {v[0]} ~ {v[1]}" for k, v in ranges.items() if v])
        print(
            f"[警告] {cfg.period} 缓存区间可能不足，将尝试下载补充...\n"
            f"请求区间: {req_start}~{req_end}\n"
            f"当前缓存区间: {avail_start_day}~{avail_end_day}\n"
            f"{detail}"
        )


def run_backtest(cfg: BacktestConfig, report_dir: Path) -> int:
    cerebro = bt.Cerebro(cheat_on_open=_is_intraday(cfg.period))

    if _is_intraday(cfg.period):
        _preflight_intraday_range(cfg)
        # 分钟回测：在 next_open 中按 14:20 开盘下单，尽量对齐 JoinQuant 的“盘中下单”口径
        try:
            cerebro.broker.set_coo(True)
        except Exception:
            pass
    else:
        # 日线回测默认用“当日收盘价成交”（避免 Backtrader 默认的“次日开盘成交”，与 JoinQuant 14:20 调仓口径差异过大）
        try:
            cerebro.broker.set_coc(True)
        except Exception:
            pass

    _add_data_feeds(cerebro, cfg)

    cerebro.broker.setcash(cfg.cash)
    cerebro.broker.addcommissioninfo(JQMinCommission(commission=cfg.commission_rate, min_commission=cfg.min_commission))
    # JoinQuant: mmf（如 511880）默认手续费为 0
    for mmf_code in ("511880.XSHG", "511010.XSHG"):
        cerebro.broker.addcommissioninfo(JQMinCommission(commission=0.0, min_commission=0.0), name=mmf_code)
    # 设置滑点：0.01% 固定滑点
    cerebro.broker.set_slippage_perc(0.0001)

    # 策略：参数默认尽量对齐 JoinQuant 版（仅启用默认开关）
    cerebro.addstrategy(
        ETFRotationStrategy,
        benchmark=cfg.benchmark,
        min_trade_value=5000.0,
        trade_time=cfg.trade_time,
        cash_buffer=0.0,
        trade_start_date=cfg.start.date().isoformat(),
        defensive_etf="511880.XSHG",  # 银华日利作为防御ETF
        no_rebuy_after_stop=bool(cfg.no_rebuy_after_stop),
    )

    # analyzers
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TimeReturn, _name="timereturn", timeframe=bt.TimeFrame.Days)

    print(f"初始资金: {cfg.cash:,.2f}")
    results = cerebro.run()
    strat = results[0]

    reporter = BacktestReporter(
        strat=strat,
        report_cfg=ReportConfig(
            title="ETF 轮动策略回测",
            start=cfg.start.date().isoformat(),
            end=cfg.end.date().isoformat(),
            benchmark=cfg.benchmark,
            etf_pool=list(cfg.etf_pool),
        ),
    )
    try:
        reporter.write_all(report_dir)
    except Exception as exc:
        import traceback

        print(f"报告生成失败: {exc}")
        traceback.print_exc()
        return 2

    final_value = strat.broker.getvalue()
    print(f"结束资金: {final_value:,.2f}")
    print(f"累计收益: {(final_value / cfg.cash - 1) * 100:.2f}%")
    print(f"报告输出: {report_dir}")
    return 0


def main(argv: Optional[Iterable[str]] = None) -> int:
    _stdout_utf8()

    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2024-01-01", type=_parse_date_ymd)
    parser.add_argument("--end", default="2024-12-31", type=_parse_date_ymd)
    parser.add_argument("--cash", default=100000.0, type=float)
    parser.add_argument("--benchmark", default="513100.XSHG")
    parser.add_argument("--period", default="1d", help="xtquant 周期，例如 1d/1m/5m/15m/60m")
    parser.add_argument("--trade-time", default="14:20", help="分钟级别回测的调仓时间（HH:MM）")
    parser.add_argument("--warmup-days", default=90, type=int, help="分钟级别：为日线信号额外加载的预热天数")
    parser.add_argument("--no-rebuy-after-stop", action="store_true", help="止损卖出后，当天禁止再次买入")
    parser.add_argument("--commission-rate", default=0.0002, type=float, help="佣金费率（万二=0.0002）")
    parser.add_argument("--min-commission", default=5.0, type=float, help="最低佣金（JoinQuant 默认 5 元）")
    parser.add_argument("--report-dir", type=Path, default=Path("../../docs/output"))
    args = parser.parse_args(list(argv) if argv is not None else None)

    etf_pool = (
        "159915.XSHE",  # 创业板ETF
        "518880.XSHG",  # 黄金ETF
        "513100.XSHG",  # 纳指ETF
        "511220.XSHG",  # 城投债ETF
        "511880.XSHG",  # 银华日利（防御ETF）
    )

    cfg = BacktestConfig(
        start=args.start,
        end=args.end,
        cash=args.cash,
        etf_pool=etf_pool,
        benchmark=args.benchmark,
        period=args.period,
        trade_time=args.trade_time,
        warmup_days=args.warmup_days,
        no_rebuy_after_stop=bool(args.no_rebuy_after_stop),
        commission_rate=args.commission_rate,
        min_commission=args.min_commission,
    )

    report_dir = args.report_dir
    report_dir.mkdir(parents=True, exist_ok=True)
    return run_backtest(cfg, report_dir=report_dir)


if __name__ == "__main__":
    raise SystemExit(main())
