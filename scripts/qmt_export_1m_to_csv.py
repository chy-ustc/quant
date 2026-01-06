#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
用 miniQMT/xtquant 批量下载并导出 1min 行情到 CSV。

设计目标：
- 面向“离线可复现”：把 xtquant 缓存里的 K 线导出为 CSV 文件。
- 面向“可跑得动”：按板块取标的、按年分文件、可跳过已存在文件。

示例：
  # 导出 2025 年沪深 A 股 + 上证/深证 ETF 的 1min 到 F:\\stockdata\\qmtdata
  python scripts/qmt_export_1m_to_csv.py --start 20250101 --end 20251231 --out-dir "F:\\stockdata\\qmtdata"

  # 只导出指定标的（更推荐先小范围跑通）
  python scripts/qmt_export_1m_to_csv.py --codes 513100.SH 159915.SZ --start 20250101 --end 20251231 --out-dir "F:\\stockdata\\qmtdata"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from quant_etf_rotation.miniqmt.xtquant_env import import_xtdata  # noqa: E402

DEFAULT_SECTORS = (
    "沪深A股",
    "上证ETF",
    "深证ETF",
)

META_DIRNAME = "_meta"
xtdata = None


def _meta_dir(out_dir: Path) -> Path:
    d = out_dir / META_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def _append_jsonl(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _read_csv_latest(path: Path, key_cols: list[str]) -> dict[tuple, dict]:
    if not path.exists():
        return {}
    try:
        df = pd.read_csv(path)
    except Exception:
        return {}
    out: dict[tuple, dict] = {}
    for _, row in df.iterrows():
        k = tuple(row[c] for c in key_cols)
        out[k] = {c: row[c] for c in df.columns}
    return out


def _write_csv_latest(path: Path, rows: dict[tuple, dict]) -> None:
    if not rows:
        return
    cols: list[str] = []
    for r in rows.values():
        for c in r.keys():
            if c not in cols:
                cols.append(c)
    df = pd.DataFrame(list(rows.values()))
    df = df[[c for c in cols if c in df.columns]]
    df.to_csv(path, index=False, encoding="utf-8")


def _yyyymmdd_today() -> str:
    return date.today().strftime("%Y%m%d")


def _normalize_yyyymmdd(s: str) -> str:
    s = (s or "").strip()
    if not s:
        raise ValueError("日期不能为空")
    digits = "".join([c for c in s if c.isdigit()])
    if len(digits) != 8:
        raise ValueError(f"日期格式应为 YYYYMMDD，得到: {s!r}")
    return digits


def _as_intraday_start(day: str) -> str:
    return f"{day}093000"


def _as_intraday_end(day: str) -> str:
    return f"{day}235959"


def _iter_year_ranges(start_day: str, end_day: str) -> list[tuple[int, str, str]]:
    if start_day > end_day:
        raise ValueError(f"start>end: {start_day}>{end_day}")
    start_y = int(start_day[:4])
    end_y = int(end_day[:4])
    out: list[tuple[int, str, str]] = []
    for y in range(start_y, end_y + 1):
        ys = f"{y}0101"
        ye = f"{y}1231"
        s = max(start_day, ys)
        e = min(end_day, ye)
        out.append((y, s, e))
    return out


def _uniq_keep_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        x = (x or "").strip()
        if not x:
            continue
        if x.startswith("#"):
            continue
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def _vendor_code_for_filename(code: str) -> str:
    c = str(code).strip().upper()
    if c.endswith(".SH"):
        return "sh" + c.split(".")[0].zfill(6)
    if c.endswith(".SZ"):
        return "sz" + c.split(".")[0].zfill(6)
    return c.replace(".", "_").lower()


def _ensure_out_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _xt_market_data_to_df(data: dict, code: str, period: str, fields: list[str]) -> pd.DataFrame:
    if not data:
        return pd.DataFrame()
    if "time" not in data:
        return pd.DataFrame()
    if code not in data["time"].index:
        return pd.DataFrame()

    trow = data["time"].loc[code]
    # xtquant 返回的 time 通常是 Unix epoch ms（UTC）。为了与国内行情习惯一致，这里转到 Asia/Shanghai。
    ts_utc = pd.to_datetime(pd.Series(trow.values), unit="ms", utc=True)
    try:
        ts = ts_utc.dt.tz_convert("Asia/Shanghai").dt.tz_localize(None)
    except Exception:
        ts = (ts_utc + pd.Timedelta(hours=8)).dt.tz_localize(None)
    df = pd.DataFrame(index=ts)
    for f in fields:
        if f == "time":
            continue
        if f not in data:
            continue
        if code not in data[f].index:
            continue
        df[f] = pd.to_numeric(pd.Series(data[f].loc[code].values, index=df.index), errors="coerce")

    df.index.name = "datetime"
    df = df.sort_index()
    df = df[~df.index.isna()]

    # 防御：去除重复时间戳（少数客户端/权限下可能出现）
    if df.index.has_duplicates:
        df = df[~df.index.duplicated(keep="last")]

    # 若字段不全，至少保证 close 存在（否则视为无效）
    if "close" not in df.columns:
        return pd.DataFrame()
    return df


def _read_last_timestamp(csv_path: Path, encoding: str) -> Optional[str]:
    if not csv_path.exists():
        return None
    try:
        with csv_path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096), os.SEEK_SET)
            tail = f.read().decode(encoding, errors="replace")
        lines = [x.strip() for x in tail.splitlines() if x.strip()]
        if len(lines) < 2:
            return None
        last = lines[-1].split(",")[0].strip()
        if not last or last.lower() == "datetime":
            return None
        return last
    except Exception:
        return None


