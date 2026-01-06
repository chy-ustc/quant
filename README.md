# ETF 轮动策略回测系统

基于 Backtrader + miniQMT(xtquant) 的 ETF 轮动策略本地回测与交易框架。策略源自 JoinQuant 动量轮动策略，支持日线/分钟级回测及模拟/实盘交易。

## 功能特性

- **回测引擎**：基于 Backtrader，支持日线和分钟级别回测
- **实盘交易**：通过 miniQMT/xtquant 接口实现模拟/实盘交易
- **WebUI**：Streamlit 交互式界面，可视化参数调整和结果展示
- **报告生成**：自动生成 Markdown 报告、CSV 数据、权益曲线图
- **消息推送**：支持企业微信、钉钉、飞书等 Webhook 通知

## 项目结构

```
quant/
├── src/
│   └── quant_etf_rotation/      # 主包
│       ├── backtest/            # 回测模块
│       │   ├── etf_rotation_engine.py   # 核心动量计算（信号层）
│       │   ├── etf_rotation_strategy.py # Backtrader 策略实现
│       │   ├── xtquant_data_feed.py     # xtquant 数据适配器
│       │   ├── run_backtest.py          # 回测 CLI 入口
│       │   └── reporting.py             # 报告生成
│       ├── trading/             # 交易模块
│       │   ├── run_trading.py           # 交易 CLI 入口
│       │   └── notifier.py              # 消息推送
│       └── miniqmt/             # miniQMT 数据接口
│           ├── xtquant_env.py           # xtquant 环境配置
│           └── data_fetcher.py          # 数据获取封装
├── webui/                       # Streamlit WebUI
│   └── backtest_app.py
├── scripts/                     # 辅助脚本
├── tests/                       # 单元测试
├── research/                    # 研究/参考代码
└── docs/                        # 文档与输出
    └── output/                  # 回测报告输出目录
```

## 快速开始

### 安装依赖

```bash
pip install -r requirements.txt
```

推荐（可编辑安装 + 提供命令行入口）：

```bash
pip install -e .
pip install -e ".[webui]"   # 需要 WebUI 时
```

### 运行回测

```bash
# 默认日线回测（2024全年）
quant-backtest

# 指定日期范围
quant-backtest --start 2023-01-01 --end 2023-12-31

# 分钟级别回测（14:20 调仓）
quant-backtest --period 1m --trade-time 14:20

# 自定义初始资金和佣金
quant-backtest --cash 200000 --commission-rate 0.0003
```

#### 回测参数说明

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--start` | 2024-01-01 | 回测开始日期 |
| `--end` | 2024-12-31 | 回测结束日期 |
| `--cash` | 100000 | 初始资金 |
| `--benchmark` | 513100.XSHG | 基准（纳指ETF） |
| `--period` | 1d | 数据周期：1d/1m/5m/15m/60m |
| `--trade-time` | 14:20 | 分钟级调仓时间（HH:MM） |
| `--warmup-days` | 90 | 日线信号预热天数 |
| `--commission-rate` | 0.0002 | 佣金费率（万二） |
| `--min-commission` | 5.0 | 最低佣金（元） |
| `--report-dir` | docs/output | 报告输出目录 |

### WebUI

```bash
pip install -r requirements.txt
streamlit run webui/backtest_app.py
```

### 模拟/实盘（miniQMT/xtquant）

```bash
# 仅计算信号（不下单）
quant-trading signal

# 查询账户状态
quant-trading status --userdata D:\\...\\userdata_mini --account 1000000365

