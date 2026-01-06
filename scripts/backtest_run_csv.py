#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
用本地 CSV 跑回测（不依赖 xtquant 连接）

依赖：
- 先用 scripts/backtest_download_data.py 生成 data/*.csv
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import backtrader as bt

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from quant_etf_rotation.backtest.etf_rotation_strategy import ETFRotationStrategy  # noqa: E402
from quant_etf_rotation.backtest.reporting import BacktestReporter, ReportConfig  # noqa: E402


def _parse_date_ymd(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d")


class CSVDataFeed(bt.feeds.GenericCSVData):
    params = (
        ("dtformat", "%Y%m%d"),
        ("datetime", 0),
        ("open", 1),
        ("high", 2),
        ("low", 3),
        ("close", 4),
        ("volume", 5),
        ("openinterest", -1),
    )


class JQMinCommission(bt.CommInfoBase):
    params = (
        ("commission", 0.0002),
        ("min_commission", 5.0),
        ("commtype", bt.CommInfoBase.COMM_PERC),
        ("stocklike", True),
    )

    def _getcommission(self, size, price, pseudoexec):
        value = abs(size) * price
        comm = value * float(self.p.commission)
        return max(float(self.p.min_commission), float(comm))


@dataclass(frozen=True)
class Cfg:
    start: datetime
    end: datetime
    cash: float
    etf_pool: tuple[str, ...]
    benchmark: str
    csv_dir: Path
    report_dir: Path


def main() -> int:
    start = _parse_date_ymd("2024-01-01")
    end = _parse_date_ymd("2024-12-31")

    cfg = Cfg(
        start=start,
        end=end,
        cash=100000.0,
        etf_pool=("159915.XSHE", "518880.XSHG", "513100.XSHG", "511220.XSHG"),
        benchmark="513100.XSHG",
        csv_dir=REPO_ROOT / "data",
        report_dir=REPO_ROOT / "docs" / "output",
    )

    cerebro = bt.Cerebro()
    cerebro.broker.setcash(cfg.cash)
    cerebro.broker.addcommissioninfo(JQMinCommission(commission=0.0002, min_commission=5.0))

    start_ymd = cfg.start.strftime("%Y%m%d")
    end_ymd = cfg.end.strftime("%Y%m%d")
    for code in cfg.etf_pool:
        path = cfg.csv_dir / f"{code.replace('.', '_')}_1d_{start_ymd}_{end_ymd}.csv"
        if not path.exists():
            raise FileNotFoundError(f"缺少 CSV：{path}，请先运行 scripts/backtest_download_data.py")
        cerebro.adddata(CSVDataFeed(dataname=str(path)), name=code)

    cerebro.addstrategy(ETFRotationStrategy, benchmark=cfg.benchmark, min_trade_value=5000.0)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TimeReturn, _name="timereturn", timeframe=bt.TimeFrame.Days)

    cfg.report_dir.mkdir(parents=True, exist_ok=True)
    results = cerebro.run()
    strat = results[0]

    BacktestReporter(
        strat=strat,
        report_cfg=ReportConfig(
            title="ETF 轮动策略回测（CSV）",
            start=cfg.start.date().isoformat(),
            end=cfg.end.date().isoformat(),
            benchmark=cfg.benchmark,
            etf_pool=list(cfg.etf_pool),
        ),
    ).write_all(cfg.report_dir)

    print(f"报告输出: {cfg.report_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
