# trading 模块重构方案

## 背景与目标

### 当前痛点
1. **ETF_NAMES 重复**: 与 backtest 模块重复定义
2. **_parse_hhmm 重复**: run_trading.py 和 run_review.py 都有定义
3. **模块接口不清晰**: `__init__.py` 为空

### 目标指标
- **可维护性**: 消除重复代码
- **可用性**: 提供清晰的公共 API 导出

## 范围

**涉及模块**: `src/quant_etf_rotation/trading/`
**不改动**: miniqmt/, backtest/, webui/

## 当前文件结构

```
trading/
├── __init__.py      # 空 (3行)
├── notifier.py      # 通知封装 (207行)
├── run_trading.py   # 交易入口 (500+行)
└── run_review.py    # 复盘入口 (400+行)
```

## 识别的问题

### 1. ETF_NAMES 重复 (高优先级)

**问题**: run_trading.py 定义了 ETF_NAMES，与 backtest/constants.py 重复

**方案**: 从 backtest.constants 导入，或创建 trading/constants.py

### 2. _parse_hhmm 重复 (中优先级)

**问题**: 两个文件都定义了相同的函数

**方案**: 提取到公共位置

### 3. 模块导出缺失 (低优先级)

**问题**: `__init__.py` 为空

**方案**: 导出核心类

## 重构计划

### 步骤 1: 从 backtest.constants 导入 ETF_NAMES

更新 run_trading.py:
```python
from ..backtest.constants import ETF_NAMES, get_etf_name
```

### 步骤 2: 更新 run_review.py

从 backtest.constants 导入，移除对 run_trading.ETF_NAMES 的依赖

### 步骤 3: 完善模块导出

更新 `__init__.py` 导出通知类

## 预期收益

| 指标 | 修改前 | 修改后 |
|------|--------|--------|
| 重复代码块 | 2 | 0 |
| 公共 API | 0 | 4+ |

## 验证清单

- [ ] `ruff check src/` 通过
- [ ] `pytest tests/` 通过
