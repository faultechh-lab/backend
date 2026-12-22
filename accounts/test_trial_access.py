from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.db import connection
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import TrialUsageIdentity, User
from .trial_access import ensure_trial
from .trial_identity import trial_identity_digests


class TrialAccessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='trial-test', email='trial@example.com', device_id='test-device',
            password='test-password',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_unused_free_account_starts_once(self):
        response = self.client.get('/api/accounts/check-auth/?lang=tr')
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        start = self.user.trial_started_at
        self.assertTrue(self.user.has_used_trial)
        self.assertIsNotNone(start)
        self.assertEqual(response.data['trial_ends_at'], start + timedelta(days=3))
        ensure_trial(self.user)
        self.assertEqual(self.user.trial_started_at, start)

    def test_used_trial_without_date_is_not_restarted(self):
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True)
        ensure_trial(self.user)
        self.assertIsNone(self.user.trial_started_at)

    def test_premium_marks_trial_used_even_with_update_fields(self):
        self.user.membership_status = 'PREMIUM'
        self.user.save(update_fields=['membership_status'])
        self.user.refresh_from_db()
        self.assertTrue(self.user.has_used_trial)
        self.user.membership_status = 'FREE'
        self.user.save(update_fields=['membership_status'])
        ensure_trial(self.user)
        self.assertIsNone(self.user.trial_started_at)

    def test_expired_trial_cannot_be_extended_by_client(self):
        start = timezone.now() - timedelta(days=4)
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=start)
        response = self.client.post('/api/accounts/trial-usage-track/', {
            'trial_started_at_ms': int(timezone.now().timestamp() * 1000),
            'trial_days': 365,
        }, format='json')
        self.assertIn(response.status_code, (200, 201))
        self.user.refresh_from_db()
        self.assertEqual(self.user.trial_started_at, start)

    def test_previous_premium_account_is_not_eligible(self):
        User.objects.filter(pk=self.user.pk).update(first_membership_date=timezone.now())
        ensure_trial(self.user)
        self.assertTrue(self.user.has_used_trial)
        self.assertIsNone(self.user.trial_started_at)


    def test_unverified_account_claims_both_identifiers(self):
        self.assertFalse(self.user.is_verified)
        response = self.client.get('/api/accounts/check-auth/?lang=tr')
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.data['trial_ends_at'])
        identities = dict(TrialUsageIdentity.objects.values_list('kind', 'digest'))
        self.assertEqual(identities, trial_identity_digests(self.user.email, self.user.device_id))
        self.assertTrue(all(len(digest) == 64 for digest in identities.values()))

    def test_used_identifiers_retained_and_each_independently_excludes_new_trial(self):
        ensure_trial(self.user)
        email, device = self.user.email, self.user.device_id
        self.user.delete()
        self.assertEqual(TrialUsageIdentity.objects.count(), 2)

        for index, identifiers in enumerate((
            {'email': email.upper(), 'device_id': 'other-device'},
            {'email': 'other@example.com', 'device_id': device.upper()},
        )):
            with self.subTest(identifiers=identifiers):
                member = User.objects.create_user(username=f'member-{index}', **identifiers)
                ensure_trial(member)
                self.assertTrue(member.has_used_trial)
                self.assertIsNone(member.trial_started_at)
                self.assertEqual(TrialUsageIdentity.objects.count(), 2)

    def test_new_trial_waits_for_both_identifiers(self):
        User.objects.filter(pk=self.user.pk).update(device_id=None)
        ensure_trial(self.user)
        self.assertFalse(self.user.has_used_trial)
        self.assertIsNone(self.user.trial_started_at)
        self.assertFalse(TrialUsageIdentity.objects.exists())

        User.objects.filter(pk=self.user.pk).update(device_id='assigned-device')
        ensure_trial(self.user)
        self.assertIsNotNone(self.user.trial_started_at)
        self.assertEqual(TrialUsageIdentity.objects.count(), 2)

    def test_backfill_keeps_oldest_use_and_preserves_an_active_trial(self):
        now = timezone.now()
        earlier = now - timedelta(days=2)
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=earlier)
        previous = User.objects.create_user(
            username='previous', email='prior@example.com', device_id=self.user.device_id,
            has_used_trial=True, trial_started_at=earlier + timedelta(hours=1),
        )
        User.objects.create_user(
            username='unused', email='unused@example.com', device_id='unused-device',
        )
        migration = import_module('accounts.migrations.0008_trial_usage_identity')
        migration.backfill_trial_identities(apps, SimpleNamespace(connection=connection))
        self.assertEqual(TrialUsageIdentity.objects.count(), 3)
        self.assertEqual(TrialUsageIdentity.objects.get(kind='device').first_used_at, earlier)

        ensure_trial(previous)
        self.assertEqual(previous.trial_started_at, earlier + timedelta(hours=1))

    def test_identity_claims_roll_back_if_account_update_fails(self):
        with patch('django.db.models.QuerySet.update', side_effect=RuntimeError('write failed')):
            with self.assertRaises(RuntimeError):
                ensure_trial(self.user)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_used_trial)
        self.assertFalse(TrialUsageIdentity.objects.exists())


    def test_uniqueness_conflict_does_not_reserve_the_other_identifier(self):
        ensure_trial(self.user)
        member = User.objects.create_user(
            username='other', email='other@example.com', device_id=self.user.device_id,
        )
        with patch('django.db.models.QuerySet.values_list', side_effect=[[], ['device']]):
            ensure_trial(member)
        self.assertEqual(member.trial_denial_reason, 'device')
        self.assertTrue(member.has_used_trial)
        self.assertIsNone(member.trial_started_at)
        self.assertEqual(TrialUsageIdentity.objects.count(), 2)
