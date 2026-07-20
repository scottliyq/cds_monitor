import asyncio
import logging
import sys
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest


sys.path.append(str(Path(__file__).resolve().parents[1] / "scripts"))

import update_cloud_cds_monitor as monitor  # noqa: E402
from update_cloud_cds_monitor import (  # noqa: E402
    CDS_ISSUERS,
    CdsSnapshot,
    ISSUERS,
    StockMetrics,
    build_historical_alerts,
    build_stock_pressure_history,
    compute_alert,
    imply_credit_metrics,
    recent_cds_change,
    select_five_year_contract,
    select_on_the_run_cdx_ig,
)


def build_orcl_snapshot() -> CdsSnapshot:
    return CdsSnapshot(
        valuation_date="2026-07-16",
        fetched_at="2026-07-17T00:00:00+00:00",
        symbol="ORCL",
        company="Oracle",
        cloud_label="OCI",
        lch_name="ORACLE CORPORATION",
        lch_ticker="ORCLE",
        tier="SNRFOR",
        doc_clause="XR14",
        contractual_definitions="ISDA2014Credit",
        fixed_rate_bps=100.0,
        maturity="2031-06-20",
        maturity_years=4.93,
        settlement_price=0.9626465,
        risk_free_rate=0.0428,
        risk_free_rate_status="fred",
        recovery_rate=0.40,
        implied_hazard_rate=0.032,
        implied_pd_to_maturity=0.146,
        implied_spread_bps=192.0,
        cdx_ig_implied_spread_bps=52.0,
        source_url="https://example.test/lch",
        model_name="flat-hazard-quarterly-v1",
    )


def test_configure_logging_suppresses_http_request_urls() -> None:
    monitor.configure_logging("INFO")

    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_price_below_par_implies_spread_above_fixed_coupon() -> None:
    result = imply_credit_metrics(
        settlement_price=0.9626465,
        fixed_rate_bps=100.0,
        maturity_years=4.93,
        risk_free_rate=0.0428,
        recovery_rate=0.40,
    )

    assert 185.0 < result.par_spread_bps < 200.0
    assert 0.13 < result.cumulative_default_probability < 0.16
    assert result.upfront_fraction > 0.0


def test_price_above_par_implies_spread_below_fixed_coupon() -> None:
    result = imply_credit_metrics(
        settlement_price=1.0229351,
        fixed_rate_bps=100.0,
        maturity_years=4.93,
        risk_free_rate=0.0428,
        recovery_rate=0.40,
    )

    assert 35.0 < result.par_spread_bps < 60.0
    assert result.cumulative_default_probability < 0.05
    assert result.upfront_fraction < 0.0


def test_select_five_year_contract_uses_standard_fields_and_closest_maturity() -> None:
    issuer = next(issuer for issuer in ISSUERS if issuer.symbol == "ORCL")
    base = {
        "Valuation Date": "Jul 16, 2026",
        "Instrument Name": "ORACLE CORPORATION",
        "Ticker": "ORCLE",
        "Tier": "SNRFOR",
        "Doc Clause": "XR14",
        "Contractual Definitions": "ISDA2014Credit",
        "Fixed Rate": "100",
        "Markit LCH Settlement Price": "0.96",
    }
    rows = [
        {**base, "Maturity": "Jun 20, 2028"},
        {**base, "Maturity": "Jun 20, 2031"},
        {**base, "Maturity": "Jun 20, 2036"},
        {**base, "Maturity": "Jun 20, 2031", "Doc Clause": "MM14"},
    ]

    selected = select_five_year_contract(rows, issuer)

    assert selected["Maturity"] == "Jun 20, 2031"
    assert selected["Doc Clause"] == "XR14"


def test_new_symbols_include_stock_only_names_and_coreweave_cds() -> None:
    issuer_by_symbol = {issuer.symbol: issuer for issuer in ISSUERS}

    assert {"SPCX", "NBIS", "CRWV"} <= set(issuer_by_symbol)
    assert {issuer.symbol for issuer in CDS_ISSUERS} == set(issuer_by_symbol) - {"SPCX", "NBIS"}
    assert issuer_by_symbol["CRWV"].fixed_rate_bps == 500.0


