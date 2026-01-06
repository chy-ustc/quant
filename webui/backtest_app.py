#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Streamlit WebUI：ETF 轮动策略回测

运行：
  streamlit run webui/backtest_app.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKTEST_ENTRY = REPO_ROOT / "src" / "quant_etf_rotation" / "backtest" / "run_backtest.py"

# ============== 工具函数 ==============

def _timestamp_dir(base: Path) -> Path:
    ts = time.strftime("%Y%m%d_%H%M%S")
    out = base / ts
    out.mkdir(parents=True, exist_ok=True)
    return out


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _load_timeseries(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")
    return df


def _read_tail(path: Path, max_lines: int = 200) -> str:
    if not path.exists():
        return ""
    try:
        # 先尝试二进制读取，然后用多种编码解码
        raw = path.read_bytes()
        for enc in ["utf-8", "gbk", "gb2312", "latin-1"]:
            try:
                text = raw.decode(enc, errors="replace")
                break
            except Exception:
                continue
        else:
            text = raw.decode("utf-8", errors="replace")
        return "\n".join(text.splitlines()[-max_lines:])
    except Exception:
        return ""


def _extract_error_summary(log_tail: str) -> Optional[str]:
    lines = [x.strip() for x in log_tail.splitlines() if x.strip()]
    if not lines:
        return None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith(("RuntimeError:", "ValueError:", "KeyError:", "AssertionError:", "IndexError:")):
            return lines[i]
    for i in range(len(lines) - 1, -1, -1):
        if "Traceback (most recent call last)" in lines[i]:
            if i + 1 < len(lines):
                return lines[-1]
    return None


def _parse_progress_from_log(log_path: Path) -> tuple[str, float]:
    """从日志解析当前进度，返回 (状态描述, 进度百分比 0-1)"""
    if not log_path.exists():
        return "准备中...", 0.0

    try:
        raw = log_path.read_bytes()[-8000:]  # 只读最后8KB
        for enc in ["utf-8", "gbk", "latin-1"]:
            try:
                text = raw.decode(enc, errors="replace")
                break
            except Exception:
                continue
        else:
            text = ""

        lines = text.splitlines()

        # 检查是否完成
        for line in reversed(lines):
            if "报告输出:" in line or "累计收益:" in line:
                return "生成报告中...", 0.95
            if "========" in line and "ETF 轮动策略回测" in text:
                return "计算指标中...", 0.90

        # 统计数据加载进度
        loaded_count = sum(1 for line in lines if "数据加载完成:" in line)
        if loaded_count > 0:
            # 假设需要加载10个数据源（5个ETF x 2种周期）
            progress = min(0.3 + loaded_count * 0.05, 0.5)
            return f"加载数据中... ({loaded_count}个)", progress

        # 检查交易记录
        trade_count = sum(1 for line in lines if "买入成交" in line or "卖出成交" in line)
        if trade_count > 0:
            return f"回测执行中... ({trade_count}笔交易)", min(0.5 + trade_count * 0.01, 0.85)

        # 检查下载状态
        if any("缓存缺失/刷新下载" in line for line in lines):
            return "下载数据中...", 0.2

        return "初始化中...", 0.1
    except Exception:
        return "运行中...", 0.5


def _parse_metrics_from_md(md_text: str) -> dict:
    """从 markdown 报告中提取所有指标"""
    metrics = {}
    lines = md_text.splitlines()
    for line in lines:
        if "|" in line and "---" not in line:
            parts = [p.strip() for p in line.split("|") if p.strip()]
            if len(parts) >= 2:
                key = parts[0]
                val = parts[1]
                # 映射所有指标
                key_map = {
                    "初始资金": "initial_cash",
                    "结束资金": "final_cash",
                    "累计收益": "total_return",
                    "年化收益": "annual_return",
                    "年化波动": "annual_vol",
                    "夏普比率": "sharpe",
                    "最大回撤": "max_drawdown",
                    "基准累计收益": "bench_return",
                    "超额收益": "excess_return",
                    "交易次数": "trade_count",
                    "胜率": "win_rate",
                    "累计手续费": "commission",
                    "Alpha(年化)": "alpha",
                    "Beta": "beta",
                    "信息比率(IR)": "info_ratio",
                }
                if key in key_map:
                    metrics[key_map[key]] = val
    return metrics


# ============== 图表函数 ==============

def _plot_equity_and_drawdown(df: pd.DataFrame) -> go.Figure:
    """合并的权益曲线和回撤图，支持缩放拖动"""
    # 转换为百分比收益率
    strategy_pct = (df["strategy_curve"] - 1) * 100 if "strategy_curve" in df.columns else None
    bench_pct = (df["bench_curve"] - 1) * 100 if "bench_curve" in df.columns else None
    drawdown_pct = df["drawdown"] * 100 if "drawdown" in df.columns else None

    fig = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.1,
        row_heights=[0.7, 0.3],
        subplot_titles=("累计收益率 (%)", "回撤 (%)")
    )

    # 策略收益曲线
    if strategy_pct is not None:
        fig.add_trace(
            go.Scatter(
                x=df.index, y=strategy_pct,
                mode="lines", name="策略",
                line=dict(color="#2E86AB", width=2.5),
                hovertemplate="%{x}<br>策略: %{y:.2f}%<extra></extra>"
            ),
            row=1, col=1
        )

    # 基准收益曲线
    if bench_pct is not None and df["bench_curve"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df.index, y=bench_pct,
                mode="lines", name="基准",
                line=dict(color="#F6AE2D", width=2, dash="dot"),
                hovertemplate="%{x}<br>基准: %{y:.2f}%<extra></extra>"
            ),
            row=1, col=1
        )

    # 回撤曲线
    if drawdown_pct is not None:
        fig.add_trace(
            go.Scatter(
                x=df.index, y=drawdown_pct,
                mode="lines", name="回撤",
                fill="tozeroy",
                line=dict(color="#E94F37", width=1.5),
                fillcolor="rgba(233, 79, 55, 0.3)",
                hovertemplate="%{x}<br>回撤: %{y:.2f}%<extra></extra>"
            ),
            row=2, col=1
        )

    # 布局配置
    fig.update_layout(
        height=600,
        margin=dict(l=60, r=30, t=50, b=50),
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1,
            bgcolor="rgba(255,255,255,0.8)"
        ),
        hovermode="x unified",
        # 添加范围选择器
        xaxis2=dict(
            rangeslider=dict(visible=True, thickness=0.05),
            rangeselector=dict(
                buttons=[
                    dict(count=1, label="1月", step="month", stepmode="backward"),
                    dict(count=3, label="3月", step="month", stepmode="backward"),
                    dict(count=6, label="6月", step="month", stepmode="backward"),
                    dict(count=1, label="1年", step="year", stepmode="backward"),
                    dict(step="all", label="全部")
                ],
                bgcolor="white",
                activecolor="#2E86AB",
                x=0, y=1.15
            )
        ),
        dragmode="zoom",  # 默认拖动模式为缩放
    )

    # Y轴配置
    fig.update_yaxes(title_text="收益率 (%)", ticksuffix="%", row=1, col=1)
    fig.update_yaxes(title_text="回撤 (%)", ticksuffix="%", row=2, col=1)

    # 添加零线
    fig.add_hline(y=0, line_dash="dash", line_color="gray", opacity=0.5, row=1, col=1)

    return fig


