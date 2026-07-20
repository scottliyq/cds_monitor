from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from postgrest.exceptions import APIError

import sys


sys.path.append(str(Path(__file__).resolve().parents[1] / "scripts"))

import supabase_repository as repository_module  # noqa: E402
from supabase_repository import (  # noqa: E402
    CDS_HISTORY_TABLE,
    MONITOR_SNAPSHOTS_TABLE,
    STOCK_HISTORY_TABLE,
    RepositoryError,
    SupabaseMonitorRepository,
    SupabaseRepository,
    SupabaseSettings,
    SupabaseUiSettings,
    load_ui_settings,
)


class FakeQuery:
    def __init__(self, client: "FakeClient", table_name: str) -> None:
        self.client = client
        self.table_name = table_name
        self.action = ""
        self.payload: Any = None
        self.on_conflict = ""
        self.cursor: int | None = None
        self.limit_count: int | None = None
        self.ordering: list[tuple[str, bool]] = []
        self.equals: dict[str, Any] = {}

    def upsert(self, payload: Any, *, on_conflict: str = "", **_: Any) -> "FakeQuery":
        self.action = "upsert"
        self.payload = payload
        self.on_conflict = on_conflict
        return self

    def select(self, *_: str, **__: Any) -> "FakeQuery":
        self.action = "select"
        return self

    def gt(self, column: str, value: int) -> "FakeQuery":
        assert column == "id"
        self.cursor = value
        return self

    def eq(self, column: str, value: Any) -> "FakeQuery":
        self.equals[column] = value
        return self

    def order(self, column: str, *, desc: bool = False, **_: Any) -> "FakeQuery":
        self.ordering.append((column, desc))
        return self

    def limit(self, count: int) -> "FakeQuery":
        self.limit_count = count
        return self

    def execute(self) -> SimpleNamespace:
        if self.client.error is not None:
            raise self.client.error
        if self.action == "upsert":
            self.client.upsert_calls.append((self.table_name, self.payload, self.on_conflict))
            return SimpleNamespace(data=self.payload if isinstance(self.payload, list) else [self.payload])

        rows = [dict(row) for row in self.client.rows.get(self.table_name, [])]
        for column, value in self.equals.items():
            rows = [row for row in rows if row.get(column) == value]
        if self.cursor is not None:
            self.client.cursors.append(self.cursor)
            rows = [row for row in rows if int(row["id"]) > self.cursor]
        for column, desc in reversed(self.ordering):
            rows.sort(key=lambda row: row[column], reverse=desc)
        if self.limit_count is not None:
            rows = rows[: self.limit_count]
        return SimpleNamespace(data=rows)


class FakeClient:
    def __init__(self, rows: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.rows = rows or {}
        self.upsert_calls: list[tuple[str, Any, str]] = []
        self.cursors: list[int] = []
        self.error: Exception | None = None

    def table(self, table_name: str) -> FakeQuery:
        return FakeQuery(self, table_name)


def build_repository(monkeypatch: pytest.MonkeyPatch, client: FakeClient, batch_size: int = 500) -> SupabaseRepository:
    monkeypatch.setattr(repository_module, "create_client", lambda _url, _key: client)
    return SupabaseRepository(SupabaseSettings("https://example.supabase.co", "backend-secret"), batch_size)


def test_settings_load_backend_secret_key_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "backend-secret")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "ui-key")

    settings = SupabaseSettings.from_env(tmp_path / "missing.env")

    assert settings.url == "https://example.supabase.co"
    assert settings.secret_key == "backend-secret"
    assert not hasattr(settings, "publishable_key")


def test_ui_settings_load_publishable_key_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co/rest/v1/")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "backend-secret")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "ui-key")

    settings = load_ui_settings(tmp_path / "missing.env")

    assert settings == SupabaseUiSettings("https://example.supabase.co", "ui-key")
    assert not hasattr(settings, "secret_key")


def test_history_upserts_are_batched_with_natural_conflict_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient()
    repository = build_repository(monkeypatch, client, batch_size=2)

    repository.upsert_cds_history([{"row": index} for index in range(5)])
    repository.upsert_stock_history([{"row": index} for index in range(3)])

    cds_calls = [call for call in client.upsert_calls if call[0] == CDS_HISTORY_TABLE]
    stock_calls = [call for call in client.upsert_calls if call[0] == STOCK_HISTORY_TABLE]
    assert [len(call[1]) for call in cds_calls] == [2, 2, 1]
    assert {call[2] for call in cds_calls} == {"valuation_date,symbol"}
    assert [len(call[1]) for call in stock_calls] == [2, 1]
    assert {call[2] for call in stock_calls} == {"date,symbol"}


def test_cds_history_uses_bigint_id_keyset_pagination(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = [{"id": index, "risk_free_rate": 0.04} for index in range(1, 6)]
    client = FakeClient({CDS_HISTORY_TABLE: expected})
    repository = build_repository(monkeypatch, client)

    rows = repository.fetch_cds_history(page_size=2)

    assert rows == expected
    assert client.cursors == [2, 4]


def test_snapshot_is_upserted_under_latest_key(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient()
    repository = build_repository(monkeypatch, client)

    payload = {
        "generated_at": "2026-07-20T00:00:00+00:00",
        "cds_valuation_date": "2026-07-18",
        "price_date": "2026-07-19",
    }
    repository.upsert_monitor_snapshot(payload)

    assert client.upsert_calls == [
        (
            MONITOR_SNAPSHOTS_TABLE,
            {
                "snapshot_key": "latest",
                "generated_at": "2026-07-20T00:00:00+00:00",
                "cds_valuation_date": "2026-07-18",
                "price_date": "2026-07-19",
                "payload": payload,
            },
            "snapshot_key",
        )
    ]


def test_ui_repository_loads_histories_and_latest_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "generated_at": "2026-07-20T00:00:00+00:00",
        "cds_valuation_date": "2026-07-18",
        "price_date": "2026-07-19",
    }
    client = FakeClient(
        {
            CDS_HISTORY_TABLE: [{"id": 1, "valuation_date": "2026-07-18", "symbol": "ORCL"}],
            STOCK_HISTORY_TABLE: [{"id": 2, "date": "2026-07-19", "symbol": "ORCL"}],
            MONITOR_SNAPSHOTS_TABLE: [{"snapshot_key": "latest", "payload": payload}],
        }
    )
    monkeypatch.setattr(repository_module, "create_client", lambda _url, _key: client)
    repository = SupabaseMonitorRepository(SupabaseUiSettings("https://example.supabase.co", "ui-key"))

    cds, stocks, latest = repository.load_monitor_data()

    assert cds.to_dict(orient="records") == [
        {"id": 1, "valuation_date": "2026-07-18", "symbol": "ORCL"}
    ]
    assert stocks.to_dict(orient="records") == [
        {"id": 2, "date": "2026-07-19", "symbol": "ORCL"}
    ]
    assert latest == payload


def test_postgrest_api_error_is_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient()
    client.error = APIError({"message": "database rejected write", "code": "PGRST000"})
    repository = build_repository(monkeypatch, client)

    with pytest.raises(RepositoryError, match="cannot upsert batch"):
        repository.upsert_cds_history([{"valuation_date": "2026-07-20", "symbol": "ORCL"}])
