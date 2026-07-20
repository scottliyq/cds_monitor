import sys
from dataclasses import replace
from pathlib import Path

import pandas as pd


sys.path.append(str(Path(__file__).resolve().parents[1] / "scripts"))

from update_cloud_cds_monitor import (  # noqa: E402
    CdsSnapshot,
    ISSUERS,
    StockMetrics,
    compute_alert,
    imply_credit_metrics,
    recent_cds_change,
    select_five_year_contract,
    select_on_the_run_cdx_ig,
    upsert_csv,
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


def test_upsert_csv_is_idempotent_and_recent_change_uses_observation_days(tmp_path: Path) -> None:
    path = tmp_path / "cds.csv"
    first = pd.DataFrame(
        [
            {"valuation_date": f"2026-07-{day:02d}", "symbol": "ORCL", "implied_spread_bps": 100.0 + day}
            for day in range(10, 16)
        ]
    )
    combined = upsert_csv(path, first, ["valuation_date", "symbol"], ["valuation_date", "symbol"])
    replacement = pd.DataFrame(
        [{"valuation_date": "2026-07-15", "symbol": "ORCL", "implied_spread_bps": 140.0}]
    )
    combined = upsert_csv(path, replacement, ["valuation_date", "symbol"], ["valuation_date", "symbol"])

    assert len(combined) == 6
    assert float(combined.iloc[-1]["implied_spread_bps"]) == 140.0
    assert recent_cds_change(combined, "ORCL", sessions=5) == 30.0
