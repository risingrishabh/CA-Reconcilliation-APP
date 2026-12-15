"""Scheduled execution with APScheduler (cron expression from SCHEDULE_CRON)."""
from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import Settings

log = logging.getLogger(__name__)


def run_once(settings: Settings, trigger: str = "scheduled") -> dict:
    from .ai.llm import LLMClient
    from .db import Repository
    from .pipeline import Pipeline

    with Repository(settings.database_url, settings.embedding_dim) as repo:
        repo.init_schema()
        stats = Pipeline(settings, repo, LLMClient(settings)).run(trigger=trigger)
    log.info("Run finished: %s", stats)
    return stats


def start(settings: Settings, run_now: bool = False) -> None:
    sched = BlockingScheduler(timezone="Asia/Kolkata")
    sched.add_job(run_once, CronTrigger.from_crontab(settings.schedule_cron, timezone="Asia/Kolkata"),
                  args=[settings], id="tax-research-run", max_instances=1, coalesce=True,
                  misfire_grace_time=3600)
    log.info("Scheduler started: '%s' (Asia/Kolkata)", settings.schedule_cron)
    if run_now:
        run_once(settings)
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Scheduler stopped")
