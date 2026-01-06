"""Pytest configuration and fixtures."""

import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta


@pytest.fixture
def sample_price_data():
    """Generate sample price data for testing."""
    dates = pd.date_range(start="2024-01-01", periods=30, freq="D")
    np.random.seed(42)
    prices = 100 * (1 + np.random.randn(30).cumsum() * 0.02)
    return pd.DataFrame({"close": prices}, index=dates)


@pytest.fixture
def sample_etf_codes():
    """Sample ETF codes for testing."""
    return [
        "513100.XSHG",  # 纳指ETF
        "159915.XSHE",  # 创业板ETF
        "510300.XSHG",  # 沪深300ETF
    ]
