#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 轮动策略：可复用的“信号层”实现（不依赖 Backtrader，已迁移至包内）。

目标：
- 同一套动量打分逻辑可在 backtest / paper / live 三种模式复用
- 与 `ETFRotationStrategy._calculate_metrics` 保持口径一致
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

import numpy as np


@dataclass(frozen=True)
class MomentumMetrics:
    annualized_returns: float
    r_squared: float
    score: float
    short_return: float
    short_momentum_pass: bool
    loss_filter_pass: bool


@dataclass(frozen=True)
class RotationSignal:
    target: Optional[str]
    scored: dict[str, MomentumMetrics]


def compute_momentum_metrics_from_closes(
    closes: Sequence[float],
    *,
    lookback_days: int = 25,
    loss: float = 0.97,
    use_short_momentum: bool = True,
    short_lookback_days: int = 12,
    short_momentum_threshold: float = 0.0,
    end_offset: int = 0,
) -> Optional[MomentumMetrics]:
    """
    Args:
        closes: 收盘价序列（旧->新）。
        end_offset: 0 表示用最后一个收盘价作为“最新值”，1 表示用倒数第二个（避免使用未完成日K/未来函数）。
    """
    closes_arr = np.asarray(list(closes), dtype=float)
    if closes_arr.size <= 0:
        return None

    if end_offset < 0:
        raise ValueError("end_offset must be >= 0")
    effective_len = int(closes_arr.size - end_offset)
    if effective_len <= 0:
        return None

    # === 短期动量 ===
    short_return = 0.0
    short_pass = True
    if use_short_momentum and effective_len >= int(short_lookback_days) + 1:
        last_close = float(closes_arr[effective_len - 1])
        prev_close = float(closes_arr[effective_len - 1 - int(short_lookback_days)])
        if prev_close > 0:
            short_return = float(last_close / prev_close - 1.0)
            short_pass = short_return >= float(short_momentum_threshold)
        else:
            # prev_close <= 0 时数据异常，不通过短期动量检查
            short_pass = False

    # === 长期动量得分 ===
    recent_days = min(int(lookback_days), effective_len - 1)
    if recent_days < 10:
        return None

    prices = closes_arr[effective_len - (recent_days + 1) : effective_len]
    if np.any(prices <= 0):
        return None

    y = np.log(prices)
    x = np.arange(len(y), dtype=float)
    weights = np.linspace(1.0, 2.0, len(y), dtype=float)

    slope, intercept = np.polyfit(x, y, 1, w=weights)
    annualized = float(math.exp(float(slope) * 250.0) - 1.0)

    # R² 计算使用加权平均
    y_mean_weighted = float(np.average(y, weights=weights))
    ss_res = float(np.sum(weights * (y - (slope * x + intercept)) ** 2))
    ss_tot = float(np.sum(weights * (y - y_mean_weighted) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 0 else 0.0

    score = float(annualized * r2)

    # === 近3日单日跌幅过滤（JoinQuant: g.loss）===
    loss_pass = True
    if effective_len >= 4:
        # 检查分母是否为0，避免除零错误
        d2 = float(closes_arr[effective_len - 2])
        d3 = float(closes_arr[effective_len - 3])
        d4 = float(closes_arr[effective_len - 4])
        if d2 > 0 and d3 > 0 and d4 > 0:
            day1 = float(closes_arr[effective_len - 1]) / d2
            day2 = d2 / d3
            day3 = d3 / d4
            if min(day1, day2, day3) < float(loss):
                score = 0.0
                loss_pass = False
        else:
            # 数据异常，不通过过滤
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


def select_rotation_target(
    closes_by_code: Mapping[str, Sequence[float]],
    *,
    lookback_days: int = 25,
    loss: float = 0.97,
    use_short_momentum: bool = True,
    short_lookback_days: int = 12,
    short_momentum_threshold: float = 0.0,
    min_score_threshold: float = 0.0,
    max_score_threshold: float = 6.0,
    defensive_etf: Optional[str] = None,
    end_offset: int = 0,
) -> RotationSignal:
    scored: dict[str, MomentumMetrics] = {}
    for code, closes in closes_by_code.items():
        m = compute_momentum_metrics_from_closes(
            closes,
            lookback_days=lookback_days,
            loss=loss,
            use_short_momentum=use_short_momentum,
            short_lookback_days=short_lookback_days,
            short_momentum_threshold=short_momentum_threshold,
            end_offset=end_offset,
        )
        if m is None:
            continue
        if not m.short_momentum_pass:
            continue
        # 要求 score > 0 且在阈值范围内（合并检查，避免 min_score_threshold=0 时的边界歧义）
        if m.score <= 0:
            continue
        if not (float(min_score_threshold) <= m.score <= float(max_score_threshold)):
            continue
        scored[str(code)] = m

    target: Optional[str] = None
    if scored:
        target = max(scored, key=lambda k: scored[k].score)
    else:
        # JoinQuant: 防御模式只要防御ETF“可交易”（在池中/未停牌/未涨跌停）即可选中；
        # 本信号层无法判断停牌/涨跌停，这里仅要求防御ETF存在于输入序列中。
        if defensive_etf and defensive_etf in closes_by_code and closes_by_code.get(defensive_etf):
            target = str(defensive_etf)
    return RotationSignal(target=target, scored=scored)
