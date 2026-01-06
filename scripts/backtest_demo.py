#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
不依赖 xtquant 的“效果演示”回测：生成合成 OHLC 数据，跑通报告/图表输出。
"""

from __future__ import annotations

import sys
from pathlib import Path

import backtrader as bt
import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from quant_etf_rotation.backtest.etf_rotation_strategy import ETFRotationStrategy  # noqa: E402
from quant_etf_rotation.backtest.reporting import BacktestReporter, ReportConfig  # noqa: E402


def _make_ohlc(seed: int, start: str, end: str) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start=start, end=end)
    n = len(idx)
    # 随机游走 + 少量趋势差异
    drift = rng.normal(0.0002, 0.0001)
    rets = rng.normal(drift, 0.012, size=n)
    close = 100.0 * np.cumprod(1.0 + rets)
    open_ = close * (1.0 + rng.normal(0.0, 0.002, size=n))
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0, 0.01, size=n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0, 0.01, size=n))
    vol = rng.integers(1_000_000, 5_000_000, size=n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": vol}, index=idx)


def main() -> int:
    start = "2024-01-01"
    end = "2024-12-31"
    etf_pool = ("159915.XSHE", "518880.XSHG", "513100.XSHG", "511220.XSHG")
    benchmark = "513100.XSHG"

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(100000.0)
    cerebro.broker.setcommission(commission=0.0002)

    for i, code in enumerate(etf_pool):
        df = _make_ohlc(20240101 + i, start, end)
        data = bt.feeds.PandasData(dataname=df)
        cerebro.adddata(data, name=code)

    cerebro.addstrategy(ETFRotationStrategy, benchmark=benchmark, min_trade_value=5000.0, printlog=False)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TimeReturn, _name="timereturn", timeframe=bt.TimeFrame.Days)

    out = REPO_ROOT / "docs" / "output_demo"
    out.mkdir(parents=True, exist_ok=True)

    results = cerebro.run()
    strat = results[0]

    BacktestReporter(
        strat=strat,
        report_cfg=ReportConfig(
            title="ETF 轮动策略回测（DEMO 合成数据）",
            start=start,
            end=end,
            benchmark=benchmark,
            etf_pool=list(etf_pool),
        ),
    ).write_all(out)

    print(f"DEMO 报告输出: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
