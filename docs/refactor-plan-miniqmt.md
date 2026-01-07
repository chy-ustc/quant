# miniqmt 模块重构方案

## 背景与目标

### 当前痛点
1. **代码重复**: `qmt_download.py` 和 `download_common_data.py` 功能高度重叠
2. **子进程逻辑分散**: 两个文件各自实现子进程隔离执行，维护成本高
3. **模块接口不清晰**: `__init__.py` 为空，外部需深层导入

### 目标指标
- **可维护性**: 消除重复代码，统一子进程执行逻辑
- **可用性**: 提供清晰的公共 API 导出
- **兼容性**: 保持现有 CLI 命令可用

## 范围

### 涉及模块
- `src/quant_etf_rotation/miniqmt/` (本次重构目标)

### 不改动
- `src/quant_etf_rotation/backtest/`
- `src/quant_etf_rotation/trading/`
- `webui/`

### 外部依赖
- xtquant (第三方库，通过环境变量配置)
- pandas, numpy (标准数据处理库)

## 模块概述

**路径**: `src/quant_etf_rotation/miniqmt/`
**职责**: 数据层 - xtquant 数据获取封装

## 当前文件结构

```
miniqmt/
├── __init__.py              # 空 (3行)
├── xtquant_env.py           # xtquant 环境引导 (98行)
├── data_fetcher.py          # 数据获取封装 (108行)
├── stock_analysis.py        # 技术面分析 (158行)
├── analyze_stock.py         # CLI: 单标的分析 (64行)
├── qmt_download.py          # CLI: 批量下载 (53行)
├── download_common_data.py  # CLI: 预置清单下载 (192行)
├── qmt_probe_capabilities.py # CLI: 能力探测 (198行)
└── setup_xtquant.py         # 测试脚本 (28行)
```

## 识别的问题

### 1. 代码重复 (高优先级)

**问题**: `qmt_download.py` 和 `download_common_data.py` 功能高度重叠
- 两者都实现批量下载 + 校验逻辑
- `download_common_data.py` 是 `qmt_download.py` 的超集

**方案**: 删除 `qmt_download.py`，保留 `download_common_data.py`

### 2. 子进程执行逻辑重复 (中优先级)

**问题**: 两个文件都有类似的子进程隔离执行逻辑
- `qmt_probe_capabilities.py:_try_download_and_read()`
- `download_common_data.py:_run_xtdata_call()`

**方案**: 提取公共函数到 `xtquant_env.py`

### 3. 模块导出缺失 (低优先级)

**问题**: `__init__.py` 为空，外部使用需要深层导入

**方案**: 在 `__init__.py` 导出核心类

### 4. CLI 入口分散 (低优先级)

**问题**: 4 个独立 CLI 脚本，用户难以发现

**方案**: 暂不整合，保持现状（各脚本职责清晰）

## 重构计划

### 步骤 1: 删除冗余文件

删除 `qmt_download.py`，其功能已被 `download_common_data.py` 覆盖。

### 步骤 2: 提取子进程执行公共函数

在 `xtquant_env.py` 添加:

```python
def run_xtdata_snippet(snippet: str, timeout_s: int = 120) -> tuple[bool, str]:
    """
    在子进程中执行 xtdata 相关代码片段，返回 (成功, 消息)。
    用于隔离执行，避免某些接口卡死导致主进程挂住。
    """
    ...
```

### 步骤 3: 更新调用方

- `download_common_data.py`: 使用 `run_xtdata_snippet`
- `qmt_probe_capabilities.py`: 使用 `run_xtdata_snippet`

### 步骤 4: 完善模块导出

更新 `__init__.py`:

```python
from .data_fetcher import DataFetcher, RealtimeTick
from .stock_analysis import AnalysisResult, analyze_ohlcv
from .xtquant_env import SnippetResult, ensure_xtquant, import_xtdata, run_xtdata_snippet

__all__ = [
    "DataFetcher",
    "RealtimeTick",
    "AnalysisResult",
    "analyze_ohlcv",
    "ensure_xtquant",
    "import_xtdata",
    "run_xtdata_snippet",
    "SnippetResult",
]
```

## 预期收益

| 指标 | 修改前 | 修改后 |
|------|--------|--------|
| 文件数 | 9 | 8 |
| 重复代码块 | 2 | 0 |
| 公共 API | 0 | 8 |

## 兼容性与迁移

### CLI 命令策略

当前 `pyproject.toml` 注册了两个下载命令：
- `qmt-download` → `qmt_download:main` (简化版)
- `qmt-download-common` → `download_common_data:main` (完整版)

**策略**: 保留 `qmt-download`（简化版）以兼容位置参数；`qmt-download-common` 提供完整版参数
- `qmt-download` → `qmt_download:main`（兼容 `qmt-download 000001.SZ --period 1d`）
- `qmt-download-common` → `download_common_data:main`（使用 `--preset/--file/--extras` 等扩展能力）

### 子进程函数设计修订

Codex 指出当前 snippet 使用相对导入会在 `python -c` 下失败。

**修订**: `run_xtdata_snippet` 返回结构化结果：

```python
@dataclass(frozen=True)
class SnippetResult:
    success: bool
    returncode: int
    stdout: str
    stderr: str
    elapsed_s: float
```

调用方根据 `returncode` 判断语义（如 `returncode==2` 表示"读为空"）。

### 模块导出策略

Codex 建议考虑 lazy export 避免导入时加载 pandas/numpy。

**决定**: 暂不实现 lazy export，保持简单导出。理由：
- miniqmt 模块本身就依赖 pandas/numpy
- 调用方通常也需要这些库

### 迁移步骤

1. 更新 `pyproject.toml`，将 `qmt-download` 指向 `qmt_download:main`
2. 保留/新增 `qmt_download.py`
3. 重新安装包: `pip install -e .`

### 回滚方案

- 如需回滚，恢复 `qmt_download.py` 文件并还原 `pyproject.toml`

## 风险评估

| 风险 | 级别 | 缓解措施 |
|------|------|----------|
| `qmt-download` CLI 不可用 | 低 | 更新 pyproject.toml 保持命令可用 |
| 子进程函数签名变更 | 低 | 保持兼容的函数签名 |

## 测试与验证

### 单元测试
- `tests/test_data_fetcher.py` - 已存在
- `tests/test_xtquant_env.py` - 已存在

### 验证清单

- [ ] `ruff check src/` 通过
- [ ] `pytest tests/` 通过
- [ ] `python -c "from quant_etf_rotation.miniqmt import DataFetcher"` 成功
