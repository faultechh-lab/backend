from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from accounts.trial_access import is_active_trial
from .models import TrialFaultCodeDailyUsage, TrialModelQuotaSetting


QUOTA_TIMEZONE = ZoneInfo('Europe/Istanbul')


@dataclass
class TrialModelQuota:
    model_ids: list[int]
    resets_at: datetime
    limit: int
    allowed: bool = True

    @property
    def remaining(self):
        return max(0, self.limit - len(self.model_ids))

    @property
    def headers(self):
        return {
            'X-Trial-Model-Limit': str(self.limit),
            'X-Trial-Model-Remaining': str(self.remaining),
            'X-Trial-Model-Reset': self.resets_at.isoformat(),
            'Cache-Control': 'private, no-store',
        }


def get_trial_model_daily_limit():
    return (
        TrialModelQuotaSetting.objects.filter(pk=1).values_list('daily_model_limit', flat=True).first()
        or TrialModelQuotaSetting.DEFAULT_DAILY_LIMIT
    )


def trial_model_quota(user, model_id=None):
    now = timezone.now()
    if user.is_staff or not is_active_trial(user, now):
        return None

    day = timezone.localdate(now, QUOTA_TIMEZONE)
    resets_at = datetime.combine(day + timedelta(days=1), time.min, QUOTA_TIMEZONE)
    limit = get_trial_model_daily_limit()
    usage_for_day = TrialFaultCodeDailyUsage.objects.filter(user=user, day=day)
    if model_id is None:
        model_ids = usage_for_day.values_list('model_ids', flat=True).first() or []
        return TrialModelQuota(model_ids, resets_at, limit)

    usage, _ = TrialFaultCodeDailyUsage.objects.get_or_create(user=user, day=day)
    while True:
        if model_id in usage.model_ids:
            return TrialModelQuota(usage.model_ids, resets_at, limit)
        if len(usage.model_ids) >= limit:
            return TrialModelQuota(usage.model_ids, resets_at, limit, allowed=False)

        model_ids = [*usage.model_ids, model_id]
        # A request from another device can advance the revision while we read it.
        claimed = usage_for_day.filter(revision=usage.revision).update(
            model_ids=model_ids, revision=usage.revision + 1,
        )
        if claimed:
            return TrialModelQuota(model_ids, resets_at, limit)
        usage.refresh_from_db(fields=['model_ids', 'revision'])
