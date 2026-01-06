# 重构工作流指南

## 概述

本文档定义了ETF轮动策略项目的重构工作流程，确保代码质量和稳定性。

## 工作流程图

```
master (稳定分支)
    │
    ├── git commit (测试框架 + skills)
    │
    └── refactor/<module-name> (重构分支)
            │
            ├── 1. 重构代码
            ├── 2. 编写/更新测试 (覆盖率 ≥ 85%)
            ├── 3. 运行测试验证
            ├── 4. Subagent评审
            │       ├── /review (代码评审)
            │       └── /security-review (安全评审)
            ├── 5. 修复评审问题
            └── 6. 合并到master
```

## 重构原则

1. **从小到大**：先重构独立模块，再处理依赖模块
2. **测试先行**：重构前确保有测试覆盖
3. **增量提交**：每个模块独立提交
4. **双重评审**：代码评审 + 安全评审

## 模块重构顺序（从小到大）

| 优先级 | 模块 | 文件 | 依赖 |
|--------|------|------|------|
| 1 | 核心引擎 | `etf_rotation_engine.py` | 无 |
| 2 | 数据获取 | `data_fetcher.py` | xtquant |
| 3 | 环境配置 | `xtquant_env.py` | 无 |
| 4 | 通知服务 | `notifier.py` | webhook |
| 5 | 数据源 | `xtquant_data_feed.py` | 2, 3 |
| 6 | 策略实现 | `etf_rotation_strategy.py` | 1, 5 |
| 7 | 报告生成 | `reporting.py` | 6 |
| 8 | 回测入口 | `run_backtest.py` | 5, 6, 7 |
| 9 | 交易入口 | `run_trading.py` | 1, 2, 4 |
| 10 | 审查入口 | `run_review.py` | 9 |

## 单模块重构流程

### Step 1: 创建分支
```bash
git checkout -b refactor/<module-name>
```

### Step 2: 重构代码
- 遵循SOLID原则
- 添加类型注解
- 优化代码结构

### Step 3: 编写测试
```bash
# 运行测试并检查覆盖率
pytest tests/test_<module>.py --cov=src/quant_etf_rotation/<path> --cov-fail-under=85
```

### Step 4: 代码检查
```bash
ruff check src/
```

### Step 5: 双重评审
```bash
# 代码评审
/review

# 安全评审
/security-review
```

### Step 6: 合并
```bash
git checkout master
git merge refactor/<module-name>
git branch -d refactor/<module-name>
```

## 待完成事项

### 当前阶段（测试框架）
- [x] 创建Skills（backtest, signal, review, stoploss）
- [x] 配置pytest + pytest-cov
- [x] 配置ruff + pre-commit
- [x] 核心引擎测试（87%覆盖率）
- [ ] 补充集成测试（使用真实数据源）

### 重构阶段
- [ ] 模块1: etf_rotation_engine.py（提升至95%）
- [ ] 模块2: data_fetcher.py
- [ ] 模块3: xtquant_env.py
- [ ] 模块4: notifier.py
- [ ] 模块5: xtquant_data_feed.py
- [ ] 模块6: etf_rotation_strategy.py
- [ ] 模块7: reporting.py
- [ ] 模块8: run_backtest.py
- [ ] 模块9: run_trading.py
- [ ] 模块10: run_review.py

## 质量标准

| 指标 | 要求 |
|------|------|
| 测试覆盖率 | ≥ 85% |
| ruff检查 | 0 errors |
| 代码评审 | /review 通过 |
| 安全评审 | /security-review 通过 |

## 相关命令

```bash
# 运行所有测试
pytest tests/ -v

# 检查覆盖率
pytest --cov=src/quant_etf_rotation --cov-report=term-missing

# 代码检查
ruff check src/

# 自动修复
ruff check src/ --fix
```
