#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
基于日线 OHLCV 的技术面分析（均线/MACD/RSI/ATR，miniqmt 工具模块）。
注意：输出仅供研究与风控参考，不构成投资建议。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low).abs(),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


@dataclass(frozen=True)
class AnalysisResult:
    as_of: pd.Timestamp
    close: float
    signal: str
    score: int
    summary: str
    levels: dict[str, float]


def analyze_ohlcv(df: pd.DataFrame, cost_price: Optional[float] = None) -> AnalysisResult:
    if df is None or df.empty:
        raise ValueError("df 为空")
    for col in ["open", "high", "low", "close", "volume"]:
        if col not in df.columns:
            raise ValueError(f"缺少列: {col}")

    data = df.copy().dropna(subset=["close"]).sort_index()

    data["sma20"] = data["close"].rolling(20).mean()
    data["sma60"] = data["close"].rolling(60).mean()
    data["ema12"] = _ema(data["close"], 12)
    data["ema26"] = _ema(data["close"], 26)
    data["macd"] = data["ema12"] - data["ema26"]
    data["macd_signal"] = _ema(data["macd"], 9)
    data["macd_hist"] = data["macd"] - data["macd_signal"]
    data["rsi14"] = rsi(data["close"], 14)
    data["atr14"] = atr(data["high"], data["low"], data["close"], 14)

    last = data.iloc[-1]
    as_of = data.index[-1]
    close = float(last["close"])

    high20 = float(data["high"].rolling(20).max().iloc[-1])
    low20 = float(data["low"].rolling(20).min().iloc[-1])
    sma20 = float(last["sma20"]) if pd.notna(last["sma20"]) else float("nan")
    sma60 = float(last["sma60"]) if pd.notna(last["sma60"]) else float("nan")
    macd_hist = float(last["macd_hist"]) if pd.notna(last["macd_hist"]) else float("nan")
    rsi14_v = float(last["rsi14"]) if pd.notna(last["rsi14"]) else float("nan")
    atr14_v = float(last["atr14"]) if pd.notna(last["atr14"]) else float("nan")

    score = 0
    reasons: list[str] = []

    if np.isfinite(sma20) and np.isfinite(sma60):
        if close > sma20 and sma20 > sma60:
            score += 2
            reasons.append("价格在20/60日均线上方（趋势偏强）")
        elif close < sma20 and sma20 < sma60:
            score -= 2
            reasons.append("价格在20/60日均线下方（趋势偏弱）")
        else:
            reasons.append("均线纠缠/震荡结构")

    if np.isfinite(macd_hist):
        if macd_hist > 0:
            score += 1
            reasons.append("MACD柱为正（动能偏多）")
        elif macd_hist < 0:
            score -= 1
            reasons.append("MACD柱为负（动能偏空）")

    if np.isfinite(rsi14_v):
        if 50 <= rsi14_v <= 70:
            score += 1
            reasons.append("RSI处于强势区间")
        elif rsi14_v < 40:
            score -= 1
            reasons.append("RSI偏弱")
        elif rsi14_v > 80:
            score -= 1
            reasons.append("RSI过热（追高风险）")

    if np.isfinite(high20) and close >= high20:
        score += 1
        reasons.append("接近/突破20日新高（可能走强）")
    if np.isfinite(low20) and close <= low20:
        score -= 1
        reasons.append("接近/跌破20日新低（可能走弱）")

    if cost_price is not None and cost_price > 0:
        pnl = close / cost_price - 1
        if pnl < -0.05:
            score -= 1
            reasons.append(f"相对成本浮亏{pnl * 100:.1f}%（需要控制回撤）")
        elif pnl > 0.1:
            score += 1
            reasons.append(f"相对成本浮盈{pnl * 100:.1f}%（注意止盈/回撤）")

    if score >= 3:
        signal = "偏多：可关注/分批介入"
    elif score <= -3:
        signal = "偏空：不建议新开仓/偏向减仓"
    else:
        signal = "震荡：观望/等待确认"

    stop_atr = close - 2 * atr14_v if np.isfinite(atr14_v) else float("nan")
    take_atr = close + 2 * atr14_v if np.isfinite(atr14_v) else float("nan")
    stop_key = max(stop_atr, low20) if np.isfinite(stop_atr) and np.isfinite(low20) else (stop_atr if np.isfinite(stop_atr) else low20)
    add_zone = sma20 if np.isfinite(sma20) else float("nan")

    levels = {
        "support_20d_low": low20,
        "resistance_20d_high": high20,
        "ma20": sma20,
        "ma60": sma60,
        "atr14": atr14_v,
        "add_zone_ma20": add_zone,
        "stop_loss_key": float(stop_key) if np.isfinite(stop_key) else float("nan"),
        "take_profit_atr2": take_atr,
    }
    summary = "；".join(reasons[:6])

    return AnalysisResult(as_of=as_of, close=close, signal=signal, score=score, summary=summary, levels=levels)