# ============== 任务管理 ==============

@dataclass
class JobState:
    pid: int
    out_dir: str
    log_path: str
    start_ts: float
    returncode: Optional[int] = None


def _job_running(job: JobState) -> bool:
    if job.returncode is not None:
        return False
    # 如果运行时间小于3秒，认为还在运行（避免误判）
    if time.time() - job.start_ts < 3:
        return True
    try:
        # 使用 tasklist 检查进程，处理编码问题
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {job.pid}"],
            capture_output=True,
        )
        # 尝试多种编码解码
        stdout = ""
        for enc in ["gbk", "utf-8", "latin-1"]:
            try:
                stdout = proc.stdout.decode(enc)
                break
            except Exception:
                continue
        return str(job.pid) in stdout
    except Exception:
        return False


def _stop_job(job: JobState) -> None:
    try:
        subprocess.run(["taskkill", "/PID", str(job.pid), "/T", "/F"], capture_output=True)
    except Exception:
        pass


def _start_job(cmd: list[str], out_dir: Path) -> JobState:
    log_path = out_dir / "run.log"
    log_f = open(log_path, "wb")  # 使用二进制模式避免编码问题
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        stdout=log_f,
        stderr=subprocess.STDOUT,
        env=env,
    )
    # 保存文件句柄引用，进程结束后由 _stop_job 或 GC 关闭
    proc._log_file = log_f
    return JobState(pid=int(proc.pid), out_dir=str(out_dir), log_path=str(log_path), start_ts=time.time())


