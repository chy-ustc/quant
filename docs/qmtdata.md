# qmtdata（miniQMT/xtquant 行情落盘规范）

目标：把 miniQMT/xtquant 本地缓存的行情，导出成可复用的离线数据文件，并记录“当前已有范围/仍缺什么”。

## 数据目录结构

根目录（你现在用的是 `F:\stockdata\qmtdata`）：

- `1m/<YEAR>/<vendor_code>_<YEAR>.csv`
  - 例：`1m/2025/sh513100_2025.csv`
  - `vendor_code` 规则：
    - `513100.SH` → `sh513100`
    - `159915.SZ` → `sz159915`
- `_meta/schema.json`：固定 schema/时区说明
- `_meta/runs.jsonl`：每次导出运行参数日志（便于追溯）
- `_meta/plan.csv`：本次运行生成的任务计划（每个 code×year 的状态）
- `_meta/coverage_latest.csv`：最新覆盖情况汇总（每个 code×year 一行）
- `_meta/failures.csv`：失败/无权限/返回空数据等记录

## CSV Schema

- 编码：默认 `utf-8`
- 时区：北京时间（Asia/Shanghai）
- 表头与列：
  - `datetime`（分钟时间戳）
  - `open,high,low,close`
  - `volume,amount`

## 1m 数据范围（重要）

miniQMT/xtquant 的分钟数据可用范围取决于你的客户端版本/权限。

在本机环境实测（2026-01-03）：
- `513100.SH` / `600000.SH`：`2024` 年窗口返回 `bars=0`
- 同样代码在 `2025` 年窗口可正常返回分钟 K 线

因此目前可以认为：**1m 只能覆盖最近约 1 年（当前落在 2025 年）**。
后续若权限升级或时间推进，这个“可用起点”可能会滚动变化。

## 导出脚本

脚本：`scripts/qmt_export_1m_to_csv.py`

常用参数：
- `--out-dir`：导出根目录（默认 `F:\stockdata\qmtdata`）
- `--start/--end`：导出日期范围（YYYYMMDD）
- `--sectors`：从板块取代码（不传时：如果没给 `--codes` 则默认用“沪深A股/上证ETF/深证ETF”；如果给了 `--codes` 则默认不跑板块，避免误全市场）
- `--codes`：显式指定代码（会与 sectors 合并）
- `--batch-count/--batch-index`：分批跑（把 codes 均分成 N 份）
- `--plan-only`：只生成 `_meta/plan.csv`，不下载导出
- `--overwrite`：覆盖重导
- `--resume`：存在 CSV 时尝试从末尾追加（适合“每日补齐”）

### 推荐流程（先计划，再分批跑）

1) 先生成计划（不执行）：

```powershell
python scripts/qmt_export_1m_to_csv.py --start 20250101 --end 20251231 --out-dir "F:\stockdata\qmtdata" --plan-only
```

2) 分批跑（示例：分 20 批，先跑第 1 批）：

```powershell
python scripts/qmt_export_1m_to_csv.py --start 20250101 --end 20251231 --out-dir "F:\stockdata\qmtdata" --batch-count 20 --batch-index 1
```

3) 每天补齐（增量）：

```powershell
python scripts/qmt_export_1m_to_csv.py --start 20250101 --end 20251231 --out-dir "F:\stockdata\qmtdata" --resume
```

导出完成后查看：
- `_meta/coverage_latest.csv`：你目前已经落盘的 code×year 覆盖范围
- `_meta/failures.csv`：哪些代码没有数据/权限不足/请求失败（需要补源或跳过）

## 每日增量更新

脚本：`scripts/qmt_update_1m_daily.py`

建议在交易日收盘后跑一次（它只回溯最近 N 天窗口并追加，不会每天重拉全年）：

```powershell
python scripts/qmt_update_1m_daily.py --out-dir "F:\stockdata\qmtdata" --days-back 7
```

分批跑（示例：分 10 批的第 1 批）：

```powershell
python scripts/qmt_update_1m_daily.py --out-dir "F:\stockdata\qmtdata" --days-back 7 --batch-count 10 --batch-index 1
```
