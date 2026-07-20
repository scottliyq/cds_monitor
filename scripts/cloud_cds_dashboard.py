#!/usr/bin/env python3
"""Interactive Streamlit dashboard for the free cloud-provider CDS monitor."""

from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from update_cloud_cds_monitor import (
    DataSourceError,
    PricingModelError,
    build_historical_alerts,
    build_stock_pressure_history,
    imply_credit_metrics,
)
from supabase_repository import SupabaseMonitorRepository, load_ui_settings


COLORS = {
    "ORCL": "#ef5b5b",
    "AMZN": "#f59e0b",
    "MSFT": "#3b82f6",
    "GOOGL": "#10b981",
    "META": "#8b5cf6",
    "CRWV": "#ec4899",
    "SPCX": "#06b6d4",
    "NBIS": "#a3e635",
}
LEVEL_LABELS = {
    "low": "🟢 低",
    "watch": "🟡 观察",
    "high": "🟠 高",
    "critical": "🔴 严重",
}
HISTORY_WINDOWS = {
    "1个月": 31,
    "3个月": 93,
    "6个月": 186,
    "1年": 370,
    "全部": None,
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
def load_monitor_data() -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    settings = load_ui_settings()
    repository = SupabaseMonitorRepository(settings)
    cds, stocks, latest = repository.load_monitor_data()
    if cds.empty or stocks.empty or not latest:
        raise ValueError("Supabase monitor tables do not contain a complete dataset")
    cds = cds.copy()
    stocks = stocks.copy()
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


def filter_history_window(
    frame: pd.DataFrame,
    date_column: str,
    lookback_days: int | None,
) -> pd.DataFrame:
    selected = frame.copy()
    if selected.empty or lookback_days is None:
        return selected
    cutoff = selected[date_column].max() - pd.Timedelta(days=lookback_days)
    return selected[selected[date_column] >= cutoff].copy()


def monitored_symbols(cds: pd.DataFrame, stocks: pd.DataFrame) -> list[str]:
    cds_symbols = set(cds.get("symbol", pd.Series(dtype=str)).dropna().astype(str))
    stock_symbols = set(stocks.get("symbol", pd.Series(dtype=str)).dropna().astype(str))
    return sorted(cds_symbols | stock_symbols)


def normalized_stock_prices(
    stocks: pd.DataFrame,
    symbols: list[str],
    lookback_days: int | None,
) -> pd.DataFrame:
    selected = stocks[stocks["symbol"].isin(symbols)].copy()
    selected = filter_history_window(selected, "date", lookback_days)
    selected = selected.sort_values(["symbol", "date"])
    selected["normalized"] = selected.groupby("symbol")["close"].transform(lambda values: values / values.iloc[0] * 100.0)
    return selected


def alert_frame(latest: dict[str, Any]) -> pd.DataFrame:
    alerts = pd.DataFrame(latest.get("alerts", []))
    stocks = pd.DataFrame(latest.get("stocks", []))
    if alerts.empty:
        return alerts
    return alerts.merge(stocks[["symbol", "close", "price_date", "volatility_20d_pct"]], on="symbol", how="left")


def latest_risk_frame(risk_history: pd.DataFrame) -> pd.DataFrame:
    if risk_history.empty:
        return risk_history.copy()
    return (
        risk_history.sort_values(["symbol", "valuation_date"])
        .groupby("symbol", as_index=False)
        .tail(1)
        .reset_index(drop=True)
    )


def risk_trend_summary(risk_history: pd.DataFrame) -> pd.DataFrame:
    output_columns = [
        "symbol",
        "level",
        "score",
        "score_delta",
        "trend",
        "implied_spread_bps",
        "cds_change_5d_bps",
        "stock_drawdown_20d_pct",
        "price_date",
    ]
    if risk_history.empty:
        return pd.DataFrame(columns=output_columns)

    rows: list[dict[str, Any]] = []
    for symbol, history in risk_history.groupby("symbol", sort=True):
        ordered = history.sort_values("valuation_date")
        latest = ordered.iloc[-1]
        score_delta: float | None = None
        trend = "样本不足"
        if len(ordered) >= 2:
            score_delta = float(latest["score"] - ordered.iloc[-2]["score"])
            if score_delta > 2.0:
                trend = "↑ 恶化"
            elif score_delta < -2.0:
                trend = "↓ 改善"
            else:
                trend = "→ 稳定"
        rows.append(
            {
                "symbol": str(symbol),
                "level": str(latest["level"]),
                "score": float(latest["score"]),
                "score_delta": score_delta,
                "trend": trend,
                "implied_spread_bps": float(latest["implied_spread_bps"]),
                "cds_change_5d_bps": latest["cds_change_5d_bps"],
                "stock_drawdown_20d_pct": float(latest["stock_drawdown_20d_pct"]),
                "price_date": latest["price_date"],
            }
        )
    return pd.DataFrame(rows, columns=output_columns).sort_values("score", ascending=False)


def render_reload_button() -> None:
    if not st.sidebar.button("重新读取 Supabase", type="primary", use_container_width=True):
        return
    load_monitor_data.clear()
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


def risk_history_figure(history: pd.DataFrame) -> go.Figure:
    figure = px.line(
        history.sort_values("valuation_date"),
        x="valuation_date",
        y="score",
        color="symbol",
        markers=True,
        color_discrete_map=COLORS,
        labels={"valuation_date": "CDS估值日", "score": "综合风险分", "symbol": "公司"},
    )
    for threshold, color, label in (
        (30.0, "#facc15", "观察 30"),
        (50.0, "#fb923c", "高风险 50"),
        (70.0, "#ef4444", "严重 70"),
    ):
        figure.add_hline(
            y=threshold,
            line_dash="dot",
            line_color=color,
            annotation_text=label,
            annotation_position="top left",
        )
    figure.update_traces(
        hovertemplate="%{fullData.name}<br>%{x|%Y-%m-%d}<br>风险分 %{y:.1f}<extra></extra>"
    )
    figure.update_layout(
        template="plotly_dark",
        height=430,
        margin=dict(l=20, r=20, t=25, b=10),
        legend_orientation="h",
        legend_y=1.08,
        xaxis_title=None,
        yaxis_title="综合风险分（0–100）",
        yaxis_range=[0, 100],
    )
    return figure


def stock_pressure_figure(history: pd.DataFrame) -> go.Figure:
    figure = px.line(
        history.sort_values("date"),
        x="date",
        y="pressure_score",
        color="symbol",
        color_discrete_map=COLORS,
        labels={"date": "日期", "pressure_score": "股价压力分", "symbol": "公司"},
    )
    figure.add_hline(
        y=20.0,
        line_dash="dot",
        line_color="#ef4444",
        annotation_text="高压力 20",
        annotation_position="top left",
    )
    figure.update_traces(
        hovertemplate=(
            "%{fullData.name}<br>%{x|%Y-%m-%d}<br>股价压力 %{y:.1f}<extra></extra>"
        )
    )
    figure.update_layout(
        template="plotly_dark",
        height=430,
        margin=dict(l=20, r=20, t=25, b=10),
        legend_orientation="h",
        legend_y=1.08,
        xaxis_title=None,
        yaxis_title="股价压力分（0–30）",
        yaxis_range=[0, 30],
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
            - CDS：LCH CDSClear 免费日终结算价；合约固定为 USD / SNRFOR / XR14 / ISDA2014Credit，按发行人实际固定票息选择最接近5年的标准到期。
            - 概率模型：季度 premium/default leg、平坦风险强度、当前回收率假设 **{recovery_rate:.0%}**；这是透明近似模型，不是官方 ISDA pricer 输出。
            - 股票：Yahoo Finance 免费日线；无 SLA，发生缺失时页面继续展示 Supabase 中最近一次成功同步的历史。
            - 历史风险：每个 CDS 估值日只使用当日及之前的股票数据重算，避免未来数据影响历史判断。
            - 预警：信用水平、相对同行、CDS变化、1D/5D跌幅和20D回撤的联合评分。股价压力分是其中0–30分的权益部分。它衡量压力共振，不证明 CDS 导致股价下跌。
            - 免费 LCH 页面只稳定提供当前快照，因此 CDS 趋势从本脚本首次运行开始积累。当前覆盖 **{len(latest.get('cds', []))}** 个 CDS 发行人、**{len(latest.get('stocks', []))}** 只股票；无公开 CDS 的标的仅展示股票压力。
            """
        )


def main() -> None:
    with st.sidebar:
        st.header("监控参数")
        render_reload_button()

    try:
        cds_raw, stocks, latest = load_monitor_data()
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        st.error("看板无法从 Supabase 读取数据。请检查 Supabase 配置、migration 和后台同步状态。")
        st.caption(f"错误类型：{type(exc).__name__}")
        st.stop()

    default_symbols = monitored_symbols(cds_raw, stocks)
    with st.sidebar:
        recovery_rate = st.slider("违约回收率", min_value=0.20, max_value=0.60, value=0.40, step=0.05)
        lookback_label = st.select_slider(
            "历史观察窗口",
            options=tuple(HISTORY_WINDOWS),
            value="6个月",
        )
        symbols = st.multiselect("公司", default_symbols, default=default_symbols)
        st.caption("CDS 数据通常比美股收盘晚1–2个工作日发布。")
        st.caption(f"Supabase 数据更新时间：{latest.get('generated_at', '—')}")

    try:
        cds = reprice_history(cds_raw, recovery_rate)
        risk_history = build_historical_alerts(cds, stocks)
        stock_pressure = build_stock_pressure_history(stocks)
    except (DataSourceError, KeyError, ValueError, PricingModelError) as exc:
        st.error(f"Supabase 历史数据无法完成风险重算：{exc}")
        st.stop()

    if not symbols:
        st.warning("请至少选择一家公司。")
        st.stop()

    current_date = cds["valuation_date"].max()
    current = cds[(cds["valuation_date"] == current_date) & (cds["symbol"].isin(symbols))].copy()
    alerts = latest_risk_frame(risk_history)
    if alerts.empty:
        alerts = alert_frame(latest)
    alerts = alerts[alerts["symbol"].isin(symbols)]
    alert_lookup = alerts.set_index("symbol").to_dict("index") if not alerts.empty else {}
    lookback_days = HISTORY_WINDOWS[lookback_label]
    selected_history_all = cds[cds["symbol"].isin(symbols)].copy()
    selected_history = filter_history_window(selected_history_all, "valuation_date", lookback_days)
    selected_risk_history = risk_history[risk_history["symbol"].isin(symbols)].copy()
    selected_risk_history = filter_history_window(
        selected_risk_history,
        "valuation_date",
        lookback_days,
    )
    selected_stock_pressure = stock_pressure[stock_pressure["symbol"].isin(symbols)].copy()
    selected_stock_pressure = filter_history_window(
        selected_stock_pressure,
        "date",
        lookback_days,
    )
    cds_symbols = set(cds["symbol"].dropna().astype(str))
    stock_only_symbols = sorted(set(symbols) - cds_symbols)

    st.title("Cloud Credit Radar")
    st.caption("免费 CDS × 股价压力监控 · Hyperscaler / AI Cloud / AI Infrastructure")
    st.markdown(
        f'<span class="data-pill">CDS {current_date.date().isoformat()}</span>'
        f'<span class="data-pill">股价 {latest.get("price_date", "—")}</span>'
        f'<span class="data-pill">回收率 {recovery_rate:.0%}</span>'
        f'<span class="data-pill">CDS历史 {selected_history_all["valuation_date"].nunique()} 个估值日</span>'
        f'<span class="data-pill">股票历史 {stocks["date"].nunique()} 个交易日</span>',
        unsafe_allow_html=True,
    )

    if stock_only_symbols:
        st.info(
            f"{', '.join(stock_only_symbols)} 当前无 LCH 公开单名 CDS，仅展示股价历史与压力分析；"
            "不会生成 CDS、违约概率或综合信用风险分。"
        )

    st.subheader("当前风险总览")
    ordered_current = list(current.sort_values("implied_spread_bps", ascending=False).itertuples(index=False))
    if not ordered_current:
        st.caption("所选标的没有公开 CDS，当前仅提供下方股价压力与相对表现。")
    else:
        metric_columns = st.columns(len(ordered_current))
        for column, row in zip(metric_columns, ordered_current, strict=True):
            with column:
                alert = alert_lookup.get(row.symbol, {})
                level = LEVEL_LABELS.get(str(alert.get("level", "low")), "⚪ 未知")
                stock_5d = float(alert.get("stock_return_5d_pct", 0.0))
                risk_score = float(alert.get("score", 0.0))
                st.metric(
                    f"{level} · {row.symbol}",
                    f"{row.implied_spread_bps:.0f} bp",
                    f"{stock_5d:+.1f}% 股价5D · 风险 {risk_score:.0f}",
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

    st.subheader("历史趋势与风险")
    risk_tab, pressure_tab = st.tabs(["综合风险分", "股价压力"])
    with risk_tab:
        if selected_risk_history.empty:
            st.info("所选标的没有可用于综合风险评分的公开 CDS。")
        elif selected_risk_history["valuation_date"].nunique() < 2:
            st.caption("当前只有一个 CDS 估值日；综合风险趋势会随每日后台同步逐步积累。")
        if not selected_risk_history.empty:
            with st.container(border=True):
                st.plotly_chart(
                    risk_history_figure(selected_risk_history),
                    use_container_width=True,
                    config={"displayModeBar": False},
                )
        summary = risk_trend_summary(selected_risk_history)
        if not summary.empty:
            summary["风险"] = summary["level"].map(LEVEL_LABELS).fillna("⚪ 未知")
            summary = summary.rename(
                columns={
                    "symbol": "代码",
                    "score": "最新风险分",
                    "score_delta": "较上次",
                    "trend": "趋势",
                    "implied_spread_bps": "估算CDS(bp)",
                    "cds_change_5d_bps": "CDS 5期变化(bp)",
                    "stock_drawdown_20d_pct": "股票20D回撤(%)",
                    "price_date": "股价日期",
                }
            )
            st.dataframe(
                summary[
                    [
                        "风险",
                        "代码",
                        "最新风险分",
                        "较上次",
                        "趋势",
                        "估算CDS(bp)",
                        "CDS 5期变化(bp)",
                        "股票20D回撤(%)",
                        "股价日期",
                    ]
                ],
                hide_index=True,
                use_container_width=True,
                column_config={
                    "最新风险分": st.column_config.ProgressColumn(
                        min_value=0,
                        max_value=100,
                        format="%.1f",
                    ),
                    "较上次": st.column_config.NumberColumn(format="%+.1f"),
                    "估算CDS(bp)": st.column_config.NumberColumn(format="%.1f"),
                    "CDS 5期变化(bp)": st.column_config.NumberColumn(format="%+.1f"),
                    "股票20D回撤(%)": st.column_config.NumberColumn(format="%.1f%%"),
                    "股价日期": st.column_config.DateColumn(format="YYYY-MM-DD"),
                },
            )
    with pressure_tab:
        st.caption("股价压力分为综合风险模型中的权益部分：1日跌幅、5日跌幅和20日回撤合计0–30分。")
        with st.container(border=True):
            st.plotly_chart(
                stock_pressure_figure(selected_stock_pressure),
                use_container_width=True,
                config={"displayModeBar": False},
            )

    with st.container(border=True):
        st.subheader("5Y CDS 估算走势")
        if selected_history.empty:
            st.info("所选标的当前没有 LCH 公开单名 CDS。")
        elif selected_history["valuation_date"].nunique() == 1:
            st.info("免费 CDS 历史从首次运行开始积累；当前只有一个估值日，先看上方横向比较。")
        else:
            st.plotly_chart(
                credit_history_figure(selected_history),
                use_container_width=True,
                config={"displayModeBar": False},
            )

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
            lambda value: "；".join(value) if isinstance(value, (list, tuple)) else str(value)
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
    else:
        st.info("所选标的暂无 CDS 综合预警；请查看股价压力与相对表现。")

    render_methodology_expander(latest, recovery_rate)
    st.markdown(
        '<p class="risk-note">本页用于监测市场信用压力与股价弱势是否同时出现。风险中性PD、估算spread和预警分均不是投资建议，也不是实际违约概率或确定性股价预测。</p>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