# ============== 主界面 ==============

def main():
    st.set_page_config(
        page_title="ETF 轮动策略回测",
        page_icon="📈",
        layout="wide",
        initial_sidebar_state="expanded"
    )

    # 标题
    st.title("📈 ETF 轮动策略回测")
    st.caption("基于动量因子的 ETF 轮动策略 | Backtrader 回测引擎")

    if "job" not in st.session_state:
        st.session_state.job = None

    # ============== 侧边栏参数 ==============
    with st.sidebar:
        st.header("⚙️ 回测参数")

        # 时间范围
        st.subheader("📅 时间范围")
        col1, col2 = st.columns(2)
        with col1:
            start = st.date_input("开始", value=date(2024, 1, 1))
        with col2:
            end = st.date_input("结束", value=date.today())

        # 资金设置
        st.subheader("💰 资金设置")
        cash = st.number_input(
            "初始资金 (元)",
            value=100000,
            min_value=10000,
            max_value=10000000,
            step=10000,
            format="%d"
        )

        # 策略参数
        st.subheader("📊 策略参数")
        benchmark = st.selectbox(
            "基准指数",
            options=["513100.XSHG", "159915.XSHE", "518880.XSHG", "511220.XSHG"],
            format_func=lambda x: {
                "513100.XSHG": "纳指ETF (513100)",
                "159915.XSHE": "创业板ETF (159915)",
                "518880.XSHG": "黄金ETF (518880)",
                "511220.XSHG": "城投债ETF (511220)"
            }.get(x, x)
        )

        period = st.selectbox(
            "K线周期",
            options=["1d", "1m", "5m", "15m", "60m"],
            index=0,
            format_func=lambda x: {
                "1d": "日线 (推荐)",
                "1m": "1分钟",
                "5m": "5分钟",
                "15m": "15分钟",
                "60m": "60分钟"
            }.get(x, x)
        )

        # 分钟级别额外参数
        if period != "1d":
            trade_time = st.text_input("调仓时间", value="14:20", help="每日调仓的时间点 (HH:MM)")
            st.warning("⚠️ 分钟数据可能受权限限制，建议先用日线测试")
        else:
            trade_time = "14:20"

        st.divider()

        # 操作按钮
        col_a, col_b = st.columns(2)
        run_clicked = col_a.button("🚀 运行回测", type="primary")
        stop_clicked = col_b.button("⏹️ 停止", disabled=st.session_state.job is None)

        if st.button("🗑️ 清空结果"):
            st.session_state.job = None
            st.rerun()

    # ============== 处理按钮事件 ==============
    if stop_clicked and st.session_state.job is not None:
        _stop_job(st.session_state.job)
        st.session_state.job.returncode = -9

    # ============== 主内容区 ==============
    if st.session_state.job is None and not run_clicked:
        # 欢迎页面
        st.info("👈 在左侧设置参数，然后点击 **运行回测** 开始")

        with st.expander("📖 策略说明", expanded=True):
            st.markdown("""
            ### ETF 轮动策略

            **核心逻辑**：
            - 动量得分 = 年化收益率 × R²（拟合优度）
            - 选择得分最高的 ETF 持有
            - 无合适标的时切换至防御性资产

            **ETF 池**：
            | 代码 | 名称 | 类型 |
            |------|------|------|
            | 159915.XSHE | 创业板ETF | 国内权益 |
            | 518880.XSHG | 黄金ETF | 大宗商品 |
            | 513100.XSHG | 纳指ETF | 海外权益 |
            | 511220.XSHG | 城投债ETF | 债券 |

            **风控机制**：
            - 固定止损：5%
            - ATR 动态止损
            - 近3日单日跌幅过滤
            """)
        return

    # 启动回测
    if run_clicked:
        out_base = REPO_ROOT / "docs" / "output_webui"
        out_dir = _timestamp_dir(out_base)
        cmd = [
            sys.executable,
            str(BACKTEST_ENTRY),
            "--start", start.isoformat(),
            "--end", end.isoformat(),
            "--cash", str(cash),
            "--benchmark", benchmark,
            "--period", period,
            "--trade-time", trade_time,
            "--report-dir", str(out_dir),
        ]
        st.session_state.job = _start_job(cmd, out_dir=out_dir)

    # 显示结果
    job: JobState = st.session_state.job
    out_dir = Path(job.out_dir)
    log_path = Path(job.log_path)
    md_path = out_dir / "backtest_report.md"
    csv_path = out_dir / "daily_timeseries.csv"
    etf_csv_path = out_dir / "etf_stats.csv"

    running = _job_running(job)

    # 状态栏
    if running:
        elapsed = time.time() - job.start_ts
        status_text, progress_pct = _parse_progress_from_log(log_path)
        st.info(f"⏳ {status_text} 已耗时 {elapsed:.0f} 秒")
        st.progress(progress_pct)
        time.sleep(2)
        st.rerun()
    else:
        # 进程结束后，等待文件写入（最多等3秒）
        if not md_path.exists():
            for _ in range(3):
                time.sleep(1)
                if md_path.exists():
                    break

        elapsed = time.time() - job.start_ts
        if md_path.exists():
            st.success(f"✅ 回测完成，总耗时 {elapsed:.1f} 秒")
        else:
            st.error(f"❌ 回测失败（耗时 {elapsed:.1f} 秒），请查看日志")

    # 结果展示
    tabs = st.tabs(["📊 概览", "📈 图表", "📋 明细", "📝 日志"])

    # Tab 1: 概览
    with tabs[0]:
        if md_path.exists():
            md_text = _read_text(md_path)
            metrics = _parse_metrics_from_md(md_text)

            # 回测区间信息
            st.info(f"📅 回测区间：{start} ~ {end} | 💰 初始资金：{cash:,} 元")

            # 指标卡片
            cols = st.columns(3)
            with cols[0]:
                st.metric("累计收益", metrics.get("total_return", "-"))
            with cols[1]:
                st.metric("年化收益", metrics.get("annual_return", "-"))
            with cols[2]:
                st.metric("最大回撤", metrics.get("max_drawdown", "-"))

            cols2 = st.columns(3)
            with cols2[0]:
                st.metric("夏普比率", metrics.get("sharpe", "-"))
            with cols2[1]:
                st.metric("胜率", metrics.get("win_rate", "-"))
            with cols2[2]:
                st.metric("交易次数", metrics.get("trade_count", "-"))

            st.divider()

            # ETF 分项统计
            if etf_csv_path.exists():
                st.subheader("📊 ETF 分项统计")
                etf_df = pd.read_csv(etf_csv_path)

                # 格式化显示
                etf_display = etf_df.copy()
                etf_display["win_rate"] = etf_display["win_rate"].apply(lambda x: f"{x*100:.1f}%")
                etf_display["total_pnl"] = etf_display["total_pnl"].apply(lambda x: f"{x:,.2f}")
                etf_display["pnl_contribution"] = etf_display["pnl_contribution"].apply(lambda x: f"{x:.1f}%")
                etf_display.columns = ["ETF代码", "名称", "交易次数", "盈利次数", "胜率", "总盈亏", "收益贡献"]
                st.dataframe(etf_display, hide_index=True)

                # 饼图展示收益贡献（使用名称作为标签）
                labels = etf_df["name"] if "name" in etf_df.columns else etf_df["code"]
                fig_pie = go.Figure(data=[go.Pie(
                    labels=labels,
                    values=etf_df["total_pnl"].abs(),
                    hole=0.4,
                    textinfo="label+percent",
                    marker=dict(colors=["#2E86AB", "#F6AE2D", "#E94F37", "#A23B72"])
                )])
                fig_pie.update_layout(
                    title="各 ETF 收益贡献占比",
                    height=350,
                    margin=dict(l=20, r=20, t=50, b=20)
                )
                st.plotly_chart(fig_pie)

            st.divider()

            # 完整报告 - 用组件展示
            with st.expander("📄 完整报告", expanded=False):
                # 资金信息
                st.subheader("💰 资金概况")
                c1, c2 = st.columns(2)
                c1.metric("初始资金", metrics.get("initial_cash", "-"))
                c2.metric("结束资金", metrics.get("final_cash", "-"))

                st.divider()

                # 收益指标
                st.subheader("📈 收益指标")
                r1, r2, r3 = st.columns(3)
                r1.metric("累计收益", metrics.get("total_return", "-"))
                r2.metric("年化收益", metrics.get("annual_return", "-"))
                r3.metric("超额收益", metrics.get("excess_return", "-"))

                r4, r5, r6 = st.columns(3)
                r4.metric("基准收益", metrics.get("bench_return", "-"))
                r5.metric("年化波动", metrics.get("annual_vol", "-"))
                r6.metric("最大回撤", metrics.get("max_drawdown", "-"))

                st.divider()

                # 风险指标
                st.subheader("📊 风险指标")
                k1, k2, k3, k4 = st.columns(4)
                k1.metric("夏普比率", metrics.get("sharpe", "-"))
                k2.metric("Alpha", metrics.get("alpha", "-"))
                k3.metric("Beta", metrics.get("beta", "-"))
                k4.metric("信息比率", metrics.get("info_ratio", "-"))

                st.divider()

                # 交易统计
                st.subheader("🔄 交易统计")
                t1, t2, t3 = st.columns(3)
                t1.metric("交易次数", metrics.get("trade_count", "-"))
                t2.metric("胜率", metrics.get("win_rate", "-"))
                t3.metric("累计手续费", metrics.get("commission", "-"))

                st.divider()

                # 权益曲线图
                st.subheader("📉 权益曲线")
                img_path = out_dir / "equity_drawdown.png"
                if img_path.exists():
                    st.image(str(img_path))
        else:
            if not running:
                tail = _read_tail(log_path, max_lines=400)
                summary = _extract_error_summary(tail)
                if summary:
                    st.error(f"错误信息：{summary}")
                st.warning("未生成结果，请查看日志标签页")

    # Tab 2: 图表
    with tabs[1]:
        if csv_path.exists():
            df = _load_timeseries(csv_path)
            fig = _plot_equity_and_drawdown(df)
            st.plotly_chart(fig)
        else:
            st.info("等待回测完成...")

    # Tab 3: 明细
    with tabs[2]:
        if csv_path.exists():
            df = _load_timeseries(csv_path)

            # 列名中文化
            col_map = {
                "strategy_ret": "策略日收益",
                "strategy_curve": "策略净值",
                "strategy_equity": "策略权益",
                "bench_close": "基准收盘",
                "bench_ret": "基准日收益",
                "bench_curve": "基准净值",
                "drawdown": "回撤",
            }
            df_display = df.copy()
            df_display.columns = [col_map.get(c, c) for c in df_display.columns]

            col1, col2 = st.columns([1, 1])
            with col1:
                st.subheader("每日数据")
                st.dataframe(df_display.tail(30))

            with col2:
                st.subheader("统计摘要")
                if "strategy_curve" in df.columns:
                    daily_returns = df["strategy_curve"].pct_change().dropna()
                    stats = {
                        "日均收益": f"{daily_returns.mean()*100:.3f}%",
                        "日收益标准差": f"{daily_returns.std()*100:.3f}%",
                        "最大单日涨幅": f"{daily_returns.max()*100:.2f}%",
                        "最大单日跌幅": f"{daily_returns.min()*100:.2f}%",
                        "正收益天数": f"{(daily_returns > 0).sum()}",
                        "负收益天数": f"{(daily_returns < 0).sum()}",
                    }
                    for k, v in stats.items():
                        st.metric(k, v)

            st.download_button(
                "📥 下载 CSV",
                data=csv_path.read_bytes(),
                file_name="backtest_result.csv",
                mime="text/csv"
            )
        else:
            st.info("等待回测完成...")

    # Tab 4: 日志
    with tabs[3]:
        st.subheader("运行日志")
        max_lines = st.slider("显示行数", 50, 500, 200, 50)
        log_content = _read_tail(log_path, max_lines=max_lines)
        st.code(log_content if log_content else "暂无日志", language="text")

        if log_path.exists():
            st.download_button(
                "📥 下载完整日志",
                data=log_path.read_bytes(),
                file_name="run.log"
            )


if __name__ == "__main__":
    main()