@dataclass(frozen=True)
class ExportResult:
    code: str
    year: int
    out_path: Path
    min_dt: str
    max_dt: str
    rows: int
    seconds: float


def export_code_year(
    code: str,
    year: int,
    start_day: str,
    end_day: str,
    out_dir: Path,
    overwrite: bool,
    resume: bool,
    encoding: str,
    fields: list[str],
) -> Optional[ExportResult]:
    vendor = _vendor_code_for_filename(code)
    year_dir = out_dir / "1m" / str(year)
    _ensure_out_dir(year_dir)
    out_path = year_dir / f"{vendor}_{year}.csv"

    if out_path.exists() and not overwrite and not resume:
        return None

    # resume: 从 CSV 最后一行继续（仅作为“减少重复导出”的优化；不保证每个客户端都严格按该时间点增量）
    effective_start = start_day
    if resume and out_path.exists():
        last_ts = _read_last_timestamp(out_path, encoding=encoding)
        if last_ts:
            try:
                dt = datetime.fromisoformat(last_ts)
                effective_start = dt.strftime("%Y%m%d")
            except Exception:
                pass

    start_time = _as_intraday_start(effective_start)
    end_time = _as_intraday_end(end_day)

    t0 = time.time()
    xtdata.download_history_data(code, "1m", start_time=start_time, end_time=end_time)
    data = xtdata.get_market_data(
        stock_list=[code],
        period="1m",
        start_time=start_time,
        end_time=end_time,
        count=-1,
        field_list=fields,
    )
    df = _xt_market_data_to_df(data, code=code, period="1m", fields=fields)
    dt_s = time.time() - t0
    if df.empty:
        return None

    # 输出 CSV：统一列顺序（常用行情字段）
    cols = [c for c in ["open", "high", "low", "close", "volume", "amount"] if c in df.columns]
    df = df[cols]

    if resume and out_path.exists() and not overwrite:
        # 读已有最后时间戳，避免重复追加（保守做法：先写到临时文件再合并会更安全，但成本更高）
        last_ts = _read_last_timestamp(out_path, encoding=encoding)
        if last_ts:
            try:
                last_dt = datetime.fromisoformat(last_ts)
                df = df[df.index > last_dt]
            except Exception:
                pass
        if df.empty:
            return None
        df.to_csv(out_path, mode="a", header=False, encoding=encoding)
    else:
        df.to_csv(out_path, encoding=encoding)

    return ExportResult(
        code=code,
        year=year,
        out_path=out_path,
        min_dt=str(df.index.min()),
        max_dt=str(df.index.max()),
        rows=int(len(df)),
        seconds=float(dt_s),
    )


