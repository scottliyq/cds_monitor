#!/usr/bin/env python3
"""Collect free cloud-provider CDS and stock data for the local risk dashboard."""

import argparse
import asyncio
import io
import json
import logging
import math
import time
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import pandas as pd
import requests
import structlog


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "data" / "cloud_cds_monitor"
DEFAULT_RECOVERY_RATE = 0.40
DEFAULT_TIMEOUT_SECONDS = 30.0
LCH_BASE_URL = (
    "https://www.lseg.com/content/lseg/en_us/post-trade/clearing/lch-services/"
    "cdsclear/essentials/pricing-data/jcr:content/root/container/"
)
LCH_SINGLE_NAME_URL = (
    f"{LCH_BASE_URL}page_content_region/page-content-region/section_511208036/"
    "section-fw/data_table_740407938.datatable.json"
)
LCH_INDEX_URL = (
    f"{LCH_BASE_URL}page_content_region/page-content-region/section_copy/"
    "section-fw/data_table_copy.datatable.json"
)
FRED_DGS5_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS5"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = "cloud-cds-monitor/1.0 research-contact-local"

LOGGER = structlog.get_logger("update_cloud_cds_monitor")


@dataclass(frozen=True)
class IssuerConfig:
    symbol: str
    company: str
    cloud_label: str
    lch_name: str
    peer_type: str = "cloud"


ISSUERS = (
    IssuerConfig("ORCL", "Oracle", "OCI", "ORACLE CORPORATION"),
    IssuerConfig("AMZN", "Amazon", "AWS", "AMAZON.COM, INC."),
    IssuerConfig("MSFT", "Microsoft", "Azure", "MICROSOFT CORPORATION"),
    IssuerConfig("GOOGL", "Alphabet", "Google Cloud", "ALPHABET INC."),
    IssuerConfig("META", "Meta", "AI hyperscaler reference", "META PLATFORMS, INC.", "reference"),
)


@dataclass(frozen=True)
class PricingResult:
    hazard_rate: float
    cumulative_default_probability: float
    par_spread_bps: float
    upfront_fraction: float
    model_name: str


@dataclass(frozen=True)
class CdsSnapshot:
    valuation_date: str
    fetched_at: str
    symbol: str
    company: str
    cloud_label: str
    lch_name: str
    lch_ticker: str
    tier: str
    doc_clause: str
    contractual_definitions: str
    fixed_rate_bps: float
    maturity: str
    maturity_years: float
    settlement_price: float
    risk_free_rate: float
    risk_free_rate_status: str
    recovery_rate: float
    implied_hazard_rate: float
    implied_pd_to_maturity: float
    implied_spread_bps: float
    cdx_ig_implied_spread_bps: float
    source_url: str
    model_name: str


@dataclass(frozen=True)
class StockMetrics:
    symbol: str
    price_date: str
    close: float
    return_1d_pct: float
    return_5d_pct: float
    return_20d_pct: float
    drawdown_20d_pct: float
    volatility_20d_pct: float


@dataclass(frozen=True)
class AlertSnapshot:
    symbol: str
    as_of: str
    score: float
    level: str
    crash_warning: bool
    implied_spread_bps: float
    implied_pd_pct: float
    cdx_ratio: float
    peer_ratio: float
    cds_change_5d_bps: float | None
    stock_return_1d_pct: float
    stock_return_5d_pct: float
    stock_drawdown_20d_pct: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class UpdateResult:
    generated_at: str
    cds_valuation_date: str
    cds_history_path: str
    stock_history_path: str
    latest_path: str
    issuer_count: int
    alert_count: int


class CloudMonitorError(RuntimeError):
    """Base error for cloud credit monitor failures."""


class DataSourceError(CloudMonitorError):
    """Raised when a public data source cannot be fetched or parsed."""


class PricingModelError(CloudMonitorError):
    """Raised when a settlement price cannot be converted by the local model."""


