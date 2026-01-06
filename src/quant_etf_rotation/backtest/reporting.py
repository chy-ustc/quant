#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
回测报告生成模块（quant_etf_rotation.backtest）

功能：
- 计算回测指标（收益、回撤、夏普等）
- 生成 Markdown 报告
- 输出 CSV 数据文件
- 绘制权益曲线图
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Optional

import backtrader as bt

# ETF 代码到名称的映射
ETF_NAMES = {
    "159915.XSHE": "创业板ETF",
    "518880.XSHG": "黄金ETF",
    "513100.XSHG": "纳指ETF",
    "511220.XSHG": "城投债ETF",
    "511880.XSHG": "银华日利",
    "510300.XSHG": "沪深300ETF",
    "510500.XSHG": "中证500ETF",
    "510050.XSHG": "上证50ETF",
    "513500.XSHG": "标普500ETF",
    "159920.XSHE": "恒生ETF",
    "588000.XSHG": "科创50ETF",
}


def get_etf_name(code: str) -> str:
    """获取 ETF 名称，未知代码返回代码本身"""
    return ETF_NAMES.get(code, code)


@dataclass(frozen=True)
class ReportConfig:
    title: str
    start: str
    end: str
    benchmark: str
    etf_pool: list[str]


def _nested_get(d: Any, path: str, default: Any = None) -> Any:
    cur = d
    for part in path.split("."):
        if cur is None:
            return default
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            cur = getattr(cur, part, None)
    return default if cur is None else cur


def _to_date_key(k: Any) -> Optional[date]:
    if isinstance(k, date):
        return k
    if hasattr(k, "date"):
        try:
            return k.date()
        except Exception:
            return None
    return None


def _try_import_matplotlib():
    try:
        import matplotlib.pyplot as plt  # type: ignore

        return plt
    except Exception:
        return None


