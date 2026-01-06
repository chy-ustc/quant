#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
探测 miniQMT/xtquant 在当前客户端下“哪些数据能下载/能读取”。

示例：
  python qmt_probe_capabilities.py 513130.SH --days 7
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import date, timedelta

from .xtquant_env import import_xtdata


def _yyyymmdd(d: date) -> str:
    return d.strftime("%Y%m%d")


def _ts(d: date, hhmmss: str) -> str:
    return f"{_yyyymmdd(d)}{hhmmss}"


def _try_download_and_read(code: str, period: str, start_time: str, end_time: str, timeout_s: int) -> tuple[bool, str]:
    # 使用子进程隔离，避免某些接口卡死导致整个探测脚本挂住
    snippet = f"""
from .xtquant_env import ensure_xtquant
ensure_xtquant()
from xtquant import xtdata
import math
xtdata.enable_hello=False
xtdata.connect()
code={code!r}
period={period!r}
start_time={start_time!r}
end_time={end_time!r}
xtdata.download_history_data(code, period, start_time=start_time, end_time=end_time)
if period == 'tick':
    data = xtdata.get_market_data(stock_list=[code], period=period, start_time=start_time, end_time=end_time, count=2)
    arr = data.get(code, None) if isinstance(data, dict) else None
    n = 0 if arr is None else len(arr)
    if n <= 0:
        raise SystemExit(2)
    last = arr[-1]
    t = int(last['time'])
    v = float(last['lastPrice'])
    print(f"ticks={{n}} last_time={{t}} last_price={{v}}")
else:
    data = xtdata.get_market_data(stock_list=[code], period=period, start_time=start_time, end_time=end_time, count=-1, field_list=['close'])
    if (not data) or ('close' not in data) or (code not in data['close'].index):
        raise SystemExit(2)
    df = data['close']
    if df.shape[1] <= 0:
        raise SystemExit(2)
    last_col = df.columns[-1]
    last_v = float(df.loc[code, last_col])
    if math.isnan(last_v):
        raise SystemExit(2)
    print(f"bars={{df.shape[1]}} last={{last_col}} close={{last_v}}")
"""
    t0 = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return False, f"timeout after {timeout_s}s"

    dt = time.time() - t0
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode == 0:
        return True, f"{out} ({dt:.1f}s)"
    if proc.returncode == 2:
        return False, f"download ok, but read empty ({dt:.1f}s)"
    tail = err.splitlines()[-1] if err else "unknown error"
    return False, f"{tail} ({dt:.1f}s)"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("code", help="例如 513130.SH")
    parser.add_argument("--days", type=int, default=7, help="回溯天数（近N天）")
    parser.add_argument("--timeout", type=int, default=120, help="单项超时秒数（主要防止卡住）")
    parser.add_argument(
        "--periods",
        nargs="*",
        default=["1d", "1m", "5m", "15m", "30m", "60m", "tick"],
        help="要探测的周期列表（例如：--periods 1d 1m tick）",
    )
    parser.add_argument("--probe-extras", action="store_true", help="额外探测基础数据接口（可能较慢/可能不支持）")
    args = parser.parse_args()

    xtdata = import_xtdata()
    xtdata.enable_hello = False
    xtdata.connect()
    print(f"[INFO] data_dir: {xtdata.get_data_dir()}")

    end_d = date.today()
    start_d = end_d - timedelta(days=max(1, args.days))

    # 先拿到“最近一个有数据的交易日”，避免用自然日范围导致返回空
    try:
        xtdata.download_history_data(args.code, "1d", start_time="")
        d = xtdata.get_market_data(stock_list=[args.code], period="1d", count=1, field_list=["close"])
        last_trade_day = str(d["close"].columns[-1])
    except Exception:
        last_trade_day = _yyyymmdd(end_d)

    # 日线用 YYYYMMDD；分钟/逐笔一般需要精确到秒
    start_1d = last_trade_day
    end_1d = last_trade_day
    start_intraday = f"{last_trade_day}093000"
    end_intraday = f"{last_trade_day}235959"

    probe_defs = {
        "1d": (start_1d, end_1d),
        "1m": (start_intraday, end_intraday),
        "5m": (start_intraday, end_intraday),
        "15m": (start_intraday, end_intraday),
        "30m": (start_intraday, end_intraday),
        "60m": (start_intraday, end_intraday),
        "tick": (start_intraday, end_intraday),
    }
    probes: list[tuple[str, str, str]] = []
    for p in args.periods:
        if p not in probe_defs:
            print(f"[WARN] unknown period ignored: {p}")
            continue
        st, et = probe_defs[p]
        probes.append((p, st, et))

    print(f"[INFO] code={args.code} last_trade_day={last_trade_day} (requested range {start_d}~{end_d})")
    print("[INFO] probing periods:")

    supported: list[str] = []
    for period, st, et in probes:
        ok, msg = _try_download_and_read(args.code, period, st, et, timeout_s=args.timeout)
        status = "OK" if ok else "FAIL"
        print(f"- {period}: {status}  {msg}")
        if ok:
            supported.append(period)

    print("\n[SUMMARY] supported periods:", ", ".join(supported) if supported else "(none)")

    # 基础数据接口（可能受客户端版本/权限影响）
    if not args.probe_extras:
        return 0

    extras = [
        ("download_index_weight", "xtdata.download_index_weight()"),
        ("download_holiday_data", "xtdata.download_holiday_data(incrementally=True)"),
        ("download_etf_info", "xtdata.download_etf_info()"),
        ("download_sector_data", "xtdata.download_sector_data()"),
    ]
    print("\n[INFO] probing extras:")
    for name, call in extras:
        snippet = (
            "from quant_etf_rotation.miniqmt.xtquant_env import ensure_xtquant\n"
            "ensure_xtquant()\n"
            "from xtquant import xtdata\n"
            "xtdata.enable_hello=False\n"
            "xtdata.connect()\n"
            f"{call}\n"
        )
        t0 = time.time()
        try:
            proc = subprocess.run(
                [sys.executable, "-c", snippet],
                capture_output=True,
                text=True,
                timeout=args.timeout,
            )
        except subprocess.TimeoutExpired:
            print(f"- {name}: FAIL timeout after {args.timeout}s")
            continue
        dt = time.time() - t0
        if proc.returncode == 0:
            print(f"- {name}: OK ({dt:.1f}s)")
        else:
            err = (proc.stderr or "").strip()
            tail = err.splitlines()[-1] if err else "unknown error"
            print(f"- {name}: FAIL {tail} ({dt:.1f}s)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