def _get_codes_from_sectors(sectors: Iterable[str]) -> list[str]:
    all_codes: list[str] = []
    for sec in sectors:
        sec = (sec or "").strip()
        if not sec:
            continue
        codes = xtdata.get_stock_list_in_sector(sec) or []
        all_codes.extend([str(x).strip() for x in codes if str(x).strip()])
    return _uniq_keep_order(all_codes)


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=r"F:\stockdata\qmtdata", help="导出目录")
    parser.add_argument("--start", required=True, help="开始日期 YYYYMMDD")
    parser.add_argument("--end", default="", help="结束日期 YYYYMMDD（默认今天）")
    parser.add_argument("--sectors", nargs="*", default=None, help="板块名称（xtquant）；不传则默认下载板块")
    parser.add_argument("--codes", nargs="*", default=[], help="显式指定代码（会与 sectors 合并）")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 个标的（用于测试）")
    parser.add_argument("--batch-count", type=int, default=0, help="把 codes 均分成 N 份（用于分批）")
    parser.add_argument("--batch-index", type=int, default=0, help="当前批次索引（1..N）")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已存在的 CSV")
    parser.add_argument("--resume", action="store_true", help="若 CSV 已存在则尝试从末尾继续追加")
    parser.add_argument("--plan-only", action="store_true", help="只生成 plan.csv，不执行下载导出")
    parser.add_argument("--encoding", default="utf-8", help="CSV 编码（utf-8/utf-8-sig/gbk 等）")
    parser.add_argument(
        "--fields",
        nargs="*",
        default=["time", "open", "high", "low", "close", "volume", "amount"],
        help="get_market_data field_list（建议包含 time）",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    out_dir = Path(args.out_dir)
    _ensure_out_dir(out_dir)
    meta_dir = _meta_dir(out_dir)

    start_day = _normalize_yyyymmdd(args.start)
    end_day = _normalize_yyyymmdd(args.end) if args.end else _yyyymmdd_today()

    global xtdata
    xtdata = import_xtdata()
    xtdata.enable_hello = False
    xtdata.connect()
    print(f"[INFO] xtdata_dir: {xtdata.get_data_dir()}")
    print(f"[INFO] out_dir: {out_dir}")
    print(f"[INFO] range: {start_day}~{end_day}  period=1m")

    # 约定：
    # - 如果用户显式传了 --codes，但没传 --sectors，则默认只处理 codes（避免意外全市场导出）
    # - 如果用户没传 --codes 且没传 --sectors，则使用 DEFAULT_SECTORS
    sectors = list(args.sectors) if args.sectors is not None else (list(DEFAULT_SECTORS) if not args.codes else [])
    print(f"[INFO] sectors: {sectors}")

    codes = _uniq_keep_order(list(args.codes or []))
    sector_codes: list[str] = []
    if sectors:
        sector_codes = _get_codes_from_sectors(sectors)
    codes = _uniq_keep_order([*codes, *sector_codes])
    codes = sorted(codes)

    if args.batch_count and args.batch_count > 0:
        n = int(args.batch_count)
        i = int(args.batch_index)
        if i <= 0 or i > n:
            raise ValueError("--batch-index 必须在 1..--batch-count 范围内")
        chunk = (len(codes) + n - 1) // n
        s = (i - 1) * chunk
        e = min(len(codes), i * chunk)
        codes = codes[s:e]
        print(f"[INFO] batch: {i}/{n} codes[{s}:{e}] -> {len(codes)}")

    if args.limit and args.limit > 0:
        codes = codes[: int(args.limit)]

    print(f"[INFO] codes: {len(codes)}")
    if not codes:
        print("[WARN] 未获取到任何标的代码（检查 sectors/codes）")
        return 2

    year_ranges = _iter_year_ranges(start_day=start_day, end_day=end_day)
    total_jobs = len(codes) * len(year_ranges)
    print(f"[INFO] jobs: {total_jobs} ({len(year_ranges)} years per code)")

    schema_path = meta_dir / "schema.json"
    if not schema_path.exists():
        schema_path.write_text(
            json.dumps(
                {
                    "dataset": "qmtdata",
                    "period": "1m",
                    "timezone": "Asia/Shanghai",
                    "columns": ["datetime", "open", "high", "low", "close", "volume", "amount"],
                    "source": "miniQMT/xtquant",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    _append_jsonl(
        meta_dir / "runs.jsonl",
        {
            "run_id": run_id,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "xtdata_dir": str(xtdata.get_data_dir()),
            "out_dir": str(out_dir),
            "period": "1m",
            "start": start_day,
            "end": end_day,
            "sectors": list(sectors),
            "codes_count": len(codes),
            "fields": list(args.fields),
            "overwrite": bool(args.overwrite),
            "resume": bool(args.resume),
            "batch_count": int(args.batch_count or 0),
            "batch_index": int(args.batch_index or 0),
        },
    )

    def out_path_for(code: str, year: int) -> Path:
        return out_dir / "1m" / str(year) / f"{_vendor_code_for_filename(code)}_{year}.csv"

    plan_rows: list[dict] = []
    jobs: list[tuple[str, int, str, str, str]] = []
    for code in codes:
        for year, ys, ye in year_ranges:
            out_path = out_path_for(code, year)
            status = "missing"
            last_ts = ""
            if out_path.exists() and not args.overwrite:
                last_ts = _read_last_timestamp(out_path, encoding=str(args.encoding)) or ""
                status = "present"
                if last_ts:
                    last_day = "".join([c for c in last_ts if c.isdigit()])[:8]
                    if last_day and last_day < ye:
                        status = "outdated"

            plan_rows.append(
                {
                    "code": code,
                    "year": year,
                    "start_day": ys,
                    "end_day": ye,
                    "out_path": str(out_path),
                    "status": status,
                    "last_ts": last_ts,
                }
            )

            if args.overwrite:
                jobs.append((code, year, ys, ye, status))
            else:
                if status in ("missing", "outdated"):
                    jobs.append((code, year, ys, ye, status))

    plan_path = meta_dir / "plan.csv"
    pd.DataFrame(plan_rows).to_csv(plan_path, index=False, encoding="utf-8")
    print(f"[INFO] plan: {plan_path}")
    print(f"[INFO] jobs_to_run: {len(jobs)}/{total_jobs}")
    if args.plan_only:
        return 0

    coverage_path = meta_dir / "coverage_latest.csv"
    coverage = _read_csv_latest(coverage_path, key_cols=["code", "year"])
    failures_path = meta_dir / "failures.csv"

    ok = 0
    skipped = total_jobs - len(jobs)
    fail = 0
    t_all = time.time()

    for code, year, ys, ye, status in jobs:
        try:
            resume_job = bool(args.resume) or (status == "outdated" and not args.overwrite)
            r = export_code_year(
                code=code,
                year=year,
                start_day=ys,
                end_day=ye,
                out_dir=out_dir,
                overwrite=bool(args.overwrite),
                resume=resume_job,
                encoding=str(args.encoding),
                fields=list(args.fields),
            )
            if r is None:
                # 需要导出但返回空：通常是权限/停牌/该周期不支持/范围不可用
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
            rows = int(r.rows) if args.overwrite else int(prev_rows + r.rows) if resume_job else int(r.rows)

            coverage[(code, year)] = {
                "code": code,
                "year": year,
                "path": str(r.out_path),
                "start_day": ys,
                "end_day": ye,
                "min_dt": min_dt,
                "max_dt": max_dt,
                "rows": rows,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            if ok <= 3:
                print(f"[OK] {code} {year} rows={r.rows} -> {r.out_path} ({r.seconds:.1f}s)")
            if (ok + fail) % 50 == 0:
                elapsed = time.time() - t_all
                speed = (ok + fail) / elapsed if elapsed > 0 else 0.0
                eta = (len(jobs) - (ok + fail)) / speed if speed > 0 else 0.0
                print(
                    f"[PROGRESS] {ok+fail}/{len(jobs)} ok={ok} fail={fail} "
                    f"speed={speed:.2f} jobs/s eta={eta/60:.1f} min"
                )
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

    dt_all = time.time() - t_all
    print(f"[SUMMARY] ok={ok} fail={fail} skip={skipped} seconds={dt_all:.1f} ({dt_all/60:.1f} min)")
    _write_csv_latest(coverage_path, coverage)
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
