#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
每日增量更新：把最近 N 天的 1m 行情追加到本地 CSV，并更新 _meta/coverage_latest.csv。

默认策略：
- 代码清单来自 out_dir/_meta/coverage_latest.csv（也就是你已落盘过的全部标的）
- 只拉取最近 N 天窗口（默认 7 天），避免每天全量重拉全年

示例：
  # 默认：更新最近 7 天（建议收盘后跑）
  python scripts/qmt_update_1m_daily.py --out-dir "F:\\stockdata\\qmtdata"

  # 只更新最近 2 天
  python scripts/qmt_update_1m_daily.py --out-dir "F:\\stockdata\\qmtdata" --days-back 2

  # 分 10 批跑第 1 批（避免单进程太久）
  python scripts/qmt_update_1m_daily.py --out-dir "F:\\stockdata\\qmtdata" --days-back 7 --batch-count 10 --batch-index 1
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from qmt_export_1m_to_csv import (  # noqa: E402
    _append_jsonl,
    _iter_year_ranges,
    _meta_dir,
    _normalize_yyyymmdd,
    _read_csv_latest,
    _read_last_timestamp,
    _vendor_code_for_filename,
    _write_csv_latest,
    export_code_year,
)
from quant_etf_rotation.miniqmt.xtquant_env import import_xtdata  # noqa: E402

xtdata = None


def _yyyymmdd(d: date) -> str:
    return d.strftime("%Y%m%d")


def _split_batch(codes: list[str], batch_count: int, batch_index: int) -> list[str]:
    n = int(batch_count)
    i = int(batch_index)
    if n <= 0:
        return codes
    if i <= 0 or i > n:
        raise ValueError("--batch-index 必须在 1..--batch-count 范围内")
    chunk = (len(codes) + n - 1) // n
    s = (i - 1) * chunk
    e = min(len(codes), i * chunk)
    return codes[s:e]


def _load_codes_from_coverage(coverage_path: Path) -> list[str]:
    if not coverage_path.exists():
        return []
    df = pd.read_csv(coverage_path)
    if "code" not in df.columns:
        return []
    codes = sorted({str(x).strip() for x in df["code"].dropna().tolist() if str(x).strip()})
    return codes


