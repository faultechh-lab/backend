from accounts.models import TrialUsageIdentity
from accounts.trial_identity import trial_identity_digests


def can_view_matches(context):
    actor = getattr(context.get('request'), 'user', None)
    return bool(actor and actor.is_staff and actor.has_perm('accounts.view_trialusageidentity'))


def legacy_matches(users):
    # A current match is evidence, not a historical denial decision.
    candidates = {
        user.pk: trial_identity_digests(user.email, user.device_id)
        for user in users
        if user.has_used_trial and not user.trial_started_at and not user.trial_denial_reason
    }
    digests = list({digest for values in candidates.values() for digest in values.values()})
    used = set()
    for offset in range(0, len(digests), 500):
        used.update(TrialUsageIdentity.objects.filter(
            digest__in=digests[offset:offset + 500]
        ).values_list('digest', flat=True))
    return {
        pk: [kind for kind, digest in values.items() if digest in used]
        for pk, values in candidates.items()
    }