# 执行调仓（需显式确认）
quant-trading rebalance --userdata D:\\...\\userdata_mini --account 1000000365 --place-orders
```

#### 交易子命令说明

| 子命令 | 说明 |
|--------|------|
| `signal` | 计算当日轮动信号，输出目标 ETF |
| `status` | 查询账户持仓和资金状态 |
| `rebalance` | 根据信号执行调仓（默认不下单，需 `--place-orders`） |

更多说明见 `docs/trading.md`。

### PowerShell/Tabby 中文乱码

如果你在 Tabby + PowerShell 里查看 Markdown/日志出现乱码（常见于 Windows PowerShell 5.1 默认用 ANSI 读 UTF-8 文件），建议：

- 直接切到 PowerShell 7（`pwsh`），或在当前会话执行：`. scripts/powershell_utf8.ps1`
- 查看文件时显式指定编码：`Get-Content -Encoding utf8 README.md`
- 让 Python 默认用 UTF-8：`setx PYTHONUTF8 1`

### xtquant 路径配置（重要）

本项目不再写死你电脑上的 xtquant 安装路径；请用环境变量配置：

- `set XTQUANT_PATH=D:\\path\\to\\xtquant_root`（目录里应包含 `xtquant/` 子目录）

注意：miniQMT 自带的 `xtquant` 通常只提供到 **Python 3.11**（`cp311`）的二进制扩展；如果你用的是 Python 3.12+，会出现 `IPythonApiClient` 导入失败。
建议使用 Python 3.11 创建虚拟环境后再运行交易相关命令。

之后再运行 `quant-backtest` / `quant-trading` 或 `scripts/` 里依赖 xtquant 的脚本（旧入口 `src/backtest` / `src/trading` 也仍可用）。

## 策略说明

### 核心原理

ETF 轮动策略基于**动量因子**，选择近期表现最强的 ETF 持有，定期轮换。

### 动量得分计算

```
score = annualized_return × R²
```

- **annualized_return**：对 log(price) 做加权线性回归，斜率年化后的收益率
- **R²**：回归拟合优度，衡量趋势稳定性
- **lookback_days**：回归窗口，默认 25 个交易日

### 过滤条件

1. **短期动量过滤**：近 12 日收益率 >= 0（避免追高回落）
2. **单日跌幅过滤**：近 3 日内无单日跌幅超过 3%（排除异常波动）
3. **得分边界**：0 < score < 6（过滤异常值）

### 风险控制

- **固定止损**：持仓亏损达 5% 时清仓
- **ATR 动态止损**：基于 ATR 指标的动态止损线
- **防御 ETF**：无有效信号时持有银华日利（511880）

### 默认 ETF 池

| 代码 | 名称 | 类型 |
|------|------|------|
| 159915.XSHE | 创业板ETF | 成长股 |
| 518880.XSHG | 黄金ETF | 避险资产 |
| 513100.XSHG | 纳指ETF | 海外科技 |
| 511220.XSHG | 城投债ETF | 固收 |
| 511880.XSHG | 银华日利 | 货币基金（防御） |

详见 `docs/backtest_summary.md`。

## 架构设计

### 两层架构

```
┌─────────────────────────────────────────────────┐
│                   信号层                         │
│  etf_rotation_engine.py（动量计算，框架无关）    │
└─────────────────────────────────────────────────┘
                      │
        ┌─────────────┴─────────────┐
        ▼                           ▼
┌───────────────────┐     ┌───────────────────┐
│     回测执行层     │     │     交易执行层     │
│   Backtrader      │     │   miniQMT/xtquant │
│ etf_rotation_     │     │   run_trading.py  │
│ strategy.py       │     │                   │
└───────────────────┘     └───────────────────┘
```

- **信号层**：`etf_rotation_engine.py` 实现动量计算，可被回测和交易模块复用
- **执行层**：回测用 Backtrader，实盘用 miniQMT/xtquant

### 代码规范

- ETF 代码格式：内部使用 JoinQuant 格式（如 `513100.XSHG`）
- xtquant 转换：`.XSHG` → `.SH`，`.XSHE` → `.SZ`
- 日线数据后缀：分钟回测中日线 feed 使用 `__D` 后缀（如 `513100.XSHG__D`）

## 输出文件

回测完成后在 `docs/output/` 生成以下文件：

| 文件 | 说明 |
|------|------|
| `backtest_report.md` | Markdown 报告（含关键指标） |
| `daily_timeseries.csv` | 每日数据（净值、收益率、回撤） |
| `equity_drawdown.png` | 权益曲线与回撤图 |

### 报告指标

- 累计收益率 / 年化收益率
- 夏普比率 / 最大回撤
- 胜率 / 盈亏比
- Alpha / Beta / 信息比率

## 测试

```bash
# 运行所有测试
pytest tests/

# 运行特定测试
pytest tests/test_etf_rotation_engine.py -v
```

### 测试覆盖

- `test_etf_rotation_engine.py`：动量计算逻辑测试
- `test_imports.py`：模块导入验证
- `test_notifier.py`：消息推送功能测试

## 开发

### 代码检查

```bash
ruff check src/
```

### 依赖管理

核心依赖在 `pyproject.toml` 中定义：
- backtrader >= 1.9.78
- pandas >= 1.5.0
- numpy >= 1.21.0
- matplotlib >= 3.5.0

WebUI 可选依赖：
- streamlit >= 1.28.0
- plotly >= 5.18.0

## License

MIT
