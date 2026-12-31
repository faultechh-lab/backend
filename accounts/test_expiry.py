from datetime import timedelta
from io import StringIO
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from orders.membership_checkout import has_premium_history
from .models import Company, DefinedDevice, User
from .expiry import sync_memberships
from .trial_access import is_active_trial


class ExpiryTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.client = APIClient()
        self.admin = self.create('staff', membership_status='FREE', is_staff=True)
        self.client.force_authenticate(self.admin)

    def create(self, name, **kwargs):
        kwargs.setdefault('membership_status', 'PREMIUM')
        return User.objects.create_user(username=name, email=f'{name}@test.example', **kwargs)

    def test_boundary_dry_run_and_repetition(self):
        expired = self.create('old', membership_expires_at=self.now)
        self.create('future', membership_expires_at=self.now + timedelta(days=2))
        self.create('missing')
        self.create('free', membership_status='FREE', membership_expires_at=self.now)
        call_command('sync_membership_expiry', dry_run=True, stdout=StringIO())
        self.assertEqual(sync_memberships(now=self.now), (1, 0))
        self.assertEqual(sync_memberships(now=self.now), (0, 0))
        expired.refresh_from_db()
        self.assertEqual(expired.membership_status, 'FREE')
        self.assertEqual(expired.premium_lapsed_at, self.now)
        self.assertTrue(has_premium_history(expired))
        self.assertEqual(User.objects.filter(premium_lapsed_at__isnull=False).count(), 1)

    def test_team_uses_company_date_and_renewal_restores_members(self):
        later = self.now + timedelta(days=5)
        owner = self.create('owner', membership_type='TEAM', membership_expires_at=later)
        member = self.create('member', membership_type='TEAM')
        company = Company.objects.create(user=owner, service_name='service', membership_expires_at=self.now)
        DefinedDevice.objects.create(company=company, user=member, device_id='example')
        rows = self.client.get('/api/config/user-list/').data
        self.assertEqual({row['username'] for row in rows if row['premium_lapsed_at']}, {'owner', 'member'})
        company.membership_expires_at = later
        company.save()
        self.assertEqual(sync_memberships(), (0, 2))
        member.refresh_from_db()
        self.assertEqual(member.membership_status, 'PREMIUM')
        self.assertIsNone(member.premium_lapsed_at)

    def test_check_auth_does_not_restart_trial_and_manual_renewal_works(self):
        user = self.create('expired', membership_expires_at=self.now,
                           trial_started_at=self.now - timedelta(hours=1))
        self.client.force_authenticate(user)
        data = self.client.get('/api/accounts/check-auth/').data
        self.assertEqual(data['membership_status'], 'FREE')
        self.assertFalse(data['is_premium'])
        self.assertIsNone(data['trial_ends_at'])
        user.refresh_from_db()
        self.assertFalse(is_active_trial(user, self.now))
        self.client.force_authenticate(self.admin)
        result = self.client.patch(f'/api/config/user-list/{user.pk}/', {
            'membership_expires_at': (self.now + timedelta(days=100)).isoformat(),
        }, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['membership_status'], 'PREMIUM')
        self.assertIsNone(result.data['premium_lapsed_at'])

    def test_payment_renewal_and_pricing(self):
        from orders.membership_checkout import available_products
        from orders.models import OrderNotification, Product
        member = self.create('returning', membership_expires_at=self.now)
        sync_memberships()
        member.refresh_from_db()
        renewal = Product.objects.get(is_renewal=True)
        self.assertTrue(available_products(member).filter(pk=renewal.pk).exists())
        self.assertFalse(available_products(member).filter(type='INDIVIDUAL', is_renewal=False).exists())
        order = OrderNotification.objects.create(user=member, product=renewal, order_number='000001')
        result = self.client.patch(f'/api/config/order-notification/?id={order.pk}',
                                   {'status': 'COMPLETED', 'approval_years': 2})
        self.assertEqual(result.status_code, 200, result.data)
        member.refresh_from_db()
        self.assertEqual(member.membership_status, 'PREMIUM')
        self.assertIsNone(member.premium_lapsed_at)
        self.assertGreater(member.membership_expires_at, self.now + timedelta(days=720))
        self.assertEqual(sync_memberships(), (0, 0))

    def test_scheduler_health_requires_success_and_does_not_run_on_read(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .expiry_schedule import run_once
        path = '/health/membership-expiry/'
        member = self.create('due', membership_expires_at=self.now)
        with TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'heartbeat'
            with patch('accounts.expiry_schedule.LAST_SUCCESS', marker), \
                    patch('accounts.expiry_schedule.FIRST_RUN', Path(tmp) / 'first'):
                self.assertEqual(self.client.get(path).status_code, 503)
                member.refresh_from_db()
                self.assertEqual(member.membership_status, 'PREMIUM')
                run_once()
                member.refresh_from_db()
                self.assertEqual(member.membership_status, 'FREE')
                self.assertEqual(self.client.head(path).status_code, 204)
                os.utime(marker, (1, 1))
                self.assertEqual(self.client.get(path).status_code, 503)

    def test_daily_schedule_and_health_across_new_year(self):
        from datetime import datetime, timezone as utc
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from .expiry_schedule import daily_trigger

        start = datetime(2026, 12, 31, 15, 48, tzinfo=utc.utc)
        trigger = daily_trigger()
        first = trigger.get_next_fire_time(None, start)
        self.assertEqual(first.isoformat(), '2027-01-01T00:05:00+03:00')
        self.assertEqual(trigger.get_next_fire_time(first, first), first + timedelta(days=1))
        with TemporaryDirectory() as tmp, \
                patch('accounts.expiry_schedule.FIRST_RUN', Path(tmp) / 'first') as marker, \
                patch('accounts.expiry_schedule.LAST_SUCCESS', Path(tmp) / 'last'), \
                patch('accounts.expiry_schedule.timezone.now') as clock:
            marker.write_text(str(first.timestamp()))
            clock.return_value = start
            response = self.client.head('/health/membership-expiry/')
            self.assertEqual(response.status_code, 204)
            self.assertNotIn('Last-Modified', response)
            self.assertEqual(response['X-Next-Run'], first.isoformat())
            clock.return_value = first + timedelta(minutes=6)
            self.assertEqual(self.client.head('/health/membership-expiry/').status_code, 503)