class BacktestReporter:
    def __init__(self, strat: bt.Strategy, report_cfg: ReportConfig):
        self.strat = strat
        self.cfg = report_cfg

    def _get_timereturn_series(self):
        import pandas as pd  # local import to keep optional

        returns_dict = self.strat.analyzers.timereturn.get_analysis()
        pairs: list[tuple[pd.Timestamp, float]] = []
        for k, v in returns_dict.items():
            try:
                ts = pd.to_datetime(k)
            except Exception:
                dk = _to_date_key(k)
                if dk is None:
                    continue
                ts = pd.to_datetime(dk)
            try:
                pairs.append((ts, float(v)))
            except Exception:
                continue
        pairs.sort(key=lambda x: x[0])
        if not pairs:
            s = pd.Series(dtype="float64", name="strategy_ret")
            return s

        s = pd.Series([v for _, v in pairs], index=pd.DatetimeIndex([t for t, _ in pairs]))
        # 统一汇总为“日度收益”：同一天出现多个时间点时，做复利合成
        s.index = s.index.normalize()
        s = s.groupby(s.index).apply(lambda x: (1.0 + x).prod() - 1.0)
        s.name = "strategy_ret"
        return s

    def _get_benchmark_close(self):
        import pandas as pd  # local import to keep optional

        # 分钟回测会额外挂一个日线数据：{code}__D
        try:
            data = self.strat.getdatabyname(f"{self.cfg.benchmark}__D")
        except KeyError:
            data = None
        if data is None:
            try:
                data = self.strat.getdatabyname(self.cfg.benchmark)
            except KeyError:
                data = None
        if data is None:
            return None

        n = len(data)
        if n <= 0:
            return None

        # 从最早到最晚
        dt_nums = list(data.datetime.get(size=n))
        closes = list(data.close.get(size=n))
        dts = [bt.num2date(x) for x in dt_nums]
        s = pd.Series(closes, index=pd.to_datetime(dts)).sort_index()
        # 日线/分钟线统一到日度索引
        s.index = s.index.normalize()
        s = s[~s.index.duplicated(keep="last")]
        s.name = "bench_close"
        return s

    def _build_dataframe(self):
        import numpy as np
        import pandas as pd

        r = self._get_timereturn_series()
        equity0 = float(getattr(self.strat.broker, "startingcash", 0.0) or 0.0)
        if equity0 <= 0:
            equity0 = float(self.strat.broker.getvalue())

        df = pd.DataFrame(index=r.index)
        df["strategy_ret"] = r
        df["strategy_curve"] = (1.0 + df["strategy_ret"]).cumprod()
        df["strategy_equity"] = df["strategy_curve"] * equity0

        bench_close = self._get_benchmark_close()
        if bench_close is not None:
            bench_close = bench_close.reindex(df.index).ffill()
            df["bench_close"] = bench_close
            df["bench_ret"] = df["bench_close"].pct_change().fillna(0.0)
            df["bench_curve"] = df["bench_close"] / float(df["bench_close"].iloc[0])
        else:
            df["bench_ret"] = np.nan
            df["bench_curve"] = np.nan

        peak = df["strategy_curve"].cummax()
        df["drawdown"] = df["strategy_curve"] / peak - 1.0

        # warmup/额外历史可能被加载进回测引擎，这里只统计配置区间内的数据
        try:
            start = pd.to_datetime(self.cfg.start)
            end = pd.to_datetime(self.cfg.end)
            df = df[(df.index >= start) & (df.index <= end)]
        except Exception:
            pass
        return df

    def _calc_metrics(self, df):
        import numpy as np

        if df is None or df.empty:
            return {
                "total_return": 0.0,
                "annual_return": 0.0,
                "annual_vol": 0.0,
                "sharpe": 0.0,
                "max_drawdown": 0.0,
                "bench_total_return": None,
                "bench_annual_return": None,
                "bench_annual_vol": None,
                "bench_sharpe": None,
                "alpha": None,
                "beta": None,
                "info_ratio": None,
            }

        ret = float(df["strategy_curve"].iloc[-1] - 1.0)
        n = int(df.shape[0])
        ann = float((1.0 + ret) ** (252.0 / max(n, 1)) - 1.0)
        vol = float(df["strategy_ret"].std(ddof=0) * (252.0**0.5))
        sharpe = float(df["strategy_ret"].mean() / df["strategy_ret"].std(ddof=0) * (252.0**0.5)) if vol > 0 else 0.0
        max_dd = float(df["drawdown"].min())

        bench_total = bench_ann = bench_vol = bench_sharpe = None
        if df["bench_curve"].notna().any():
            bench_total = float(df["bench_curve"].iloc[-1] - 1.0)
            bench_ann = float((1.0 + bench_total) ** (252.0 / max(n, 1)) - 1.0)
            bvol = float(df["bench_ret"].std(ddof=0) * (252.0**0.5))
            bench_vol = bvol
            bench_sharpe = float(df["bench_ret"].mean() / df["bench_ret"].std(ddof=0) * (252.0**0.5)) if bvol > 0 else 0.0

        beta = alpha = info = None
        if df["bench_ret"].notna().all():
            x = df["bench_ret"].to_numpy()
            y = df["strategy_ret"].to_numpy()
            vx = float(np.var(x))
            if vx > 0:
                beta = float(np.cov(x, y, ddof=0)[0, 1] / vx)
                alpha = float((np.mean(y) - beta * np.mean(x)) * 252.0)
            diff = (df["strategy_ret"] - df["bench_ret"]).to_numpy()
            vdiff = float(np.std(diff, ddof=0))
            info = float(np.mean(diff) / vdiff * (252.0**0.5)) if vdiff > 0 else 0.0

        return {
            "total_return": ret,
            "annual_return": ann,
            "annual_vol": vol,
            "sharpe": sharpe,
            "max_drawdown": max_dd,
            "bench_total_return": bench_total,
            "bench_annual_return": bench_ann,
            "bench_annual_vol": bench_vol,
            "bench_sharpe": bench_sharpe,
            "alpha": alpha,
            "beta": beta,
            "info_ratio": info,
        }

    def _trade_metrics(self):
        trades = self.strat.analyzers.trades.get_analysis()
        total_closed = int(_nested_get(trades, "total.closed", 0) or 0)
        won = int(_nested_get(trades, "won.total", 0) or 0)
        lost = int(_nested_get(trades, "lost.total", 0) or 0)
        win_rate = float(won / total_closed) if total_closed > 0 else 0.0
        pnl_net = float(_nested_get(trades, "pnl.net.total", 0.0) or 0.0)
        pnl_avg = float(_nested_get(trades, "pnl.net.average", 0.0) or 0.0)
        return {
            "trades_closed": total_closed,
            "trades_won": won,
            "trades_lost": lost,
            "win_rate": win_rate,
            "pnl_net": pnl_net,
            "pnl_avg": pnl_avg,
        }

    def _etf_stats(self) -> list[dict]:
        """计算每个 ETF 的交易统计"""
        exec_records = getattr(self.strat, "exec_records", [])
        if not exec_records:
            return []

        # 按 ETF 分组计算
        from collections import defaultdict
        etf_data = defaultdict(lambda: {
            "buy_count": 0, "sell_count": 0,
            "total_buy_value": 0.0, "total_sell_value": 0.0,
            "total_pnl": 0.0, "holding_days": 0,
            "trades": []
        })

        # 配对买卖计算盈亏
        holdings = {}  # code -> (buy_date, buy_price, size)

        for rec in exec_records:
            code = rec["code"]
            if rec["side"] == "BUY":
                etf_data[code]["buy_count"] += 1
                etf_data[code]["total_buy_value"] += abs(rec["value"])
                holdings[code] = (rec["date"], rec["price"], rec["size"])
            else:  # SELL
                etf_data[code]["sell_count"] += 1
                etf_data[code]["total_sell_value"] += abs(rec["value"])
                if code in holdings:
                    buy_date, buy_price, buy_size = holdings[code]
                    pnl = (rec["price"] - buy_price) * abs(rec["size"])
                    etf_data[code]["total_pnl"] += pnl
                    etf_data[code]["trades"].append({
                        "buy_date": buy_date, "sell_date": rec["date"],
                        "buy_price": buy_price, "sell_price": rec["price"],
                        "pnl": pnl
                    })
                    del holdings[code]

        # 汇总结果
        results = []
        total_pnl = sum(d["total_pnl"] for d in etf_data.values())

        for code in sorted(etf_data.keys()):
            d = etf_data[code]
            trade_count = min(d["buy_count"], d["sell_count"])
            win_count = sum(1 for t in d["trades"] if t["pnl"] > 0)
            win_rate = win_count / trade_count if trade_count > 0 else 0
            pnl_pct = d["total_pnl"] / total_pnl * 100 if total_pnl != 0 else 0

            results.append({
                "code": code,
                "name": get_etf_name(code),
                "trade_count": trade_count,
                "win_count": win_count,
                "win_rate": win_rate,
                "total_pnl": d["total_pnl"],
                "pnl_contribution": pnl_pct,
            })

        return sorted(results, key=lambda x: x["total_pnl"], reverse=True)

    def print_console_summary(self) -> None:
        df = self._build_dataframe()
        m = self._calc_metrics(df)
        tm = self._trade_metrics()

        initial_cash = float(getattr(self.strat.broker, "startingcash", 0.0) or 0.0)
        final_value = float(self.strat.broker.getvalue())
        total_commission = float(getattr(self.strat, "total_commission", 0.0) or 0.0)

        print()
        print("=" * 72)
        print(self.cfg.title)
        print("-" * 72)
        print(f"回测区间: {self.cfg.start} ~ {self.cfg.end}  (交易日: {df.shape[0]})")
        print(f"基准: {self.cfg.benchmark}")
        print(f"初始资金: {initial_cash:,.2f}")
        print(f"结束资金: {final_value:,.2f}")
        if df.empty:
            print("提示: 无日度收益序列（可能区间过短/无有效bar/分钟级别缺少足够历史用于选股）")
            print("=" * 72)
            print()
            return
        print(f"累计收益: {m['total_return'] * 100:.2f}%")
        print(f"年化收益: {m['annual_return'] * 100:.2f}%")
        print(f"年化波动: {m['annual_vol'] * 100:.2f}%")
        print(f"夏普比率: {m['sharpe']:.3f}")
        print(f"最大回撤: {m['max_drawdown'] * 100:.2f}%")
        if m["bench_total_return"] is not None:
            print(f"基准累计收益: {m['bench_total_return'] * 100:.2f}%")
            print(f"超额收益: {(m['total_return'] - m['bench_total_return']) * 100:.2f}%")
        print(f"交易次数: {tm['trades_closed']}")
        print(f"胜率: {tm['win_rate'] * 100:.2f}%")
        print(f"累计手续费: {total_commission:,.2f}")
        if m["alpha"] is not None and m["beta"] is not None:
            print(f"Alpha(年化): {m['alpha'] * 100:.2f}%")
            print(f"Beta: {m['beta']:.3f}")
        if m["info_ratio"] is not None:
            print(f"信息比率(IR): {m['info_ratio']:.3f}")
        print("=" * 72)
        print()

    def write_all(self, out_dir: Path) -> None:
        import pandas as pd

        out_dir.mkdir(parents=True, exist_ok=True)

        df = self._build_dataframe()
        m = self._calc_metrics(df)
        tm = self._trade_metrics()
        etf_stats = self._etf_stats()

        self.print_console_summary()

        plot_path = out_dir / "equity_drawdown.png"
        md_path = out_dir / "backtest_report.md"
        csv_path = out_dir / "daily_timeseries.csv"
        etf_csv_path = out_dir / "etf_stats.csv"

        if df.empty:
            self._write_markdown(md_path, plot_path.name, m, tm, df, etf_stats)
            df.to_csv(csv_path, index_label="date")
            return

        self._plot_equity_drawdown(df, plot_path)
        self._write_markdown(md_path, plot_path.name, m, tm, df, etf_stats)
        df.to_csv(csv_path, index_label="date")

        # 保存 ETF 统计
        if etf_stats:
            etf_df = pd.DataFrame(etf_stats)
            etf_df.to_csv(etf_csv_path, index=False)

    def _plot_equity_drawdown(self, df, path: Path) -> None:
        plt = _try_import_matplotlib()
        if plt is None:
            print("提示：未安装 matplotlib，跳过图表输出（equity_drawdown.png）")
            return

        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7), sharex=True, gridspec_kw={"height_ratios": [3, 1]})

        ax1.plot(df.index, df["strategy_curve"], label="strategy", linewidth=1.6)
        if df["bench_curve"].notna().any():
            ax1.plot(df.index, df["bench_curve"], label=f"benchmark ({self.cfg.benchmark})", linewidth=1.2, alpha=0.85)
        ax1.set_title("Equity Curve (Normalized)")
        ax1.grid(True, alpha=0.3)
        ax1.legend()

        ax2.fill_between(df.index, df["drawdown"], 0.0, color="tab:red", alpha=0.25)
        ax2.plot(df.index, df["drawdown"], color="tab:red", linewidth=1.0)
        ax2.set_title("Drawdown")
        ax2.grid(True, alpha=0.3)

        fig.tight_layout()
        fig.savefig(path, dpi=160)
        plt.close(fig)

    def _write_markdown(self, path: Path, plot_filename: str, m, tm, df, etf_stats=None) -> None:
        initial_cash = float(getattr(self.strat.broker, "startingcash", 0.0) or 0.0)
        final_value = float(self.strat.broker.getvalue())
        total_commission = float(getattr(self.strat, "total_commission", 0.0) or 0.0)

        lines: list[str] = []
        lines.append(f"# {self.cfg.title}")
        lines.append("")
        lines.append("## 基本信息")
        lines.append("")
        lines.append(f"- 回测区间：{self.cfg.start} ~ {self.cfg.end}（交易日：{df.shape[0]}）")
        lines.append(f"- ETF 池：{', '.join(self.cfg.etf_pool)}")
        lines.append(f"- 基准：{self.cfg.benchmark}")
        lines.append("")
        lines.append("## 关键指标（JoinQuant 风格）")
        lines.append("")
        lines.append("| 指标 | 数值 |")
        lines.append("|---|---:|")
        lines.append(f"| 初始资金 | {initial_cash:,.2f} |")
        lines.append(f"| 结束资金 | {final_value:,.2f} |")
        if df.empty:
            lines.append("| 备注 | 无日度收益序列（区间过短/无有效bar/分钟级别缺少足够历史） |")
            lines.append("")
            lines.append("## 明细数据")
            lines.append("")
            lines.append("- `daily_timeseries.csv`：为空（无日度收益序列）。")
            lines.append("")
            path.write_text("\n".join(lines), encoding="utf-8")
            return
        lines.append(f"| 累计收益 | {m['total_return'] * 100:.2f}% |")
        lines.append(f"| 年化收益 | {m['annual_return'] * 100:.2f}% |")
        lines.append(f"| 年化波动 | {m['annual_vol'] * 100:.2f}% |")
        lines.append(f"| 夏普比率 | {m['sharpe']:.3f} |")
        lines.append(f"| 最大回撤 | {m['max_drawdown'] * 100:.2f}% |")
        if m["bench_total_return"] is not None:
            lines.append(f"| 基准累计收益 | {m['bench_total_return'] * 100:.2f}% |")
            lines.append(f"| 超额收益 | {(m['total_return'] - m['bench_total_return']) * 100:.2f}% |")
        lines.append(f"| 交易次数 | {tm['trades_closed']} |")
        lines.append(f"| 胜率 | {tm['win_rate'] * 100:.2f}% |")
        lines.append(f"| 累计手续费 | {total_commission:,.2f} |")
        if m["alpha"] is not None:
            lines.append(f"| Alpha(年化) | {m['alpha'] * 100:.2f}% |")
        if m["beta"] is not None:
            lines.append(f"| Beta | {m['beta']:.3f} |")
        if m["info_ratio"] is not None:
            lines.append(f"| 信息比率(IR) | {m['info_ratio']:.3f} |")
        lines.append("")
        lines.append("## 图表")
        lines.append("")
        lines.append(f"![equity]({plot_filename})")
        lines.append("")

        # ETF 分项统计
        if etf_stats:
            lines.append("## ETF 分项统计")
            lines.append("")
            lines.append("| ETF代码 | 名称 | 交易次数 | 盈利次数 | 胜率 | 总盈亏 | 收益贡献 |")
            lines.append("|---|---|---:|---:|---:|---:|---:|")
            for s in etf_stats:
                lines.append(f"| {s['code']} | {s['name']} | {s['trade_count']} | {s['win_count']} | {s['win_rate']*100:.1f}% | {s['total_pnl']:,.2f} | {s['pnl_contribution']:.1f}% |")
            lines.append("")

        lines.append("## 明细数据")
        lines.append("")
        lines.append("- `daily_timeseries.csv`：包含策略/基准曲线、日收益、回撤等。")
        if etf_stats:
            lines.append("- `etf_stats.csv`：各 ETF 交易统计。")
        lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")
