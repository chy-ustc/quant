# backtest 模块重构方案

## 背景与目标

### 当前痛点
1. **代码重复**: `ETF_NAMES` 字典在两个文件中重复定义
2. **模块接口不清晰**: `__init__.py` 为空
3. **全局状态管理**: 数据源使用全局变量管理连接状态

### 目标指标
- **可维护性**: 消除重复代码
- **可用性**: 提供清晰的公共 API 导出

## 范围

**涉及模块**: `src/quant_etf_rotation/backtest/`
**不改动**: miniqmt/, trading/, webui/

## 当前文件结构

```
backtest/
├── __init__.py              # 空 (3行)
├── etf_rotation_engine.py   # 核心动量计算 (171行)
├── etf_rotation_strategy.py # Backtrader 策略 (517行)
├── run_backtest.py          # CLI 入口 (284行)
├── xtquant_data_feed.py     # 数据源适配 (459行)
└── reporting.py             # 报告生成 (489行)
```

## 识别的问题

### 1. ETF_NAMES 重复定义 (高优先级)

**问题**: 两个文件都定义了 `ETF_NAMES` 字典
- `etf_rotation_strategy.py:27-35`
- `reporting.py:23-35`

**方案**: 提取到公共模块 `constants.py`

### 2. 模块导出缺失 (低优先级)

**问题**: `__init__.py` 为空

**方案**: 导出核心类和函数

### 3. 全局状态 (暂不处理)

**问题**: `xtquant_data_feed.py` 使用全局变量
- `_XT_CONNECTED`, `_DOWNLOAD_ONCE`, `_XTDATA`

**决定**: 暂不重构，当前设计是为了避免重复连接，符合实际需求

## 重构计划

### 步骤 1: 创建 constants.py

```python
# src/quant_etf_rotation/backtest/constants.py
ETF_NAMES = {
    "159915.XSHE": "创业板ETF",
    "518880.XSHG": "黄金ETF",
    "513100.XSHG": "纳指ETF",
    # ... 完整列表
}

def get_etf_name(code: str) -> str:
    return ETF_NAMES.get(code, code.split(".")[0])
```

### 步骤 2: 更新调用方

- `etf_rotation_strategy.py`: 从 constants 导入
- `reporting.py`: 从 constants 导入

### 步骤 3: 完善模块导出

更新 `__init__.py`:

```python
from .constants import ETF_NAMES, get_etf_name
from .etf_rotation_engine import MomentumMetrics, RotationSignal, compute_momentum_metrics_from_closes, select_rotation_target
from .etf_rotation_strategy import ETFRotationStrategy
from .reporting import BacktestReporter, ReportConfig
from .run_backtest import BacktestConfig, run_backtest

__all__ = [
    "ETF_NAMES", "get_etf_name",
    "MomentumMetrics", "RotationSignal",
    "compute_momentum_metrics_from_closes", "select_rotation_target",
    "ETFRotationStrategy",
    "BacktestReporter", "ReportConfig",
    "BacktestConfig", "run_backtest",
]
```

## 预期收益

| 指标 | 修改前 | 修改后 |
|------|--------|--------|
| 文件数 | 6 | 7 |
| 重复代码块 | 1 | 0 |
| 公共 API | 0 | 10+ |

## 风险评估

| 风险 | 级别 | 缓解措施 |
|------|------|----------|
| 导入路径变更 | 低 | 内部模块，无外部依赖 |

## 验证清单

- [ ] `ruff check src/` 通过
- [ ] `pytest tests/` 通过
- [ ] `python -c "from quant_etf_rotation.backtest import ETFRotationStrategy"` 成功
