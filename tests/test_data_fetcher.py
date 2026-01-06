"""Integration tests for data_fetcher module."""

import pytest

# 尝试导入xtquant，如果失败则跳过测试
try:
    from quant_etf_rotation.miniqmt.data_fetcher import DataFetcher, RealtimeTick
    XTQUANT_AVAILABLE = True
except ImportError:
    XTQUANT_AVAILABLE = False


@pytest.mark.skipif(not XTQUANT_AVAILABLE, reason="xtquant not available")
class TestDataFetcher:
    """Integration tests for DataFetcher (requires xtquant)."""

    def test_init(self):
        """Test DataFetcher initialization."""
        fetcher = DataFetcher(quiet=True)
        assert fetcher is not None

    def test_connect(self):
        """Test connection to xtquant."""
        fetcher = DataFetcher(quiet=True)
        # connect不应抛出异常
        fetcher.connect()

    def test_get_kline_data(self):
        """Test getting K-line data."""
        fetcher = DataFetcher(quiet=True)
        # 获取纳指ETF日线数据
        df = fetcher.get_kline_data("513100.SH", period="1d", count=30)
        assert df is not None
        assert len(df) > 0
        assert "close" in df.columns
