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
        self.assertEqual(self.member.membership_expires_at, AFTER + timedelta(days=425))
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
