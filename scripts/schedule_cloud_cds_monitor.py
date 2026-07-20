#!/usr/bin/env python3
"""Run the cloud CDS Supabase updater on a YAML-configured schedule."""

import argparse
import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import schedule
import structlog
import yaml

from supabase_repository import RepositoryError, SupabaseRepository, SupabaseSettings
from update_cloud_cds_monitor import CloudMonitorError, configure_logging, run_update


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = ROOT / "config" / "cloud_cds_schedule.yaml"
LOGGER = structlog.get_logger("schedule_cloud_cds_monitor")
DAY_NAMES = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
STOCK_RANGES = ("6mo", "1y", "2y", "5y")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


@dataclass(frozen=True)
class UpdateSettings:
    recovery_rate: float
    timeout_seconds: float
    stock_range: str
    log_level: str


@dataclass(frozen=True)
class ScheduledJobSettings:
    name: str
    enabled: bool
    days: tuple[str, ...]
    at: str


@dataclass(frozen=True)
class SchedulerSettings:
    timezone: str
    poll_interval_seconds: int
    run_on_startup: bool
    jobs: tuple[ScheduledJobSettings, ...]
    update: UpdateSettings


class SchedulerConfigError(ValueError):
    """Raised when the YAML scheduler configuration is invalid."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to the YAML scheduler configuration.",
    )
    return parser.parse_args()


def _mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SchedulerConfigError(f"{field_name} must be a YAML mapping")
    return value


def _boolean(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise SchedulerConfigError(f"{field_name} must be true or false")
    return value


def _positive_number(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise SchedulerConfigError(f"{field_name} must be greater than zero")
    return float(value)


def _parse_job(raw_job: Any, index: int) -> ScheduledJobSettings:
    job = _mapping(raw_job, f"scheduler.jobs[{index}]")
    name = str(job.get("name", "")).strip()
    if not name:
        raise SchedulerConfigError(f"scheduler.jobs[{index}].name is required")
    enabled = _boolean(job.get("enabled", True), f"scheduler.jobs[{index}].enabled")
    raw_days = job.get("days")
    if not isinstance(raw_days, list) or not raw_days:
        raise SchedulerConfigError(f"scheduler.jobs[{index}].days must be a non-empty list")
    days = tuple(str(day).strip().lower() for day in raw_days)
    invalid_days = sorted(set(days) - set(DAY_NAMES))
    if invalid_days:
        raise SchedulerConfigError(
            f"scheduler.jobs[{index}].days contains invalid values: {', '.join(invalid_days)}"
        )
    at = str(job.get("at", "")).strip()
    try:
        datetime.strptime(at, "%H:%M")
    except ValueError as exc:
        raise SchedulerConfigError(
            f"scheduler.jobs[{index}].at must use 24-hour HH:MM format"
        ) from exc
    return ScheduledJobSettings(name=name, enabled=enabled, days=days, at=at)


def load_scheduler_settings(path: Path) -> SchedulerSettings:
    try:
        raw_config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SchedulerConfigError(f"cannot read scheduler config {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise SchedulerConfigError(f"invalid YAML in scheduler config {path}: {exc}") from exc

    config = _mapping(raw_config, "root")
    if config.get("version") != 1:
        raise SchedulerConfigError("version must be 1")
    scheduler_config = _mapping(config.get("scheduler"), "scheduler")
    update_config = _mapping(config.get("update"), "update")

    timezone = str(scheduler_config.get("timezone", "")).strip()
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise SchedulerConfigError(f"unknown scheduler.timezone: {timezone}") from exc

    poll_interval = _positive_number(
        scheduler_config.get("poll_interval_seconds"),
        "scheduler.poll_interval_seconds",
    )
    if not poll_interval.is_integer() or poll_interval > 60:
        raise SchedulerConfigError("scheduler.poll_interval_seconds must be an integer from 1 to 60")
    run_on_startup = _boolean(
        scheduler_config.get("run_on_startup"),
        "scheduler.run_on_startup",
    )
    raw_jobs = scheduler_config.get("jobs")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise SchedulerConfigError("scheduler.jobs must be a non-empty list")
    jobs = tuple(_parse_job(raw_job, index) for index, raw_job in enumerate(raw_jobs))
    enabled_names = [job.name for job in jobs if job.enabled]
    if not enabled_names:
        raise SchedulerConfigError("scheduler.jobs must contain at least one enabled job")
    if len(enabled_names) != len(set(enabled_names)):
        raise SchedulerConfigError("enabled scheduler job names must be unique")

    recovery_rate = _positive_number(update_config.get("recovery_rate"), "update.recovery_rate")
    if recovery_rate >= 1.0:
        raise SchedulerConfigError("update.recovery_rate must be less than 1")
    timeout_seconds = _positive_number(
        update_config.get("timeout_seconds"),
        "update.timeout_seconds",
    )
    stock_range = str(update_config.get("stock_range", "")).strip()
    if stock_range not in STOCK_RANGES:
        raise SchedulerConfigError(f"update.stock_range must be one of: {', '.join(STOCK_RANGES)}")
    log_level = str(update_config.get("log_level", "")).strip().upper()
    if log_level not in LOG_LEVELS:
        raise SchedulerConfigError(f"update.log_level must be one of: {', '.join(LOG_LEVELS)}")

    return SchedulerSettings(
        timezone=timezone,
        poll_interval_seconds=int(poll_interval),
        run_on_startup=run_on_startup,
        jobs=jobs,
        update=UpdateSettings(
            recovery_rate=recovery_rate,
            timeout_seconds=timeout_seconds,
            stock_range=stock_range,
            log_level=log_level,
        ),
    )


def run_update_job(settings: UpdateSettings) -> None:
    LOGGER.info("scheduled_cloud_cds_update_started", stock_range=settings.stock_range)
    try:
        repository = SupabaseRepository(SupabaseSettings.from_env())
        result = asyncio.run(
            run_update(
                repository=repository,
                recovery_rate=settings.recovery_rate,
                timeout_seconds=settings.timeout_seconds,
                stock_range=settings.stock_range,
            )
        )
    except (CloudMonitorError, RepositoryError, ValueError, OSError) as exc:
        LOGGER.exception(
            "scheduled_cloud_cds_update_failed",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return
    LOGGER.info("scheduled_cloud_cds_update_complete", **asdict(result))


def register_jobs(
    settings: SchedulerSettings,
    scheduler: schedule.Scheduler,
    job_runner: Callable[[UpdateSettings], None] = run_update_job,
) -> list[schedule.Job]:
    registered: list[schedule.Job] = []
    for job_settings in settings.jobs:
        if not job_settings.enabled:
            continue
        for day in job_settings.days:
            day_schedule = getattr(scheduler.every(), day)
            job = (
                day_schedule.at(job_settings.at, settings.timezone)
                .do(job_runner, settings.update)
                .tag(job_settings.name)
            )
            registered.append(job)
    return registered


def run_scheduler(settings: SchedulerSettings) -> None:
    scheduler = schedule.Scheduler()
    jobs = register_jobs(settings, scheduler)
    LOGGER.info(
        "cloud_cds_scheduler_started",
        timezone=settings.timezone,
        poll_interval_seconds=settings.poll_interval_seconds,
        run_on_startup=settings.run_on_startup,
        registered_job_count=len(jobs),
        next_run=min(job.next_run for job in jobs).isoformat(),
    )
    if settings.run_on_startup:
        run_update_job(settings.update)
    while True:
        scheduler.run_pending()
        time.sleep(settings.poll_interval_seconds)


def main() -> int:
    args = parse_args()
    try:
        settings = load_scheduler_settings(args.config)
        configure_logging(settings.update.log_level)
        run_scheduler(settings)
    except SchedulerConfigError as exc:
        configure_logging("INFO")
        LOGGER.exception(
            "cloud_cds_scheduler_config_invalid",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return 1
    except KeyboardInterrupt:
        LOGGER.info("cloud_cds_scheduler_stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
