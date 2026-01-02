# ETF收益率稳定性轮动策略技术文档

> **策略名称**：ETF收益率稳定性轮动策略（带短期动量过滤和ATR动态止损）
> **策略作者**：屌丝逆袭量化
> **优化时间**：2025-12-30
> **版本说明**：修复未来函数版本

---

## 目录

1. [策略概述](#1-策略概述)
2. [策略参数配置](#2-策略参数配置)
3. [ETF池配置](#3-etf池配置)
4. [核心算法详解](#4-核心算法详解)
5. [技术指标计算](#5-技术指标计算)
6. [风险控制机制](#6-风险控制机制)
7. [交易执行逻辑](#7-交易执行逻辑)
8. [代码结构与函数说明](#8-代码结构与函数说明)
9. [策略优缺点分析](#9-策略优缺点分析)
10. [优化建议](#10-优化建议)
11. [附录](#11-附录)

---

## 1. 策略概述

### 1.1 策略简介

本策略是一个基于**动量因子**的ETF轮动策略，核心思想是在多个不同类别的ETF之间进行动态轮换，选择趋势最强且最稳定的ETF进行持有。策略结合了多种技术指标过滤和ATR动态止损机制，以实现风险可控的资产配置。

### 1.2 策略特点

| 特点 | 描述 |
|------|------|
| **多资产轮动** | 覆盖国内股票、海外股票、黄金、债券四大类资产 |
| **动量选股** | 基于加权线性回归计算动量得分，选择趋势最强的ETF |
| **动态止损** | 采用ATR指标进行动态止损，适应市场波动 |
| **防御机制** | 市场不佳时自动切换至货币基金ETF |
| **未来函数修复** | 使用前1分钟价格，避免未来函数问题 |

### 1.3 策略逻辑流程图

```
┌─────────────────────────────────────────────────────────────────┐
│                        策略执行流程                              │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────┐    ┌──────────┐    ┌──────────┐    ┌──────────┐  │
│  │ 09:30    │    │ 计算动量 │    │ 技术指标 │    │ 14:20    │  │
│  │ 持仓检查 │───▶│ 得分     │───▶│ 过滤     │───▶│ 轮动调仓 │  │
│  │ ATR止损  │    │          │    │          │    │          │  │
│  └──────────┘    └──────────┘    └──────────┘    └──────────┘  │
│       │                                               │         │
│       ▼                                               ▼         │
│  ┌──────────┐                                   ┌──────────┐   │
│  │ 触发止损 │                                   │ 选择最优 │   │
│  │ 立即卖出 │                                   │ ETF持有  │   │
│  └──────────┘                                   └──────────┘   │
│                                                       │         │
│                                                       ▼         │
│                                               ┌──────────────┐  │
│                                               │ 无合适标的？ │  │
│                                               │ 切换防御ETF  │  │
│                                               └──────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

### 1.4 适用场景

- **适用市场**：A股ETF市场、跨境ETF
- **适用周期**：中短期趋势交易（日线级别）
- **资金规模**：建议10万以上，以覆盖交易成本
- **风险偏好**：中等风险偏好投资者

---

## 2. 策略参数配置

### 2.1 实盘交易设置

```python
# 避免未来函数
set_option("avoid_future_data", True)
set_option("use_real_price", True)
```

### 2.2 交易成本设置

| 类型 | 买入佣金 | 卖出佣金 | 印花税 | 最低佣金 | 滑点 |
|------|----------|----------|--------|----------|------|
| 基金(fund) | 0.02% | 0.02% | 0 | 5元 | 0.01% |
| 股票(stock) | - | - | - | - | 0.3% |
| 货币基金(mmf) | 0 | 0 | 0 | 0 | - |

### 2.3 核心策略参数

#### 2.3.1 基础参数

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.lookback_days` | 25 | 动量计算回看天数 |
| `g.holdings_num` | 1 | 最大持仓数量 |
| `g.stop_loss` | 0.95 | 固定止损比例（亏损5%止损） |
| `g.loss` | 0.97 | 单日跌幅阈值（超3%排除） |
| `g.min_money` | 5000 | 最小交易金额（元） |
| `g.min_score_threshold` | 0.0 | 最低得分阈值 |
| `g.max_score_threshold` | 6.0 | 最高得分阈值（排除异常值） |

#### 2.3.2 短期动量过滤参数

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_short_momentum_filter` | True | 是否启用短期动量过滤 |
| `g.short_lookback_days` | 12 | 短期动量回看天数 |
| `g.short_momentum_threshold` | 0.0 | 短期动量阈值 |

#### 2.3.3 ATR动态止损参数

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_atr_stop_loss` | True | 是否启用ATR止损 |
| `g.atr_period` | 14 | ATR计算周期 |
| `g.atr_multiplier` | 2 | ATR倍数 |
| `g.atr_trailing_stop` | False | 是否启用跟踪止损 |
| `g.atr_exclude_defensive` | True | 防御ETF是否豁免ATR止损 |

#### 2.3.4 MA均线过滤参数（默认关闭）

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_ma_filter` | False | 是否启用MA过滤 |
| `g.ma_short_period` | 5 | 短期均线周期 |
| `g.ma_long_period` | 25 | 长期均线周期 |
| `g.ma_filter_condition` | "above" | 过滤条件（above/below） |

#### 2.3.5 RSI过滤参数（默认关闭）

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_rsi_filter` | False | 是否启用RSI过滤 |
| `g.rsi_period` | 6 | RSI计算周期 |
| `g.rsi_lookback_days` | 1 | RSI回看天数 |
| `g.rsi_threshold` | 95 | RSI超买阈值 |

#### 2.3.6 MACD过滤参数（默认关闭）

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_macd_filter` | False | 是否启用MACD过滤 |
| `g.macd_fast_period` | 12 | 快线周期 |
| `g.macd_slow_period` | 26 | 慢线周期 |
| `g.macd_signal_period` | 9 | 信号线周期 |
| `g.macd_filter_condition` | "bullish" | 过滤条件 |

#### 2.3.7 成交量过滤参数（默认关闭）

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_volume_filter` | False | 是否启用成交量过滤 |
| `g.volume_lookback_days` | 7 | 成交量回看天数 |
| `g.volume_threshold` | 2.0 | 成交量异常倍数阈值 |
| `g.volume_exclude_defensive` | True | 防御ETF是否豁免 |

#### 2.3.8 布林带过滤参数（默认关闭）

| 参数名 | 默认值 | 说明 |
|--------|--------|------|
| `g.use_bollinger_filter` | False | 是否启用布林带过滤 |
| `g.bollinger_period` | 20 | 布林带周期 |
| `g.bollinger_std` | 2.0 | 标准差倍数 |
| `g.bollinger_lookback_days` | 3 | 回看天数 |

---

## 3. ETF池配置

### 3.1 主要ETF池（当前使用）

策略默认使用4只ETF，覆盖四大类资产：

| 代码 | 名称 | 资产类别 | 特点 |
|------|------|----------|------|
| 159915.XSHE | 创业板ETF | 国内权益 | 高波动、高成长 |
| 518880.XSHG | 黄金ETF | 大宗商品 | 避险资产、抗通胀 |
| 513100.XSHG | 纳指ETF | 海外权益 | 美股科技股敞口 |
| 511220.XSHG | 城投债ETF | 债券 | 低波动、稳定收益 |

### 3.2 防御ETF

| 代码 | 名称 | 用途 |
|------|------|------|
| 511880.XSHG | 银华日利 | 货币基金ETF，市场不佳时的避风港 |

### 3.3 扩展ETF池（备选）

代码中预留了更大的ETF池 `g.etf_pool0`，包含更多资产类别：

**大宗商品ETF：**
- 518880.XSHG（黄金ETF）
- 159980.XSHE（有色金属ETF）
- 159985.XSHE（豆粕ETF）
- 501018.XSHG（南方原油）

**国际ETF：**
- 513100.XSHG（纳指ETF）
- 513500.XSHG（标普500ETF）
- 513520.XSHG（日经ETF）
- 513030.XSHG（德国DAX）
- 513080.XSHG（法国CAC40）

**香港ETF：**
- 159920.XSHE（恒生ETF）

**中国ETF：**
- 510300.XSHG（沪深300ETF）
- 510500.XSHG（中证500ETF）
- 510050.XSHG（上证50ETF）
- 159915.XSHE（创业板ETF）
- 588080.XSHG（科创50ETF）
- 更多...

**防御ETF：**
- 511010.XSHG（国债ETF）
- 511880.XSHG（银华日利）

---

## 4. 核心算法详解

### 4.1 动量得分计算

策略的核心是**加权线性回归动量得分**，计算公式如下：

```
得分 = 年化收益率 × R²（拟合优度）
```

#### 4.1.1 计算步骤

**Step 1: 获取价格数据**
```python
# 获取过去25天的收盘价
prices = attribute_history(etf, lookback, '1d', ['close'], skip_paused=True)
# 使用前1分钟价格作为当前价格（避免未来函数）
current_price = get_previous_minute_price(etf, context)
```

**Step 2: 对数价格转换**
```python
y = np.log(price_series)  # 对数价格
x = np.arange(len(y))     # 时间序列 [0, 1, 2, ..., n]
```

**Step 3: 加权线性回归**
```python
# 权重从1线性增加到2，近期数据权重更高
weights = np.linspace(1, 2, len(y))
slope, intercept = np.polyfit(x, y, 1, w=weights)
```

**Step 4: 计算年化收益率**
```python
# 斜率转换为年化收益率（假设一年250个交易日）
annualized_returns = math.exp(slope * 250) - 1
```

**Step 5: 计算R²（拟合优度）**
```python
# 加权残差平方和
ss_res = np.sum(weights * (y - (slope * x + intercept)) ** 2)
# 加权总平方和
ss_tot = np.sum(weights * (y - np.mean(y)) ** 2)
# R²值
r_squared = 1 - ss_res / ss_tot
```

**Step 6: 计算最终得分**
```python
score = annualized_returns * r_squared
```

#### 4.1.2 得分含义

| 得分范围 | 含义 |
|----------|------|
| score > 0 | 上涨趋势 |
| score < 0 | 下跌趋势 |
| R² 接近 1 | 趋势稳定 |
| R² 接近 0 | 趋势不稳定 |

**策略偏好**：高得分 = 强趋势 + 高稳定性

### 4.2 短期动量过滤

除了长期动量得分，策略还计算短期动量作为过滤条件：

```python
# 短期收益率（12天）
short_return = price_series[-1] / price_series[-(short_lookback_days + 1)] - 1

# 短期年化收益率
short_annualized = (1 + short_return) ** (250 / short_lookback_days) - 1

# 过滤条件：短期收益率 >= 0
short_momentum_pass = short_return >= g.short_momentum_threshold
```

**作用**：排除短期下跌的ETF，避免抄底失败。

### 4.3 近3日跌幅检查

策略会检查近3个交易日是否有单日大跌：

```python
day1_ratio = price_series[-1] / price_series[-2]  # 今日涨跌幅
day2_ratio = price_series[-2] / price_series[-3]  # 昨日涨跌幅
day3_ratio = price_series[-3] / price_series[-4]  # 前日涨跌幅

# 如果任一天跌幅超过3%，得分置为0
if min(day1_ratio, day2_ratio, day3_ratio) < 0.97:
    score = 0
```

**作用**：排除近期有异常大跌的ETF，避免追跌。

---

## 5. 技术指标计算

### 5.1 ATR（平均真实波幅）

ATR是衡量市场波动性的重要指标，用于动态止损。

**计算公式：**

```python
# 真实波幅 TR = max(当日最高-最低, |当日最高-昨收|, |当日最低-昨收|)
for i in range(1, len(high_prices)):
    tr1 = high_prices[i] - low_prices[i]
    tr2 = abs(high_prices[i] - close_prices[i-1])
    tr3 = abs(low_prices[i] - close_prices[i-1])
    tr_values[i] = max(tr1, tr2, tr3)

# ATR = TR的N日简单移动平均（默认14日）
for i in range(period, len(tr_values)):
    atr_values[i] = np.mean(tr_values[i-period+1:i+1])
```

### 5.2 RSI（相对强弱指数）

RSI用于判断超买超卖状态。

**计算公式：**

```python
# 计算价格变动
deltas = np.diff(prices)
gains = np.where(deltas > 0, deltas, 0)   # 上涨幅度
losses = np.where(deltas < 0, -deltas, 0)  # 下跌幅度

# 平滑移动平均
avg_gains[period] = np.mean(gains[:period])
avg_losses[period] = np.mean(losses[:period])

for i in range(period + 1, len(prices)):
    avg_gains[i] = (avg_gains[i-1] * (period - 1) + gains[i-1]) / period
    avg_losses[i] = (avg_losses[i-1] * (period - 1) + losses[i-1]) / period

# RSI = 100 - 100/(1+RS)，其中 RS = 平均涨幅/平均跌幅
rs = avg_gains[i] / avg_losses[i]
rsi = 100 - (100 / (1 + rs))
```

**过滤逻辑**：当RSI > 95且价格跌破MA5时，排除该ETF。

### 5.3 MACD（指数平滑异同移动平均线）

**计算公式：**

```python
def calculate_ema(data, period):
    ema = np.zeros_like(data)
    ema[0] = data[0]
    alpha = 2 / (period + 1)
    for i in range(1, len(data)):
        ema[i] = alpha * data[i] + (1 - alpha) * ema[i-1]
    return ema

ema_fast = calculate_ema(prices, 12)   # 快线EMA12
ema_slow = calculate_ema(prices, 26)   # 慢线EMA26
dif = ema_fast - ema_slow              # DIF线
dea = calculate_ema(dif, 9)            # DEA信号线
macd_bar = dif - dea                   # MACD柱
```

**过滤逻辑**：当DIF < DEA时（死叉），排除该ETF。

### 5.4 布林带（Bollinger Bands）

**计算公式：**

```python
for i in range(period - 1, len(prices)):
    window = prices[i-period+1:i+1]
    middle = np.mean(window)           # 中轨 = 20日均线
    std = np.std(window)               # 标准差

    middle_band[i] = middle
    upper_band[i] = middle + 2 * std   # 上轨 = 中轨 + 2倍标准差
    lower_band[i] = middle - 2 * std   # 下轨 = 中轨 - 2倍标准差
```

**过滤逻辑**：近3日曾突破上轨，且当前价格跌破MA5时，排除该ETF。

---

## 6. 风险控制机制

### 6.1 固定百分比止损

最基础的止损机制，当持仓亏损达到固定比例时触发卖出。

```python
# 止损阈值：5%
g.stop_loss = 0.95

# 止损逻辑
if current_price <= cost_price * g.stop_loss:
    # 触发止损，卖出全部持仓
    smart_order_target_value(security, 0, context)
```

| 参数 | 值 | 说明 |
|------|-----|------|
| 止损比例 | 5% | 亏损5%时触发 |
| 执行时间 | 14:20 | 每日轮动交易时检查 |

### 6.2 ATR动态止损（核心创新）

ATR动态止损是本策略的核心风控机制，根据市场波动性动态调整止损距离。

#### 6.2.1 两种止损模式

**模式一：固定止损（默认）**
```python
g.atr_trailing_stop = False
atr_stop_price = cost_price - g.atr_multiplier * current_atr
```

**模式二：跟踪止损**
```python
g.atr_trailing_stop = True
atr_stop_price = position_high - g.atr_multiplier * current_atr
```

#### 6.2.2 ATR止损示意图

```
固定止损模式：
价格 ▲
     │     ╱╲    ╱╲
     │    ╱  ╲  ╱  ╲
     │───●────╲╱────────  ← 成本价
     │   │
     │   │  2×ATR
     │   │
     │───┴────────────────  ← 止损价 = 成本价 - 2×ATR
     └─────────────────────▶ 时间

跟踪止损模式：
价格 ▲
     │         ●最高价
     │        ╱│╲
     │       ╱ │ ╲
     │      ╱  │2×ATR
     │     ╱   │  ╲
     │────●────┴───╳止损触发
     │   成本价
     └─────────────────────▶ 时间
```

#### 6.2.3 ATR止损优势

| 优势 | 说明 |
|------|------|
| 适应波动 | 高波动时止损宽松，低波动时止损收紧 |
| 避免震荡出局 | 不会因正常波动被止损 |
| 保护利润 | 跟踪模式可锁定浮盈 |

### 6.3 防御模式

当市场整体不佳，所有ETF得分都不满足条件时，策略自动切换到防御模式。

```python
# 检查是否有合适的ETF
if ranked_etfs and ranked_etfs[0]['score'] >= g.min_score_threshold:
    target_etf = ranked_etfs[0]['etf']  # 选择得分最高的ETF
else:
    # 进入防御模式
    if is_defensive_etf_available(context):
        target_etf = g.defensive_etf  # 切换到货币基金ETF
    else:
        target_etf = None  # 空仓
```

**防御ETF特点**：
- 511880.XSHG（银华日利）是货币基金ETF
- 年化收益约2-3%，波动极小
- 可T+0交易，流动性好

---

## 7. 交易执行逻辑

### 7.1 交易时间安排

| 时间 | 函数 | 功能 |
|------|------|------|
| 09:30 | `check_positions` | 检查持仓状态 |
| 09:30 | `check_atr_stop_loss` | ATR止损检查 |
| 14:20 | `etf_trade` | 主交易（轮动调仓） |

### 7.2 智能下单函数

`smart_order_target_value` 函数包含多重检查机制：

```python
def smart_order_target_value(security, target_value, context):
    # 1. 停牌检查
    if current_data[security].paused:
        return False

    # 2. 涨跌停检查
    if current_price >= current_data[security].high_limit:
        return False  # 涨停不买
    if current_price <= current_data[security].low_limit:
        return False  # 跌停不卖

    # 3. 最小交易金额检查
    if 0 < trade_value < g.min_money:
        return False

    # 4. T+1限制检查
    if amount_diff < 0:
        closeable_amount = position.closeable_amount
        if closeable_amount == 0:
            return False  # 当天买入不可卖

    # 5. 执行下单
    order_result = order(security, amount_diff)
```

### 7.3 轮动调仓流程

```
┌─────────────────────────────────────────────────────────────┐
│                    每日14:20执行                             │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  Step 1: 计算所有ETF的动量得分                               │
│     ↓                                                       │
│  Step 2: 应用各种过滤条件                                    │
│     ↓                                                       │
│  Step 3: 按得分排序，选择最优ETF                             │
│     ↓                                                       │
│  Step 4: 检查固定百分比止损                                  │
│     ↓                                                       │
│  Step 5: 卖出不在目标列表的持仓                              │
│     ↓                                                       │
│  Step 6: 买入目标ETF（全仓）                                 │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### 7.4 未来函数修复

策略特别注意避免未来函数问题：

```python
def get_previous_minute_price(security, context):
    """
    获取前1分钟的价格，避免未来函数
    """
    end_time = context.current_dt
    start_time = end_time - timedelta(minutes=2)

    minute_data = get_price(
        security,
        start_date=start_time,
        end_date=end_time,
        frequency='1m',
        fields=['close']
    )

    # 返回前1分钟的收盘价（倒数第二根K线）
    return minute_data['close'].iloc[-2]
```

**为什么需要修复？**
- 当前分钟的K线可能未完成
- 使用当前价格会导致回测结果失真
- 实盘中无法获取"未来"价格

---

## 8. 代码结构与函数说明

### 8.1 代码模块划分

```
etf.py
├── 初始化模块
│   └── initialize()           # 策略初始化
│
├── 价格获取模块
│   ├── get_previous_minute_price()   # 获取前1分钟价格
│   └── get_previous_minute_volume()  # 获取前1分钟成交量
│
├── 技术指标模块
│   ├── calculate_atr()        # ATR计算
│   ├── calculate_rsi()        # RSI计算
│   ├── calculate_macd()       # MACD计算
│   └── calculate_bollinger_bands()  # 布林带计算
│
├── 过滤模块
│   ├── check_bollinger_filter()  # 布林带过滤
│   └── check_volume_anomaly()    # 成交量异常检查
│
├── 核心计算模块
│   └── calculate_momentum_metrics()  # 动量得分计算
│
├── 持仓管理模块
│   ├── check_positions()      # 持仓检查
│   ├── check_atr_stop_loss()  # ATR止损检查
│   └── get_security_name()    # 获取证券名称
│
├── 交易执行模块
│   ├── smart_order_target_value()    # 智能下单
│   ├── is_defensive_etf_available()  # 防御ETF可用性检查
│   └── get_ranked_etfs()             # 获取排名ETF
│
└── 主交易模块
    ├── etf_trade()            # ETF轮动交易主函数
    └── trade()                # 兼容性函数
```

### 8.2 核心函数详解

#### 8.2.1 initialize(context)

**功能**：策略初始化，设置所有参数

**调用时机**：策略启动时调用一次

**主要操作**：
- 设置交易成本和滑点
- 定义ETF池
- 初始化策略参数
- 注册定时任务

#### 8.2.2 calculate_momentum_metrics(etf, context)

**功能**：计算ETF的动量得分和各项指标

**返回值**：字典，包含以下字段

| 字段 | 类型 | 说明 |
|------|------|------|
| etf | str | ETF代码 |
| score | float | 动量得分 |
| annualized_returns | float | 年化收益率 |
| r_squared | float | R²拟合优度 |
| current_price | float | 当前价格 |
| short_return | float | 短期收益率 |
| short_momentum_pass | bool | 短期动量是否通过 |
| ma5, ma25 | float | 均线值 |
| rsi_filter_pass | bool | RSI过滤是否通过 |
| macd_filter_pass | bool | MACD过滤是否通过 |
| volume_filter_pass | bool | 成交量过滤是否通过 |
| bollinger_filter_pass | bool | 布林带过滤是否通过 |

#### 8.2.3 etf_trade(context)

**功能**：ETF轮动交易主函数

**调用时机**：每日14:20

**执行流程**：
1. 调用 `get_ranked_etfs()` 获取排名
2. 输出分析日志
3. 选择目标ETF或进入防御模式
4. 执行固定百分比止损
5. 卖出非目标持仓
6. 买入目标ETF

### 8.3 全局变量说明

| 变量 | 类型 | 说明 |
|------|------|------|
| `g.etf_pool` | list | ETF池列表 |
| `g.positions` | dict | 持仓记录 |
| `g.position_highs` | dict | 持仓最高价记录 |
| `g.position_stop_prices` | dict | ATR止损价记录 |
| `g.defensive_etf` | str | 防御ETF代码 |

---

## 9. 策略优缺点分析

### 9.1 优点

| 优点 | 说明 |
|------|------|
| **资产分散** | 覆盖国内股票、海外股票、黄金、债券四大类资产 |
| **动态止损** | ATR止损适应市场波动，避免被正常震荡止损 |
| **防御机制** | 市场不佳时自动切换货币基金，保护本金 |
| **趋势跟踪** | 选择趋势强且稳定的资产，顺势而为 |
| **代码规范** | 修复了未来函数问题，回测结果更可靠 |
| **可扩展性** | 预留多种技术指标过滤器，可灵活开启 |

### 9.2 缺点与风险

| 缺点 | 说明 | 应对建议 |
|------|------|----------|
| **单一持仓** | holdings_num=1，集中度高 | 可增加持仓数量分散风险 |
| **轮动频繁** | 可能产生较多交易成本 | 增加换仓阈值 |
| **趋势反转** | 动量策略在趋势反转时可能亏损 | 结合其他指标确认 |
| **参数敏感** | 25天回看期等参数需要验证 | 进行参数敏感性分析 |
| **滑点影响** | 实盘滑点可能大于回测设置 | 保守估计滑点 |

---

## 10. 优化建议

### 10.1 参数优化方向

#### 10.1.1 回看周期优化

```python
# 建议测试范围
lookback_days_range = [15, 20, 25, 30, 35]
short_lookback_range = [5, 8, 12, 15, 20]
```

#### 10.1.2 ATR参数优化

```python
# ATR周期
atr_period_range = [10, 14, 20]

# ATR倍数
atr_multiplier_range = [1.5, 2.0, 2.5, 3.0]
```

### 10.2 策略改进建议

#### 10.2.1 增加持仓分散

```python
# 当前：单一持仓
g.holdings_num = 1

# 建议：持有2-3只ETF分散风险
g.holdings_num = 2
```

#### 10.2.2 增加换仓阈值

```python
# 只有当新ETF得分显著高于当前持仓时才换仓
score_diff_threshold = 0.1  # 得分差异阈值
```

#### 10.2.3 启用可选过滤器

```python
# 建议开启MA过滤，确认趋势
g.use_ma_filter = True
g.ma_filter_condition = "above"  # MA5 > MA25

# 建议开启RSI过滤，避免追高
g.use_rsi_filter = True
g.rsi_threshold = 90
```

### 10.3 回测建议

#### 10.3.1 回测时间段

建议在以下市场环境中分别测试：

| 市场环境 | 时间段示例 | 测试目的 |
|----------|------------|----------|
| 牛市 | 2019-2021 | 验证趋势跟踪能力 |
| 熊市 | 2022 | 验证防御机制 |
| 震荡市 | 2023-2024 | 验证轮动效果 |

#### 10.3.2 关键指标

| 指标 | 说明 | 参考值 |
|------|------|--------|
| 年化收益率 | 策略年化收益 | > 15% |
| 最大回撤 | 最大亏损幅度 | < 15% |
| 夏普比率 | 风险调整收益 | > 1.0 |
| 换手率 | 交易频率 | 适中 |
| 胜率 | 盈利交易占比 | > 50% |

---

## 11. 附录

### 11.1 ETF代码对照表

| 代码 | 名称 | 类型 |
|------|------|------|
| 159915.XSHE | 创业板ETF | 国内权益 |
| 518880.XSHG | 黄金ETF | 大宗商品 |
| 513100.XSHG | 纳指ETF | 海外权益 |
| 511220.XSHG | 城投债ETF | 债券 |
| 511880.XSHG | 银华日利 | 货币基金 |

### 11.2 日志符号说明

| 符号 | 含义 |
|------|------|
| 🎯 | 选择目标ETF |
| 🛡️ | 进入防御模式 |
| 💤 | 进入空仓模式 |
| 📥 | 买入操作 |
| 📤 | 卖出操作 |
| 🚨 | 止损触发 |
| ⚠️ | 警告信息 |
| ⛔ | 过滤排除 |
| 📊 | 持仓/指标信息 |
| 📉 | 动量不足 |
| 📈 | 布林带信息 |

### 11.3 版本历史

| 版本 | 日期 | 更新内容 |
|------|------|----------|
| v1.0 | 2025-12-30 | 初始版本，修复未来函数问题 |

---

## 12. 免责声明

本文档仅供学习和研究使用，不构成任何投资建议。量化策略存在风险，历史回测结果不代表未来收益。投资者应根据自身风险承受能力谨慎决策。

---

*文档生成时间：2026-01-02*
