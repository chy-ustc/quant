# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ETF rotation strategy backtesting and trading system built on Backtrader + miniQMT (xtquant). The system implements a momentum-based ETF rotation strategy originally from JoinQuant.

## Common Commands

### Install Dependencies
```bash
pip install -r requirements.txt
```

Recommended (editable install + console scripts)
```bash
pip install -e .
pip install -e ".[webui]"
```

### Run Backtest (Daily)
```bash
quant-backtest --start 2024-01-01 --end 2024-12-31
```

### Run Backtest (Intraday)
```bash
quant-backtest --period 1m --trade-time 14:20
```

### Run WebUI
```bash
streamlit run webui/backtest_app.py
```

### Trading Commands (miniQMT)
```bash
quant-trading signal                    # Calculate signal only
quant-trading status --userdata <path> --account <id>   # Query account
quant-trading rebalance --userdata <path> --account <id> --place-orders  # Execute trades
```

### Lint
```bash
ruff check src/
```

## Architecture

### Two-Layer Design
- **Signal Layer** (`src/quant_etf_rotation/backtest/etf_rotation_engine.py`): Reusable momentum scoring logic, independent of execution framework
- **Execution Layer**:
  - Backtest: Backtrader (`src/quant_etf_rotation/backtest/`)
  - Live/Paper: miniQMT/xtquant (`src/quant_etf_rotation/trading/`)

### Key Modules

**src/quant_etf_rotation/backtest/**
- `etf_rotation_engine.py` - Core momentum calculation: `score = annualized_return * R²` (weighted log-price regression)
- `etf_rotation_strategy.py` - Backtrader strategy implementation with stop-loss logic
- `xtquant_data_feed.py` - Backtrader data feed adapter for xtquant
- `run_backtest.py` - CLI entry point with `BacktestConfig` dataclass
- `reporting.py` - Generates markdown reports, CSV exports, and equity charts

**src/quant_etf_rotation/trading/**
- `run_trading.py` - Live/paper trading entry with subcommands: `signal`, `status`, `rebalance`
- `notifier.py` - Webhook notifications (WeCom, DingTalk, Feishu)

**src/quant_etf_rotation/miniqmt/**
- `xtquant_env.py` - Ensures xtquant is importable
- `data_fetcher.py` - Wrapper for xtquant data APIs

**webui/**
- `backtest_app.py` - Streamlit UI for interactive backtesting

### Code Conventions

- ETF codes use JoinQuant format internally: `513100.XSHG` (Shanghai), `159915.XSHE` (Shenzhen)
- xtquant format conversion: `.XSHG` → `.SH`, `.XSHE` → `.SZ`
- Strategy parameters align with JoinQuant defaults (lookback=25, loss=0.97, short_lookback=12)

### Strategy Logic

1. **Momentum Score**: Weighted linear regression on log(price), score = annualized_return * R²
2. **Filters**:
   - Short-term momentum (12-day return >= 0)
   - Single-day loss filter (no day in last 3 with >3% drop)
   - Score bounds (0 < score < 6)
3. **Risk Control**: Fixed 5% stop-loss + ATR-based dynamic stop-loss
4. **Execution**: Daily rebalance at 14:20, lot size 100 shares

### Data Flow

Intraday backtests load both minute and daily data feeds. Daily data calculates signals; minute data executes trades. The `__D` suffix convention distinguishes daily feeds (e.g., `513100.XSHG__D`).

## Development Workflow

使用 `/dev-workflow` 启动 Claude + Codex 协作开发工作流。

### 阶段一：方案规划循环

1. Claude 规划方案
2. 调用 Codex MCP 评审方案
3. 迭代修改直到 Codex 返回「通过」

### 阶段二：模块执行循环

对每个模块：
1. Claude 修改代码
2. 并行评审：
   - Codex 评审代码修改
   - Subagent 评审/编写测试用例
3. 双方通过后进入下一模块

### Codex 评审协议

**评审标准：**
- 只关注：架构设计、逻辑错误、安全漏洞、性能问题
- 忽略：代码风格、命名偏好、微小优化建议

**返回格式：**
- 「通过」：无重大问题
- 「需修改」+ 问题列表：存在必须修复的问题