def _probe_last_trade_day(probe_code: str) -> str:
    try:
        xtdata.download_history_data(probe_code, "1d", start_time="")
        d = xtdata.get_market_data(stock_list=[probe_code], period="1d", count=1, field_list=["close"])
        if not d or "close" not in d:
            return _yyyymmdd(date.today())
        cols = list(d["close"].columns)
        if not cols:
            return _yyyymmdd(date.today())
        s = "".join([c for c in str(cols[-1]) if c.isdigit()])[:8]
        return s if len(s) == 8 else _yyyymmdd(date.today())
    except Exception:
        return _yyyymmdd(date.today())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=r"F:\stockdata\qmtdata", help="数据根目录")
    parser.add_argument("--days-back", type=int, default=7, help="回溯天数（用自然日窗口覆盖交易日缺口）")
    parser.add_argument("--end", default="", help="结束日期 YYYYMMDD（默认今天）")
    parser.add_argument("--encoding", default="utf-8", help="CSV 编码（需与导出脚本一致）")
    parser.add_argument("--batch-count", type=int, default=0, help="把 codes 均分成 N 份")
    parser.add_argument("--batch-index", type=int, default=0, help="当前批次索引（1..N）")
    parser.add_argument("--limit", type=int, default=0, help="只更新前 N 个标的（测试用）")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    meta = _meta_dir(out_dir)
    coverage_path = meta / "coverage_latest.csv"
    failures_path = meta / "failures.csv"

    global xtdata
    xtdata = import_xtdata()
    xtdata.enable_hello = False
    xtdata.connect()

    codes = _load_codes_from_coverage(coverage_path)
    if not codes:
        raise RuntimeError(f"未找到 {coverage_path}，请先跑一次全量导出生成 coverage_latest.csv")

    end_day = _normalize_yyyymmdd(args.end) if args.end else ""
    if not end_day:
        probe_code = "513100.SH" if "513100.SH" in codes else codes[0]
        end_day = _probe_last_trade_day(probe_code)

    end_d = datetime.strptime(end_day, "%Y%m%d").date()
    start_d = end_d - timedelta(days=max(1, int(args.days_back)))
    start_day = _yyyymmdd(start_d)

    codes = _split_batch(codes, batch_count=int(args.batch_count or 0), batch_index=int(args.batch_index or 0))
    if args.limit and args.limit > 0:
        codes = codes[: int(args.limit)]

    print(f"[INFO] out_dir: {out_dir}")
    print(f"[INFO] range: {start_day}~{end_day} (days_back={args.days_back})")
    print(f"[INFO] codes: {len(codes)}")

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    _append_jsonl(
        meta / "runs.jsonl",
        {
            "run_id": run_id,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "run_type": "daily_update",
            "xtdata_dir": str(xtdata.get_data_dir()),
            "out_dir": str(out_dir),
            "period": "1m",
            "start": start_day,
            "end": end_day,
            "days_back": int(args.days_back),
            "codes_count": len(codes),
            "batch_count": int(args.batch_count or 0),
            "batch_index": int(args.batch_index or 0),
        },
    )

    coverage = _read_csv_latest(coverage_path, key_cols=["code", "year"])

    ok = 0
    empty = 0
    fail = 0
    t0 = time.time()

    year_ranges = _iter_year_ranges(start_day=start_day, end_day=end_day)
    for code in codes:
        for year, ys, ye in year_ranges:
            out_path = out_dir / "1m" / str(year) / f"{_vendor_code_for_filename(code)}_{year}.csv"
            last_ts = _read_last_timestamp(out_path, encoding=str(args.encoding)) if out_path.exists() else None
            # 若已有数据且已覆盖到 ye，则跳过
            if last_ts:
                last_day = "".join([c for c in last_ts if c.isdigit()])[:8]
                if last_day and last_day >= ye:
                    continue

            try:
                r = export_code_year(
                    code=code,
                    year=year,
                    start_day=ys,
                    end_day=ye,
                    out_dir=out_dir,
                    overwrite=False,
                    resume=True,
                    encoding=str(args.encoding),
                    fields=["time", "open", "high", "low", "close", "volume", "amount"],
                )
                if r is None:
                    empty += 1
                    if empty <= 3:
                        print(f"[EMPTY] {code} {year}")
                    try:
                        if not failures_path.exists():
                            failures_path.write_text("ts,code,year,start_day,end_day,error\n", encoding="utf-8")
                        with failures_path.open("a", encoding="utf-8") as f:
                            f.write(
                                f"{datetime.now().isoformat(timespec='seconds')},{code},{year},{ys},{ye},empty_or_no_permission\n"
                            )
                    except Exception:
                        pass
                    continue

                ok += 1
                prev = coverage.get((code, year), {}) if isinstance(coverage, dict) else {}
                prev_min = str(prev.get("min_dt", "") or "")
                prev_max = str(prev.get("max_dt", "") or "")
                prev_rows = int(prev.get("rows", 0) or 0) if str(prev.get("rows", "") or "").strip() else 0

                min_dt = prev_min or r.min_dt
                max_dt = r.max_dt
                if prev_max and prev_max > max_dt:
                    max_dt = prev_max

                coverage[(code, year)] = {
                    "code": code,
                    "year": year,
                    "path": str(r.out_path),
                    "start_day": str(prev.get("start_day", ys) or ys),
                    "end_day": ye,
                    "min_dt": min_dt,
                    "max_dt": max_dt,
                    "rows": int(prev_rows + r.rows),
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                }

                if ok <= 3:
                    print(f"[OK] {code} {year} +{r.rows} rows ({r.seconds:.1f}s)")
                if (ok + fail + empty) % 200 == 0:
                    elapsed = time.time() - t0
                    speed = (ok + fail + empty) / elapsed if elapsed > 0 else 0.0
                    print(f"[PROGRESS] ok={ok} empty={empty} fail={fail} speed={speed:.2f}/s")
            except Exception as exc:
                fail += 1
                if fail <= 5:
                    print(f"[FAIL] {code} {year}: {exc}")
                try:
                    if not failures_path.exists():
                        failures_path.write_text("ts,code,year,start_day,end_day,error\n", encoding="utf-8")
                    with failures_path.open("a", encoding="utf-8") as f:
                        msg = str(exc).replace(",", " ").replace("\n", " ").strip()
                        f.write(f"{datetime.now().isoformat(timespec='seconds')},{code},{year},{ys},{ye},{msg}\n")
                except Exception:
                    pass
                continue

    _write_csv_latest(coverage_path, coverage)
    dt = time.time() - t0
    print(f"[SUMMARY] ok={ok} empty={empty} fail={fail} seconds={dt:.1f} ({dt/60:.1f} min)")
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
