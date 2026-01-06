# ETF 轮动：模拟/实盘（miniQMT/xtquant）

本项目的策略分为两层：

- **信号层（可复用）**：`src/quant_etf_rotation/backtest/etf_rotation_engine.py`
- **执行层**
  - 回测：`Backtrader`（`src/quant_etf_rotation/backtest/`）
  - 模拟/实盘：`miniQMT/xtquant`（`src/quant_etf_rotation/trading/run_trading.py`）

## 运行方式

推荐先执行 `pip install -e .`，然后直接使用 `quant-trading ...`；未安装时也可用 `python src/trading/run_trading.py ...`（兼容入口）。

### 前置条件（Python 版本）

miniQMT 的 `xtquant` 通常只提供到 **Python 3.11**（`cp311`）的二进制扩展；如果你用的是 Python 3.12+，会在导入 `xtquant` 时失败（`IPythonApiClient` 找不到）。
建议用 Python 3.11 创建 venv 后再运行本文命令。

### 1) 只计算信号（不下单）

```bash
quant-trading signal
```

如需在指定时间点出信号（并可配合通知推送），加 `--wait --trade-time`：

```bash
quant-trading signal --wait --trade-time 14:20
```

如需“当日盘中信号”（对齐 JoinQuant：用前 1 分钟收盘价作为今日日K close），加 `--signal-mode jq`（默认就是它）：

```bash
quant-trading signal --wait --trade-time 14:20 --signal-mode jq
```

### 2) 查询资金与持仓

```bash
quant-trading status --userdata D:\...\userdata_mini --account 1000000365
```

### 3) 按信号调仓（默认 dry-run）

```bash
quant-trading rebalance --userdata D:\...\userdata_mini --account 1000000365
```

如需真正发送委托，需要显式加 `--place-orders`：

```bash
quant-trading rebalance --userdata D:\...\userdata_mini --account 1000000365 --place-orders
```

## 通知推送（推荐）

你可以配置 Webhook，把“信号/调仓/下单”结果推送到手机上（企业微信/钉钉/飞书群机器人都支持）。

如果你不想建群、只想点对点发给自己：企业微信“群机器人 Webhook”做不到（它只能发到群）。
这时请用 **企业微信自建应用（应用消息）**，本项目也支持（`--notify-format wecom_app`）。

命令行参数：

- `--notify-webhook <URL>`
- `--notify-format wecom|wecom_app|dingtalk|feishu|generic`

也可用环境变量（更适合放到计划任务里）：

- `TRADING_NOTIFY_WEBHOOK_URL`
- `TRADING_NOTIFY_WEBHOOK_FORMAT`（默认 `wecom`）

示例：

```bash
set TRADING_NOTIFY_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...
quant-trading signal --wait --trade-time 14:20
```

### 企业微信点对点（自建应用）配置步骤

1) 登录企业微信管理后台 →「应用管理」→「自建」→「创建应用」  
2) 设置“可见范围”包含你自己（否则收不到）  
3) 记录应用的 `AgentId` 和 `Secret`  
4) 获取你自己的 `userid`（管理后台通讯录成员里通常可见“帐号/用户ID”）

然后在运行机器上配置环境变量（推荐，不把 Secret 写进命令行）：

```bash
set TRADING_NOTIFY_WEBHOOK_FORMAT=wecom_app
set WECOM_CORP_ID=wwxxxxxxxxxxxxxx
set WECOM_CORP_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
set WECOM_AGENT_ID=1000002
set WECOM_TO_USER=your_userid
quant-trading signal --wait --trade-time 14:20
```

## 定时运行配置

### 方案一：Windows 任务计划程序（推荐）

每天 14:20 自动运行信号计算并推送到微信。

**1) 创建批处理脚本 `auto-signal.bat`：**

```batch
@echo off
chcp 65001 >nul
cd /d D:\howiecheng\quant
quant-trading signal >> logs\signal.log 2>&1
```

**2) 创建任务计划：**

```powershell
schtasks /create /tn "ETF轮动信号" /tr "D:\howiecheng\quant\auto-signal.bat" /sc daily /st 14:20 /f
```

**3) 防止电脑休眠：**

Windows 设置 → 电源 → 睡眠 → 改为"从不"

**4) 查看/删除任务：**

```powershell
schtasks /query /tn "ETF轮动信号"
schtasks /delete /tn "ETF轮动信号" /f
```

**5)（可选）动态止损定时任务（推荐）**

止损检查建议盘中每 1~5 分钟跑一次（默认 dry-run；设置环境变量 `STOPLOSS_PLACE_ORDERS=1` 才会真正卖出）。

```powershell
schtasks /create /tn "ETF轮动止损" /tr "D:\howiecheng\quant\auto-stoploss.bat" /sc daily /st 09:35 /ri 5 /du 05:30 /f
```

### 方案二：手动等待模式

脚本启动后自动等待到指定时间执行：

```bash
quant-trading signal --wait --trade-time 14:20
```

## 关键参数

- `--trade-time HH:MM`：调仓时刻（配合 `--wait` 可等待到该时刻再执行）
- `--pool ...`：ETF 池（支持 JoinQuant 代码 `*.XSHG/*.XSHE` 或 xtquant 代码 `*.SH/*.SZ`）
- `--price-type latest|fix`：委托报价方式
