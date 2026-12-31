from django.db.models import Case, DateTimeField, Exists, F, OuterRef, Subquery, When
from django.utils import timezone

from .membership import membership_access_ends_at
from .models import Company, DefinedDevice, MembershipChoices, PlanType, User


def with_access_end(users):
    # Match membership_access_ends_at: owned company first, then latest linked device.
    owned = Company.objects.filter(user_id=OuterRef('pk')).order_by('pk')
    linked = DefinedDevice.objects.filter(user_id=OuterRef('pk')).order_by('-created_at')
    company_end = Case(
        When(Exists(owned), then=Subquery(owned.values('membership_expires_at')[:1])),
        default=Subquery(linked.values('company__membership_expires_at')[:1]),
        output_field=DateTimeField(),
    )
    return users.annotate(access_end=Case(
        When(membership_type=PlanType.TEAM, then=company_end),
        default=F('membership_expires_at'), output_field=DateTimeField(),
    ))


def sync_memberships(users=None, *, now=None, dry_run=False):
    now = now or timezone.now()
    rows = with_access_end(User.objects.all() if users is None else users)
    expired = rows.filter(membership_status=MembershipChoices.PREMIUM, access_end__lte=now)
    renewed = rows.filter(membership_status=MembershipChoices.FREE,
                          premium_lapsed_at__isnull=False, access_end__gt=now)
    if dry_run:
        return expired.count(), renewed.count()
    # Conditional writes leave concurrent renewals and manually free accounts alone.
    ended = expired.update(membership_status=MembershipChoices.FREE,
                           premium_lapsed_at=F('access_end'), has_used_trial=True)
    restored = renewed.update(membership_status=MembershipChoices.PREMIUM,
                              premium_lapsed_at=None, has_used_trial=True)
    return ended, restored


def sync_user(user):
    if user.membership_status != MembershipChoices.PREMIUM and not user.premium_lapsed_at:
        return None
    end = membership_access_ends_at(user)
    if end is None or (end > timezone.now()) == (user.membership_status == MembershipChoices.PREMIUM):
        return end
    sync_memberships(User.objects.filter(pk=user.pk))
    user.refresh_from_db(fields=['membership_status', 'membership_expires_at', 'premium_lapsed_at', 'has_used_trial'])
    return membership_access_ends_at(user)
