from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from django.db import router, transaction

from .utils import create_audit_log


_membership_audit_context = ContextVar('membership_audit_context', default=(None, 'system', {}))
_period_fields = ('membership_created_at', 'membership_expires_at')


@contextmanager
def membership_audit_context(request, source, **metadata):
    actor = getattr(request, 'user', None)
    if not getattr(actor, 'is_authenticated', False):
        actor = None
    token = _membership_audit_context.set((actor, source, metadata))
    try:
        yield
    finally:
        _membership_audit_context.reset(token)


class MembershipAuditSerializerMixin:
    membership_audit_source = 'admin_api'

    def save(self, **kwargs):
        with membership_audit_context(self.context.get('request'), self.membership_audit_source):
            return super().save(**kwargs)


def _state(row, entity):
    row = row or {}
    started_at, expires_at = (row.get(field) for field in _period_fields)
    status = row.get('membership_status')
    if entity == 'company':
        status = 'PREMIUM' if started_at or expires_at else None
    return {
        'status': status,
        'plan': 'TEAM' if entity == 'company' and status else row.get('membership_type'),
        'started_at': started_at,
        'expires_at': expires_at,
    }


def _membership_action(previous, current):
    from .models import AuditLog, MembershipChoices

    actions = AuditLog.ActionChoices
    if current['status'] != MembershipChoices.PREMIUM:
        return None
    if previous['status'] != MembershipChoices.PREMIUM:
        return actions.PREMIUM_ACTIVATED

    old_start, new_start = previous['started_at'], current['started_at']
    old_end, new_end = previous['expires_at'], current['expires_at']
    if new_start and (not old_start or new_start > old_start):
        return actions.MEMBERSHIP_RENEWED
    if new_end and (not old_end or new_end > old_end):
        return actions.MEMBERSHIP_EXTENDED
    return None


def audit_membership_save(entity):
    def decorate(save):
        @wraps(save)
        def wrapped(instance, *args, **kwargs):
            fields = _period_fields
            if entity == 'user':
                fields += ('membership_status', 'membership_type')
            update_fields = kwargs.get('update_fields')
            if update_fields is not None and not set(fields).intersection(update_fields):
                return save(instance, *args, **kwargs)

            using = kwargs.get('using') or router.db_for_write(type(instance), instance=instance)
            kwargs['using'] = using
            rows = type(instance)._base_manager.using(using).filter(pk=instance.pk)
            with transaction.atomic(using=using):
                previous = _state(rows.select_for_update().values(*fields).first(), entity)
                result = save(instance, *args, **kwargs)
                extra = ('user_id', 'service_name') if entity == 'company' else ()
                saved = type(instance)._base_manager.using(using).values(*fields, *extra).get(pk=instance.pk)
                current = _state(saved, entity)
                action = _membership_action(previous, current)
                if action:
                    actor, source, metadata = _membership_audit_context.get()
                    details = {
                        **metadata,
                        'entity': entity,
                        'source': source,
                        'actor_id': str(actor.pk) if actor else None,
                        'actor_username': actor.get_username() if actor else None,
                    }
                    affected_user = instance
                    if entity == 'company':
                        from .models import User

                        affected_user = User._base_manager.using(using).get(pk=saved['user_id'])
                        details.update(company_id=str(instance.pk), company_name=saved['service_name'])
                    for prefix, state in (('previous', previous), ('current', current)):
                        details.update({
                            f'{prefix}_status': state['status'],
                            f'{prefix}_plan': state['plan'],
                            f'{prefix}_started_at': state['started_at'].isoformat() if state['started_at'] else None,
                            f'{prefix}_expires_at': state['expires_at'].isoformat() if state['expires_at'] else None,
                        })
                    create_audit_log(
                        user=affected_user,
                        action=action,
                        details=details,
                        using=using,
                    )
                return result

        return wrapped

    return decorate
