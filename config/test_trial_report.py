from datetime import datetime, timedelta

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from accounts.trial_access import ensure_trial
from .trial_report import legacy_matches


class TrialReportTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='owner', email='admin@example.org',
                                              is_staff=True, is_superuser=True)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.original = User.objects.create_user(username='original', email='used@example.org',
                                                 device_id='original-device')
        ensure_trial(self.original)

    def report(self, account):
        response = self.client.get(f'/api/config/user-list/{account.pk}/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('trial_denial_reason', response.data)
        return response.data['trial_info']

    def test_deny_reason_persists_after_identifier_change(self):
        self.original.delete()
        for reason, email, device in [
            ('email', 'used@example.org', 'another-device'),
            ('device', 'other@example.org', 'original-device'),
            ('both', 'used@example.org', 'original-device'),
        ]:
            user = User.objects.create_user(username=reason, email=email, device_id=device)
            ensure_trial(user)
            User.objects.filter(pk=user.pk).update(device_id='replacement', email='replacement@example.org')
            self.assertEqual(self.report(user), {'reason': reason})
            user.delete()

    def test_list_reports_exact_72_hours_and_prior_premium(self):
        user = User.objects.create_user(username='old', email='old@example.org', renewal_count=1)
        ensure_trial(user)
        response = self.client.get('/api/config/user-list/')
        self.assertEqual(response.status_code, 200)
        rows = {item['username']: item['trial_info'] for item in response.data}
        self.assertEqual(datetime.fromisoformat(rows['original']['ends_at']),
                         self.original.trial_started_at + timedelta(days=3))
        self.assertEqual(rows['old'], {'reason': 'premium'})
        self.assertEqual(rows['owner'], {})

    def test_legacy_matches_are_labelled_and_batched(self):
        users = [User.objects.create_user(username=f'u{i}', email=f'u{i}@example.org',
                                          device_id='original-device', has_used_trial=True)
                 for i in range(3)]
        with self.assertNumQueries(1):
            self.assertEqual(legacy_matches(users), {u.pk: ['device'] for u in users})
        self.assertEqual(self.report(users[0]), {'matches': ['device']})
        self.client.force_authenticate(User.objects.create_user(username='staff', email='staff@example.org',
                                                               is_staff=True))
        self.assertEqual(self.report(users[0]), {'restricted': True})
        self.client.force_authenticate(self.original)
        self.assertEqual(self.client.get('/api/config/user-list/').status_code, 403)
