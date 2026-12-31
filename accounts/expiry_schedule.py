from pathlib import Path
from time import time

from django.db import close_old_connections
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import http_date
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .expiry import sync_memberships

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


def schedule():
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger

    scheduler = BlockingScheduler(timezone='UTC')
    scheduler.add_job(
        run_once, CronTrigger.from_crontab('* * * * *', timezone='UTC'),
        next_run_time=timezone.now(), coalesce=True, max_instances=1, misfire_grace_time=45,
    )
    scheduler.start()


@require_safe
@never_cache
def health(request):
    # Container-local heartbeat. Never include account data or membership counts.
    try:
        last = LAST_SUCCESS.stat().st_mtime
    except FileNotFoundError:
        return HttpResponse(status=503)
    return HttpResponse(status=204 if time() - last < 150 else 503,
                        headers={'Last-Modified': http_date(last)})
