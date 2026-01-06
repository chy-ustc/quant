#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ETF 轮动：paper/live 运行入口（miniQMT/xtquant）。

特点：
- 复用 `quant_etf_rotation.backtest.etf_rotation_engine` 的动量打分口径
- 信号使用日线；执行价格使用实时 tick（或最新价）
- 默认不下单；需要显式传 `--place-orders` 才会发送委托

示例（只看信号）：
  cd src/trading
  python run_trading.py signal

示例（查询账户）：
  python run_trading.py status --userdata D:\\...\\userdata_mini --account 1000000365

示例（按信号调仓，下单需要显式确认）：
  python run_trading.py rebalance --userdata D:\\...\\userdata_mini --account 1000000365 --place-orders
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

# 加载 .env 配置文件
try:
    from dotenv import load_dotenv
    _env_file = Path(__file__).resolve().parents[3] / ".env"
    if _env_file.exists():
        load_dotenv(_env_file, override=False)
except ImportError:
    pass  # python-dotenv 未安装时跳过

from ..backtest.etf_rotation_engine import RotationSignal, select_rotation_target
from ..miniqmt.data_fetcher import DataFetcher
from ..miniqmt.xtquant_env import ensure_xtquant
from .notifier import PushPlusNotifier, WebhookNotifier, WeComAppNotifier


def _default_pool() -> tuple[str, ...]:
    return (
        "159915.XSHE",  # 创业板ETF
        "518880.XSHG",  # 黄金ETF
        "513100.XSHG",  # 纳指ETF
        "511220.XSHG",  # 城投债ETF
        "511880.XSHG",  # 银华日利（防御ETF）
    )


# ETF 名称映射
ETF_NAMES: dict[str, str] = {
    "159915.XSHE": "创业板ETF",
    "159915.SZ": "创业板ETF",
    "518880.XSHG": "黄金ETF",
    "518880.SH": "黄金ETF",
    "513100.XSHG": "纳指ETF",
    "513100.SH": "纳指ETF",
    "511220.XSHG": "城投债ETF",
    "511220.SH": "城投债ETF",
    "511880.XSHG": "银华日利",
    "511880.SH": "银华日利",
}


def _get_etf_name(code: str) -> str:
    """获取 ETF 名称，未知则返回代码"""
    return ETF_NAMES.get(code, code)


def convert_jq_to_xt(code: str) -> str:
    if code.endswith(".XSHG"):
        return code.replace(".XSHG", ".SH")
    if code.endswith(".XSHE"):
        return code.replace(".XSHE", ".SZ")
    return code


def convert_xt_to_jq(code: str) -> str:
    if code.endswith(".SH"):
        return code.replace(".SH", ".XSHG")
    if code.endswith(".SZ"):
        return code.replace(".SZ", ".XSHE")
    return code


def _parse_hhmm(s: str) -> tuple[int, int]:
    hh, mm = (int(x) for x in str(s).split(":"))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"invalid HH:MM: {s!r}")
    return hh, mm


def _wait_until_trade_time(trade_time: str) -> None:
    hh, mm = _parse_hhmm(trade_time)
    while True:
        now = datetime.now()
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now >= target:
            return
        time.sleep(min(5.0, max(0.2, (target - now).total_seconds())))


def _safe_last_price(df: pd.DataFrame) -> float:
    try:
        v = float(df["close"].iloc[-1])
    except Exception:
        return 0.0
    return v if v > 0 else 0.0


def _infer_end_offset_for_intraday_decision(daily_df: pd.DataFrame) -> int:
    """
    交易时点（如 14:20）做决策：若日线数据已包含“今天”的 bar，则丢弃它，避免使用未完成日K。
    """
    if daily_df is None or daily_df.empty:
        return 0
    try:
        last_day = pd.Timestamp(daily_df.index[-1]).date()
    except Exception:
        return 0
    return 1 if last_day >= date.today() else 0


def _auto_download_history(fetcher: DataFetcher, pool: Iterable[str], *, signal_mode: str) -> None:
    """
    尽量把“最新行情”下载到 miniQMT 本地缓存，避免用陈旧数据出信号/下单。

    - 日线：增量下载（start_time=""）
    - 分钟线：仅在 jq 模式需要，尽量下载当天 09:30 起的 1m
    """
    mode = str(signal_mode or "").strip().lower()
    today_yyyymmdd = datetime.now().strftime("%Y%m%d")
    minute_start = f"{today_yyyymmdd}093000"

    for code in pool:
        xt_code = convert_jq_to_xt(code)
        try:
            fetcher.download_history(xt_code, period="1d", start_time="")
        except Exception as exc:
            print(f"[WARN] download 1d failed: {xt_code} {exc}")

        if mode in ("jq",):
            try:
                fetcher.download_history(xt_code, period="1m", start_time=minute_start)
            except Exception as exc:
                print(f"[WARN] download 1m failed: {xt_code} {exc}")


