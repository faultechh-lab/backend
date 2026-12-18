from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Q
from django.utils import timezone

from accounts.models import MembershipChoices, PlanType, User
from .models import OrderNotification, OrderStatus, Product

ISTANBUL = ZoneInfo('Europe/Istanbul')


def has_premium_history(user):
    return bool(
        user.membership_status == MembershipChoices.PREMIUM
        or user.first_membership_date
        or user.renewal_count
        or user.membership_history.exists()
    )


def available_products(user):
    products = Product.objects.filter(is_active=True)
    if user.membership_type == PlanType.TEAM:
        return products.filter(type=PlanType.TEAM, is_renewal=False)
    return products.filter(
        Q(type=PlanType.TEAM, is_renewal=False)
        | Q(type=PlanType.INDIVIDUAL, is_renewal=has_premium_history(user))
    )


def discount_is_active(product, now):
    return not product.promotion_ends_on or timezone.localdate(now, ISTANBUL) < product.promotion_ends_on


def checkout_price(product, now):
    if discount_is_active(product, now) and 0 < product.discount_price < product.price:
        return product.discount_price
    return product.price


def apply_membership_payment(notification, previous_status):
    if (
        previous_status == OrderStatus.COMPLETED
        or notification.status != OrderStatus.COMPLETED
        or notification.membership_applied_at
    ):
        return

    now = timezone.now()
    user = User.objects.select_for_update().get(pk=notification.user_id)
    base = now
    if notification.product.type == PlanType.INDIVIDUAL and user.membership_expires_at and user.membership_expires_at > now:
        base = user.membership_expires_at

    user.membership_status = MembershipChoices.PREMIUM
    user.membership_created_at = now
    user.membership_expires_at = base + timedelta(days=365)
    user.save(update_fields=[
        'membership_status', 'membership_created_at', 'membership_expires_at',
        'first_membership_date', 'renewal_count',
    ])
    notification.membership_applied_at = now
    OrderNotification.objects.filter(pk=notification.pk).update(membership_applied_at=now)
