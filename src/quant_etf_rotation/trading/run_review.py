#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Daily Review (miniQMT/xtquant)

收盘后复盘：拉取当日成交 + 当前持仓，落盘结构化数据，并生成 Markdown + Excel 报告；
可选调用 OpenAI 兼容接口生成 AI 复盘建议（失败会降级，不阻塞落盘）。

用法示例：
  python -m quant_etf_rotation.trading.run_review --wait --review-time 15:30
  quant-review --userdata "D:/.../userdata_mini" --account 8886... --report-dir docs/output/review
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pandas as pd

try:
    from dotenv import load_dotenv

    _env_file = Path(__file__).resolve().parents[3] / ".env"
    if _env_file.exists():
        load_dotenv(_env_file, override=False)
except ImportError:
    pass

from ..miniqmt.data_fetcher import DataFetcher
from ..miniqmt.xtquant_env import ensure_xtquant
from .run_trading import ETF_NAMES, convert_xt_to_jq


def _argv_has(arg_list: list[str], flag: str) -> bool:
    return any(a == flag or a.startswith(flag + "=") for a in arg_list)


def _get_etf_name(code: str) -> str:
    return ETF_NAMES.get(code, code)


def _parse_hhmm(s: str) -> tuple[int, int]:
    hh, mm = (int(x) for x in str(s).split(":"))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"invalid HH:MM: {s!r}")
    return hh, mm


def _wait_until_time(hhmm: str) -> None:
    hh, mm = _parse_hhmm(hhmm)
    while True:
        now = datetime.now()
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now >= target:
            return
        time.sleep(min(5.0, max(0.2, (target - now).total_seconds())))


def _first_attr(obj: Any, names: tuple[str, ...], default: Any = None) -> Any:
    for name in names:
        if hasattr(obj, name):
            v = getattr(obj, name)
            if v is not None:
                return v
    return default


def _to_float(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
    except Exception:
        return float(default)
    if not (x == x) or x in (float("inf"), float("-inf")):
        return float(default)
    return x


def _to_int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except Exception:
        return int(default)


def _parse_trade_datetime(v: Any) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, (int, float)):
        x = float(v)
        if x <= 0:
            return None
        # 10位秒级 / 13位毫秒级
        if x > 2_000_000_000_000:
            return datetime.fromtimestamp(x / 1000.0)
        if x > 2_000_000_000:
            return datetime.fromtimestamp(x)
        # 20260106142000 这种
        s = str(int(x))
        if len(s) == 14:
            try:
                return datetime.strptime(s, "%Y%m%d%H%M%S")
            except Exception:
                return None
        return None

    s = str(v).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M%S", "%Y%m%d %H%M%S"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            pass
    for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%Y%m%d%H%M", "%Y%m%d %H%M"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            pass
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(s, fmt).time()
            return datetime.combine(date.today(), t)
        except Exception:
            pass
    return None


def _infer_side(raw: Any) -> str:
    s = str(raw).strip().upper()
    if s in {"BUY", "B", "LONG"}:
        return "BUY"
    if s in {"SELL", "S", "SHORT"}:
        return "SELL"

    try:
        ensure_xtquant()
        from xtquant import xtconstant  # type: ignore[import-not-found]

        buy = int(getattr(xtconstant, "STOCK_BUY", 23))
        sell = int(getattr(xtconstant, "STOCK_SELL", 24))
    except Exception:
        buy, sell = 23, 24

    try:
        x = int(raw)
    except Exception:
        return "UNKNOWN"
    if x == buy:
        return "BUY"
    if x == sell:
        return "SELL"
    return "UNKNOWN"


def _connect_trader(userdata_path: str, session_id: int):
    ensure_xtquant()
    from xtquant.xttrader import XtQuantTrader  # type: ignore[import-not-found]

    trader = XtQuantTrader(str(userdata_path), int(session_id))
    trader.start()
    last_ret: Optional[int] = None
    for _ in range(10):
        ret = int(trader.connect())
        if ret == 0:
            return trader
        last_ret = ret
        time.sleep(2.0)
    trader.stop()
    raise RuntimeError(f"XtQuantTrader.connect() failed: {last_ret}")


def _make_account(account_id: str, account_type: str = "STOCK"):
    ensure_xtquant()
    from xtquant.xttype import StockAccount  # type: ignore[import-not-found]

    return StockAccount(str(account_id), str(account_type))


def _query_trades(trader, account) -> list[Any]:
    for name in ("query_stock_trades", "query_stock_deals", "query_trades", "query_deals"):
        if not hasattr(trader, name):
            continue
        try:
            return list(getattr(trader, name)(account) or [])
        except Exception as exc:
            print(f"[WARN] {name} failed: {exc}")
    return []


def _query_orders(trader, account) -> list[Any]:
    for name in ("query_stock_orders", "query_orders"):
        if not hasattr(trader, name):
            continue
        try:
            return list(getattr(trader, name)(account) or [])
        except Exception as exc:
            print(f"[WARN] {name} failed: {exc}")
    return []


