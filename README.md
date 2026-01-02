# ETF 轮动策略回测系统

基于 Backtrader + miniQMT(xtquant) 的 ETF 轮动策略本地回测框架。

## 项目结构

```
quant/
├── src/
│   ├── backtest/            # 回测核心代码
│   ├── joinquant/           # JoinQuant 原始策略（参考）
│   └── miniqmt/             # miniQMT 数据工具
├── webui/                   # Streamlit WebUI
├── scripts/                 # 辅助脚本
└── docs/                    # 文档
```

## 快速开始

### 安装依赖

```bash
pip install -r requirements.txt
```

### 运行回测

```bash
cd src/backtest
python run_backtest.py
```

### 分钟级别回测

```bash
python run_backtest.py --period 1m --trade-time 14:20
```

### WebUI

```bash
pip install -r requirements.txt
streamlit run webui/backtest_app.py
```

## 策略说明

- 动量得分 = 年化收益率 x R²
- 近 3 日单日跌幅过滤
- 固定止损 + ATR 动态止损

详见 `docs/backtest_summary.md`。
