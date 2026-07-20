import sys
import types
from pathlib import Path
from typing import Any

import pandas as pd


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.append(str(SCRIPTS_DIR))

try:
    import supabase_repository  # noqa: F401
except ModuleNotFoundError:
    repository_stub = types.ModuleType("supabase_repository")
    repository_stub.load_ui_settings = lambda: None
    repository_stub.SupabaseMonitorRepository = object
    sys.modules["supabase_repository"] = repository_stub

import cloud_cds_dashboard as dashboard  # noqa: E402


def sample_monitor_data() -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    cds = pd.DataFrame(
        [
            {
                "valuation_date": "2026-07-16",
                "symbol": "ORCL",
                "settlement_price": 0.96,
                "fixed_rate_bps": 100.0,
                "maturity_years": 4.9,
                "risk_free_rate": 0.04,
            }
        ]
    )
    stocks = pd.DataFrame([{"date": "2026-07-17", "symbol": "ORCL", "close": 150.0}])
    latest = {"generated_at": "2026-07-20T05:33:47+00:00", "alerts": [], "stocks": []}
    return cds, stocks, latest


def test_load_monitor_data_uses_supabase_repository(monkeypatch: Any) -> None:
    expected_settings = object()
    expected_data = sample_monitor_data()
    received_settings: list[object] = []

    class FakeRepository:
        def __init__(self, settings: object) -> None:
            received_settings.append(settings)

        def load_monitor_data(self) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
            return expected_data

    monkeypatch.setattr(dashboard, "load_ui_settings", lambda: expected_settings)
    monkeypatch.setattr(dashboard, "SupabaseMonitorRepository", FakeRepository)
    dashboard.load_monitor_data.clear()

    cds, stocks, latest = dashboard.load_monitor_data()

    assert received_settings == [expected_settings]
    assert pd.api.types.is_datetime64_any_dtype(cds["valuation_date"])
    assert pd.api.types.is_datetime64_any_dtype(stocks["date"])
    assert latest == expected_data[2]
    dashboard.load_monitor_data.clear()


def test_reload_button_only_clears_cache_and_reruns(monkeypatch: Any) -> None:
    events: list[str] = []
    monkeypatch.setattr(dashboard.st.sidebar, "button", lambda *args, **kwargs: True)
    monkeypatch.setattr(dashboard.load_monitor_data, "clear", lambda: events.append("clear"))
    monkeypatch.setattr(dashboard.st, "rerun", lambda: events.append("rerun"))

    dashboard.render_reload_button()

    assert events == ["clear", "rerun"]


def test_filter_history_window_keeps_requested_calendar_period() -> None:
    frame = pd.DataFrame(
        {
            "date": pd.to_datetime(["2026-01-01", "2026-06-20", "2026-07-20"]),
            "value": [1, 2, 3],
        }
    )

    selected = dashboard.filter_history_window(frame, "date", lookback_days=31)

    assert selected["value"].tolist() == [2, 3]
    assert len(dashboard.filter_history_window(frame, "date", lookback_days=None)) == 3


def test_monitored_symbols_include_stock_only_names() -> None:
    cds = pd.DataFrame([{"symbol": "CRWV"}, {"symbol": "ORCL"}])
    stocks = pd.DataFrame(
        [{"symbol": "ORCL"}, {"symbol": "SPCX"}, {"symbol": "NBIS"}]
    )

    assert dashboard.monitored_symbols(cds, stocks) == ["CRWV", "NBIS", "ORCL", "SPCX"]


def test_risk_trend_summary_classifies_score_changes() -> None:
    history = pd.DataFrame(
        [
            {
                "valuation_date": pd.Timestamp("2026-07-10"),
                "symbol": "ORCL",
                "level": "watch",
                "score": 40.0,
                "implied_spread_bps": 150.0,
                "cds_change_5d_bps": None,
                "stock_drawdown_20d_pct": -5.0,
                "price_date": pd.Timestamp("2026-07-10"),
            },
            {
                "valuation_date": pd.Timestamp("2026-07-17"),
                "symbol": "ORCL",
                "level": "high",
                "score": 55.0,
                "implied_spread_bps": 190.0,
                "cds_change_5d_bps": 40.0,
                "stock_drawdown_20d_pct": -10.0,
                "price_date": pd.Timestamp("2026-07-17"),
            },
            {
                "valuation_date": pd.Timestamp("2026-07-17"),
                "symbol": "MSFT",
                "level": "low",
                "score": 12.0,
                "implied_spread_bps": 47.0,
                "cds_change_5d_bps": None,
                "stock_drawdown_20d_pct": -2.0,
                "price_date": pd.Timestamp("2026-07-17"),
            },
        ]
    )

    summary = dashboard.risk_trend_summary(history).set_index("symbol")

    assert summary.loc["ORCL", "score_delta"] == 15.0
    assert summary.loc["ORCL", "trend"] == "↑ 恶化"
    assert summary.loc["MSFT", "trend"] == "样本不足"


def test_dashboard_has_no_local_runtime_data_or_subprocess_dependency() -> None:
    source = (SCRIPTS_DIR / "cloud_cds_dashboard.py").read_text(encoding="utf-8")

    assert "subprocess" not in source
    assert "pd.read_csv" not in source
    assert "latest.json" not in source
    assert "update_cloud_cds_monitor.py" not in source
    assert "立即抓取最新公开数据" not in source
