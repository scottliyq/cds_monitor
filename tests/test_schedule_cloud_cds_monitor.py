import sys
from pathlib import Path
from typing import Any

import pytest
import schedule


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.append(str(SCRIPTS_DIR))

from schedule_cloud_cds_monitor import (  # noqa: E402
    SchedulerConfigError,
    load_scheduler_settings,
    register_jobs,
)


def write_config(path: Path, *, days: str = "[monday, friday]") -> None:
    path.write_text(
        f"""
version: 1
scheduler:
  timezone: Asia/Shanghai
  poll_interval_seconds: 15
  run_on_startup: true
  jobs:
    - name: test_update
      enabled: true
      days: {days}
      at: "09:30"
update:
  recovery_rate: 0.35
  timeout_seconds: 20
  stock_range: 6mo
  log_level: WARNING
""".strip(),
        encoding="utf-8",
    )


def test_load_scheduler_settings_reads_yaml(tmp_path: Path) -> None:
    config_path = tmp_path / "schedule.yaml"
    write_config(config_path)

    settings = load_scheduler_settings(config_path)

    assert settings.timezone == "Asia/Shanghai"
    assert settings.poll_interval_seconds == 15
    assert settings.run_on_startup is True
    assert settings.jobs[0].days == ("monday", "friday")
    assert settings.jobs[0].at == "09:30"
    assert settings.update.recovery_rate == 0.35
    assert settings.update.stock_range == "6mo"
    assert settings.update.log_level == "WARNING"


def test_register_jobs_creates_one_schedule_per_day(tmp_path: Path) -> None:
    config_path = tmp_path / "schedule.yaml"
    write_config(config_path)
    settings = load_scheduler_settings(config_path)
    scheduler = schedule.Scheduler()
    received: list[Any] = []

    jobs = register_jobs(settings, scheduler, received.append)

    assert len(jobs) == 2
    assert len(scheduler.jobs) == 2
    assert all("test_update" in job.tags for job in jobs)
    assert all(str(job.at_time_zone) == "Asia/Shanghai" for job in jobs)


def test_invalid_day_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "schedule.yaml"
    write_config(config_path, days="[workday]")

    with pytest.raises(SchedulerConfigError, match="invalid values: workday"):
        load_scheduler_settings(config_path)
