#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
批量下载“常用”行情/基础数据到 miniQMT 本地缓存（默认：近N年日线）。

说明：
- 历史行情下载后会落到 miniQMT 的 datadir（xtdata.get_data_dir()）
- 默认按预置清单下载；也可用 --codes/--file 自定义

示例：
  python download_common_data.py --preset hs_tech_etf --years 10
  python download_common_data.py --preset core --years 10 --extras
  python download_common_data.py --codes 600519.SH 000001.SZ --years 10
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

from .xtquant_env import import_xtdata

PRESETS: dict[str, list[str]] = {
    # 恒生科技相关（A股场内ETF）
    "hs_tech_etf": [
        "513130.SH",
        "513180.SH",
        "513010.SH",
        "159740.SZ",
        "159742.SZ",
        "159741.SZ",
    ],
    # 常用“观察盘”基础：指数 + 大盘ETF + 海外/商品 + 你项目里常见ETF池
    "core": [
        # 指数
        "000300.SH",  # 沪深300
        "000905.SH",  # 中证500（若无权限可删）
        "000852.SH",  # 中证1000（若无权限可删）
        "000001.SH",  # 上证综指
        "399001.SZ",  # 深证成指
        "399006.SZ",  # 创业板指
        # 大盘/行业ETF（可按需增删）
        "510300.SH",
        "510500.SH",
        "159915.SZ",
        "588000.SH",
        # 海外/商品/债券（你仓库策略里常用）
        "513100.SH",  # 纳指
        "513500.SH",  # 标普500
        "518880.SH",  # 黄金
        "511880.SH",  # 货币/短债（防守）
        # 恒生科技
        "513130.SH",
        "513180.SH",
        "159740.SZ",
        "159742.SZ",
    ],
}


def _uniq_keep_order(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        x = x.strip()
        if not x or x.startswith("#"):
            continue
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def _years_start_yyyymmdd(years: int) -> str:
    if years <= 0:
        return ""
    start = date.today() - timedelta(days=365 * years)
    return start.strftime("%Y%m%d")


def _read_codes_file(path: str) -> list[str]:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    return _uniq_keep_order(text.splitlines())

def _run_xtdata_call(code: str, timeout_s: int) -> tuple[bool, str]:
    snippet = (
        "from quant_etf_rotation.miniqmt.xtquant_env import ensure_xtquant\n"
        "ensure_xtquant()\n"
        "from xtquant import xtdata\n"
        "xtdata.enable_hello=False\n"
        "xtdata.connect()\n"
        f"{code}\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return False, f"timeout after {timeout_s}s"
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    msg = out if out else err
    return proc.returncode == 0, msg

def _download_extras(timeout_s: int) -> None:
    # 部分接口在 miniQMT 轻量客户端可能不支持（会提示升级投研版/更新客户端）
    tasks: list[tuple[str, str]] = [
        ("holiday", "xtdata.download_holiday_data(incrementally=True)"),
        ("sector", "xtdata.download_sector_data()"),
        ("etf_info", "xtdata.download_etf_info()"),
        ("index_weight", "xtdata.download_index_weight()"),
    ]
    for name, call in tasks:
        ok, msg = _run_xtdata_call(call, timeout_s=timeout_s)
        if ok:
            print(f"[OK] {name} 数据更新完成")
        else:
            tail = (msg or "").strip()
            tail = tail.splitlines()[-1] if tail else ""
            print(f"[WARN] {name} 更新失败/跳过: {tail or 'unknown error'}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preset", choices=sorted(PRESETS.keys()), default="core", help="预置清单")
    parser.add_argument("--codes", nargs="*", default=[], help="额外追加的代码列表")
    parser.add_argument("--file", default="", help="从文件读代码（utf-8，每行一个，#开头为注释）")
    parser.add_argument("--period", default="1d", help="周期：tick/1m/5m/15m/1d 等")
    parser.add_argument("--years", type=int, default=10, help="近N年（用于生成start_time）")
    parser.add_argument("--start", default="", help="显式指定 start_time（YYYYMMDD 或 YYYYMMDDhhmmss），优先于 --years")
    parser.add_argument("--extras", action="store_true", help="同时更新 holiday/sector/etf_info/index_weight 等基础数据")
    parser.add_argument("--extras-timeout", type=int, default=180, help="extras 单项超时秒数（防止卡住）")
    parser.add_argument("--check-count", type=int, default=1, help="每个标的下载后校验读取几条")
    parser.add_argument("--dry-run", action="store_true", help="只打印将下载的代码，不执行")
    args = parser.parse_args()

    start_time = args.start.strip() or _years_start_yyyymmdd(args.years)
    codes = list(PRESETS[args.preset])
    if args.file:
        codes.extend(_read_codes_file(args.file))
    codes.extend(args.codes or [])
    codes = _uniq_keep_order(codes)

    xtdata = import_xtdata()
    xtdata.enable_hello = False
    xtdata.connect()
    print(f"[INFO] 数据目录: {xtdata.get_data_dir()}")
    print(f"[INFO] period={args.period} start_time={start_time or '(incremental)'}  codes={len(codes)}")

    if args.dry_run:
        for c in codes:
            print(c)
        return 0

    if args.extras:
        _download_extras(timeout_s=args.extras_timeout)

    ok = 0
    fail = 0
    for code in codes:
        try:
            xtdata.download_history_data(code, args.period, start_time=start_time)
            data = xtdata.get_market_data(stock_list=[code], period=args.period, count=args.check_count, field_list=["close"])
            if not data or "close" not in data or code not in data["close"].index:
                print(f"[FAIL] {code}: 下载后仍无法读取行情（可能无权限/代码不正确/该品种不支持该周期）")
                fail += 1
                continue
            close_df = data["close"]
            last_col = close_df.columns[-1]
            last_close = float(close_df.loc[code, last_col])
            print(f"[OK] {code}: {last_col} close={last_close:.4f}")
            ok += 1
        except Exception as exc:
            print(f"[FAIL] {code}: {exc}")
            fail += 1

    print(f"\n[SUMMARY] ok={ok} fail={fail}")
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
