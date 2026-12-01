from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import AuditLog, Company, DefinedDevice, User
from .models import Brand, Category, FaultCodes, FavoriteBrand, FavoriteFaultCode, FavoriteModel, Model


class PremiumContentTests(TestCase):
    endpoints = (
        'fault-codes-list', 'parameter-list', 'boiler-card-repair',
        'boiler-parts-list', 'video-list', 'room-thermostat',
        'search-fault-codes', 'favorite-fault-code',
    )

    catalog_favorites = ('favorite-brand', 'favorite-model')

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='content-user', email='content@example.com')
        cls.token = Token.objects.create(user=cls.user)
        cls.category = Category.objects.create(name='Test', type='Arıza Kodu')
        cls.brand = Brand.objects.create(name='Test', category=cls.category)
        cls.model = Model.objects.create(name='Test', category=cls.category, brand=cls.brand)
        cls.fault = FaultCodes.objects.create(
            category=cls.category, brand=cls.brand, model=cls.model,
            code='F01', fault_description='PREMIUM_SECRET',
        )
        FavoriteFaultCode.objects.create(user=cls.user, fault=cls.fault)
        FavoriteBrand.objects.create(user=cls.user, brand=cls.brand)
        FavoriteModel.objects.create(user=cls.user, model=cls.model)

    def setUp(self):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')

    def assert_endpoints(self, expected):
        for endpoint in self.endpoints:
            with self.subTest(endpoint=endpoint):
                response = self.client.get(f'/api/faults/{endpoint}/', {
                    'model_id': self.model.pk, 'search': 'F01', 'lang': 'tr',
                })
                self.assertEqual(response.status_code, expected)
                if expected != 200:
                    self.assertNotIn('PREMIUM_SECRET', str(response.data))
                if expected == 403:
                    self.assertEqual(response.data['code'], 'premium_required')

    def test_anonymous_denied(self):
        self.client.credentials()
        self.assert_endpoints(401)
        for endpoint in self.catalog_favorites:
            self.assertEqual(self.client.get(f'/api/faults/{endpoint}/').status_code, 401)

    def test_expired_trial_can_read_empty_catalog_favorites_but_cannot_modify(self):
        User.objects.filter(pk=self.user.pk).update(
            has_used_trial=True, trial_started_at=timezone.now() - timedelta(days=4),
        )
        for endpoint in self.catalog_favorites:
            with self.subTest(endpoint=endpoint):
                url = f'/api/faults/{endpoint}/'
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data, [])
                self.assertEqual(self.client.post(url, {}).status_code, 403)
                self.assertEqual(self.client.delete(url).status_code, 403)

        User.objects.filter(pk=self.user.pk).update(trial_started_at=timezone.now())
        for endpoint in self.catalog_favorites:
            with self.subTest(endpoint=endpoint):
                response = self.client.get(f'/api/faults/{endpoint}/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.data), 1)

    def test_search_audits_expired_trial_with_request_metadata(self):
        User.objects.filter(pk=self.user.pk).update(
            has_used_trial=True, trial_started_at=timezone.now() - timedelta(days=4),
        )
        response = self.client.get(
            '/api/faults/search-fault-codes/', {'search': 'F01', 'lang': 'tr'},
            HTTP_X_FORWARDED_FOR='192.0.2.12', HTTP_USER_AGENT='test-mobile',
        )
        self.assertEqual(response.status_code, 403)
        log = AuditLog.objects.get(action=AuditLog.ActionChoices.FAULT_CODES_ACCESS)
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.ip_address, '192.0.2.12')
        self.assertEqual(log.user_agent, 'test-mobile')
        self.assertEqual(log.details['source'], 'search')
        self.assertEqual(log.details['trial_status'], 'expired')
        self.assertEqual(log.details['http_status'], 403)
        self.assertEqual(log.details['record_count'], 0)

    def test_unauthorized_fault_codes_request_is_logged_without_user(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token invalid')
        response = self.client.get(
            '/api/faults/fault-codes-list/', {'model_id': self.model.pk},
            REMOTE_ADDR='192.0.2.10', HTTP_USER_AGENT='test-mobile',
        )
        self.assertEqual(response.status_code, 401)
        log = AuditLog.objects.get(action=AuditLog.ActionChoices.FAULT_CODES_ACCESS)
        self.assertIsNone(log.user_id)
        self.assertEqual(log.ip_address, '192.0.2.10')
        self.assertEqual(log.user_agent, 'test-mobile')
        self.assertEqual(log.details, {
            'source': 'list',
            'http_status': 401, 'record_count': 0, 'trial_status': 'unknown',
            'model_id': str(self.model.pk),
        })

    def test_unhandled_fault_codes_error_is_logged_for_free_user(self):
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=timezone.now())
        self.client.raise_request_exception = False

        with patch('faults.views.FaultCodesListView.get', side_effect=RuntimeError('test error')):
            response = self.client.get('/api/faults/fault-codes-list/', {'model_id': self.model.pk})

        self.assertEqual(response.status_code, 500)
        log = AuditLog.objects.get(action=AuditLog.ActionChoices.FAULT_CODES_ACCESS)
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.details, {
            'source': 'list',
            'http_status': 500, 'record_count': 0, 'trial_status': 'active',
            'model_id': str(self.model.pk),
        })

    def test_fault_codes_audit_tracks_only_free_accounts_and_records_returned_count(self):
        logs = AuditLog.objects.filter(action=AuditLog.ActionChoices.FAULT_CODES_ACCESS)
        url = '/api/faults/fault-codes-list/'
        params = {'model_id': self.model.pk, 'lang': 'tr'}
        start = timezone.now()

        User.objects.filter(pk=self.user.pk).update(
            has_used_trial=True, trial_started_at=start - timedelta(days=4),
        )
        self.assertEqual(self.client.get(url, params).status_code, 403)
        self.assertEqual(logs.get().details, {
            'source': 'list',
            'http_status': 403, 'record_count': 0, 'trial_status': 'expired',
            'model_id': str(self.model.pk),
        })

        User.objects.filter(pk=self.user.pk).update(trial_started_at=start)
        self.assertEqual(self.client.get(url, params).status_code, 200)
        self.assertEqual(logs.first().details, {
            'source': 'list',
            'http_status': 200, 'record_count': 1, 'trial_status': 'active',
            'model_id': str(self.model.pk),
        })

        User.objects.filter(pk=self.user.pk).update(
            membership_status='PREMIUM', membership_expires_at=start + timedelta(days=1),
        )
        self.assertEqual(self.client.get(url, params).status_code, 200)
        self.assertEqual(logs.count(), 2)

    def test_unused_free_account_denied_without_starting_trial(self):
        self.assert_endpoints(403)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.trial_started_at)

    def test_active_trial_allowed(self):
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=timezone.now())
        self.assert_endpoints(200)
        response = self.client.get('/api/faults/search-fault-codes/', {'search': 'F01', 'lang': 'tr'})
        self.assertNotIn('PREMIUM_SECRET', str(response.data))
        self.assertEqual(response.data[0]['model_id'], self.model.pk)

    def test_expired_trial_denied(self):
        User.objects.filter(pk=self.user.pk).update(
            has_used_trial=True, trial_started_at=timezone.now() - timedelta(days=4),
        )
        self.assert_endpoints(403)

    def test_exact_trial_end_denied(self):
        now = timezone.now()
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=now - timedelta(days=3))
        with patch('accounts.permissions.timezone.now', return_value=now):
            self.assert_endpoints(403)

    def test_same_session_loses_access_when_trial_ends(self):
        start = timezone.now()
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=start)
        self.assert_endpoints(200)
        with patch('accounts.permissions.timezone.now', return_value=start + timedelta(days=3)):
            self.assert_endpoints(403)

    def test_future_start_denied(self):
        User.objects.filter(pk=self.user.pk).update(has_used_trial=True, trial_started_at=timezone.now() + timedelta(days=1))
        self.assert_endpoints(403)

    def test_active_premium_allowed(self):
        User.objects.filter(pk=self.user.pk).update(
            membership_status='PREMIUM', membership_expires_at=timezone.now() + timedelta(days=1),
        )
        self.assert_endpoints(200)

    def test_expired_premium_cannot_fall_back_to_trial(self):
        User.objects.filter(pk=self.user.pk).update(
            membership_status='PREMIUM', membership_expires_at=timezone.now() - timedelta(days=1),
            has_used_trial=True, trial_started_at=timezone.now(),
        )
        self.assert_endpoints(403)

    def test_missing_premium_expiration_denied(self):
        User.objects.filter(pk=self.user.pk).update(membership_status='PREMIUM')
        self.assert_endpoints(403)

    def test_team_uses_company_expiry(self):
        owner = User.objects.create_user(username='company-owner', email='owner@example.com')
        company = Company.objects.create(user=owner, service_name='Test', membership_expires_at=timezone.now() + timedelta(days=1))
        DefinedDevice.objects.create(user=self.user, company=company, device_id='test-device')
        User.objects.filter(pk=self.user.pk).update(membership_status='PREMIUM', membership_type='TEAM')
        self.assert_endpoints(200)
        Company.objects.filter(pk=company.pk).update(membership_expires_at=timezone.now() - timedelta(days=1))
        self.assert_endpoints(403)

    def test_staff_can_manage_content_without_subscription(self):
        User.objects.filter(pk=self.user.pk).update(is_staff=True)
        self.assert_endpoints(200)

    def test_free_information_still_public(self):
        self.client.credentials()
        for endpoint in ('category-list', 'spare-parts-definitions', 'boiler-working-principle', 'instrument-usage', 'boiler-repair-guide'):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.client.get(f'/api/faults/{endpoint}/', {'lang': 'tr'}).status_code, 200)
