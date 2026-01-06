"""
quant-etf-rotation

顶层包：将回测(backtest)、交易(trading)、miniQMT(xtquant)工具统一到同一个可安装包下，
避免在业务代码里通过 `sys.path.insert(...)` 做路径黑魔法。
"""

from __future__ import annotations

