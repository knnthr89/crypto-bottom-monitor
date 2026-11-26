"""Background schedule inside the web process (Railway runs one replica).
- daily check: every day at DAILY_JOB_HOUR:DAILY_JOB_MINUTE local time
- monthly plan: PAYDAY_DAY at 09:00 local time
Sunday's daily check also sends the weekly digest."""
import logging

from . import config

log = logging.getLogger(__name__)
_scheduler = None


def start():
    global _scheduler
    s = config.settings
    if not s.ENABLE_SCHEDULER or _scheduler is not None:
        return None
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from . import jobs

    _scheduler = BackgroundScheduler(timezone=s.TIMEZONE)
    _scheduler.add_job(jobs.daily_job, CronTrigger(hour=s.DAILY_JOB_HOUR, minute=s.DAILY_JOB_MINUTE, timezone=s.TIMEZONE),
                       id="daily", misfire_grace_time=3600, coalesce=True, max_instances=1)
    _scheduler.add_job(jobs.monthly_job, CronTrigger(day=s.PAYDAY_DAY, hour=9, minute=0, timezone=s.TIMEZONE),
                       id="monthly", misfire_grace_time=6 * 3600, coalesce=True, max_instances=1)
    _scheduler.start()
    log.info("scheduler started: daily %02d:%02d, monthly day %d (%s)",
             s.DAILY_JOB_HOUR, s.DAILY_JOB_MINUTE, s.PAYDAY_DAY, s.TIMEZONE)
    return _scheduler


def shutdown():
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
