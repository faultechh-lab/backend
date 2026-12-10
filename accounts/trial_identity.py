from hashlib import sha256
from hmac import new as hmac_digest

from django.conf import settings


def trial_identity_digests(email, device_id):
    # Keep v1 normalization and its namespace stable for persisted digests.
    values = {'email': email, 'device': device_id}
    key = settings.TRIAL_USAGE_HASH_KEY.encode()
    return {
        kind: hmac_digest(key, f'trial-identity:v1:{kind}:{value}'.encode(), sha256).hexdigest()
        for kind, raw in values.items()
        if (value := (raw or '').strip().casefold())
    }
