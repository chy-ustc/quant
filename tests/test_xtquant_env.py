"""Integration tests for xtquant_env module."""

import pytest

from quant_etf_rotation.miniqmt.xtquant_env import (
    ensure_xtquant,
    import_xtdata,
)


class TestEnsureXtquant:
    """Tests for ensure_xtquant function."""

    def test_returns_string(self):
        """Test ensure_xtquant returns a string."""
        result = ensure_xtquant()
        assert isinstance(result, str)


class TestImportXtdata:
    """Tests for import_xtdata function."""

    def test_import_xtdata_success(self):
        """Test importing xtdata module."""
        xtdata = import_xtdata()
        assert xtdata is not None
        # 验证基本属性存在
        assert hasattr(xtdata, "get_market_data")
