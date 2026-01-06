# ETF 轮动策略回测（本地 Backtrader）

这个项目的回测会在运行时生成 JoinQuant 风格的回测摘要与图表。

## 运行回测

推荐先执行 `pip install -e .`，然后直接运行：

```bash
quant-backtest
```

兼容旧入口（仍可用）：

```bash
cd src/backtest
python run_backtest.py
```

默认：
- 回测区间：`2024-01-01 ~ 2024-12-31`
- ETF 池：`159915.XSHE / 518880.XSHG / 513100.XSHG / 511220.XSHG`
- 基准：`513100.XSHG`
- 数据源：`xtquant`（miniQMT）
- 输出目录：`docs/output/`

支持分钟级别回测（信号用“日线”，执行用“分钟线”，对齐 JoinQuant 的 `attribute_history('1d') + get_price('1m')` 思路）：

```bash
quant-backtest --period 1m --trade-time 14:20
```

提示：
- 分钟级别仍然需要日线历史来计算动量得分（至少 10 个交易日才会开始有信号），区间太短会出现“无日度收益序列”的提示。
- 某些标的/周期可能需要更高的行情权限；如果分钟数据为空，先用 `qmt-probe`（或 `src/miniqmt/qmt_probe_capabilities.py`）验证周期支持情况。

如果想用本地 CSV（离线/可复现，脚本已挪到 `scripts/`）：

```bash
python scripts/backtest_download_data.py
python scripts/backtest_run_csv.py
```

## 输出内容（参考 JoinQuant）

运行后会生成：
- `docs/output/backtest_report.md`：指标汇总（累计/年化收益、夏普、最大回撤、胜率、Alpha/Beta/IR 等）+ 图表
- `docs/output/equity_drawdown.png`：策略 vs 基准的权益曲线与回撤曲线
- `docs/output/daily_timeseries.csv`：日度明细（策略/基准曲线、日收益、回撤等）

注：图表依赖 `matplotlib`；若未安装，将只生成 markdown/csv，不输出 png。

## 数据缓存与性能

- `xtquant` 本身会把历史数据落到本地缓存；回测启动时会优先直接读取，只有缓存缺失时才触发下载（日志会打印“缓存缺失/刷新下载”）。
- 如果希望完全离线/更稳定可复现，建议走 CSV 路径：`scripts/backtest_download_data.py` + `scripts/backtest_run_csv.py`。

## WebUI

```bash
python -m pip install -e ".[webui]"
streamlit run webui/backtest_app.py
```

## 策略一致性说明

Backtrader 版策略在 `src/quant_etf_rotation/backtest/etf_rotation_strategy.py`，核心逻辑对齐 `research/joinquant/etf.py` 的默认启用部分：
- 动量得分：年化收益率 × R²（加权回归）
- 近 3 日单日跌幅过滤（`loss=0.97`）
- 短期动量过滤（默认启用）
- 固定止损 + ATR 止损（默认启用）

由于本地回测使用日线数据，JoinQuant 的“分钟级取价避免未来函数”“定时在 14:20 下单”等细节无法 1:1 复刻（Backtrader 默认在下一根 bar 成交）。
