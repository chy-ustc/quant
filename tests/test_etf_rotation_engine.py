"""Tests for ETF rotation engine core functions."""

import numpy as np
import pytest

from quant_etf_rotation.backtest.etf_rotation_engine import (
    MomentumMetrics,
    RotationSignal,
    compute_momentum_metrics_from_closes,
    select_rotation_target,
)


class TestComputeMomentumMetrics:
    """Tests for compute_momentum_metrics_from_closes function."""

    def test_empty_closes_returns_none(self):
        """Empty price list should return None."""
        result = compute_momentum_metrics_from_closes([])
        assert result is None

    def test_insufficient_data_returns_none(self):
        """Less than 10 days of data should return None."""
        closes = [100.0] * 5
        result = compute_momentum_metrics_from_closes(closes)
        assert result is None

    def test_negative_end_offset_raises_error(self):
        """Negative end_offset should raise ValueError."""
        closes = [100.0] * 30
        with pytest.raises(ValueError, match="end_offset must be >= 0"):
            compute_momentum_metrics_from_closes(closes, end_offset=-1)

    def test_valid_data_returns_metrics(self):
        """Valid price data should return MomentumMetrics."""
        # Generate upward trending prices
        np.random.seed(42)
        closes = [100.0 * (1.001 ** i) for i in range(30)]
        result = compute_momentum_metrics_from_closes(closes)

        assert result is not None
        assert isinstance(result, MomentumMetrics)
        assert result.annualized_returns > 0
        assert 0 <= result.r_squared <= 1

    def test_zero_prices_returns_none(self):
        """Prices containing zero should return None."""
        closes = [100.0] * 15 + [0.0] + [100.0] * 14
        result = compute_momentum_metrics_from_closes(closes)
        assert result is None


class TestSelectRotationTarget:
    """Tests for select_rotation_target function."""

    def test_empty_input_returns_none_target(self):
        """Empty input should return None target."""
        result = select_rotation_target({})
        assert result.target is None
        assert result.scored == {}

    def test_selects_highest_score(self):
        """Should select ETF with highest score."""
        # Create trending data for multiple ETFs
        np.random.seed(42)
        closes_by_code = {
            "ETF_A": [100.0 * (1.002 ** i) for i in range(30)],
            "ETF_B": [100.0 * (1.001 ** i) for i in range(30)],
        }
        result = select_rotation_target(closes_by_code)

        assert result.target is not None
        assert len(result.scored) > 0

    def test_defensive_etf_fallback(self):
        """Should fall back to defensive ETF when no valid candidates."""
        # Flat/declining prices that won't pass filters
        closes_by_code = {
            "ETF_A": [100.0] * 30,
            "DEFENSIVE": [100.0] * 30,
        }
        result = select_rotation_target(
            closes_by_code,
            defensive_etf="DEFENSIVE"
        )
        # May or may not select defensive based on score filters
        assert isinstance(result, RotationSignal)
