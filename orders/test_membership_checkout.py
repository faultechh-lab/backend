from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import MembershipChoices, User
from .models import OrderNotification, Product

BEFORE = datetime(2026, 12, 31, 20, 59, tzinfo=timezone.utc)
AFTER = BEFORE + timedelta(minutes=1)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    ORDER_NOTIFICATION_EMAIL='orders@example.test',
)
class MembershipCheckoutTests(TestCase):
    def setUp(self):
        self.member = User.objects.create_user(
            username='member', email='member@example.test', membership_status=MembershipChoices.PREMIUM,
            membership_created_at=BEFORE - timedelta(days=300),
            membership_expires_at=AFTER + timedelta(days=60),
        )
        self.expired = User.objects.create_user(
            username='expired', email='expired@example.test',
            first_membership_date=BEFORE - timedelta(days=800),
            membership_expires_at=BEFORE - timedelta(days=1),
        )
        self.new = User.objects.create_user(username='new', email='new@example.test')
        self.admin = User.objects.create_user(username='admin', email='admin@example.test', is_staff=True)
        self.renewal = Product.objects.get(is_renewal=True)
        self.initial = Product.objects.get(type='INDIVIDUAL', is_renewal=False)
        self.client = APIClient()

    def test_istanbul_cutoff_and_eligibility(self):
        for user, card, regular_amount in [
            (self.member, self.renewal, '2350.00'),
            (self.expired, self.renewal, '2350.00'),
            (self.new, self.initial, '2500.00'),
        ]:
            self.client.force_authenticate(user)
            for now, amount in [(BEFORE, '2200.00'), (AFTER, regular_amount)]:
                with patch('orders.views.timezone.now', return_value=now):
                    cards = self.client.get('/api/orders/products/').data
                self.assertEqual([(item['id'], item['checkout_amount']) for item in cards], [(card.pk, amount)])
        self.renewal.is_active = False
        self.renewal.save()
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get('/api/orders/products/').data, [])

    def submit(self, user, card, expected, number='123456'):
        self.client.force_authenticate(user)
        return self.client.post('/api/orders/order-notifications/create/', {
            'product': card.pk, 'order_number': number, 'expected_amount': expected,
        }, format='json')

    def approve(self, notification_id, state='COMPLETED'):
        self.client.force_authenticate(self.admin)
        return self.client.patch(f'/api/config/order-notification/?id={notification_id}', {'status': state})

    def test_renewal_notifies_admin_and_keeps_amount_and_remaining_days(self):
        with patch('orders.views.timezone.now', return_value=BEFORE), self.captureOnCommitCallbacks(execute=True):
            created = self.submit(self.member, self.renewal, '2200.00')
            self.assertEqual(created.status_code, 201)
            self.assertEqual(self.submit(self.member, self.renewal, '2200.00').status_code, 200)
            self.assertEqual(self.submit(self.member, self.renewal, '2200.00', '222222').status_code, 409)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Üyelik Uzatma', mail.outbox[0].subject)
        self.assertIn('2200.00 TL', mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ['orders@example.test'])

        with patch('orders.membership_checkout.timezone.now', return_value=AFTER):
            self.assertEqual(self.approve(created.data['id'], 'Tamamlandı').status_code, 200)
            self.assertEqual(self.approve(created.data['id'], 'PENDING').status_code, 200)
            self.assertEqual(self.approve(created.data['id']).status_code, 200)
        self.member.refresh_from_db()
        # The one-year term crosses 29 February 2028.
        self.assertEqual(self.member.membership_expires_at, (AFTER + timedelta(days=60)).replace(year=2028))
        self.assertEqual(OrderNotification.objects.get(pk=created.data['id']).membership_years, 1)
        self.assertEqual(self.member.renewal_count, 2)
        self.assertEqual(OrderNotification.objects.get(pk=created.data['id']).amount, Decimal('2200.00'))

    def test_expired_renewal_restarts_today_and_rejects_old_price(self):
        with patch('orders.views.timezone.now', return_value=AFTER):
            self.assertEqual(self.submit(self.expired, self.renewal, '2200.00').status_code, 409)
            self.assertEqual(self.submit(self.new, self.renewal, '2350.00').status_code, 400)
            self.assertEqual(self.submit(self.expired, self.initial, '2500.00').status_code, 400)
            created = self.submit(self.expired, self.renewal, '2350.00')
            self.assertEqual(created.status_code, 201)
            self.assertEqual(self.approve(created.data['id']).status_code, 200)
        self.expired.refresh_from_db()
        self.assertEqual(self.expired.membership_expires_at, AFTER + timedelta(days=365))

    def confirm_years(self, order, years, **kwargs):
        self.client.force_authenticate(self.admin)
        return self.client.patch(f'/api/config/order-notification/?id={order.pk}', {
            'status': 'COMPLETED', 'approval_years': years, **kwargs,
        }, format='multipart')

    def test_five_years_preserves_time_and_records_actor_only_once(self):
        from accounts.models import AuditLog
        order = OrderNotification.objects.create(user=self.member, product=self.renewal,
                                                 amount=2200, order_number='123456')
        current = self.member.membership_expires_at
        self.client.force_authenticate(self.admin)
        with patch('orders.membership_checkout.timezone.now', return_value=AFTER):
            preview = self.client.get('/api/config/order-notification/').data[0]['approval']
            expected = current.replace(year=current.year + 5)
            self.assertEqual(datetime.fromisoformat(preview['expiries'][4]), expected)
            result = self.confirm_years(order, 5, expected_expiry=preview['current'])
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data['membership_years'], 5)
            self.assertEqual(self.confirm_years(order, 5).status_code, 200)
            self.approve(order.pk, 'PENDING')
            self.assertEqual(self.confirm_years(order, 2).status_code, 400)
            self.assertEqual(self.confirm_years(order, 5).status_code, 200)
        self.member.refresh_from_db()
        self.assertEqual(self.member.membership_expires_at, expected)
        log = AuditLog.objects.get(user=self.member, details__source='order_confirmation')
        self.assertEqual(log.details['membership_years'], 5)
        self.assertEqual(log.details['actor_username'], 'admin')
        self.assertEqual(log.details['order_number'], '123456')

    def test_invalid_or_stale_approval_rolls_back(self):
        order = OrderNotification.objects.create(user=self.member, product=self.renewal, order_number='123456')
        self.assertEqual(self.confirm_years(order, 2, expected_end_date='2020-01-01').status_code, 400)
        for value in (0, 6, '1.5', 'abc'):
            self.assertEqual(self.confirm_years(order, value).status_code, 400)
        self.assertEqual(self.confirm_years(order, 3, expected_expiry='').status_code, 400)
        self.assertEqual(self.confirm_years(order, 3, expected_expiry=BEFORE.isoformat()).status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING')
        self.assertIsNone(order.membership_years)
        self.assertIsNone(order.membership_applied_at)

    def test_new_account_and_leap_year(self):
        order = OrderNotification.objects.create(user=self.new, product=self.initial, order_number='123456')
        leap = datetime(2028, 2, 29, 12, tzinfo=timezone.utc)
        with patch('orders.membership_checkout.timezone.now', return_value=leap):
            self.assertEqual(self.confirm_years(order, 3, expected_expiry='').status_code, 200)
        self.new.refresh_from_db()
        self.assertEqual(self.new.membership_expires_at, leap.replace(year=2031, day=28))

    def test_team_extends_company_only_with_unambiguous_owner(self):
        from accounts.models import Company
        from types import SimpleNamespace
        from accounts.permissions import HasPremiumContentAccess
        team = Product.objects.create(type='TEAM', title='Team', price=5000, discount_price=0)
        order = OrderNotification.objects.create(user=self.new, product=team, order_number='123456')
        with patch('orders.membership_checkout.timezone.now', return_value=BEFORE):
            self.assertEqual(self.confirm_years(order, 2).status_code, 400)
            company = Company.objects.create(user=self.new, service_name='Test', membership_expires_at=AFTER)
            self.assertEqual(self.confirm_years(order, 2).status_code, 200)
        self.new.refresh_from_db()
        company.refresh_from_db()
        self.assertEqual(company.membership_expires_at, AFTER.replace(year=2028))
        self.assertEqual(self.new.membership_type, 'TEAM')
        with patch('accounts.permissions.timezone.now', return_value=AFTER.replace(year=2027)):
            self.assertTrue(HasPremiumContentAccess().has_permission(SimpleNamespace(user=self.new), None))
        self.assertEqual(self.new.membership_status, 'PREMIUM')
        self.assertEqual(company.membership_history.count(), 1)

    def test_django_admin_four_years(self):
        from django.contrib import admin
        from django.test import RequestFactory
        order = OrderNotification.objects.create(user=self.new, product=self.initial, order_number='432100')
        request = RequestFactory().post('/')
        request.user = self.admin
        request.user.is_superuser = True
        model_admin = admin.site._registry[OrderNotification]
        form_class = model_admin.get_form(request, order)
        form = form_class({'status': 'COMPLETED', 'approval_years': '4'}, instance=order)
        self.assertTrue(form.is_valid(), form.errors)
        with patch('orders.membership_checkout.timezone.now', return_value=AFTER):
            model_admin.save_model(request, form.save(commit=False), form, True)
        order.refresh_from_db()
        self.new.refresh_from_db()
        self.assertEqual(order.membership_years, 4)
        self.assertEqual(self.new.membership_expires_at, AFTER.replace(year=2030))
        self.assertTrue(form_class(instance=order).fields['approval_years'].disabled)

    def test_mobile_cannot_choose_duration_or_approve(self):
        self.client.force_authenticate(self.new)
        with patch('orders.views.timezone.now', return_value=BEFORE):
            response = self.client.post('/api/orders/order-notifications/create/', {
                'product': self.initial.pk, 'order_number': '123456', 'expected_amount': '2200.00',
                'status': 'COMPLETED', 'approval_years': 5, 'membership_years': 5,
            }, format='json')
        self.assertEqual(response.status_code, 201)
        order = OrderNotification.objects.get(pk=response.data['id'])
        self.assertEqual(order.status, 'PENDING')
        self.assertIsNone(order.membership_years)
        self.assertEqual(self.client.patch(f'/api/config/order-notification/?id={order.pk}', {
            'status': 'COMPLETED', 'approval_years': 5,
        }).status_code, 403)
