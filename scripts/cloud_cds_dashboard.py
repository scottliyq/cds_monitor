#!/usr/bin/env python3
"""Interactive Streamlit dashboard for the free cloud-provider CDS monitor."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from update_cloud_cds_monitor import (
    DEFAULT_DATA_DIR,
    ISSUERS,
    PricingModelError,
    imply_credit_metrics,
)


ROOT = Path(__file__).resolve().parents[1]
COLORS = {
    "ORCL": "#ef5b5b",
    "AMZN": "#f59e0b",
    "MSFT": "#3b82f6",
    "GOOGL": "#10b981",
    "META": "#8b5cf6",
}
LEVEL_LABELS = {
    "low": "🟢 低",
    "watch": "🟡 观察",
    "high": "🟠 高",
    "critical": "🔴 严重",
}


st.set_page_config(
    page_title="Cloud Credit Radar",
    page_icon="◉",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container {padding-top: 1.3rem; padding-bottom: 2rem; max-width: 1550px;}
      [data-testid="stMetric"] {background: rgba(255,255,255,0.02);}
      .risk-note {font-size: .84rem; color: #8b95a7; line-height: 1.45;}
      .data-pill {display:inline-block; padding:.2rem .55rem; border-radius:999px;
                  background:#16202d; color:#b8c3d4; font-size:.78rem; margin-right:.35rem;}
      h1, h2, h3 {letter-spacing: -0.02em;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(ttl=300)
def load_monitor_data(data_dir_text: str) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    data_dir = Path(data_dir_text)
    cds_path = data_dir / "cds_history.csv"
    stock_path = data_dir / "stock_history.csv"
    latest_path = data_dir / "latest.json"
    if not cds_path.exists() or not stock_path.exists() or not latest_path.exists():
        raise FileNotFoundError(f"monitor data not initialized in {data_dir}")
    cds = pd.read_csv(cds_path)
    stocks = pd.read_csv(stock_path)
    latest = json.loads(latest_path.read_text(encoding="utf-8"))
    cds["valuation_date"] = pd.to_datetime(cds["valuation_date"])
    stocks["date"] = pd.to_datetime(stocks["date"])
    return cds, stocks, latest


def reprice_history(cds: pd.DataFrame, recovery_rate: float) -> pd.DataFrame:
    repriced = cds.copy()
    spreads: list[float] = []
    probabilities: list[float] = []
    hazards: list[float] = []
    for row in repriced.itertuples(index=False):
        result = imply_credit_metrics(
            settlement_price=float(row.settlement_price),
            fixed_rate_bps=float(row.fixed_rate_bps),
            maturity_years=float(row.maturity_years),
            risk_free_rate=float(row.risk_free_rate),
            recovery_rate=recovery_rate,
        )
        spreads.append(result.par_spread_bps)
        probabilities.append(result.cumulative_default_probability)
        hazards.append(result.hazard_rate)
    repriced["implied_spread_bps"] = spreads
    repriced["implied_pd_to_maturity"] = probabilities
    repriced["implied_hazard_rate"] = hazards
    repriced["recovery_rate"] = recovery_rate
    return repriced


def normalized_stock_prices(stocks: pd.DataFrame, symbols: list[str], lookback_days: int) -> pd.DataFrame:
    cutoff = stocks["date"].max() - pd.Timedelta(days=lookback_days)
    selected = stocks[(stocks["symbol"].isin(symbols)) & (stocks["date"] >= cutoff)].copy()
    selected = selected.sort_values(["symbol", "date"])
    selected["normalized"] = selected.groupby("symbol")["close"].transform(lambda values: values / values.iloc[0] * 100.0)
    return selected


def alert_frame(latest: dict[str, Any]) -> pd.DataFrame:
    alerts = pd.DataFrame(latest.get("alerts", []))
    stocks = pd.DataFrame(latest.get("stocks", []))
    if alerts.empty:
        return alerts
    return alerts.merge(stocks[["symbol", "close", "price_date", "volatility_20d_pct"]], on="symbol", how="left")


def render_refresh_button(data_dir: Path) -> None:
    if not st.sidebar.button("立即抓取最新公开数据", type="primary", use_container_width=True):
        return
    command = [
        sys.executable,
        str(ROOT / "scripts" / "update_cloud_cds_monitor.py"),
        "--data-dir",
        str(data_dir),
    ]
    with st.spinner("正在获取 LCH、FRED 与股票数据…"):
        try:
            completed = subprocess.run(
                command,
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            st.sidebar.error(f"刷新失败：{exc}")
            return
    if completed.returncode != 0:
        error_text = completed.stderr.strip() or completed.stdout.strip() or "未知错误"
        st.sidebar.error(f"刷新失败：{error_text[-800:]}")
        return
    load_monitor_data.clear()
    st.sidebar.success("数据刷新成功")
    st.rerun()


def current_credit_figure(current: pd.DataFrame) -> go.Figure:
    ordered = current.sort_values("implied_spread_bps", ascending=False)
    figure = go.Figure(
        go.Bar(
            x=ordered["symbol"],
            y=ordered["implied_spread_bps"],
            marker_color=[COLORS.get(symbol, "#64748b") for symbol in ordered["symbol"]],
            text=ordered["implied_spread_bps"].map(lambda value: f"{value:.0f}bp"),
            textposition="outside",
            hovertemplate="%{x}<br>估算5Y CDS %{y:.1f}bp<extra></extra>",
        )
    )
    cdx_level = float(current["cdx_ig_implied_spread_bps"].median())
    figure.add_hline(
        y=cdx_level,
        line_dash="dot",
        line_color="#8b95a7",
        annotation_text=f"CDX IG ≈ {cdx_level:.0f}bp",
        annotation_position="top left",
    )
    figure.update_layout(
        template="plotly_dark",
        height=390,
        margin=dict(l=20, r=20, t=25, b=10),
        xaxis_title=None,
        yaxis_title="估算 conventional spread（bp）",
        showlegend=False,
    )
    return figure


def credit_history_figure(history: pd.DataFrame) -> go.Figure:
    figure = px.line(
        history.sort_values("valuation_date"),
        x="valuation_date",
        y="implied_spread_bps",
        color="symbol",
        markers=True,
        color_discrete_map=COLORS,
        labels={"valuation_date": "日期", "implied_spread_bps": "估算CDS（bp）", "symbol": "公司"},
    )
    figure.update_traces(hovertemplate="%{fullData.name}<br>%{x|%Y-%m-%d}<br>%{y:.1f}bp<extra></extra>")
    figure.update_layout(
        template="plotly_dark",
        height=430,
        margin=dict(l=20, r=20, t=25, b=10),
        legend_orientation="h",
        legend_y=1.08,
        xaxis_title=None,
        yaxis_title="估算5Y CDS（bp）",
    )
    return figure


def stock_history_figure(stocks: pd.DataFrame) -> go.Figure:
    figure = px.line(
        stocks,
        x="date",
        y="normalized",
        color="symbol",
        color_discrete_map=COLORS,
        labels={"date": "日期", "normalized": "归一化股价", "symbol": "公司"},
    )
    figure.add_hline(y=100.0, line_dash="dot", line_color="#667085")
    figure.update_traces(hovertemplate="%{fullData.name}<br>%{x|%Y-%m-%d}<br>指数 %{y:.1f}<extra></extra>")
    figure.update_layout(
        template="plotly_dark",
        height=430,
        margin=dict(l=20, r=20, t=25, b=10),
        legend_orientation="h",
        legend_y=1.08,
        xaxis_title=None,
        yaxis_title="起点 = 100",
    )
    return figure


def risk_scatter_figure(current: pd.DataFrame, alerts: pd.DataFrame) -> go.Figure:
    plot_data = current[["symbol", "implied_spread_bps", "implied_pd_to_maturity"]].merge(
        alerts[["symbol", "score", "stock_drawdown_20d_pct", "level"]],
        on="symbol",
        how="left",
    )
    plot_data["implied_pd_pct"] = plot_data["implied_pd_to_maturity"] * 100.0
    plot_data["bubble_size"] = plot_data["score"].fillna(10.0).clip(lower=10.0)
    figure = px.scatter(
        plot_data,
        x="implied_pd_pct",
        y="stock_drawdown_20d_pct",
        size="bubble_size",
        color="symbol",
        text="symbol",
        color_discrete_map=COLORS,
        size_max=48,
        labels={
            "implied_pd_pct": "风险中性到期违约概率（%）",
            "stock_drawdown_20d_pct": "股价较20日高点回撤（%）",
            "symbol": "公司",
        },
    )
    figure.update_traces(textposition="top center", hovertemplate="%{text}<br>PD %{x:.2f}%<br>20D回撤 %{y:.2f}%<extra></extra>")
    figure.add_hline(y=-12.0, line_dash="dot", line_color="#ef5b5b", annotation_text="-12%回撤线")
    figure.update_layout(
        template="plotly_dark",
        height=420,
        margin=dict(l=20, r=20, t=25, b=10),
        showlegend=False,
    )
    return figure


def render_methodology_expander(latest: dict[str, Any], recovery_rate: float) -> None:
    with st.expander("数据、模型与限制"):
        st.markdown(
            f"""
            - CDS：LCH CDSClear 免费日终结算价；合约固定为 USD / SNRFOR / XR14 / ISDA2014Credit / 100bp，选择最接近5年的标准到期。
            - 概率模型：季度 premium/default leg、平坦风险强度、当前回收率假设 **{recovery_rate:.0%}**；这是透明近似模型，不是官方 ISDA pricer 输出。
            - 股票：Yahoo Finance 免费日线；无 SLA，发生缺失时页面保留上一份本地历史。
            - 预警：信用水平、相对同行、CDS变化、1D/5D跌幅和20D回撤的联合评分。它衡量压力共振，不证明 CDS 导致股价下跌。
            - 免费 LCH 页面只稳定提供当前快照，因此 CDS 趋势从本脚本首次运行开始积累。当前共 **{len(latest.get('cds', []))}** 个发行人。
            """
        )


def main() -> None:
    data_dir = DEFAULT_DATA_DIR
    with st.sidebar:
        st.header("监控参数")
        recovery_rate = st.slider("违约回收率", min_value=0.20, max_value=0.60, value=0.40, step=0.05)
        lookback_label = st.select_slider("股价观察窗口", options=("1个月", "3个月", "6个月", "1年"), value="6个月")
        default_symbols = [issuer.symbol for issuer in ISSUERS]
        symbols = st.multiselect("公司", default_symbols, default=default_symbols)
        st.caption("CDS 数据通常比美股收盘晚1–2个工作日发布。")
        render_refresh_button(data_dir)

    try:
        cds_raw, stocks, latest = load_monitor_data(str(data_dir))
        cds = reprice_history(cds_raw, recovery_rate)
    except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError, PricingModelError) as exc:
        st.error(f"看板数据不可用：{exc}")
        st.code(
            "source $(conda info --base)/etc/profile.d/conda.sh && conda activate py312aiproxy "
            "&& python scripts/update_cloud_cds_monitor.py",
            language="bash",
        )
        st.stop()

    if not symbols:
        st.warning("请至少选择一家公司。")
        st.stop()

    current_date = cds["valuation_date"].max()
    current = cds[(cds["valuation_date"] == current_date) & (cds["symbol"].isin(symbols))].copy()
    alerts = alert_frame(latest)
    alerts = alerts[alerts["symbol"].isin(symbols)]
    alert_lookup = alerts.set_index("symbol").to_dict("index") if not alerts.empty else {}

    st.title("Cloud Credit Radar")
    st.caption("免费 CDS × 股价压力监控 · Oracle / AWS / Azure / Google Cloud / Meta 参考")
    st.markdown(
        f'<span class="data-pill">CDS {current_date.date().isoformat()}</span>'
        f'<span class="data-pill">股价 {latest.get("price_date", "—")}</span>'
        f'<span class="data-pill">回收率 {recovery_rate:.0%}</span>',
        unsafe_allow_html=True,
    )

    st.subheader("当前风险总览")
    ordered_current = list(current.sort_values("implied_spread_bps", ascending=False).itertuples(index=False))
    metric_columns = st.columns(len(ordered_current))
    for column, row in zip(metric_columns, ordered_current, strict=True):
        with column:
            alert = alert_lookup.get(row.symbol, {})
            level = LEVEL_LABELS.get(str(alert.get("level", "low")), "⚪ 未知")
            stock_5d = float(alert.get("stock_return_5d_pct", 0.0))
            st.metric(
                f"{level} · {row.symbol}",
                f"{row.implied_spread_bps:.0f} bp",
                f"{stock_5d:+.1f}% 股价5D · PD {row.implied_pd_to_maturity:.1%}",
                border=True,
            )

    left, right = st.columns((1.05, 0.95))
    with left:
        with st.container(border=True):
            st.subheader("谁的信用保护最贵？")
            st.plotly_chart(current_credit_figure(current), use_container_width=True, config={"displayModeBar": False})
    with right:
        with st.container(border=True):
            st.subheader("信用风险与股价回撤共振")
            st.plotly_chart(risk_scatter_figure(current, alerts), use_container_width=True, config={"displayModeBar": False})

    selected_history = cds[cds["symbol"].isin(symbols)].copy()
    with st.container(border=True):
        st.subheader("5Y CDS 估算走势")
        if selected_history["valuation_date"].nunique() == 1:
            st.info("免费 CDS 历史从首次运行开始积累；当前只有一个估值日，先看上方横向比较。")
        else:
            st.plotly_chart(
                credit_history_figure(selected_history),
                use_container_width=True,
                config={"displayModeBar": False},
            )

    lookback_days = {"1个月": 31, "3个月": 93, "6个月": 186, "1年": 370}[lookback_label]
    stock_plot = normalized_stock_prices(stocks, symbols, lookback_days)
    with st.container(border=True):
        st.subheader("股价相对表现")
        st.plotly_chart(stock_history_figure(stock_plot), use_container_width=True, config={"displayModeBar": False})

    st.subheader("预警明细")
    if not alerts.empty:
        display = alerts.copy()
        display["预警"] = display["level"].map(LEVEL_LABELS).fillna("⚪ 未知")
        display["急跌共振"] = display["crash_warning"].map({True: "是", False: "否"})
        display["原因"] = display["reasons"].map(
            lambda value: "；".join(value) if isinstance(value, list) else str(value)
        )
        display = display.rename(
            columns={
                "symbol": "代码",
                "score": "风险分",
                "implied_spread_bps": "估算CDS(bp)",
                "implied_pd_pct": "风险中性PD(%)",
                "stock_return_1d_pct": "股价1D(%)",
                "stock_return_5d_pct": "股价5D(%)",
                "stock_drawdown_20d_pct": "20D回撤(%)",
                "close": "收盘价",
            }
        )
        st.dataframe(
            display[
                [
                    "预警",
                    "代码",
                    "风险分",
                    "估算CDS(bp)",
                    "风险中性PD(%)",
                    "股价1D(%)",
                    "股价5D(%)",
                    "20D回撤(%)",
                    "急跌共振",
                    "原因",
                ]
            ].sort_values("风险分", ascending=False),
            hide_index=True,
            use_container_width=True,
            column_config={
                "风险分": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.2f"),
                "风险中性PD(%)": st.column_config.NumberColumn(format="%.2f"),
            },
        )

    render_methodology_expander(latest, recovery_rate)
    st.markdown(
        '<p class="risk-note">本页用于监测市场信用压力与股价弱势是否同时出现。风险中性PD、估算spread和预警分均不是投资建议，也不是实际违约概率或确定性股价预测。</p>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
