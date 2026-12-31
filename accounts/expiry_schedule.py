from pathlib import Path
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import close_old_connections
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import http_date
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .expiry import sync_memberships

ISTANBUL = ZoneInfo('Europe/Istanbul')
FIRST_RUN = Path('/tmp/faultech-expiry.first-run')
LAST_SUCCESS = Path('/tmp/faultech-expiry.last-success')


def run_once():
    close_old_connections()
    try:
        expired, renewed = sync_memberships()
        LAST_SUCCESS.touch()
        if expired or renewed:
            print(f'Membership expiry: {expired} expired, {renewed} restored', flush=True)
    finally:
        close_old_connections()


def daily_trigger():
    from apscheduler.triggers.cron import CronTrigger

    return CronTrigger.from_crontab('5 0 * * *', timezone=ISTANBUL)


def schedule():
    from apscheduler.events import EVENT_SCHEDULER_STARTED
    from apscheduler.schedulers.blocking import BlockingScheduler

    scheduler = BlockingScheduler(timezone=ISTANBUL)
    job = scheduler.add_job(run_once, daily_trigger(), coalesce=True, max_instances=1,
                            misfire_grace_time=300)

    def ready(event):
        first = job.next_run_time
        FIRST_RUN.write_text(str(first.timestamp()))
        print(f'Membership expiry scheduled for {first.isoformat()}', flush=True)

    scheduler.add_listener(ready, EVENT_SCHEDULER_STARTED)
    scheduler.start()


@require_safe
@never_cache
def health(request):
    now = timezone.now().astimezone(ISTANBUL)
    upcoming = daily_trigger().get_next_fire_time(None, now)
    headers = {'X-Next-Run': upcoming.isoformat()}
    try:
        last = LAST_SUCCESS.stat().st_mtime
        headers['Last-Modified'] = http_date(last)
    except FileNotFoundError:
        last = 0
    # A fresh container waits until 00:05 without performing an extra sync on boot.
    try:
        first = float(FIRST_RUN.read_text())
    except (FileNotFoundError, ValueError):
        first = 0
    due = upcoming - timedelta(days=1)
    if now < due + timedelta(minutes=5):
        due -= timedelta(days=1)
    healthy = first > due.timestamp() or last >= due.timestamp()
    return HttpResponse(status=204 if healthy else 503, headers=headers)
