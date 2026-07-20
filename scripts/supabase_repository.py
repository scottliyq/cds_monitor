"""Supabase persistence adapter for the cloud CDS monitor backend."""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx
import pandas as pd
from dotenv import load_dotenv
from postgrest.exceptions import APIError
from supabase import Client, create_client


ROOT = Path(__file__).resolve().parents[1]
CDS_HISTORY_TABLE = "cloud_cds_history"
STOCK_HISTORY_TABLE = "cloud_stock_history"
MONITOR_SNAPSHOTS_TABLE = "cloud_monitor_snapshots"
DEFAULT_BATCH_SIZE = 500
DEFAULT_PAGE_SIZE = 1_000


class RepositoryError(RuntimeError):
    """Raised when Supabase persistence cannot complete."""


def _normalize_supabase_url(url: str) -> str:
    """Accept either a project URL or its exact PostgREST endpoint."""
    parsed = urlsplit(url)
    if parsed.path.rstrip("/") != "/rest/v1":
        return url.rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, "", parsed.query, parsed.fragment))


@dataclass(frozen=True)
class SupabaseSettings:
    """Backend-only Supabase connection settings."""

    url: str
    secret_key: str

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "SupabaseSettings":
        """Load the backend URL and secret key without exposing their values."""
        load_dotenv(dotenv_path=env_path or ROOT / ".env", override=False)
        values = {
            "SUPABASE_URL": os.getenv("SUPABASE_URL", "").strip(),
            "SUPABASE_SECRET_KEY": os.getenv("SUPABASE_SECRET_KEY", "").strip(),
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise ValueError(f"missing required environment variables: {', '.join(missing)}")
        return cls(
            url=_normalize_supabase_url(values["SUPABASE_URL"]),
            secret_key=values["SUPABASE_SECRET_KEY"],
        )


@dataclass(frozen=True)
class SupabaseUiSettings:
    """Read-only Supabase connection settings used by the UI."""

    url: str
    publishable_key: str


def load_ui_settings(env_path: Path | None = None) -> SupabaseUiSettings:
    """Load only the URL and publishable key needed by the UI."""
    load_dotenv(dotenv_path=env_path or ROOT / ".env", override=False)
    values = {
        "SUPABASE_URL": os.getenv("SUPABASE_URL", "").strip(),
        "SUPABASE_PUBLISHABLE_KEY": os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip(),
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ValueError(f"missing required environment variables: {', '.join(missing)}")
    return SupabaseUiSettings(
        url=_normalize_supabase_url(values["SUPABASE_URL"]),
        publishable_key=values["SUPABASE_PUBLISHABLE_KEY"],
    )


class MonitorRepository(Protocol):
    """Persistence contract used by the asynchronous update workflow."""

    cds_history_table: str
    stock_history_table: str
    monitor_snapshots_table: str

    def get_latest_risk_free_rate(self) -> float | None:
        """Return the most recently persisted risk-free rate, if any."""

    def fetch_cds_history(self, page_size: int = DEFAULT_PAGE_SIZE) -> list[dict[str, Any]]:
        """Read CDS history using the bigint id as a keyset cursor."""

    def upsert_cds_history(self, rows: Sequence[dict[str, Any]]) -> None:
        """Upsert CDS rows by valuation date and symbol."""

    def upsert_stock_history(self, rows: Sequence[dict[str, Any]]) -> None:
        """Upsert stock rows by date and symbol."""

    def upsert_monitor_snapshot(self, payload: dict[str, Any]) -> None:
        """Replace the latest JSON snapshot."""


class _SupabaseReader:
    """Shared synchronous reader for backend and UI adapters."""

    def __init__(self, url: str, api_key: str) -> None:
        self._client: Client = create_client(url, api_key)

    def load_monitor_data(self) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
        """Load both histories and the latest aggregate snapshot."""
        cds = pd.DataFrame(self._fetch_all_by_id(CDS_HISTORY_TABLE, DEFAULT_PAGE_SIZE))
        stocks = pd.DataFrame(self._fetch_all_by_id(STOCK_HISTORY_TABLE, DEFAULT_PAGE_SIZE))
        latest = self._fetch_latest_snapshot()
        return cds, stocks, latest

    def _fetch_latest_snapshot(self) -> dict[str, Any]:
        try:
            response = (
                self._client.table(MONITOR_SNAPSHOTS_TABLE)
                .select("payload")
                .eq("snapshot_key", "latest")
                .limit(1)
                .execute()
            )
        except APIError as exc:
            raise RepositoryError("cannot read the latest monitor snapshot") from exc
        except httpx.HTTPError as exc:
            raise RepositoryError("network error while reading the latest monitor snapshot") from exc

        rows = self._response_rows(response.data, MONITOR_SNAPSHOTS_TABLE)
        if not rows or not isinstance(rows[0].get("payload"), dict):
            raise RepositoryError("latest monitor snapshot is missing or invalid")
        return rows[0]["payload"]

    def _fetch_all_by_id(self, table_name: str, page_size: int) -> list[dict[str, Any]]:
        if page_size < 1:
            raise ValueError("page_size must be at least 1")

        rows: list[dict[str, Any]] = []
        last_id: int | None = None
        while True:
            query = self._client.table(table_name).select("*").order("id").limit(page_size)
            if last_id is not None:
                query = query.gt("id", last_id)
            try:
                response = query.execute()
            except APIError as exc:
                raise RepositoryError(f"cannot read page from {table_name}") from exc
            except httpx.HTTPError as exc:
                raise RepositoryError(f"network error while reading page from {table_name}") from exc

            page = self._response_rows(response.data, table_name)
            rows.extend(page)
            if len(page) < page_size:
                return rows
            cursor = page[-1].get("id")
            if not isinstance(cursor, int):
                raise RepositoryError(f"{table_name} returned an invalid bigint id cursor")
            last_id = cursor

    @staticmethod
    def _response_rows(data: Any, table_name: str) -> list[dict[str, Any]]:
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise RepositoryError(f"{table_name} returned an unexpected response shape")
        return data


class SupabaseMonitorRepository(_SupabaseReader):
    """Read-only Supabase adapter used by the Streamlit UI."""

    def __init__(self, settings: SupabaseUiSettings) -> None:
        super().__init__(settings.url, settings.publishable_key)


class SupabaseRepository(_SupabaseReader):
    """Backend Supabase adapter intended to run through asyncio.to_thread."""

    cds_history_table = CDS_HISTORY_TABLE
    stock_history_table = STOCK_HISTORY_TABLE
    monitor_snapshots_table = MONITOR_SNAPSHOTS_TABLE

    def __init__(self, settings: SupabaseSettings, batch_size: int = DEFAULT_BATCH_SIZE) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        super().__init__(settings.url, settings.secret_key)
        self._batch_size = batch_size

    def get_latest_risk_free_rate(self) -> float | None:
        try:
            response = (
                self._client.table(self.cds_history_table)
                .select("risk_free_rate")
                .order("valuation_date", desc=True)
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
        except APIError as exc:
            raise RepositoryError("cannot read the latest CDS risk-free rate") from exc
        except httpx.HTTPError as exc:
            raise RepositoryError("network error while reading the latest CDS risk-free rate") from exc

        rows = self._response_rows(response.data, self.cds_history_table)
        if not rows or rows[0].get("risk_free_rate") is None:
            return None
        return float(rows[0]["risk_free_rate"])

    def fetch_cds_history(self, page_size: int = DEFAULT_PAGE_SIZE) -> list[dict[str, Any]]:
        return self._fetch_all_by_id(self.cds_history_table, page_size)

    def upsert_cds_history(self, rows: Sequence[dict[str, Any]]) -> None:
        self._upsert_batches(self.cds_history_table, rows, "valuation_date,symbol")

    def upsert_stock_history(self, rows: Sequence[dict[str, Any]]) -> None:
        self._upsert_batches(self.stock_history_table, rows, "date,symbol")

    def upsert_monitor_snapshot(self, payload: dict[str, Any]) -> None:
        required_fields = ("generated_at", "cds_valuation_date", "price_date")
        missing = [field for field in required_fields if not payload.get(field)]
        if missing:
            raise RepositoryError(f"monitor snapshot is missing required fields: {', '.join(missing)}")
        row = {
            "snapshot_key": "latest",
            "generated_at": payload["generated_at"],
            "cds_valuation_date": payload["cds_valuation_date"],
            "price_date": payload["price_date"],
            "payload": payload,
        }
        try:
            (
                self._client.table(self.monitor_snapshots_table)
                .upsert(row, on_conflict="snapshot_key")
                .execute()
            )
        except APIError as exc:
            raise RepositoryError("cannot upsert the latest monitor snapshot") from exc
        except httpx.HTTPError as exc:
            raise RepositoryError("network error while upserting the latest monitor snapshot") from exc

    def _upsert_batches(
        self,
        table_name: str,
        rows: Sequence[dict[str, Any]],
        on_conflict: str,
    ) -> None:
        for start in range(0, len(rows), self._batch_size):
            batch = list(rows[start : start + self._batch_size])
            try:
                self._client.table(table_name).upsert(batch, on_conflict=on_conflict).execute()
            except APIError as exc:
                raise RepositoryError(f"cannot upsert batch into {table_name}") from exc
            except httpx.HTTPError as exc:
                raise RepositoryError(f"network error while upserting batch into {table_name}") from exc
