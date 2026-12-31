from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import MembershipChoices, TrialUsageIdentity, User
from .trial_identity import trial_identity_digests


TRIAL_DURATION = timedelta(days=3)


def is_active_trial(user, now):
    started_at = user.trial_started_at
    return bool(
        user.membership_status == MembershipChoices.FREE
        and not user.premium_lapsed_at and user.has_used_trial and started_at and started_at <= now < started_at + TRIAL_DURATION
    )


def _claim_trial_identities(digests, started_at):
    def matching_kinds():
        return set(TrialUsageIdentity.objects.filter(
            digest__in=digests.values()
        ).values_list('kind', flat=True))

    conflicts = matching_kinds()
    if conflicts:
        return conflicts

    try:
        with transaction.atomic():
            TrialUsageIdentity.objects.bulk_create([
                TrialUsageIdentity(kind=kind, digest=digest, first_used_at=started_at)
                for kind, digest in digests.items()
            ])
    except IntegrityError:
        # Another account may have claimed one identity between the check and insert.
        conflicts = matching_kinds()
        if conflicts:
            return conflicts
        raise
    return set()


def ensure_trial(user):
    """Claim both trial identifiers and start the account's trial in one transaction."""
    with transaction.atomic():
        account = User.objects.select_for_update().only(
            'membership_status', 'first_membership_date', 'renewal_count',
            'has_used_trial', 'trial_started_at', 'email', 'device_id', 'trial_denial_reason',
        ).get(pk=user.pk)

        if not account.has_used_trial:
            updates = {}
            if account.membership_status == MembershipChoices.PREMIUM or account.first_membership_date or account.renewal_count:
                updates = {'has_used_trial': True, 'trial_denial_reason': 'premium'}
            elif account.membership_status == MembershipChoices.FREE and account.trial_started_at is None:
                digests = trial_identity_digests(account.email, account.device_id)
                if len(digests) == 2:
                    started_at = timezone.now()
                    updates = {'has_used_trial': True, 'trial_denial_reason': None}
                    conflicts = _claim_trial_identities(digests, started_at)
                    if conflicts:
                        updates['trial_denial_reason'] = 'both' if len(conflicts) == 2 else next(iter(conflicts))
                    else:
                        updates['trial_started_at'] = started_at
            if updates:
                User.objects.filter(pk=account.pk).update(**updates)
                for field, value in updates.items():
                    setattr(account, field, value)

        user.has_used_trial = account.has_used_trial
        user.trial_started_at = account.trial_started_at
        user.trial_denial_reason = account.trial_denial_reason
    return user