def _query_asset(trader, account) -> dict[str, Any]:
    asset = trader.query_stock_asset(account)
    return {
        "cash": _to_float(_first_attr(asset, ("cash", "available_cash", "enable_balance", "balance"), 0.0)),
        "total_asset": _to_float(_first_attr(asset, ("total_asset", "total_assets", "total"), 0.0)),
        "market_value": _to_float(_first_attr(asset, ("market_value", "market_value_total", "stock_value", "market"), 0.0)),
        "frozen_cash": _to_float(_first_attr(asset, ("frozen_cash", "frozen"), 0.0)),
    }


def _query_positions(trader, account) -> list[dict[str, Any]]:
    positions = trader.query_stock_positions(account) or []
    rows: list[dict[str, Any]] = []
    for p in positions:
        code = str(_first_attr(p, ("stock_code", "code", "symbol"), "") or "")
        if not code:
            continue
        vol_total = _to_int(_first_attr(p, ("volume", "total_volume", "position"), 0))
        vol_can_use = _to_int(_first_attr(p, ("can_use_volume", "available_volume", "enable_volume"), vol_total))
        avg = _to_float(_first_attr(p, ("avg_price", "avg_cost", "cost_price", "open_price", "m_dOpenPrice"), 0.0))
        last = _to_float(_first_attr(p, ("last_price", "market_price", "cur_price", "price"), 0.0))
        name = str(_first_attr(p, ("stock_name", "name", "security_name"), "") or "") or _get_etf_name(code)
        rows.append(
            {
                "code": code,
                "code_jq": convert_xt_to_jq(code),
                "name": name,
                "volume": int(vol_total),
                "can_use_volume": int(vol_can_use),
                "avg_price": float(avg),
                "last_price": float(last),
            }
        )
    return rows


def _fill_prices_for_positions(fetcher: DataFetcher, positions: list[dict[str, Any]]) -> None:
    for row in positions:
        code = str(row.get("code", "") or "")
        if not code:
            continue
        last = float(row.get("last_price", 0.0) or 0.0)
        if last > 0:
            continue
        px = 0.0
        px_time = ""
        try:
            df = fetcher.get_kline_data(code, period="1d", count=3)
            if df is not None and not df.empty:
                px = _to_float(df["close"].iloc[-1], 0.0)
                px_time = str(df.index[-1])
        except Exception:
            px = 0.0
        if px <= 0:
            try:
                tick = fetcher.get_realtime_tick(code)
            except Exception:
                tick = None
            if tick is not None:
                px = float(tick.price or 0.0)
                px_time = str(tick.time or "")
        if px > 0:
            row["last_price"] = float(px)
        if px_time:
            row["price_time"] = px_time


def _derive_position_metrics(positions: list[dict[str, Any]]) -> dict[str, float]:
    total_cost = 0.0
    total_mv = 0.0
    total_pnl = 0.0
    for row in positions:
        vol = int(row.get("volume", 0) or 0)
        avg = float(row.get("avg_price", 0.0) or 0.0)
        last = float(row.get("last_price", 0.0) or 0.0)
        cost = float(vol) * float(avg) if vol > 0 and avg > 0 else 0.0
        mv = float(vol) * float(last) if vol > 0 and last > 0 else 0.0
        pnl = mv - cost if mv > 0 and cost > 0 else 0.0
        row["cost_value"] = float(cost)
        row["market_value"] = float(mv)
        row["unrealized_pnl"] = float(pnl)
        row["unrealized_pnl_pct"] = float(pnl / cost) if cost > 0 else 0.0
        total_cost += cost
        total_mv += mv
        total_pnl += pnl
    return {"total_cost": float(total_cost), "total_market_value": float(total_mv), "total_unrealized_pnl": float(total_pnl)}


def _extract_trades_for_date(trades: list[Any], review_date: date) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for t in trades:
        code = str(_first_attr(t, ("stock_code", "code", "symbol", "ticker"), "") or "")
        if not code:
            continue
        dt = _parse_trade_datetime(_first_attr(t, ("trade_time", "traded_time", "deal_time", "time", "datetime"), None))
        if dt is None:
            dt = _parse_trade_datetime(_first_attr(t, ("insert_time", "order_time"), None))
        if dt is not None and dt.date() != review_date:
            continue

        raw_side = _first_attr(t, ("order_type", "side", "direction", "bsflag", "buy_sell"), "")
        side = _infer_side(raw_side)
        price = _to_float(_first_attr(t, ("trade_price", "price", "deal_price", "fill_price"), 0.0))
        vol = _to_int(_first_attr(t, ("trade_volume", "volume", "deal_volume", "fill_volume", "qty"), 0))
        amount = _to_float(_first_attr(t, ("trade_amount", "amount", "deal_amount", "turnover"), 0.0))
        if amount <= 0 and price > 0 and vol > 0:
            amount = float(price) * float(vol)

        trade_id = _first_attr(t, ("trade_id", "deal_id", "execution_id"), "")
        order_id = _first_attr(t, ("order_id", "entrust_no", "client_order_id"), "")
        strategy_name = _first_attr(t, ("strategy_name", "strategy", "stgy_name"), "")
        remark = _first_attr(t, ("remark", "memo", "comment"), "")
        commission = _to_float(_first_attr(t, ("commission", "fee", "cost"), 0.0))
        tax = _to_float(_first_attr(t, ("tax", "stamp_tax"), 0.0))
        name = str(_first_attr(t, ("stock_name", "name", "security_name"), "") or "") or _get_etf_name(code)

        signed_amount = float(amount) * (-1.0 if side == "SELL" else 1.0)
        rows.append(
            {
                "time": dt.strftime("%Y-%m-%d %H:%M:%S") if dt is not None else "",
                "code": code,
                "code_jq": convert_xt_to_jq(code),
                "name": name,
                "side": side,
                "price": float(price),
                "volume": int(vol),
                "amount": signed_amount,
                "commission": float(commission),
                "tax": float(tax),
                "order_id": str(order_id),
                "trade_id": str(trade_id),
                "strategy_name": str(strategy_name),
                "remark": str(remark),
                "raw_side": str(raw_side),
            }
        )
    rows.sort(key=lambda r: r.get("time", ""))
    return rows