def test_coreweave_selects_issuer_specific_500bp_coupon() -> None:
    issuer = next(issuer for issuer in CDS_ISSUERS if issuer.symbol == "CRWV")
    base = {
        "Valuation Date": "Jul 17, 2026",
        "Instrument Name": "COREWEAVE, INC.",
        "Ticker": "COREWEI",
        "Tier": "SNRFOR",
        "Doc Clause": "XR14",
        "Contractual Definitions": "ISDA2014Credit",
        "Markit LCH Settlement Price": "0.95",
    }
    rows = [
        {**base, "Fixed Rate": "100", "Maturity": "Jun 20, 2031"},
        {**base, "Fixed Rate": "500", "Maturity": "Dec 20, 2030"},
        {**base, "Fixed Rate": "500", "Maturity": "Jun 20, 2031"},
    ]

    selected = select_five_year_contract(rows, issuer)

    assert selected["Fixed Rate"] == "500"
    assert selected["Maturity"] == "Jun 20, 2031"


def test_select_cdx_prefers_highest_series_five_year_contract() -> None:
    rows = [
        {
            "Instrument": "CDX-NAIGS45V1-5Y",
            "Instrument Name": "CDX.NA.IG.45",
            "Series": "45",
            "Version": "1",
            "Fixed Rate": "100",
        },
        {
            "Instrument": "CDX-NAIGS46V1-3Y",
            "Instrument Name": "CDX.NA.IG.46",
            "Series": "46",
            "Version": "1",
            "Fixed Rate": "100",
        },
        {
            "Instrument": "CDX-NAIGS46V1-5Y",
            "Instrument Name": "CDX.NA.IG.46",
            "Series": "46",
            "Version": "1",
            "Fixed Rate": "100",
        },
    ]

    assert select_on_the_run_cdx_ig(rows)["Series"] == "46"


def test_high_credit_and_equity_stress_triggers_crash_warning() -> None:
    stock = StockMetrics(
        symbol="ORCL",
        price_date="2026-07-17",
        close=126.0,
        return_1d_pct=-3.0,
        return_5d_pct=-9.0,
        return_20d_pct=-24.0,
        drawdown_20d_pct=-20.0,
        volatility_20d_pct=55.0,
    )

    alert = compute_alert(build_orcl_snapshot(), stock, peer_median_spread_bps=50.0, cds_change_5d_bps=20.0)

    assert alert.level in ("high", "critical")
    assert alert.crash_warning is True
    assert any("同行" in reason for reason in alert.reasons)


def test_healthy_credit_and_stock_remain_low_risk() -> None:
    cds = replace(
        build_orcl_snapshot(),
        implied_spread_bps=45.0,
        implied_pd_to_maturity=0.035,
        cdx_ig_implied_spread_bps=50.0,
    )
    stock = StockMetrics(
        symbol="ORCL",
        price_date="2026-07-17",
        close=200.0,
        return_1d_pct=1.0,
        return_5d_pct=3.0,
        return_20d_pct=5.0,
        drawdown_20d_pct=0.0,
        volatility_20d_pct=20.0,
    )

    alert = compute_alert(cds, stock, peer_median_spread_bps=50.0, cds_change_5d_bps=-2.0)

    assert alert.level == "low"
    assert alert.crash_warning is False


def test_recent_cds_change_uses_observation_days() -> None:
    history = pd.DataFrame(
        [
            {"valuation_date": f"2026-07-{day:02d}", "symbol": "ORCL", "implied_spread_bps": 100.0 + day}
            for day in range(10, 16)
        ]
    )
    history.loc[history["valuation_date"] == "2026-07-15", "implied_spread_bps"] = 140.0

    assert recent_cds_change(history, "ORCL", sessions=5) == 30.0


def test_historical_alerts_do_not_use_future_stock_prices() -> None:
    first = replace(
        build_orcl_snapshot(),
        valuation_date="2026-07-10",
        fetched_at="2026-07-10T23:00:00+00:00",
        implied_spread_bps=150.0,
        implied_pd_to_maturity=0.12,
    )
    second = replace(
        build_orcl_snapshot(),
        valuation_date="2026-07-16",
        implied_spread_bps=192.0,
        implied_pd_to_maturity=0.146,
    )
    cds_history = pd.DataFrame([asdict(first), asdict(second)])
    stocks = pd.DataFrame(
        [
            {
                "date": (date(2026, 6, 20) + timedelta(days=index)).isoformat(),
                "symbol": "ORCL",
                "close": 100.0 + index,
            }
            for index in range(27)
        ]
        + [{"date": "2026-07-17", "symbol": "ORCL", "close": 40.0}]
    )

    with_future = build_historical_alerts(cds_history, stocks)
    without_future = build_historical_alerts(
        cds_history,
        stocks[stocks["date"] <= "2026-07-16"],
    )

    assert len(with_future) == 2
    pd.testing.assert_series_equal(
        with_future["score"].reset_index(drop=True),
        without_future["score"].reset_index(drop=True),
    )
    assert with_future["price_date"].max() <= pd.Timestamp("2026-07-16")


