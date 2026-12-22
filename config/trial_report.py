from accounts.models import TrialUsageIdentity, User
from accounts.trial_identity import trial_identity_digests


def can_view_matches(context):
    actor = getattr(context.get('request'), 'user', None)
    return bool(actor and actor.is_staff and actor.has_perm('accounts.view_trialusageidentity'))


def _first_accounts(device_keys):
    # A device alone can match many accounts. Require the original trial timestamp too.
    starts = list({started for _, started in device_keys})
    found = {}
    for offset in range(0, len(starts), 500):
        rows = User.objects.filter(
            trial_started_at__in=starts[offset:offset + 500],
        ).values_list('trial_started_at', 'device_id', 'username', 'email')
        for started, device, username, email in rows:
            key = (trial_identity_digests(None, device).get('device'), started)
            if key in device_keys:
                # Never choose arbitrarily between ambiguous records.
                found[key] = None if key in found else {'username': username, 'email': email}
    return found


def trial_reports(users, actor):
    candidates = {}
    for user in users:
        if user.has_used_trial and not user.trial_started_at:
            candidates[user.pk] = (user.trial_denial_reason, trial_identity_digests(user.email, user.device_id))

    digests = list({digest for reason, values in candidates.values() for kind, digest in values.items()
                    if not reason or (kind == 'device' and reason in ('device', 'both'))})
    used = {}
    for offset in range(0, len(digests), 500):
        used.update(TrialUsageIdentity.objects.filter(
            digest__in=digests[offset:offset + 500]
        ).values_list('digest', 'first_used_at'))

    reports = {}
    device_keys = {}
    for pk, (reason, values) in candidates.items():
        # A current match is evidence, not a historical denial decision.
        reports[pk] = {'reason': reason} if reason else {
            'matches': [kind for kind, digest in values.items() if digest in used]
        }
        device = values.get('device')
        if (not reason or reason in ('device', 'both')) and device in used:
            device_keys[pk] = (device, used[device])

    if device_keys and actor.has_perm('accounts.view_user'):
        accounts = _first_accounts(set(device_keys.values()))
        for pk, key in device_keys.items():
            reports[pk]['device_trial'] = {'started_at': key[1].isoformat(), 'account': accounts.get(key)}
    return reports