def _calc_atr_from_daily_ohlc(daily_df: pd.DataFrame, *, period: int) -> float:
    if daily_df is None or daily_df.empty or int(period) <= 0:
        return 0.0
    df = daily_df.copy()
    # 避免用到“今日未完成日K”
    if _infer_end_offset_for_intraday_decision(df) == 1:
        df = df.iloc[:-1].copy()
    if df.empty:
        return 0.0
    for c in ("high", "low", "close"):
        if c not in df.columns:
            return 0.0
    df = df.sort_index()

    prev_close = df["close"].shift(1)
    tr1 = (df["high"] - df["low"]).abs()
    tr2 = (df["high"] - prev_close).abs()
    tr3 = (df["low"] - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(int(period), min_periods=int(period)).mean()
    v = float(atr.iloc[-1]) if not atr.empty else 0.0
    return v if v > 0 else 0.0


def _append_intraday_price_as_today_close(
    fetcher: DataFetcher,
    *,
    code: str,
    daily_df: pd.DataFrame,
    closes: list[float],
    intraday_price: float,
) -> list[float]:
    """
    对齐 JoinQuant：日线历史（到昨日） + 盘中价格作为“今天 close”。

    - 若日线数据已包含“今天”的 bar，则先丢弃它（避免未完成日K/口径不一致）
    - 再把 intraday_price 追加到序列末尾
    """
    px = float(intraday_price)
    if px <= 0:
        return list(closes)

    out = list(closes)
    if daily_df is not None and not daily_df.empty:
        try:
            last_day = pd.Timestamp(daily_df.index[-1]).date()
        except Exception:
            last_day = None
        if last_day == date.today() and out:
            out = out[:-1]

    out.append(px)
    return out


def _previous_minute_close(fetcher: DataFetcher, code: str) -> float:
    """
    JoinQuant 的 get_previous_minute_price：取前 1 分钟收盘价（而不是当前分钟的可能未完成 bar）。
    """
    xt_code = convert_jq_to_xt(code)
    try:
        df = fetcher.get_kline_data(xt_code, period="1m", count=3)
    except Exception:
        return 0.0
    if df is None or df.empty or "close" not in df.columns:
        return 0.0
    if len(df) >= 2:
        return float(df["close"].iloc[-2])
    return float(df["close"].iloc[-1])


def _fetch_daily_closes(
    fetcher: DataFetcher,
    codes: Iterable[str],
    *,
    count: int,
) -> tuple[dict[str, list[float]], dict[str, pd.DataFrame]]:
    closes_by_code: dict[str, list[float]] = {}
    frames: dict[str, pd.DataFrame] = {}
    for code in codes:
        xt_code = convert_jq_to_xt(code)
        df = fetcher.get_kline_data(xt_code, period="1d", count=count)
        frames[code] = df
        frames[xt_code] = df
        closes_by_code[code] = [float(x) for x in df["close"].astype("float64").tolist()]
    return closes_by_code, frames


def _apply_intraday_prices(
    fetcher: DataFetcher,
    pool: tuple[str, ...],
    closes_by_code: dict[str, list[float]],
    frames: dict[str, pd.DataFrame],
    signal_mode: str,
) -> None:
    """
    将盘中价格追加到 closes 序列末尾（就地修改）。

    当实时价格获取失败时，使用日线最后一个收盘价作为 fallback，
    避免追加 0.0 导致动量计算异常。
    """
    for c in pool:
        if signal_mode == "jq":
            px = _previous_minute_close(fetcher, c)
        else:
            tick = fetcher.get_realtime_tick(convert_jq_to_xt(c))
            px = float(tick.price) if tick and tick.price > 0 else 0.0

        # 如果实时价格获取失败（px<=0），使用日线最后一个收盘价作为 fallback
        if px <= 0 and closes_by_code.get(c):
            px = float(closes_by_code[c][-1]) if closes_by_code[c] else 0.0
            if px > 0:
                print(f"[WARN] {c} 实时价格获取失败，使用日线收盘价 {px:.4f} 作为今日价格")

        # 只有价格有效时才追加
        if px > 0:
            closes_by_code[c] = _append_intraday_price_as_today_close(
                fetcher, code=c, daily_df=frames[c], closes=closes_by_code[c], intraday_price=px
            )
        else:
            print(f"[WARN] {c} 无法获取有效价格，将使用已完成日线数据")


@dataclass(frozen=True)
class AccountSnapshot:
    cash: float
    positions: dict[str, int]  # code -> volume
    avg_price: dict[str, float]  # code -> avg_price


def _connect_trader(userdata_path: str, session_id: int):
    ensure_xtquant()
    from xtquant.xttrader import XtQuantTrader

    trader = XtQuantTrader(userdata_path, int(session_id))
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
    from xtquant.xttype import StockAccount

    return StockAccount(str(account_id), str(account_type))


def _query_account_snapshot(trader, account) -> AccountSnapshot:
    asset = trader.query_stock_asset(account)
    cash = float(getattr(asset, "cash", 0.0) or 0.0)
    positions = trader.query_stock_positions(account) or []

    pos_map: dict[str, int] = {}
    avg_map: dict[str, float] = {}
    for p in positions:
        code = str(getattr(p, "stock_code", "") or "")
        # 使用 can_use_volume（可卖数量）而非 volume（总持仓）
        vol = int(getattr(p, "can_use_volume", 0) or getattr(p, "volume", 0) or 0)
        if not code or vol <= 0:
            continue
        pos_map[code] = pos_map.get(code, 0) + vol
        cand = None
        for name in ("avg_price", "avg_cost", "cost_price", "open_price", "m_dOpenPrice"):
            if hasattr(p, name):
                cand = getattr(p, name)
                if cand is not None:
                    break
        try:
            avg = float(cand or 0.0)
        except Exception:
            avg = 0.0
        if not math.isfinite(avg) or avg <= 0:
            avg = 0.0
        avg_map[code] = avg
    return AccountSnapshot(cash=cash, positions=pos_map, avg_price=avg_map)


def _pick_single_holding(positions: dict[str, int], pool_xt: set[str]) -> Optional[str]:
    """返回池内持仓最大的标的（若有多个则返回持仓量最大的）"""
    held = [(c, v) for c, v in positions.items() if v > 0 and c in pool_xt]
    if len(held) == 0:
        return None
    if len(held) == 1:
        return held[0][0]
    # 多持仓时返回持仓量最大的
    held.sort(key=lambda x: x[1], reverse=True)
    return held[0][0]


def _get_extra_holdings(positions: dict[str, int], pool_xt: set[str], keep: set[str]) -> list[tuple[str, int]]:
    """获取需要清仓的多余持仓（除了 keep 集合之外的池内持仓）"""
    extras = []
    for code, vol in positions.items():
        if vol > 0 and code in pool_xt and code not in keep:
            extras.append((code, vol))
    return extras


def _wait_order_filled(
    trader,
    account,
    order_id: int,
    *,
    timeout_s: float = 30.0,
    poll_interval_s: float = 0.5,
) -> bool:
    """
    等待订单成交或超时。

    Returns:
        True 如果订单已成交/部分成交，False 如果超时或订单失败
    """
    if order_id <= 0:
        return False

    import time as _time
    start = _time.time()
    while _time.time() - start < timeout_s:
        try:
            orders = trader.query_stock_orders(account)
            if orders:
                for o in orders:
                    if int(getattr(o, "order_id", 0) or 0) == order_id:
                        status = int(getattr(o, "order_status", 0) or 0)
                        # xtquant 订单状态：
                        # 50=待报, 51=已报, 52=部成, 53=已成, 54=部撤, 55=已撤, 56=废单
                        if status in (53, 52, 54):  # 已成、部成、部撤
                            return True
                        if status in (55, 56):  # 已撤、废单
                            return False
        except Exception as e:
            print(f"[WARN] query_stock_orders error: {e}")
        trader.sleep(poll_interval_s)

    print(f"[WARN] order {order_id} wait timeout after {timeout_s}s")
    return False


def _check_order_id(order_id: int, action: str) -> bool:
    """检查 order_id 是否有效，负数表示下单失败"""
    if order_id < 0:
        print(f"[ERROR] {action} order failed, order_id={order_id}")
        return False
    return True


def _calc_buy_size(
    *,
    cash: float,
    price: float,
    lot_size: int,
    cash_buffer: float,
    commission_rate: float,
    min_commission: float,
) -> int:
    if cash <= 0 or price <= 0:
        return 0
    usable_cash = float(cash) * (1.0 - float(cash_buffer))
    lot = int(lot_size) if int(lot_size) > 0 else 1
    size = int(usable_cash / float(price))
    size = (size // lot) * lot
    if size <= 0:
        return 0

    def commission(s: int) -> float:
        value = float(abs(s)) * float(price)
        return max(float(min_commission), value * float(commission_rate))

    while size > 0:
        total = float(size) * float(price) + commission(size)
        if total <= usable_cash:  # 使用 usable_cash 而非 cash，保证 cash_buffer 生效
            break
        size = ((size - lot) // lot) * lot

    return max(0, int(size))


def _print_signal(sig: RotationSignal, topn: int = 5) -> None:
    print(f"[SIGNAL] target={sig.target!r} candidates={len(sig.scored)}")
    if not sig.scored:
        return
    ranked = sorted(sig.scored.items(), key=lambda kv: kv[1].score, reverse=True)[: int(topn)]
    for code, m in ranked:
        print(
            f"- {code}: score={m.score:.4f} ann={m.annualized_returns:.4f} r2={m.r_squared:.4f} "
            f"short={m.short_return:.4f} loss_ok={m.loss_filter_pass}"
        )


def _format_signal_message(sig: RotationSignal, *, topn: int = 5, html: bool = True) -> str:
    """格式化信号消息，支持 HTML 格式"""
    if html:
        return _format_signal_html(sig, topn=topn)
    # 纯文本格式
    lines = [
        f"[TIME] {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"[SIGNAL] target={sig.target!r} candidates={len(sig.scored)}",
    ]
    if sig.scored:
        ranked = sorted(sig.scored.items(), key=lambda kv: kv[1].score, reverse=True)[: int(topn)]
        for code, m in ranked:
            name = _get_etf_name(code)
            lines.append(f"- {name}({code}): score={m.score:.4f}")
    return "\n".join(lines)


def _format_signal_html(sig: RotationSignal, *, topn: int = 5) -> str:
    """生成 HTML 格式的信号消息"""
    target_name = _get_etf_name(sig.target) if sig.target else "空仓"
    target_code = sig.target or ""
    gen_time = f"{datetime.now():%Y-%m-%d %H:%M:%S}"

    html = f"""<h3>📊 ETF轮动信号</h3>
 <p><b>生成时间：</b>{gen_time}</p>
 <p><b>目标持仓：</b><span style="color:#e74c3c;font-size:16px;">{target_name}</span> {target_code}</p>
 <p><b>候选数量：</b>{len(sig.scored)}</p>
 <hr/>
 <p><b>排名详情：</b></p>
 <table border="1" cellpadding="5" cellspacing="0" style="border-collapse:collapse;">
<tr style="background:#f0f0f0;"><th>排名</th><th>名称</th><th>代码</th><th>得分</th><th>年化</th><th>R²</th></tr>"""

    if sig.scored:
        ranked = sorted(sig.scored.items(), key=lambda kv: kv[1].score, reverse=True)[: int(topn)]
        for i, (code, m) in enumerate(ranked, 1):
            name = _get_etf_name(code)
            color = "#e74c3c" if i == 1 else "#333"
            html += f"""<tr><td>{i}</td><td style="color:{color};">{name}</td><td>{code}</td>"""
            html += f"""<td>{m.score:.4f}</td><td>{m.annualized_returns:.2%}</td><td>{m.r_squared:.4f}</td></tr>"""

    html += "</table>"
    return html


def _format_stoploss_message(
    *,
    holdings: list[dict],
    use_fixed: bool,
    stop_loss: float,
    use_atr: bool,
    atr_period: int,
    atr_multiplier: float,
    atr_exclude_defensive: bool,
    defensive_xt: str | None,
    place_orders: bool,
    html: bool,
) -> str:
    gen_time = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    fixed_desc = f"开（阈值={stop_loss:.2f}，约{(stop_loss - 1.0):.0%}）" if use_fixed else "关"
    atr_desc = f"开（周期={atr_period}，倍数={atr_multiplier:g}）" if use_atr else "关"
    if atr_exclude_defensive and defensive_xt:
        atr_desc += f"，防守({defensive_xt})不启用"
    mode_desc = "会下单卖出" if place_orders else "仅发信号（不下单）"

    triggered = sum(1 for h in holdings if h.get("hit_any"))
    total = len(holdings)

    if not html:
        lines = [
            f"[TIME] {gen_time}",
            f"[止损巡检] 持仓={total} 触发={triggered} 模式={mode_desc}",
            f"[参数] 固定止损={fixed_desc} | ATR止损={atr_desc}",
        ]
        if not holdings:
            lines.append("- 当前无持仓")
            return "\n".join(lines)

        for h in holdings:
            code = str(h["code"])
            name = str(h["name"])
            vol = int(h["vol"])
            avg = float(h.get("avg", 0.0) or 0.0)
            px = float(h.get("px", 0.0) or 0.0)
            pnl_pct = float(h.get("pnl_pct", 0.0) or 0.0)
            fixed_stop = h.get("fixed_stop")
            atr_stop = h.get("atr_stop")
            reason = str(h.get("reason") or "正常")

            fixed_s = f"{float(fixed_stop):.4f}" if fixed_stop else "-"
            atr_s = f"{float(atr_stop):.4f}" if atr_stop else "-"
            lines.append(
                f"- {name}({code}) 持仓={vol} 成本={avg:.4f} 现价={px:.4f} 盈亏={pnl_pct:.2%} "
                f"固定线={fixed_s} ATR线={atr_s} 结果={reason}"
            )
        return "\n".join(lines)

    html_msg = f"""<h3>ETF轮动止损巡检</h3>
<p><b>生成时间：</b>{gen_time}</p>
<p><b>巡检模式：</b>{mode_desc}</p>
<p><b>触发情况：</b>持仓 {total}，触发 {triggered}</p>
<p><b>参数：</b>固定止损：{fixed_desc}；ATR止损：{atr_desc}</p>
<hr/>
<table border="1" cellpadding="5" cellspacing="0" style="border-collapse:collapse;">
<tr style="background:#f0f0f0;">
  <th>名称</th><th>代码</th><th>持仓</th><th>成本</th><th>现价</th><th>盈亏</th><th>固定止损线</th><th>ATR止损线</th><th>结果</th>
</tr>"""

    if not holdings:
        html_msg += """<tr><td colspan="9" style="text-align:center;">当前无持仓</td></tr>"""
    else:
        for h in holdings:
            code = str(h["code"])
            name = str(h["name"])
            vol = int(h["vol"])
            avg = float(h.get("avg", 0.0) or 0.0)
            px = float(h.get("px", 0.0) or 0.0)
            pnl_pct = float(h.get("pnl_pct", 0.0) or 0.0)
            fixed_stop = h.get("fixed_stop")
            atr_stop = h.get("atr_stop")
            reason = str(h.get("reason") or "正常")
            hit_any = bool(h.get("hit_any"))

            fixed_s = f"{float(fixed_stop):.4f}" if fixed_stop else "-"
            atr_s = f"{float(atr_stop):.4f}" if atr_stop else "-"
            color = "#e74c3c" if hit_any else "#333"
            html_msg += f"""<tr>
<td style="color:{color};">{name}</td><td>{code}</td><td>{vol}</td>
<td>{avg:.4f}</td><td>{px:.4f}</td><td>{pnl_pct:.2%}</td>
<td>{fixed_s}</td><td>{atr_s}</td><td style="color:{color};">{reason}</td>
</tr>"""

    html_msg += "</table>"
    return html_msg


def _notify(args, content: str, *, fallback_text: str | None = None) -> None:
    fmt = str(getattr(args, "notify_format", "") or "").strip().lower() or str(
        os.environ.get("TRADING_NOTIFY_WEBHOOK_FORMAT", "wecom")
    ).strip().lower()
    timeout_s = float(getattr(args, "notify_timeout_s", 10.0) or 10.0)
    strict = bool(getattr(args, "notify_strict", False))

    if fmt == "pushplus":
        token = str(getattr(args, "pushplus_token", "") or "").strip() or str(
            os.environ.get("PUSHPLUS_TOKEN", "") or ""
        ).strip()
        if not token:
            print("[WARN] notify skipped: missing PUSHPLUS_TOKEN")
            return
        title = (
            str(getattr(args, "pushplus_title", "") or "").strip()
            or str(os.environ.get("PUSHPLUS_TITLE", "") or "").strip()
            or "ETF轮动信号"
        )
        mail = str(getattr(args, "pushplus_mail", "") or "").strip() or str(
            os.environ.get("PUSHPLUS_MAIL", "") or ""
        ).strip()

        # 发送到微信公众号
        res = PushPlusNotifier(token=token, title=title, timeout_s=timeout_s, strict=strict).send(content)
        if not res.ok:
            print(f"[WARN] pushplus wechat notify failed: {res}")
            # 兼容性回退：少数情况下 html 模板可能被服务端校验拒绝，回退到 txt 尝试保证能收到通知。
            fallback = fallback_text if (fallback_text is not None and str(fallback_text).strip()) else content
            res_fallback = PushPlusNotifier(token=token, title=title, template="txt", timeout_s=timeout_s, strict=False).send(
                fallback
            )
            if not res_fallback.ok:
                print(f"[WARN] pushplus wechat notify fallback failed: {res_fallback}")

        # 同时发送到邮箱
        if mail:
            res2 = PushPlusNotifier(
                token=token, title=title, channel="mail", to=mail, timeout_s=timeout_s, strict=strict
            ).send(content)
            if not res2.ok:
                print(f"[WARN] pushplus mail notify failed: {res2}")
                res2_fallback = PushPlusNotifier(
                    token=token, title=title, channel="mail", to=mail, template="txt", timeout_s=timeout_s, strict=False
                ).send(content)
                if not res2_fallback.ok:
                    print(f"[WARN] pushplus mail notify fallback failed: {res2_fallback}")
        return

    elif fmt == "wecom_app":
        corp_id = str(getattr(args, "wecom_corp_id", "") or "").strip() or str(os.environ.get("WECOM_CORP_ID", "") or "")
        corp_secret = str(getattr(args, "wecom_corp_secret", "") or "").strip() or str(
            os.environ.get("WECOM_CORP_SECRET", "") or ""
        )
        agent_id_s = str(getattr(args, "wecom_agent_id", "") or "").strip() or str(os.environ.get("WECOM_AGENT_ID", "") or "")
        to_user = str(getattr(args, "wecom_to_user", "") or "").strip() or str(os.environ.get("WECOM_TO_USER", "") or "")

        if not (corp_id and corp_secret and agent_id_s and to_user):
            print("[WARN] notify skipped: missing WECOM_CORP_ID/WECOM_CORP_SECRET/WECOM_AGENT_ID/WECOM_TO_USER")
            return
        res = WeComAppNotifier(
            corp_id=corp_id,
            corp_secret=corp_secret,
            agent_id=int(agent_id_s),
            to_user=to_user,
            timeout_s=timeout_s,
            strict=strict,
        ).send(content)
    else:
        url = str(getattr(args, "notify_webhook", "") or "").strip() or str(
            os.environ.get("TRADING_NOTIFY_WEBHOOK_URL", "") or ""
        ).strip()
        if not url:
            return
        res = WebhookNotifier(url=url, fmt=fmt, timeout_s=timeout_s, strict=strict).send(content)

    if not res.ok:
        print(f"[WARN] notify failed: {res}")


def cmd_signal(args) -> int:
    if args.wait:
        _wait_until_trade_time(str(args.trade_time))

    fetcher = DataFetcher()
    pool = tuple(args.pool) if args.pool else _default_pool()
    if bool(getattr(args, "auto_download", True)):
        _auto_download_history(fetcher, pool, signal_mode=str(args.signal_mode or "yesterday"))
    closes_by_code, frames = _fetch_daily_closes(fetcher, pool, count=int(args.history_count))

    signal_mode = str(args.signal_mode or "yesterday").strip().lower()
    if signal_mode in ("jq", "today"):
        _apply_intraday_prices(fetcher, pool, closes_by_code, frames, signal_mode)
        end_offset = 0
    else:
        # 盘中决策默认用"已完成日线"：若某标的日线已包含今日日K，则仅对该标的丢弃之，避免用全局 end_offset 误伤其它标的。
        for c in pool:
            if _infer_end_offset_for_intraday_decision(frames[c]) == 1 and closes_by_code.get(c):
                closes_by_code[c] = closes_by_code[c][:-1]
        end_offset = 0

    sig = select_rotation_target(
        closes_by_code,
        lookback_days=int(args.lookback_days),
        loss=float(args.loss),
        use_short_momentum=bool(args.use_short_momentum),
        short_lookback_days=int(args.short_lookback_days),
        short_momentum_threshold=float(args.short_momentum_threshold),
        min_score_threshold=float(args.min_score_threshold),
        max_score_threshold=float(args.max_score_threshold),
        defensive_etf=str(args.defensive_etf) if args.defensive_etf else None,
        end_offset=int(end_offset),
    )
    _print_signal(sig, topn=int(args.topn))

    fmt = str(getattr(args, "notify_format", "") or "").strip().lower() or str(
        os.environ.get("TRADING_NOTIFY_WEBHOOK_FORMAT", "wecom")
    ).strip().lower()
    html = fmt == "pushplus"
    notify_topn = int(args.topn)
    if fmt == "pushplus":
        notify_topn = min(notify_topn, 2)
    msg_html = _format_signal_message(sig, topn=notify_topn, html=True)
    msg_txt = _format_signal_message(sig, topn=notify_topn, html=False)
    _notify(args, msg_html if html else msg_txt, fallback_text=msg_txt)
    return 0


def cmd_status(args) -> int:
    userdata = str(args.userdata or "").strip()
    account_id = str(args.account or "").strip()
    if not userdata or not account_id:
        raise SystemExit("--userdata and --account are required for status")

    trader = _connect_trader(userdata, session_id=int(args.session))
    try:
        account = _make_account(account_id, account_type=str(args.account_type))
        trader.subscribe(account)
        snap = _query_account_snapshot(trader, account)
    finally:
        trader.stop()

    print(f"[ASSET] cash={snap.cash:.2f} positions={len(snap.positions)}")
    for code, vol in sorted(snap.positions.items()):
        avg = snap.avg_price.get(code, 0.0)
        print(f"- {code}: volume={vol} avg_price={avg:.4f}")
    lines = [f"[ASSET] cash={snap.cash:.2f} positions={len(snap.positions)}"]
    for code, vol in sorted(snap.positions.items()):
        avg = snap.avg_price.get(code, 0.0)
        lines.append(f"- {code}: volume={vol} avg_price={avg:.4f}")
    _notify(args, "\n".join(lines))
    return 0


def cmd_stoploss(args) -> int:
    pool = tuple(args.pool) if args.pool else _default_pool()
    pool_xt = {convert_jq_to_xt(c) for c in pool}

    if args.wait:
        _wait_until_trade_time(str(args.trade_time))

    fetcher = DataFetcher()
    if bool(getattr(args, "auto_download", True)):
        # 止损检查需要 1m（取前1分钟）+ 1d（算ATR）
        _auto_download_history(fetcher, pool, signal_mode="jq")

    userdata = str(args.userdata or "").strip()
    account_id = str(args.account or "").strip()
    if not userdata or not account_id:
        raise SystemExit("--userdata and --account are required for stoploss")

    stop_loss = float(args.stop_loss)
    use_fixed = bool(args.use_fixed_stop)
    use_atr = bool(args.use_atr_stop)
    atr_period = int(args.atr_period)
    atr_multiplier = float(args.atr_multiplier)
    atr_exclude_defensive = bool(args.atr_exclude_defensive)
    defensive = str(args.defensive_etf or "").strip() or None
    if defensive is None and "511880.XSHG" in pool:
        defensive = "511880.XSHG"
    defensive_xt = convert_jq_to_xt(defensive) if defensive else None
    notify_always = bool(getattr(args, "notify_always", False))

    trader = _connect_trader(userdata, session_id=int(args.session))
    try:
        ensure_xtquant()
        from xtquant import xtconstant

        account = _make_account(account_id, account_type=str(args.account_type))
        trader.subscribe(account)

        snap = _query_account_snapshot(trader, account)
        held = [(c, v) for c, v in snap.positions.items() if v > 0 and c in pool_xt]

        def _prev_min_price_xt(code_xt: str) -> float:
            try:
                df = fetcher.get_kline_data(code_xt, period="1m", count=3)
            except Exception:
                return 0.0
            if df is None or df.empty or "close" not in df.columns:
                return 0.0
            if len(df) >= 2:
                return float(df["close"].iloc[-2])
            return float(df["close"].iloc[-1])

        def _daily_df_xt(code_xt: str) -> pd.DataFrame:
            return fetcher.get_kline_data(code_xt, period="1d", count=int(args.atr_history_count))

        def order_stock(code: str, side: str, volume: int, price: float) -> int:
            order_type = xtconstant.STOCK_BUY if side == "BUY" else xtconstant.STOCK_SELL
            if str(args.price_type).lower() == "fix":
                price_type = xtconstant.FIX_PRICE
                price_arg = float(price)
            else:
                price_type = xtconstant.LATEST_PRICE
                price_arg = 0.0
            return int(
                trader.order_stock(
                    account,
                    str(code),
                    int(order_type),
                    int(volume),
                    int(price_type),
                    float(price_arg),
                    str(args.strategy_name or "etf_rotation_stoploss"),
                    str(args.remark or ""),
                )
            )

        triggered = 0
        holdings: list[dict] = []

        for code_xt, vol in held:
            avg = float(snap.avg_price.get(code_xt, 0.0) or 0.0)
            if avg <= 0:
                holdings.append(
                    {
                        "code": code_xt,
                        "name": _get_etf_name(code_xt),
                        "vol": int(vol),
                        "avg": 0.0,
                        "px": 0.0,
                        "pnl_pct": 0.0,
                        "fixed_stop": None,
                        "atr_stop": None,
                        "hit_any": False,
                        "reason": "数据缺失：成本价不可用",
                    }
                )
                continue

            px = _prev_min_price_xt(code_xt)
            if px <= 0:
                try:
                    px = _safe_last_price(_daily_df_xt(code_xt))
                except Exception:
                    px = 0.0
            if px <= 0:
                holdings.append(
                    {
                        "code": code_xt,
                        "name": _get_etf_name(code_xt),
                        "vol": int(vol),
                        "avg": float(avg),
                        "px": 0.0,
                        "pnl_pct": 0.0,
                        "fixed_stop": None,
                        "atr_stop": None,
                        "hit_any": False,
                        "reason": "数据缺失：行情不可用",
                    }
                )
                continue

            fixed_stop = avg * stop_loss if use_fixed else 0.0
            atr_stop = 0.0
            atr_v = 0.0
            if use_atr and not (atr_exclude_defensive and defensive_xt and code_xt == defensive_xt):
                try:
                    atr_v = _calc_atr_from_daily_ohlc(_daily_df_xt(code_xt), period=atr_period)
                except Exception:
                    atr_v = 0.0
                if atr_v > 0:
                    atr_stop = avg - atr_multiplier * atr_v

            hit_fixed = use_fixed and fixed_stop > 0 and px <= fixed_stop
            hit_atr = use_atr and atr_stop > 0 and px <= atr_stop
            hit_any = hit_fixed or hit_atr

            reason = "正常"
            if hit_fixed and hit_atr:
                reason = "触发止损：固定 + ATR"
            elif hit_fixed:
                reason = "触发止损：固定"
            elif hit_atr:
                reason = "触发止损：ATR"

            holdings.append(
                {
                    "code": code_xt,
                    "name": _get_etf_name(code_xt),
                    "vol": int(vol),
                    "avg": float(avg),
                    "px": float(px),
                    "pnl_pct": (float(px) / float(avg) - 1.0) if avg > 0 else 0.0,
                    "fixed_stop": float(fixed_stop) if use_fixed and fixed_stop > 0 else None,
                    "atr_stop": float(atr_stop) if use_atr and atr_stop > 0 else None,
                    "atr_v": float(atr_v) if atr_v > 0 else None,
                    "hit_any": bool(hit_any),
                    "reason": reason,
                }
            )

            if not hit_any:
                continue

            triggered += 1
            if not args.place_orders:
                continue

            order_id = order_stock(code_xt, "SELL", int(vol), px)
            if _check_order_id(order_id, f"SELL {code_xt}"):
                print(f"[ORDER] SELL {code_xt} volume={vol} price~={px:.4f} reason={reason}")
                print(f"[ORDER] order_id={order_id}")

        fmt = str(getattr(args, "notify_format", "") or "").strip().lower() or str(
            os.environ.get("TRADING_NOTIFY_WEBHOOK_FORMAT", "wecom")
        ).strip().lower()
        html = fmt == "pushplus"
        msg_html = _format_stoploss_message(
            holdings=holdings,
            use_fixed=use_fixed,
            stop_loss=stop_loss,
            use_atr=use_atr,
            atr_period=atr_period,
            atr_multiplier=atr_multiplier,
            atr_exclude_defensive=atr_exclude_defensive,
            defensive_xt=defensive_xt,
            place_orders=bool(args.place_orders),
            html=True,
        )
        msg_txt = _format_stoploss_message(
            holdings=holdings,
            use_fixed=use_fixed,
            stop_loss=stop_loss,
            use_atr=use_atr,
            atr_period=atr_period,
            atr_multiplier=atr_multiplier,
            atr_exclude_defensive=atr_exclude_defensive,
            defensive_xt=defensive_xt,
            place_orders=bool(args.place_orders),
            html=False,
        )

        print(msg_txt)
        if notify_always or triggered > 0:
            _notify(args, msg_html if html else msg_txt, fallback_text=msg_txt)
        return 0
    finally:
        trader.stop()


def cmd_rebalance(args) -> int:
    pool = tuple(args.pool) if args.pool else _default_pool()
    pool_xt = {convert_jq_to_xt(c) for c in pool}

    if args.wait:
        _wait_until_trade_time(str(args.trade_time))

    fetcher = DataFetcher()
    if bool(getattr(args, "auto_download", True)):
        _auto_download_history(fetcher, pool, signal_mode=str(args.signal_mode or "yesterday"))
    closes_by_code, frames = _fetch_daily_closes(fetcher, pool, count=int(args.history_count))
    signal_mode = str(args.signal_mode or "yesterday").strip().lower()
    if signal_mode in ("jq", "today"):
        _apply_intraday_prices(fetcher, pool, closes_by_code, frames, signal_mode)
        end_offset = 0
    else:
        for c in pool:
            if _infer_end_offset_for_intraday_decision(frames[c]) == 1 and closes_by_code.get(c):
                closes_by_code[c] = closes_by_code[c][:-1]
        end_offset = 0

    sig = select_rotation_target(
        closes_by_code,
        lookback_days=int(args.lookback_days),
        loss=float(args.loss),
        use_short_momentum=bool(args.use_short_momentum),
        short_lookback_days=int(args.short_lookback_days),
        short_momentum_threshold=float(args.short_momentum_threshold),
        min_score_threshold=float(args.min_score_threshold),
        max_score_threshold=float(args.max_score_threshold),
        defensive_etf=str(args.defensive_etf) if args.defensive_etf else None,
        end_offset=int(end_offset),
    )
    _print_signal(sig, topn=int(args.topn))

    fmt = str(getattr(args, "notify_format", "") or "").strip().lower() or str(
        os.environ.get("TRADING_NOTIFY_WEBHOOK_FORMAT", "wecom")
    ).strip().lower()
    html = fmt == "pushplus"
    notify_topn = int(args.topn)
    if fmt == "pushplus":
        notify_topn = min(notify_topn, 2)
    msg_html = _format_signal_message(sig, topn=notify_topn, html=True)
    msg_txt = _format_signal_message(sig, topn=notify_topn, html=False)
    _notify(args, msg_html if html else msg_txt, fallback_text=msg_txt)

    target_jq = sig.target
    target_xt = convert_jq_to_xt(target_jq) if target_jq else None

    userdata = str(args.userdata or "").strip()
    account_id = str(args.account or "").strip()
    if not userdata or not account_id:
        raise SystemExit("--userdata and --account are required for rebalance")

    trader = _connect_trader(userdata, session_id=int(args.session))
    try:
        ensure_xtquant()
        from xtquant import xtconstant

        account = _make_account(account_id, account_type=str(args.account_type))
        trader.subscribe(account)

        snap = _query_account_snapshot(trader, account)
        current = _pick_single_holding(snap.positions, pool_xt=pool_xt)

        print(f"[HOLDING] current={current!r} target={target_xt!r}")

        if not args.place_orders:
            print("[DRYRUN] orders not sent (add --place-orders to submit).")
            _notify(args, f"[DRYRUN] current={current!r} target={target_xt!r}")
            return 0

        strategy_name = str(args.strategy_name or "etf_rotation")
        remark = str(args.remark or "")

        def order_stock(code: str, side: str, volume: int, price: float) -> int:
            order_type = xtconstant.STOCK_BUY if side == "BUY" else xtconstant.STOCK_SELL
            if str(args.price_type).lower() == "fix":
                price_type = xtconstant.FIX_PRICE
                price_arg = float(price)
            else:
                price_type = xtconstant.LATEST_PRICE
                price_arg = 0.0
            return int(
                trader.order_stock(
                    account,
                    str(code),
                    int(order_type),
                    int(volume),
                    int(price_type),
                    float(price_arg),
                    strategy_name,
                    remark,
                )
            )

        def _get_price_with_fallback(code: str) -> float:
            """统一的价格获取逻辑：实时价 -> 日线收盘价"""
            tick = fetcher.get_realtime_tick(code)
            if tick and tick.price > 0:
                return float(tick.price)
            return _safe_last_price(frames.get(code, frames.get(convert_xt_to_jq(code), pd.DataFrame())))

        # 0) 先清理多余持仓（除了 current 和 target_xt 之外的）
        keep_set = {current, target_xt} - {None}
        extras = _get_extra_holdings(snap.positions, pool_xt, keep=keep_set)
        for extra_code, extra_vol in extras:
            px = _get_price_with_fallback(extra_code)
            print(f"[ORDER] SELL (extra) {extra_code} volume={extra_vol} price~={px:.4f}")
            order_id = order_stock(extra_code, "SELL", extra_vol, px)
            if not _check_order_id(order_id, f"SELL {extra_code}"):
                continue
            print(f"[ORDER] order_id={order_id}")
            _notify(args, f"[ORDER] SELL (extra) {extra_code} volume={extra_vol} order_id={order_id}")
            if args.wait_fill:
                _wait_order_filled(trader, account, order_id, timeout_s=float(args.fill_timeout_s))

        # 1) 需要清仓
        if not target_xt:
            if current:
                vol = int(snap.positions.get(current, 0) or 0)
                if vol > 0:
                    px = _get_price_with_fallback(current)
                    print(f"[ORDER] SELL {current} volume={vol} price~={px:.4f}")
                    order_id = order_stock(current, "SELL", vol, px)
                    if _check_order_id(order_id, f"SELL {current}"):
                        print(f"[ORDER] order_id={order_id}")
                        _notify(args, f"[ORDER] SELL {current} volume={vol} order_id={order_id}")
            return 0

        # 2) 已持有目标
        if current == target_xt:
            return 0

        # 3) 先卖后买（避免资金占用导致买入失败）
        sell_order_id = None
        sell_failed = False
        if current:
            vol = int(snap.positions.get(current, 0) or 0)
            if vol > 0:
                px = _get_price_with_fallback(current)
                print(f"[ORDER] SELL {current} volume={vol} price~={px:.4f}")
                sell_order_id = order_stock(current, "SELL", vol, px)
                if not _check_order_id(sell_order_id, f"SELL {current}"):
                    sell_order_id = None
                    sell_failed = True
                else:
                    print(f"[ORDER] order_id={sell_order_id}")
                    _notify(args, f"[ORDER] SELL {current} volume={vol} order_id={sell_order_id}")

        # 等待卖出成交
        if sell_order_id and sell_order_id > 0:
            if args.wait_fill:
                filled = _wait_order_filled(trader, account, sell_order_id, timeout_s=float(args.fill_timeout_s))
                if not filled:
                    print(f"[WARN] SELL order {sell_order_id} not filled, proceeding with caution")
            else:
                trader.sleep(float(args.sell_wait_s))

        # 卖出失败则不继续买入
        if sell_failed:
            print(f"[ABORT] SELL failed, skip BUY {target_xt}")
            _notify(args, f"[ABORT] SELL failed, skip BUY {target_xt}")
            return 1

        snap2 = _query_account_snapshot(trader, account)
        cash = float(snap2.cash)

        price = _get_price_with_fallback(target_xt)

        size = _calc_buy_size(
            cash=cash,
            price=price,
            lot_size=int(args.lot_size),
            cash_buffer=float(args.cash_buffer),
            commission_rate=float(args.commission_rate),
            min_commission=float(args.min_commission),
        )
        if cash < float(args.min_trade_value) or size <= 0:
            print(f"[SKIP] BUY {target_xt} cash={cash:.2f} size={size} < min_trade_value={float(args.min_trade_value):.2f}")
            return 0

        print(f"[ORDER] BUY {target_xt} volume={size} price~={price:.4f} cash={cash:.2f}")
        buy_order_id = order_stock(target_xt, "BUY", size, price)
        if _check_order_id(buy_order_id, f"BUY {target_xt}"):
            print(f"[ORDER] order_id={buy_order_id}")
            _notify(args, f"[ORDER] BUY {target_xt} volume={size} order_id={buy_order_id}")
        return 0
    finally:
        trader.stop()


def _add_common_signal_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--pool", nargs="*", default=None, help="ETF 池（JoinQuant 或 xtquant 代码均可）")
    p.add_argument(
        "--auto-download",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="运行前尽量增量下载最新行情到 miniQMT 本地缓存（默认开启；用 --no-auto-download 关闭）",
    )
    p.add_argument("--history-count", type=int, default=300, help="日线历史条数（用于动量回归）")
    p.add_argument("--lookback-days", type=int, default=25)
    p.add_argument("--loss", type=float, default=0.97)
    p.add_argument("--use-short-momentum", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--short-lookback-days", type=int, default=12)
    p.add_argument("--short-momentum-threshold", type=float, default=0.0)
    p.add_argument("--min-score-threshold", type=float, default=0.0)
    p.add_argument("--max-score-threshold", type=float, default=6.0)
    p.add_argument("--defensive-etf", default=None, help="防御 ETF（可选）")
    p.add_argument("--topn", type=int, default=5, help="打印前 N 个候选")
    p.add_argument(
        "--signal-mode",
        choices=["yesterday", "jq", "today"],
        default="jq",
        help="信号日线口径：jq=JoinQuant（默认：日线到昨日 + 前1分钟收盘作为今日）；yesterday=仅用已完成日线；today=用实时最新价作为今日",
    )


def _add_timing_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--trade-time", default="14:20", help="调仓/出信号时间（HH:MM）")
    p.add_argument("--wait", action="store_true", help="等待到 trade-time 再执行")


def _add_notify_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--notify-webhook", default="", help="Webhook URL（也可用环境变量 TRADING_NOTIFY_WEBHOOK_URL）")
    p.add_argument(
        "--notify-format",
        choices=["wecom", "wecom_app", "dingtalk", "feishu", "generic", "pushplus"],
        default="pushplus",
        help="通知方式：pushplus=微信公众号推送(推荐)；wecom=群机器人；也可用环境变量 TRADING_NOTIFY_WEBHOOK_FORMAT",
    )
    p.add_argument("--notify-timeout-s", type=float, default=10.0, help="Webhook 超时秒数")
    p.add_argument("--notify-strict", action="store_true", help="通知失败则报错退出")
    # PushPlus
    p.add_argument("--pushplus-token", default="", help="PushPlus token（也可用 PUSHPLUS_TOKEN）")
    p.add_argument("--pushplus-title", default="ETF轮动信号", help="PushPlus 消息标题")
    p.add_argument("--pushplus-mail", default="", help="同时发送到邮箱（也可用 PUSHPLUS_MAIL）")
    # 企业微信
    p.add_argument("--wecom-corp-id", default="", help="企业微信 CorpID（也可用 WECOM_CORP_ID）")
    p.add_argument("--wecom-corp-secret", default="", help="企业微信应用 Secret（也可用 WECOM_CORP_SECRET）")
    p.add_argument("--wecom-agent-id", default="", help="企业微信应用 AgentID（也可用 WECOM_AGENT_ID）")
    p.add_argument("--wecom-to-user", default="", help="企业微信接收人 userid（也可用 WECOM_TO_USER）")


def main(argv: Optional[Iterable[str]] = None) -> int:
    os.environ.setdefault("PYTHONUTF8", "1")
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # py3.7+
    except Exception:
        pass

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sig = sub.add_parser("signal", help="只计算并打印信号")
    _add_common_signal_args(p_sig)
    _add_timing_args(p_sig)
    _add_notify_args(p_sig)
    p_sig.set_defaults(_fn=cmd_signal)

    p_status = sub.add_parser("status", help="查询账户资产/持仓（miniQMT）")
    p_status.add_argument("--userdata", default=os.environ.get("QMT_USERDATA", ""), help="miniQMT userdata_mini 路径")
    p_status.add_argument("--account", default=os.environ.get("QMT_ACCOUNT", ""), help="资金账号")
    p_status.add_argument("--account-type", default=os.environ.get("QMT_ACCOUNT_TYPE", "STOCK"), help="账户类型（默认 STOCK）")
    p_status.add_argument("--session", type=int, default=int(os.environ.get("QMT_SESSION", "123456")), help="会话 ID（不同策略建议不同）")
    _add_notify_args(p_status)
    p_status.set_defaults(_fn=cmd_status)

    p_sl = sub.add_parser("stoploss", help="动态止损检查（默认 dry-run）")
    _add_common_signal_args(p_sl)
    p_sl.add_argument("--userdata", default=os.environ.get("QMT_USERDATA", ""), help="miniQMT userdata_mini 路径")
    p_sl.add_argument("--account", default=os.environ.get("QMT_ACCOUNT", ""), help="资金账号")
    p_sl.add_argument("--account-type", default=os.environ.get("QMT_ACCOUNT_TYPE", "STOCK"), help="账户类型（默认 STOCK）")
    p_sl.add_argument("--session", type=int, default=int(os.environ.get("QMT_SESSION", "123456")), help="会话 ID（不同策略建议不同）")
    _add_timing_args(p_sl)
    p_sl.add_argument("--place-orders", action="store_true", help="真正发送委托（默认仅 dry-run）")
    p_sl.add_argument("--price-type", choices=["latest", "fix"], default="latest", help="委托报价方式")
    p_sl.add_argument("--strategy-name", default="etf_rotation_stoploss", help="下单策略名")
    p_sl.add_argument("--remark", default="", help="下单备注")
    p_sl.add_argument("--use-fixed-stop", action=argparse.BooleanOptionalAction, default=True, help="启用固定比例止损")
    p_sl.add_argument("--stop-loss", type=float, default=float(os.environ.get("STOP_LOSS", "0.95")), help="固定止损比例（0.95=亏损5%%）")
    p_sl.add_argument("--use-atr-stop", action=argparse.BooleanOptionalAction, default=True, help="启用 ATR 动态止损")
    p_sl.add_argument("--atr-period", type=int, default=int(os.environ.get("ATR_PERIOD", "14")), help="ATR 周期")
    p_sl.add_argument("--atr-multiplier", type=float, default=float(os.environ.get("ATR_MULTIPLIER", "2")), help="ATR 倍数")
    p_sl.add_argument(
        "--atr-exclude-defensive",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="防御ETF豁免 ATR 止损",
    )
    p_sl.add_argument("--atr-history-count", type=int, default=200, help="计算 ATR 的日线历史条数")
    p_sl.add_argument("--notify-always", action="store_true", help="每次巡检都通知（默认仅触发止损时通知）")
    _add_notify_args(p_sl)
    p_sl.set_defaults(_fn=cmd_stoploss)

    p_reb = sub.add_parser("rebalance", help="按信号调仓（默认不下单）")
    _add_common_signal_args(p_reb)
    p_reb.add_argument("--userdata", default=os.environ.get("QMT_USERDATA", ""), help="miniQMT userdata_mini 路径")
    p_reb.add_argument("--account", default=os.environ.get("QMT_ACCOUNT", ""), help="资金账号")
    p_reb.add_argument("--account-type", default=os.environ.get("QMT_ACCOUNT_TYPE", "STOCK"), help="账户类型（默认 STOCK）")
    p_reb.add_argument("--session", type=int, default=int(os.environ.get("QMT_SESSION", "123456")), help="会话 ID（不同策略建议不同）")
    _add_timing_args(p_reb)
    p_reb.add_argument("--place-orders", action="store_true", help="真正发送委托（默认仅 dry-run）")
    p_reb.add_argument("--price-type", choices=["latest", "fix"], default="latest", help="委托报价方式")
    p_reb.add_argument("--strategy-name", default="etf_rotation", help="下单策略名")
    p_reb.add_argument("--remark", default="", help="下单备注")
    p_reb.add_argument("--sell-wait-s", type=float, default=1.0, help="卖出后等待秒数再买入（仅当 --no-wait-fill 时使用）")
    p_reb.add_argument("--wait-fill", action=argparse.BooleanOptionalAction, default=True, help="等待卖出订单成交后再买入（默认开启，用 --no-wait-fill 关闭）")
    p_reb.add_argument("--fill-timeout-s", type=float, default=30.0, help="等待订单成交的超时秒数")
    p_reb.add_argument("--min-trade-value", type=float, default=5000.0)
    p_reb.add_argument("--lot-size", type=int, default=100)
    # JoinQuant 默认口径（fund）：commission=0.0002, min_commission=5；默认不预留现金缓冲。
    p_reb.add_argument("--cash-buffer", type=float, default=0.0)
    p_reb.add_argument("--commission-rate", type=float, default=0.0002)
    p_reb.add_argument("--min-commission", type=float, default=5.0)
    _add_notify_args(p_reb)
    p_reb.set_defaults(_fn=cmd_rebalance)

    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args._fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