def test_stock_pressure_history_tracks_drawdown_without_exceeding_model_cap() -> None:
    closes = [100.0] * 20 + [80.0]
    stocks = pd.DataFrame(
        [
            {
                "date": (date(2026, 6, 1) + timedelta(days=index)).isoformat(),
                "symbol": "ORCL",
                "close": close,
            }
            for index, close in enumerate(closes)
        ]
    )

    pressure = build_stock_pressure_history(stocks)
    latest = pressure.iloc[-1]

    assert latest["drawdown_20d_pct"] == pytest.approx(-20.0)
    assert latest["pressure_score"] > 20.0
    assert latest["pressure_score"] <= 30.0


class FakeMonitorRepository:
    cds_history_table = "cloud_cds_history"
    stock_history_table = "cloud_stock_history"
    monitor_snapshots_table = "cloud_monitor_snapshots"

    def __init__(self) -> None:
        self.cds_rows: list[dict[str, Any]] = []
        self.stock_rows: list[dict[str, Any]] = []
        self.snapshot: dict[str, Any] | None = None

    def get_latest_risk_free_rate(self) -> float | None:
        return 0.04

    def fetch_cds_history(self, page_size: int = 1_000) -> list[dict[str, Any]]:
        assert page_size == 1_000
        return [{"id": index, **row} for index, row in enumerate(self.cds_rows, start=1)]

    def upsert_cds_history(self, rows: list[dict[str, Any]]) -> None:
        self.cds_rows = list(rows)

    def upsert_stock_history(self, rows: list[dict[str, Any]]) -> None:
        self.stock_rows = list(rows)

    def upsert_monitor_snapshot(self, payload: dict[str, Any]) -> None:
        self.snapshot = payload


def build_stock_frame(symbol: str, company: str) -> pd.DataFrame:
    start = date(2026, 6, 1)
    return pd.DataFrame(
        [
            {
                "date": (start + timedelta(days=index)).isoformat(),
                "symbol": symbol,
                "company": company,
                "close": 100.0 + index,
                "volume": 1_000 + index,
                "fetched_at": "2026-07-20T00:00:00+00:00",
                "source_url": f"https://example.test/{symbol}",
            }
            for index in range(30)
        ]
    )


def test_run_update_persists_only_through_supabase_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuers = ISSUERS[:2]
    orcl = build_orcl_snapshot()
    amzn = replace(
        orcl,
        symbol="AMZN",
        company="Amazon",
        cloud_label="AWS",
        lch_name="AMAZON.COM, INC.",
        lch_ticker="AMZN",
        implied_spread_bps=60.0,
        implied_pd_to_maturity=0.05,
    )
    stock_frames = [build_stock_frame(issuer.symbol, issuer.company) for issuer in issuers]

    async def fake_collect_public_data(
        timeout_seconds: float,
        stock_range: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, list[pd.DataFrame]]:
        assert timeout_seconds == 10.0
        assert stock_range == "6mo"
        return [], [], "", stock_frames

    monkeypatch.setattr(monitor, "ISSUERS", issuers)
    monkeypatch.setattr(monitor, "collect_public_data", fake_collect_public_data)
    monkeypatch.setattr(monitor, "build_cds_snapshots", lambda *_args, **_kwargs: [orcl, amzn])
    repository = FakeMonitorRepository()

    result = asyncio.run(
        monitor.run_update(
            repository=repository,
            recovery_rate=0.40,
            timeout_seconds=10.0,
            stock_range="6mo",
        )
    )

    assert len(repository.cds_rows) == 2
    assert len(repository.stock_rows) == 60
    assert repository.snapshot is not None
    assert repository.snapshot["cds_valuation_date"] == "2026-07-16"
    assert len(repository.snapshot["alerts"]) == 2
    assert result.cds_history_table == "cloud_cds_history"
    assert result.stock_history_table == "cloud_stock_history"
    assert result.monitor_snapshots_table == "cloud_monitor_snapshots"
