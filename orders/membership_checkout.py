from calendar import monthrange
from zoneinfo import ZoneInfo

from django.db.models import Q
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from accounts.membership_audit import membership_audit_context
from accounts.models import Company, MembershipChoices, PlanType, User
from .models import OrderNotification, OrderStatus, Product

ISTANBUL = ZoneInfo('Europe/Istanbul')


def has_premium_history(user):
    return bool(
        user.membership_status == MembershipChoices.PREMIUM
        or user.premium_lapsed_at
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


def expiry_after_years(current, now, years):
    base = timezone.localtime(max(current or now, now), ISTANBUL)
    year = base.year + years
    return base.replace(year=year, day=min(base.day, monthrange(year, base.month)[1]))


def approval_preview(order):
    if order.membership_applied_at or order.status == OrderStatus.COMPLETED:
        return None
    if order.product.type == PlanType.TEAM:
        companies = list(order.user.companies.all())
        if len(companies) != 1:
            return {'error': 'Kurumsal ödeme için kullanıcıya ait tek bir şirket olmalı.'}
        target = companies[0]
    else:
        if order.user.membership_type == PlanType.TEAM:
            return {'error': 'Takım hesabındaki bireysel ödemeyi onaylamadan önce üyelik türünü kontrol edin.'}
        target = order.user
    current = target.membership_expires_at
    now = timezone.now()
    return {
        'company': getattr(target, 'service_name', None) if isinstance(target, Company) else None,
        'current': current.isoformat() if current else None,
        'expiries': [expiry_after_years(current, now, n).isoformat() for n in range(1, 6)],
    }


def apply_membership_payment(notification, previous_status, *, years=1, request=None, **preview):
    # Callers lock the order in the same transaction as these membership writes.
    if (previous_status == OrderStatus.COMPLETED or notification.status != OrderStatus.COMPLETED
            or notification.membership_applied_at):
        return
    if years not in range(1, 6):
        raise ValidationError({'detail': 'Üyelik süresi 1 ile 5 yıl arasında olmalı.'})

    user = User.objects.select_for_update().get(pk=notification.user_id)
    team = notification.product.type == PlanType.TEAM
    if team:
        companies = list(Company.objects.select_for_update().filter(user=user)[:2])
        if len(companies) != 1:
            raise ValidationError({'detail': 'Kurumsal ödeme için kullanıcıya ait tek bir şirket olmalı.'})
        target = companies[0]
    elif user.membership_type == PlanType.TEAM:
        raise ValidationError({'detail': 'Takım hesabında bireysel ödeme onaylanamaz.'})
    else:
        target = user

    current = target.membership_expires_at
    if 'expected_expiry' in preview and preview['expected_expiry'] != current:
        raise ValidationError({'detail': 'Üyelik tarihi değişti. Listeyi yenileyip tekrar kontrol edin.'})
    now = timezone.now()
    expires = expiry_after_years(current, now, years)
    if 'expected_end_date' in preview and preview['expected_end_date'] != expires.date():
        raise ValidationError({'detail': 'Yeni bitiş tarihi değişti. Lütfen tekrar kontrol edin.'})
    with membership_audit_context(request, 'order_confirmation', membership_years=years,
                                  order_notification_id=str(notification.pk),
                                  order_number=notification.order_number):
        fields = ['membership_created_at', 'membership_expires_at', 'first_membership_date', 'renewal_count']
        target.membership_created_at = now
        target.membership_expires_at = expires
        if team:
            target.save(update_fields=fields)
            user.membership_type = PlanType.TEAM
            fields = ['membership_type']
        user.membership_status = MembershipChoices.PREMIUM
        user.save(update_fields=[*fields, 'membership_status'])

    notification.membership_applied_at = now
    notification.membership_years = years
    OrderNotification.objects.filter(pk=notification.pk).update(
        membership_applied_at=now, membership_years=years,
    )
