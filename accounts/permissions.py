from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission

from .expiry import sync_user
from .models import MembershipChoices
from .trial_access import is_active_trial


class HasPremiumContentAccess(BasePermission):
    """Authorize content on each request; never trust the mobile access flags."""

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        if user.is_staff:
            return True
        expires_at = sync_user(user)
        now = timezone.now()
        if user.membership_status == MembershipChoices.PREMIUM:
            allowed = bool(expires_at and now < expires_at)
        else:
            allowed = is_active_trial(user, now)
        if not allowed:
            raise PermissionDenied({
                'detail': 'An active premium membership or trial is required.',
                'code': 'premium_required',
            })
        return True