class RepositoryError(CloudMonitorError):
    """Raised when local monitor history cannot be read or written."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Directory for CSV and JSON outputs.")
    parser.add_argument(
        "--recovery-rate",
        type=float,
        default=DEFAULT_RECOVERY_RATE,
        help="Recovery-rate assumption used for risk-neutral PD estimates.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Per-request timeout in seconds.",
    )
    parser.add_argument(
        "--stock-range",
        default="1y",
        choices=("6mo", "1y", "2y", "5y"),
        help="Yahoo Finance history range refreshed on each run.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Structured log level.",
    )
    return parser.parse_args()


def configure_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level)),
        cache_logger_on_first_use=True,
    )


def parse_lch_date(value: str) -> date:
    return datetime.strptime(value, "%b %d, %Y").date()


def years_between(start: date, end: date) -> float:
    return max((end - start).days / 365.25, 1.0 / 365.25)


async def fetch_json(url: str, timeout_seconds: float, params: dict[str, str] | None = None) -> Any:
    def _request() -> Any:
        last_error: requests.RequestException | json.JSONDecodeError | None = None
        for attempt in range(3):
            try:
                response = requests.get(
                    url,
                    params=params,
                    headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                    timeout=timeout_seconds,
                )
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(0.75 * (2**attempt))
        raise DataSourceError(f"failed to fetch JSON from {url} after 3 attempts: {last_error}")

    return await asyncio.to_thread(_request)


async def fetch_text(
    url: str,
    timeout_seconds: float,
    params: dict[str, str] | None = None,
    attempts: int = 3,
) -> str:
    if attempts < 1:
        raise ValueError("attempts must be at least 1")

    def _request() -> str:
        last_error: requests.RequestException | None = None
        for attempt in range(attempts):
            try:
                response = requests.get(
                    url,
                    params=params,
                    headers={"User-Agent": USER_AGENT, "Accept": "text/csv,text/plain,*/*"},
                    timeout=timeout_seconds,
                )
                response.raise_for_status()
                return response.text
            except requests.RequestException as exc:
                last_error = exc
                if attempt < attempts - 1:
                    time.sleep(0.75 * (2**attempt))
        raise DataSourceError(f"failed to fetch text from {url} after {attempts} attempts: {last_error}")

    return await asyncio.to_thread(_request)


def extract_lch_rows(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("Data"), list):
        raise DataSourceError("LCH response is missing the Data array")
    rows = payload["Data"]
    if not rows:
        raise DataSourceError("LCH response returned no rows")
    return [dict(row) for row in rows if isinstance(row, dict)]


def select_five_year_contract(rows: list[dict[str, Any]], issuer: IssuerConfig) -> dict[str, Any]:
    candidates = [
        row
        for row in rows
        if str(row.get("Instrument Name", "")).upper() == issuer.lch_name
        and str(row.get("Tier", "")).upper() == "SNRFOR"
        and str(row.get("Doc Clause", "")).upper() == "XR14"
        and str(row.get("Contractual Definitions", "")) == "ISDA2014Credit"
        and float(row.get("Fixed Rate", 0)) == 100.0
    ]
    if not candidates:
        raise DataSourceError(f"no standard North American 5Y CDS candidates found for {issuer.symbol}")

    valuation_date = parse_lch_date(str(candidates[0]["Valuation Date"]))
    target_maturity = valuation_date + timedelta(days=round(365.25 * 5))
    selected = min(
        candidates,
        key=lambda row: abs((parse_lch_date(str(row["Maturity"])) - target_maturity).days),
    )
    maturity_gap_days = abs((parse_lch_date(str(selected["Maturity"])) - target_maturity).days)
    if maturity_gap_days > 550:
        raise DataSourceError(f"closest {issuer.symbol} CDS maturity is {maturity_gap_days} days away from 5Y")
    return selected


def select_on_the_run_cdx_ig(rows: list[dict[str, Any]]) -> dict[str, Any]:
    candidates = [
        row
        for row in rows
        if str(row.get("Instrument Name", "")).startswith("CDX.NA.IG.")
        and str(row.get("Instrument", "")).endswith("-5Y")
        and float(row.get("Fixed Rate", 0)) == 100.0
    ]
    if not candidates:
        raise DataSourceError("no on-the-run CDX.NA.IG 5Y row found")
    return max(candidates, key=lambda row: (int(row.get("Series", 0)), int(row.get("Version", 0))))


def _credit_legs(
    hazard_rate: float,
    maturity_years: float,
    risk_free_rate: float,
    recovery_rate: float,
) -> tuple[float, float]:
    period_count = max(1, math.ceil(maturity_years * 4))
    period_end_times = [min((index + 1) * 0.25, maturity_years) for index in range(period_count)]
    previous_time = 0.0
    previous_survival = 1.0
    protection_leg = 0.0
    risky_annuity = 0.0

    for period_end in period_end_times:
        accrual = period_end - previous_time
        survival = math.exp(-hazard_rate * period_end)
        default_probability = previous_survival - survival
        discount_factor = math.exp(-risk_free_rate * period_end)
        protection_leg += (1.0 - recovery_rate) * discount_factor * default_probability
        risky_annuity += discount_factor * (
            survival * accrual + 0.5 * accrual * default_probability
        )
        previous_time = period_end
        previous_survival = survival

    return protection_leg, risky_annuity


def imply_credit_metrics(
    settlement_price: float,
    fixed_rate_bps: float,
    maturity_years: float,
    risk_free_rate: float,
    recovery_rate: float = DEFAULT_RECOVERY_RATE,
) -> PricingResult:
    if not 0.0 <= recovery_rate < 1.0:
        raise ValueError("recovery_rate must be in [0, 1)")
    if maturity_years <= 0.0:
        raise ValueError("maturity_years must be positive")
    if not 0.25 <= settlement_price <= 1.75:
        raise ValueError("settlement_price is outside the supported range")

    coupon = fixed_rate_bps / 10_000.0
    upfront_fraction = 1.0 - settlement_price

    def model_upfront(hazard_rate: float) -> float:
        protection_leg, risky_annuity = _credit_legs(
            hazard_rate,
            maturity_years,
            risk_free_rate,
            recovery_rate,
        )
        return protection_leg - coupon * risky_annuity

    lower_hazard = 0.0
    upper_hazard = 5.0
    lower_value = model_upfront(lower_hazard)
    upper_value = model_upfront(upper_hazard)
    if upfront_fraction < lower_value - 1e-8 or upfront_fraction > upper_value + 1e-8:
        raise PricingModelError(
            f"upfront {upfront_fraction:.6f} cannot be fitted in model range "
            f"[{lower_value:.6f}, {upper_value:.6f}]"
        )

    for _ in range(120):
        midpoint = (lower_hazard + upper_hazard) / 2.0
        if model_upfront(midpoint) < upfront_fraction:
            lower_hazard = midpoint
        else:
            upper_hazard = midpoint

    hazard_rate = (lower_hazard + upper_hazard) / 2.0
    protection_leg, risky_annuity = _credit_legs(
        hazard_rate,
        maturity_years,
        risk_free_rate,
        recovery_rate,
    )
    if risky_annuity <= 0.0:
        raise PricingModelError("risky annuity is not positive")

    return PricingResult(
        hazard_rate=hazard_rate,
        cumulative_default_probability=1.0 - math.exp(-hazard_rate * maturity_years),
        par_spread_bps=protection_leg / risky_annuity * 10_000.0,
        upfront_fraction=upfront_fraction,
        model_name="flat-hazard-quarterly-v1",
    )


def parse_fred_rate(csv_text: str, on_or_before: date) -> float:
    try:
        frame = pd.read_csv(io.StringIO(csv_text))
    except pd.errors.ParserError as exc:
        raise DataSourceError(f"cannot parse FRED DGS5 CSV: {exc}") from exc
    if "observation_date" not in frame.columns or "DGS5" not in frame.columns:
        raise DataSourceError("FRED DGS5 CSV has unexpected columns")
    frame["observation_date"] = pd.to_datetime(frame["observation_date"], errors="coerce")
    frame["DGS5"] = pd.to_numeric(frame["DGS5"], errors="coerce")
    eligible = frame[
        frame["observation_date"].notna()
        & frame["DGS5"].notna()
        & (frame["observation_date"].dt.date <= on_or_before)
    ]
    if eligible.empty:
        raise DataSourceError(f"FRED DGS5 has no observation on or before {on_or_before}")
    return float(eligible.iloc[-1]["DGS5"]) / 100.0


def resolve_risk_free_rate(
    fred_csv: str,
    valuation_date: date,
    local_fallback_rate: float | None,
) -> tuple[float, str]:
    if fred_csv.strip():
        return parse_fred_rate(fred_csv, valuation_date), "fred"
    if local_fallback_rate is not None and local_fallback_rate > 0.0:
        return local_fallback_rate, "local_fallback"
    return 0.04, "fixed_fallback"


def parse_yahoo_history(payload: Any, issuer: IssuerConfig, fetched_at: str) -> pd.DataFrame:
    try:
        result = payload["chart"]["result"][0]
        timestamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise DataSourceError(f"Yahoo response has unexpected schema for {issuer.symbol}") from exc

    rows: list[dict[str, Any]] = []
    for index, timestamp in enumerate(timestamps):
        close = quote.get("close", [])[index]
        if close is None:
            continue
        rows.append(
            {
                "date": datetime.fromtimestamp(int(timestamp), tz=UTC).date().isoformat(),
                "symbol": issuer.symbol,
                "company": issuer.company,
                "close": float(close),
                "volume": int(quote.get("volume", [0] * len(timestamps))[index] or 0),
                "fetched_at": fetched_at,
                "source_url": YAHOO_CHART_URL.format(symbol=issuer.symbol),
            }
        )
    if not rows:
        raise DataSourceError(f"Yahoo returned no usable prices for {issuer.symbol}")
    return pd.DataFrame(rows)


def calculate_stock_metrics(stock_rows: pd.DataFrame, symbol: str) -> StockMetrics:
    symbol_rows = stock_rows[stock_rows["symbol"] == symbol].copy()
    if symbol_rows.empty:
        raise DataSourceError(f"no stock rows available for {symbol}")
    symbol_rows["date"] = pd.to_datetime(symbol_rows["date"])
    symbol_rows = symbol_rows.sort_values("date").drop_duplicates("date", keep="last")
    closes = symbol_rows["close"].astype(float)
    latest = float(closes.iloc[-1])

    def return_for_sessions(sessions: int) -> float:
        if len(closes) <= sessions:
            return 0.0
        return (latest / float(closes.iloc[-sessions - 1]) - 1.0) * 100.0

    trailing_20 = closes.tail(20)
    drawdown_20d = (latest / float(trailing_20.max()) - 1.0) * 100.0
    returns = closes.pct_change().dropna().tail(20)
    volatility_20d = float(returns.std(ddof=1) * math.sqrt(252) * 100.0) if len(returns) >= 2 else 0.0

    return StockMetrics(
        symbol=symbol,
        price_date=symbol_rows.iloc[-1]["date"].date().isoformat(),
        close=latest,
        return_1d_pct=return_for_sessions(1),
        return_5d_pct=return_for_sessions(5),
        return_20d_pct=return_for_sessions(20),
        drawdown_20d_pct=drawdown_20d,
        volatility_20d_pct=volatility_20d,
    )


def recent_cds_change(cds_history: pd.DataFrame, symbol: str, sessions: int = 5) -> float | None:
    if cds_history.empty or "symbol" not in cds_history.columns:
        return None
    rows = cds_history[cds_history["symbol"] == symbol].copy()
    if rows.empty:
        return None
    rows["valuation_date"] = pd.to_datetime(rows["valuation_date"])
    rows = rows.sort_values("valuation_date").drop_duplicates("valuation_date", keep="last")
    if len(rows) <= sessions:
        return None
    return float(rows.iloc[-1]["implied_spread_bps"] - rows.iloc[-sessions - 1]["implied_spread_bps"])


def compute_alert(
    cds: CdsSnapshot,
    stock: StockMetrics,
    peer_median_spread_bps: float,
    cds_change_5d_bps: float | None,
) -> AlertSnapshot:
    cdx_ratio = cds.implied_spread_bps / max(cds.cdx_ig_implied_spread_bps, 1.0)
    peer_ratio = cds.implied_spread_bps / max(peer_median_spread_bps, 1.0)

    credit_level_score = min(35.0, cds.implied_pd_to_maturity * 220.0)
    relative_score = min(20.0, max(0.0, peer_ratio - 1.0) * 12.0)
    widening_score = min(15.0, max(0.0, cds_change_5d_bps or 0.0) * 0.5)
    equity_score = (
        min(10.0, max(0.0, -stock.return_1d_pct) * 1.5)
        + min(10.0, max(0.0, -stock.return_5d_pct) * 0.8)
        + min(10.0, max(0.0, -stock.drawdown_20d_pct) * 0.5)
    )
    score = min(100.0, credit_level_score + relative_score + widening_score + equity_score)

    if score >= 70.0:
        level = "critical"
    elif score >= 50.0:
        level = "high"
    elif score >= 30.0:
        level = "watch"
    else:
        level = "low"

    reasons: list[str] = []
    if cds.implied_spread_bps >= 150.0:
        reasons.append("估算5Y CDS高于150bp")
    elif cds.implied_spread_bps >= 100.0:
        reasons.append("估算5Y CDS高于100bp")
    if peer_ratio >= 2.0:
        reasons.append("CDS超过同行中位数2倍")
    if cdx_ratio >= 2.0:
        reasons.append("CDS超过CDX IG约2倍")
    if cds_change_5d_bps is not None and cds_change_5d_bps >= 15.0:
        reasons.append("5个观测日CDS扩大至少15bp")
    if stock.return_5d_pct <= -8.0:
        reasons.append("股价5日跌幅超过8%")
    if stock.drawdown_20d_pct <= -12.0:
        reasons.append("股价较20日高点回撤超过12%")
    if not reasons:
        reasons.append("信用与股价压力未触发主要阈值")

    crash_warning = (
        (cds.implied_spread_bps >= 150.0 and stock.return_5d_pct <= -5.0)
        or ((cds_change_5d_bps or 0.0) >= 15.0 and stock.drawdown_20d_pct <= -8.0)
        or (stock.return_1d_pct <= -8.0)
    )

    return AlertSnapshot(
        symbol=cds.symbol,
        as_of=max(cds.valuation_date, stock.price_date),
        score=round(score, 2),
        level=level,
        crash_warning=crash_warning,
        implied_spread_bps=round(cds.implied_spread_bps, 2),
        implied_pd_pct=round(cds.implied_pd_to_maturity * 100.0, 2),
        cdx_ratio=round(cdx_ratio, 2),
        peer_ratio=round(peer_ratio, 2),
        cds_change_5d_bps=None if cds_change_5d_bps is None else round(cds_change_5d_bps, 2),
        stock_return_1d_pct=round(stock.return_1d_pct, 2),
        stock_return_5d_pct=round(stock.return_5d_pct, 2),
        stock_drawdown_20d_pct=round(stock.drawdown_20d_pct, 2),
        reasons=tuple(reasons),
    )


def upsert_csv(path: Path, new_rows: pd.DataFrame, key_columns: list[str], sort_columns: list[str]) -> pd.DataFrame:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = pd.DataFrame()
    if path.exists():
        try:
            existing = pd.read_csv(path)
        except (OSError, pd.errors.ParserError) as exc:
            raise RepositoryError(f"cannot read {path}: {exc}") from exc
    combined = pd.concat([existing, new_rows], ignore_index=True)
    combined = combined.drop_duplicates(subset=key_columns, keep="last").sort_values(sort_columns)
    try:
        combined.to_csv(path, index=False)
    except OSError as exc:
        raise RepositoryError(f"cannot write {path}: {exc}") from exc
    return combined


def write_latest_json(
    path: Path,
    generated_at: str,
    cds_snapshots: list[CdsSnapshot],
    stock_metrics: list[StockMetrics],
    alerts: list[AlertSnapshot],
) -> None:
    payload = {
        "generated_at": generated_at,
        "cds_valuation_date": max(snapshot.valuation_date for snapshot in cds_snapshots),
        "price_date": max(metric.price_date for metric in stock_metrics),
        "methodology": {
            "cds_source": LCH_SINGLE_NAME_URL,
            "stock_source": "Yahoo Finance chart endpoint",
            "risk_free_source": FRED_DGS5_URL,
            "contract": "USD / SNRFOR / XR14 / ISDA2014Credit / 100bp / closest-to-5Y",
            "model": "flat hazard, quarterly premium/default legs; not official ISDA output",
            "warning": "Risk-neutral PD and alert scores are market-risk indicators, not physical default forecasts.",
        },
        "cds": [asdict(snapshot) for snapshot in cds_snapshots],
        "stocks": [asdict(metric) for metric in stock_metrics],
        "alerts": [{**asdict(alert), "reasons": list(alert.reasons)} for alert in alerts],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        raise RepositoryError(f"cannot write {path}: {exc}") from exc


async def collect_public_data(
    timeout_seconds: float,
    stock_range: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, list[pd.DataFrame]]:
    fetched_at = datetime.now(tz=UTC).isoformat()
    fred_start = (date.today() - timedelta(days=60)).isoformat()

    async def fetch_recent_fred() -> str:
        try:
            return await fetch_text(
                FRED_DGS5_URL,
                min(timeout_seconds, 8.0),
                params={"cosd": fred_start, "coed": date.today().isoformat()},
                attempts=1,
            )
        except DataSourceError as exc:
            LOGGER.warning("fred_dgs5_unavailable", error=str(exc), fallback="local_or_fixed")
            return ""

    requests_to_run = [
        fetch_json(LCH_SINGLE_NAME_URL, timeout_seconds),
        fetch_json(LCH_INDEX_URL, timeout_seconds),
    ]
    requests_to_run.extend(
        fetch_json(
            YAHOO_CHART_URL.format(symbol=issuer.symbol),
            timeout_seconds,
            params={
                "range": stock_range,
                "interval": "1d",
                "events": "history",
                "includeAdjustedClose": "true",
            },
        )
        for issuer in ISSUERS
    )
    results = await asyncio.gather(*requests_to_run)
    single_rows = extract_lch_rows(results[0])
    index_rows = extract_lch_rows(results[1])
    fred_csv = await fetch_recent_fred()
    stock_frames = [
        parse_yahoo_history(results[index + 2], issuer, fetched_at)
        for index, issuer in enumerate(ISSUERS)
    ]
    return single_rows, index_rows, fred_csv, stock_frames


def build_cds_snapshots(
    single_rows: list[dict[str, Any]],
    index_rows: list[dict[str, Any]],
    fred_csv: str,
    recovery_rate: float,
    fetched_at: str,
    local_fallback_rate: float | None = None,
) -> list[CdsSnapshot]:
    selected_rows = {issuer.symbol: select_five_year_contract(single_rows, issuer) for issuer in ISSUERS}
    valuation_dates = {parse_lch_date(str(row["Valuation Date"])) for row in selected_rows.values()}
    if len(valuation_dates) != 1:
        raise DataSourceError(f"issuer valuation dates do not agree: {sorted(valuation_dates)}")
    valuation_date = next(iter(valuation_dates))
    risk_free_rate, risk_free_rate_status = resolve_risk_free_rate(
        fred_csv,
        valuation_date,
        local_fallback_rate,
    )

    cdx_row = select_on_the_run_cdx_ig(index_rows)
    cdx_maturity = parse_lch_date(str(cdx_row["Maturity"]))
    cdx_pricing = imply_credit_metrics(
        settlement_price=float(cdx_row["Markit LCH Settlement Price"]),
        fixed_rate_bps=float(cdx_row["Fixed Rate"]),
        maturity_years=years_between(valuation_date, cdx_maturity),
        risk_free_rate=risk_free_rate,
        recovery_rate=recovery_rate,
    )

    snapshots: list[CdsSnapshot] = []
    for issuer in ISSUERS:
        row = selected_rows[issuer.symbol]
        maturity = parse_lch_date(str(row["Maturity"]))
        maturity_years = years_between(valuation_date, maturity)
        pricing = imply_credit_metrics(
            settlement_price=float(row["Markit LCH Settlement Price"]),
            fixed_rate_bps=float(row["Fixed Rate"]),
            maturity_years=maturity_years,
            risk_free_rate=risk_free_rate,
            recovery_rate=recovery_rate,
        )
        snapshots.append(
            CdsSnapshot(
                valuation_date=valuation_date.isoformat(),
                fetched_at=fetched_at,
                symbol=issuer.symbol,
                company=issuer.company,
                cloud_label=issuer.cloud_label,
                lch_name=issuer.lch_name,
                lch_ticker=str(row["Ticker"]),
                tier=str(row["Tier"]),
                doc_clause=str(row["Doc Clause"]),
                contractual_definitions=str(row["Contractual Definitions"]),
                fixed_rate_bps=float(row["Fixed Rate"]),
                maturity=maturity.isoformat(),
                maturity_years=round(maturity_years, 6),
                settlement_price=float(row["Markit LCH Settlement Price"]),
                risk_free_rate=risk_free_rate,
                risk_free_rate_status=risk_free_rate_status,
                recovery_rate=recovery_rate,
                implied_hazard_rate=pricing.hazard_rate,
                implied_pd_to_maturity=pricing.cumulative_default_probability,
                implied_spread_bps=pricing.par_spread_bps,
                cdx_ig_implied_spread_bps=cdx_pricing.par_spread_bps,
                source_url=LCH_SINGLE_NAME_URL,
                model_name=pricing.model_name,
            )
        )
    return snapshots


async def run_update(
    data_dir: Path,
    recovery_rate: float,
    timeout_seconds: float,
    stock_range: str,
) -> UpdateResult:
    if not 0.0 <= recovery_rate < 1.0:
        raise ValueError("recovery_rate must be in [0, 1)")

    generated_at = datetime.now(tz=UTC).isoformat()
    single_rows, index_rows, fred_csv, stock_frames = await collect_public_data(timeout_seconds, stock_range)
    cds_history_path = data_dir / "cds_history.csv"
    local_fallback_rate: float | None = None
    if cds_history_path.exists():
        try:
            existing_cds = pd.read_csv(cds_history_path)
        except (OSError, pd.errors.ParserError) as exc:
            raise RepositoryError(f"cannot read {cds_history_path}: {exc}") from exc
        if not existing_cds.empty and "risk_free_rate" in existing_cds.columns:
            local_fallback_rate = float(existing_cds.iloc[-1]["risk_free_rate"])
    cds_snapshots = build_cds_snapshots(
        single_rows,
        index_rows,
        fred_csv,
        recovery_rate,
        generated_at,
        local_fallback_rate,
    )

    stock_history_path = data_dir / "stock_history.csv"
    latest_path = data_dir / "latest.json"
    cds_new = pd.DataFrame([asdict(snapshot) for snapshot in cds_snapshots])
    stock_new = pd.concat(stock_frames, ignore_index=True)
    cds_history = upsert_csv(
        cds_history_path,
        cds_new,
        key_columns=["valuation_date", "symbol"],
        sort_columns=["valuation_date", "symbol"],
    )
    stock_history = upsert_csv(
        stock_history_path,
        stock_new,
        key_columns=["date", "symbol"],
        sort_columns=["date", "symbol"],
    )

    stock_metrics = [calculate_stock_metrics(stock_history, issuer.symbol) for issuer in ISSUERS]
    metric_by_symbol = {metric.symbol: metric for metric in stock_metrics}
    cloud_peer_spreads = [
        snapshot.implied_spread_bps
        for snapshot in cds_snapshots
        if snapshot.symbol != "ORCL" and next(i for i in ISSUERS if i.symbol == snapshot.symbol).peer_type == "cloud"
    ]
    peer_median = median(cloud_peer_spreads)
    alerts = [
        compute_alert(
            snapshot,
            metric_by_symbol[snapshot.symbol],
            peer_median,
            recent_cds_change(cds_history, snapshot.symbol),
        )
        for snapshot in cds_snapshots
    ]
    write_latest_json(latest_path, generated_at, cds_snapshots, stock_metrics, alerts)

    return UpdateResult(
        generated_at=generated_at,
        cds_valuation_date=max(snapshot.valuation_date for snapshot in cds_snapshots),
        cds_history_path=str(cds_history_path),
        stock_history_path=str(stock_history_path),
        latest_path=str(latest_path),
        issuer_count=len(cds_snapshots),
        alert_count=sum(alert.level in ("high", "critical") for alert in alerts),
    )


async def main_async(args: argparse.Namespace) -> int:
    result = await run_update(
        data_dir=args.data_dir,
        recovery_rate=args.recovery_rate,
        timeout_seconds=args.timeout_seconds,
        stock_range=args.stock_range,
    )
    LOGGER.info("cloud_cds_update_complete", **asdict(result))
    return 0


def main() -> int:
    args = parse_args()
    configure_logging(args.log_level)
    try:
        return asyncio.run(main_async(args))
    except (CloudMonitorError, ValueError, OSError) as exc:
        LOGGER.error("cloud_cds_update_failed", error=str(exc), error_type=type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