def _summarize_trades(trade_rows: list[dict[str, Any]]) -> dict[str, float]:
    buy_amount = sum(float(r.get("amount", 0.0) or 0.0) for r in trade_rows if str(r.get("side", "")).upper() == "BUY")
    sell_amount = sum(
        abs(float(r.get("amount", 0.0) or 0.0)) for r in trade_rows if str(r.get("side", "")).upper() == "SELL"
    )
    turnover = sum(abs(float(r.get("amount", 0.0) or 0.0)) for r in trade_rows)
    fees = sum(float(r.get("commission", 0.0) or 0.0) + float(r.get("tax", 0.0) or 0.0) for r in trade_rows)
    return {
        "trade_count": float(len(trade_rows)),
        "buy_amount": float(buy_amount),
        "sell_amount": float(sell_amount),
        "net_amount": float(buy_amount - sell_amount),
        "turnover": float(turnover),
        "fees": float(fees),
    }


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_csv(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def _render_md_table(headers: list[str], rows: list[list[str]]) -> str:
    def esc(x: str) -> str:
        return str(x).replace("\n", " ").replace("|", "\\|").strip()

    widths = [len(h) for h in headers]
    for r in rows:
        for i, v in enumerate(r):
            widths[i] = max(widths[i], len(esc(v)))
    line1 = "| " + " | ".join(esc(h).ljust(widths[i]) for i, h in enumerate(headers)) + " |"
    line2 = "| " + " | ".join("-" * widths[i] for i in range(len(headers))) + " |"
    body = ["| " + " | ".join(esc(v).ljust(widths[i]) for i, v in enumerate(r)) + " |" for r in rows]
    return "\n".join([line1, line2, *body])


def _format_money(x: Any) -> str:
    try:
        v = float(x)
    except Exception:
        return str(x)
    return f"{v:,.2f}"


def _format_pct(x: Any) -> str:
    try:
        v = float(x)
    except Exception:
        return str(x)
    return f"{v*100:.2f}%"


def _find_prev_summary(report_dir: Path, review_date: date) -> Optional[Path]:
    if not report_dir.exists():
        return None
    candidates: list[tuple[date, Path]] = []
    for p in report_dir.iterdir():
        if not p.is_dir():
            continue
        try:
            d = datetime.strptime(p.name, "%Y-%m-%d").date()
        except Exception:
            continue
        if d < review_date:
            f = p / "summary.json"
            if f.exists():
                candidates.append((d, f))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def _openai_chat(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    max_tokens: int,
    timeout_s: float,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    with urlopen(req, timeout=float(timeout_s)) as resp:  # noqa: S310 - user-controlled endpoint via env/arg
        body = resp.read().decode("utf-8", errors="replace")
    return json.loads(body)


def _openai_responses(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    max_tokens: int,
    timeout_s: float,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/responses"
    payload = {
        "model": model,
        "instructions": system,
        "input": user,
        "temperature": float(temperature),
        "max_output_tokens": int(max_tokens),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    with urlopen(req, timeout=float(timeout_s)) as resp:  # noqa: S310 - user-controlled endpoint via env/arg
        body = resp.read().decode("utf-8", errors="replace")
    return json.loads(body)


def _extract_openai_responses_text(res: Any) -> str:
    if not isinstance(res, dict):
        return ""
    if isinstance(res.get("output_text"), str) and res["output_text"].strip():
        return str(res["output_text"]).strip()
    if isinstance(res.get("choices"), list) and res["choices"]:
        try:
            s = (res["choices"][0] or {}).get("message", {}).get("content", "")
        except Exception:
            s = ""
        if isinstance(s, str) and s.strip():
            return s.strip()
    out = res.get("output", [])
    texts: list[str] = []
    if isinstance(out, list):
        for item in out:
            if not isinstance(item, dict):
                continue
            content = item.get("content", [])
            if isinstance(content, str):
                if content.strip():
                    texts.append(content.strip())
                continue
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                t = block.get("text")
                if isinstance(t, str) and t.strip():
                    texts.append(t.strip())
    return "\n".join(texts).strip()


def _anthropic_messages_url(base_url: str) -> str:
    b = base_url.rstrip("/")
    if b.endswith("/v1/messages"):
        return b
    if b.endswith("/v1"):
        return b + "/messages"
    return b + "/v1/messages"


def _anthropic_messages(
    *,
    base_url: str,
    api_key: str,
    auth_token: str,
    model: str,
    system: str,
    user: str,
    temperature: float,
    max_tokens: int,
    timeout_s: float,
) -> dict[str, Any]:
    url = _anthropic_messages_url(base_url)
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "anthropic-version": os.environ.get("ANTHROPIC_VERSION", "2023-06-01"),
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    elif api_key:
        headers["x-api-key"] = api_key
    payload = {
        "model": model,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(url, data=data, method="POST", headers=headers)
    with urlopen(req, timeout=float(timeout_s)) as resp:  # noqa: S310 - user-controlled endpoint via env/arg
        body = resp.read().decode("utf-8", errors="replace")
    return json.loads(body)


def _extract_anthropic_text(res: Any) -> str:
    if not isinstance(res, dict):
        return ""
    content = res.get("content", [])
    if isinstance(content, str):
        return content.strip()
    texts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            t = block.get("text")
            if isinstance(t, str) and t.strip():
                texts.append(t.strip())
    return "\n".join(texts).strip()


def _truncate_for_log(s: str, max_len: int = 800) -> str:
    t = str(s or "")
    if len(t) <= max_len:
        return t
    return t[: max(0, int(max_len) - 20)] + "...(truncated)..."


def _run_subprocess(
    args: list[str],
    *,
    input_text: Optional[str] = None,
    timeout_s: float = 120.0,
) -> tuple[int, str, str]:
    proc = subprocess.run(
        args,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=float(timeout_s),
        check=False,
    )
    return int(proc.returncode), str(proc.stdout or ""), str(proc.stderr or "")


def _run_claude_cli(
    *,
    prompt: str,
    system: str,
    model: str,
    timeout_s: float,
) -> tuple[bool, str, dict[str, Any]]:
    exe = shutil.which("claude.cmd") or shutil.which("claude")
    if not exe:
        return False, "", {"provider": "claude_cli", "reason": "claude_not_found_in_path"}

    tools = os.environ.get("CLAUDE_CLI_TOOLS", "")
    permission_mode = os.environ.get("CLAUDE_CLI_PERMISSION_MODE", "bypassPermissions")
    max_budget = (os.environ.get("CLAUDE_CLI_MAX_BUDGET_USD", "") or "").strip()
    skip_perms = str(os.environ.get("CLAUDE_CLI_DANGEROUSLY_SKIP_PERMISSIONS", "") or "").strip()
    skip_perms_flag = skip_perms.lower() in {"1", "true", "yes", "y"}

    args = [
        exe,
        "--print",
        "--output-format",
        "text",
        "--no-session-persistence",
        "--permission-mode",
        str(permission_mode),
        "--tools",
        str(tools),
        "--system-prompt",
        str(system),
    ]
    if skip_perms_flag:
        args.append("--dangerously-skip-permissions")
    if model:
        args.extend(["--model", str(model)])
    if max_budget:
        args.extend(["--max-budget-usd", str(max_budget)])

    rc, out, err = _run_subprocess(args, input_text=prompt, timeout_s=timeout_s)
    if rc != 0:
        return False, "", {"provider": "claude_cli", "returncode": rc, "stderr": _truncate_for_log(err)}
    content = out.strip()
    if not content:
        return False, "", {"provider": "claude_cli", "returncode": rc, "reason": "empty_output"}
    return True, content, {"provider": "claude_cli", "returncode": rc}


def _run_codex_cli(
    *,
    prompt: str,
    model: str,
    timeout_s: float,
    out_file: Path,
) -> tuple[bool, str, dict[str, Any]]:
    exe = shutil.which("codex.cmd") or shutil.which("codex")
    if not exe:
        return False, "", {"provider": "codex_cli", "reason": "codex_not_found_in_path"}

    sandbox = (os.environ.get("CODEX_SANDBOX", "") or "").strip() or "read-only"
    profile = (os.environ.get("CODEX_PROFILE", "") or "").strip()

    out_file.parent.mkdir(parents=True, exist_ok=True)
    if out_file.exists():
        try:
            out_file.unlink()
        except Exception:
            pass

    args = [exe, "exec", "-"]
    args.extend(["--output-last-message", str(out_file)])
    args.extend(["-C", str(Path.cwd())])
    if sandbox:
        args.extend(["-s", str(sandbox)])
    if profile:
        args.extend(["-p", str(profile)])
    if model:
        args.extend(["-m", str(model)])

    rc, _out, err = _run_subprocess(args, input_text=prompt, timeout_s=timeout_s)
    if rc != 0:
        return False, "", {"provider": "codex_cli", "returncode": rc, "stderr": _truncate_for_log(err)}
    try:
        content = out_file.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as exc:
        return False, "", {"provider": "codex_cli", "returncode": rc, "reason": f"read_output_failed: {exc}"}
    if not content:
        return False, "", {"provider": "codex_cli", "returncode": rc, "reason": "empty_output"}
    return True, content, {"provider": "codex_cli", "returncode": rc, "output_file": str(out_file)}


def _build_ai_prompt(summary: dict[str, Any]) -> str:
    trades = summary.get("trades", []) or []
    positions = summary.get("positions", []) or []
    metrics = summary.get("metrics", {}) or {}

    trades_brief = [
        {
            "time": t.get("time", ""),
            "code": t.get("code_jq", t.get("code", "")),
            "side": t.get("side", ""),
            "price": t.get("price", 0.0),
            "volume": t.get("volume", 0),
            "amount": t.get("amount", 0.0),
        }
        for t in trades[:50]
    ]
    positions_brief = [
        {
            "code": p.get("code_jq", p.get("code", "")),
            "name": p.get("name", ""),
            "volume": p.get("volume", 0),
            "avg_price": p.get("avg_price", 0.0),
            "last_price": p.get("last_price", 0.0),
            "unrealized_pnl": p.get("unrealized_pnl", 0.0),
            "unrealized_pnl_pct": p.get("unrealized_pnl_pct", 0.0),
        }
        for p in positions[:30]
    ]
    brief = {
        "date": summary.get("date", ""),
        "account": summary.get("account", {}),
        "asset": summary.get("asset", {}),
        "metrics": {
            "trade_count": metrics.get("trade_count", 0),
            "turnover": metrics.get("turnover", 0.0),
            "fees": metrics.get("fees", 0.0),
            "total_unrealized_pnl": metrics.get("total_unrealized_pnl", 0.0),
        },
        "positions": positions_brief,
        "trades": trades_brief,
        "deltas_vs_prev": summary.get("deltas_vs_prev", {}),
    }
    return (
        "请基于以下【结构化复盘数据】输出一份可执行的收盘复盘（中文），目标是持续优化策略与执行。\n\n"
        "输出结构（请严格按标题输出）：\n"
        "1) 今日概览（3-6条要点）\n"
        "2) 持仓与风险（敞口/集中度/回撤风险/异常）\n"
        "3) 交易复盘（按交易目的与执行质量，而不是复述流水）\n"
        "4) 可以立刻改进的3件事（具体到可做的检查项/参数/规则）\n"
        "5) 明日计划（如果需要，给出观察点与触发条件）\n\n"
        "注意：不要编造不存在的数据；若信息不足请明确指出缺什么。\n\n"
        f"结构化复盘数据(JSON)：\n{json.dumps(brief, ensure_ascii=False, indent=2)}\n"
    )


def _generate_ai_review(
    out_dir: Path,
    summary: dict[str, Any],
    *,
    provider: str,
    force: bool,
    model: str,
    base_url: str,
    temperature: float,
    max_tokens: int,
    timeout_s: float,
) -> dict[str, Any]:
    provider_norm = str(provider or "").strip().lower() or "openai_chat"

    system = "你是资深量化交易复盘助手，擅长用数据驱动的方式定位策略与执行问题，并给出可落地改进项。"
    prompt = _build_ai_prompt(summary)
    prompt_path = out_dir / "ai_prompt.txt"
    prompt_path.write_text(prompt, encoding="utf-8")

    try:
        provider_used = provider_norm
        content = ""
        usage: dict[str, Any] = {}

        if provider_norm in {"openai_chat", "openai", "chat", "chat_completions"}:
            api_key = (os.environ.get("OPENAI_API_KEY", "") or "").strip()
            if not api_key:
                if force:
                    raise RuntimeError("OPENAI_API_KEY is empty")
                return {"enabled": False, "reason": "missing OPENAI_API_KEY", "prompt_file": str(prompt_path)}
            res = _openai_chat(
                base_url=base_url,
                api_key=api_key,
                model=model,
                system=system,
                user=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
            )
            content = (
                (res.get("choices") or [{}])[0].get("message", {}).get("content", "")
                if isinstance(res, dict)
                else ""
            )
            usage = res.get("usage", {}) if isinstance(res, dict) else {}
            provider_used = "openai_chat"

        elif provider_norm in {"openai_responses", "responses", "openai_response"}:
            api_key = (os.environ.get("OPENAI_API_KEY", "") or "").strip()
            if not api_key:
                if force:
                    raise RuntimeError("OPENAI_API_KEY is empty")
                return {"enabled": False, "reason": "missing OPENAI_API_KEY", "prompt_file": str(prompt_path)}
            res = _openai_responses(
                base_url=base_url,
                api_key=api_key,
                model=model,
                system=system,
                user=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
            )
            content = _extract_openai_responses_text(res)
            usage = res.get("usage", {}) if isinstance(res, dict) else {}
            provider_used = "openai_responses"

        elif provider_norm in {"anthropic", "claude", "anthropic_messages"}:
            api_key = (os.environ.get("ANTHROPIC_API_KEY", "") or "").strip()
            auth_token = (os.environ.get("ANTHROPIC_AUTH_TOKEN", "") or "").strip()
            if not (api_key or auth_token):
                if force:
                    raise RuntimeError("ANTHROPIC_API_KEY/ANTHROPIC_AUTH_TOKEN is empty")
                return {
                    "enabled": False,
                    "reason": "missing ANTHROPIC_API_KEY/ANTHROPIC_AUTH_TOKEN",
                    "prompt_file": str(prompt_path),
                }
            res = _anthropic_messages(
                base_url=base_url,
                api_key=api_key,
                auth_token=auth_token,
                model=model,
                system=system,
                user=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
            )
            content = _extract_anthropic_text(res)
            usage = res.get("usage", {}) if isinstance(res, dict) else {}
            provider_used = "anthropic"

        elif provider_norm in {"claude_cli", "claude-p", "claude_p"}:
            ok, text, meta = _run_claude_cli(prompt=prompt, system=system, model=model, timeout_s=timeout_s)
            if not ok:
                return {"enabled": False, "reason": meta.get("stderr") or meta.get("reason") or "claude_cli_failed", "prompt_file": str(prompt_path)}
            content = text
            usage = {"meta": meta}
            provider_used = "claude_cli"

        elif provider_norm in {"codex_cli", "codex", "codex_exec"}:
            combined = f"{system}\n\n{prompt}"
            ok, text, meta = _run_codex_cli(
                prompt=combined,
                model=model,
                timeout_s=timeout_s,
                out_file=out_dir / "ai_review_codex_last_message.txt",
            )
            if not ok:
                return {"enabled": False, "reason": meta.get("stderr") or meta.get("reason") or "codex_cli_failed", "prompt_file": str(prompt_path)}
            content = text
            usage = {"meta": meta}
            provider_used = "codex_cli"

        else:
            raise ValueError(f"unknown llm provider: {provider}")
    except (HTTPError, URLError, TimeoutError) as exc:
        return {"enabled": False, "reason": f"llm_request_failed: {exc}", "prompt_file": str(prompt_path)}
    except Exception as exc:
        return {"enabled": False, "reason": f"llm_error: {exc}", "prompt_file": str(prompt_path)}

    resp_path = out_dir / "ai_review.md"
    resp_path.write_text(str(content).strip() + "\n", encoding="utf-8")

    return {
        "enabled": True,
        "provider": provider_used,
        "base_url": base_url,
        "model": model,
        "temperature": float(temperature),
        "max_tokens": int(max_tokens),
        "usage": usage,
        "prompt_file": str(prompt_path),
        "response_file": str(resp_path),
    }


@dataclass(frozen=True)
class ReviewConfig:
    userdata: str
    account: str
    account_type: str
    session: int
    review_date: date
    review_time: str
    wait: bool
    report_dir: Path
    write_excel: bool
    llm: bool
    llm_force: bool
    llm_provider: str
    llm_model: str
    llm_base_url: str
    llm_temperature: float
    llm_max_tokens: int
    llm_timeout_s: float


def run(cfg: ReviewConfig) -> Path:
    if cfg.wait:
        _wait_until_time(cfg.review_time)

    out_dir = Path(cfg.report_dir) / cfg.review_date.strftime("%Y-%m-%d")
    out_dir.mkdir(parents=True, exist_ok=True)

    trader = _connect_trader(cfg.userdata, session_id=int(cfg.session))
    account = _make_account(cfg.account, cfg.account_type)
    try:
        trader.subscribe(account)
        asset = _query_asset(trader, account)
        positions = _query_positions(trader, account)
        orders = _query_orders(trader, account)
        trades = _query_trades(trader, account)
    finally:
        try:
            trader.stop()
        except Exception:
            pass

    fetcher = DataFetcher(quiet=True)
    try:
        fetcher.connect()
        _fill_prices_for_positions(fetcher, positions)
    except Exception as exc:
        print(f"[WARN] market data unavailable: {exc}")

    pos_metrics = _derive_position_metrics(positions)
    trade_rows = _extract_trades_for_date(trades, cfg.review_date)
    trade_metrics = _summarize_trades(trade_rows)

    deltas: dict[str, Any] = {}
    prev_path = _find_prev_summary(Path(cfg.report_dir), cfg.review_date)
    if prev_path is not None:
        try:
            prev = json.loads(prev_path.read_text(encoding="utf-8"))
            prev_asset = prev.get("asset", {}) or {}
            prev_total = _to_float(prev_asset.get("total_asset", 0.0), 0.0)
            cur_total = _to_float(asset.get("total_asset", 0.0), 0.0)
            deltas["prev_date"] = str(prev.get("date", ""))
            if prev_total > 0 and cur_total > 0:
                deltas["delta_total_asset"] = float(cur_total - prev_total)
                deltas["delta_total_asset_pct"] = float((cur_total - prev_total) / prev_total) if prev_total > 0 else 0.0
        except Exception as exc:
            print(f"[WARN] read prev summary failed: {exc}")

    summary: dict[str, Any] = {
        "date": cfg.review_date.strftime("%Y-%m-%d"),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "account": {
            "account": cfg.account,
            "account_type": cfg.account_type,
            "session": int(cfg.session),
            "userdata": cfg.userdata,
        },
        "asset": asset,
        "positions": positions,
        "trades": trade_rows,
        "orders_raw_count": int(len(orders)),
        "metrics": {
            **pos_metrics,
            **trade_metrics,
        },
        "deltas_vs_prev": deltas,
    }

    ai_meta: dict[str, Any] = {}
    if cfg.llm:
        ai_meta = _generate_ai_review(
            out_dir,
            summary,
            provider=cfg.llm_provider,
            force=cfg.llm_force,
            model=cfg.llm_model,
            base_url=cfg.llm_base_url,
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
            timeout_s=cfg.llm_timeout_s,
        )
        summary["ai"] = ai_meta

    _write_json(out_dir / "summary.json", summary)
    pos_df = pd.DataFrame(positions)
    trades_df = pd.DataFrame(trade_rows)
    _write_csv(out_dir / "positions.csv", pos_df)
    _write_csv(out_dir / "trades.csv", trades_df)

    if cfg.write_excel:
        xlsx_path = out_dir / "review.xlsx"
        try:
            with pd.ExcelWriter(xlsx_path, engine="openpyxl") as w:
                pd.DataFrame(
                    [
                        {"key": "date", "value": summary["date"]},
                        {"key": "generated_at", "value": summary["generated_at"]},
                        {"key": "cash", "value": summary["asset"]["cash"]},
                        {"key": "total_asset", "value": summary["asset"]["total_asset"]},
                        {"key": "market_value", "value": summary["asset"]["market_value"]},
                        {"key": "turnover", "value": summary["metrics"]["turnover"]},
                        {"key": "fees", "value": summary["metrics"]["fees"]},
                        {"key": "total_unrealized_pnl", "value": summary["metrics"]["total_unrealized_pnl"]},
                        {"key": "prev_date", "value": deltas.get("prev_date", "")},
                        {"key": "delta_total_asset", "value": deltas.get("delta_total_asset", "")},
                        {"key": "delta_total_asset_pct", "value": deltas.get("delta_total_asset_pct", "")},
                    ]
                ).to_excel(w, sheet_name="Summary", index=False)
                pos_df.to_excel(w, sheet_name="Positions", index=False)
                trades_df.to_excel(w, sheet_name="Trades", index=False)
                if ai_meta:
                    pd.DataFrame([ai_meta]).to_excel(w, sheet_name="AI", index=False)
        except ImportError as exc:
            raise RuntimeError("Excel output requires openpyxl: pip install openpyxl") from exc

    md_lines: list[str] = []
    md_lines.append(f"# 收盘复盘 {summary['date']}")
    md_lines.append("")
    md_lines.append("## 概览")
    md_lines.append(
        f"- 现金：{_format_money(summary['asset']['cash'])}；总资产：{_format_money(summary['asset']['total_asset'])}；"
        f"持仓市值：{_format_money(summary['asset']['market_value'])}"
    )
    md_lines.append(
        f"- 今日成交笔数：{int(summary['metrics']['trade_count'])}；成交额(双边)：{_format_money(summary['metrics']['turnover'])}；"
        f"费用：{_format_money(summary['metrics']['fees'])}"
    )
    md_lines.append(f"- 持仓浮动盈亏：{_format_money(summary['metrics']['total_unrealized_pnl'])}")
    if deltas.get("prev_date"):
        md_lines.append(
            f"- 相对上一份复盘({deltas.get('prev_date')}): 总资产变动 {_format_money(deltas.get('delta_total_asset', 0.0))}"
            f" ({_format_pct(deltas.get('delta_total_asset_pct', 0.0))})"
        )
    md_lines.append("")

    md_lines.append("## 当前持仓")
    if positions:
        headers = ["代码", "名称", "数量", "成本价", "最新价", "市值", "浮盈亏", "浮盈亏%"]
        rows = [
            [
                str(p.get("code_jq", p.get("code", ""))),
                str(p.get("name", "")),
                str(int(p.get("volume", 0) or 0)),
                _format_money(p.get("avg_price", 0.0)),
                _format_money(p.get("last_price", 0.0)),
                _format_money(p.get("market_value", 0.0)),
                _format_money(p.get("unrealized_pnl", 0.0)),
                _format_pct(p.get("unrealized_pnl_pct", 0.0)),
            ]
            for p in positions
        ]
        md_lines.append(_render_md_table(headers, rows))
    else:
        md_lines.append("- 无持仓")
    md_lines.append("")

    md_lines.append("## 今日成交")
    if trade_rows:
        headers = ["时间", "代码", "方向", "价格", "数量", "金额"]
        rows = [
            [
                str(t.get("time", "")),
                str(t.get("code_jq", t.get("code", ""))),
                str(t.get("side", "")),
                _format_money(t.get("price", 0.0)),
                str(int(t.get("volume", 0) or 0)),
                _format_money(t.get("amount", 0.0)),
            ]
            for t in trade_rows
        ]
        md_lines.append(_render_md_table(headers, rows))
    else:
        md_lines.append("- 无成交（或成交查询接口不可用）")
    md_lines.append("")

    md_lines.append("## AI 复盘")
    if ai_meta.get("enabled"):
        try:
            ai_text = (out_dir / "ai_review.md").read_text(encoding="utf-8").strip()
        except Exception:
            ai_text = ""
        md_lines.append(ai_text or "- AI 输出为空")
    else:
        md_lines.append(f"- 未生成：{ai_meta.get('reason', 'llm disabled')}")
        if ai_meta.get("prompt_file"):
            md_lines.append(f"- Prompt：`{ai_meta['prompt_file']}`")
    md_lines.append("")

    (out_dir / "review.md").write_text("\n".join(md_lines), encoding="utf-8")
    print(f"[OK] review written: {out_dir}")
    return out_dir


def _parse_date(s: str) -> date:
    return datetime.strptime(str(s), "%Y-%m-%d").date()


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Daily review after market close (miniQMT/xtquant)")
    p.add_argument("--userdata", default=os.environ.get("QMT_USERDATA", ""), help="miniQMT userdata_mini 路径")
    p.add_argument("--account", default=os.environ.get("QMT_ACCOUNT", ""), help="资金账号")
    p.add_argument("--account-type", default=os.environ.get("QMT_ACCOUNT_TYPE", "STOCK"), help="账户类型（默认 STOCK）")
    p.add_argument("--session", type=int, default=int(os.environ.get("QMT_SESSION", "123456")), help="xtquant session id")
    p.add_argument("--review-date", default=date.today().strftime("%Y-%m-%d"), help="复盘日期 YYYY-MM-DD（默认今天）")
    p.add_argument("--review-time", default=os.environ.get("REVIEW_TIME", "15:30"), help="复盘时间 HH:MM（默认15:30）")
    p.add_argument("--wait", action="store_true", help="启动后等待到 review-time 再执行")
    p.add_argument(
        "--report-dir",
        default=os.environ.get("REVIEW_REPORT_DIR", str(Path("docs") / "output" / "review")),
        help="输出目录（默认 docs/output/review）",
    )
    p.add_argument("--no-excel", action="store_true", help="不输出 Excel（review.xlsx）")

    p.add_argument("--llm", action="store_true", help="启用 LLM 复盘（OpenAI/Anthropic 任选其一）")
    p.add_argument("--llm-force", action="store_true", help="强制 LLM：缺 key/请求失败则报错退出")
    p.add_argument(
        "--llm-provider",
        default=os.environ.get("REVIEW_LLM_PROVIDER", "openai_chat"),
        choices=["openai_chat", "openai_responses", "anthropic", "claude", "claude_cli", "codex_cli"],
        help="LLM 提供方：openai_chat/openai_responses/anthropic(claude)/claude_cli/codex_cli",
    )
    p.add_argument("--llm-model", default=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"))
    p.add_argument("--llm-base-url", default=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    p.add_argument("--llm-temperature", type=float, default=float(os.environ.get("OPENAI_TEMPERATURE", "0.2")))
    p.add_argument("--llm-max-tokens", type=int, default=int(os.environ.get("OPENAI_MAX_TOKENS", "900")))
    p.add_argument("--llm-timeout-s", type=float, default=float(os.environ.get("OPENAI_TIMEOUT_S", "60")))

    args = p.parse_args(argv)
    if not str(args.userdata).strip():
        p.error("--userdata is required (or set QMT_USERDATA)")
    if not str(args.account).strip():
        p.error("--account is required (or set QMT_ACCOUNT)")

    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    provider = str(args.llm_provider or "openai_chat").strip().lower()
    llm_model = str(args.llm_model)
    llm_base_url = str(args.llm_base_url)
    model_explicit = _argv_has(raw_argv, "--llm-model")
    base_url_explicit = _argv_has(raw_argv, "--llm-base-url")

    if provider in {"anthropic", "claude", "claude_cli"}:
        if not base_url_explicit:
            llm_base_url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
        if not model_explicit:
            llm_model = (
                os.environ.get("ANTHROPIC_MODEL", "")
                or os.environ.get("ANTHROPIC_DEFAULT_OPUS_MODEL", "")
                or ("opus" if provider == "claude_cli" else "claude-3-5-sonnet-20241022")
            )

    if provider in {"codex_cli"}:
        if not model_explicit:
            llm_model = ""
        if not base_url_explicit:
            llm_base_url = ""

    cfg = ReviewConfig(
        userdata=str(args.userdata),
        account=str(args.account),
        account_type=str(args.account_type),
        session=int(args.session),
        review_date=_parse_date(str(args.review_date)),
        review_time=str(args.review_time),
        wait=bool(args.wait),
        report_dir=Path(str(args.report_dir)),
        write_excel=not bool(args.no_excel),
        llm=bool(args.llm),
        llm_force=bool(args.llm_force),
        llm_provider=str(provider),
        llm_model=llm_model,
        llm_base_url=llm_base_url,
        llm_temperature=float(args.llm_temperature),
        llm_max_tokens=int(args.llm_max_tokens),
        llm_timeout_s=float(args.llm_timeout_s),
    )

    try:
        run(cfg)
    except Exception as exc:
        print(f"[ERROR] review failed: {exc}")
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
