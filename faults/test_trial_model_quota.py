from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.db.models import QuerySet
from django.test import Client, TestCase
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import AuditLog, User
from .models import Brand, Category, FaultCodes, FavoriteFaultCode, Model, TrialFaultCodeDailyUsage, TrialModelQuotaSetting


class TrialModelQuotaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.now = datetime(2026, 12, 1, 23, 55, tzinfo=ZoneInfo('Europe/Istanbul'))
        cls.user = User.objects.create_user(
            username='quota-test', email='quota@example.com', has_used_trial=True,
            trial_started_at=cls.now - timedelta(days=1),
        )
        cls.token = Token.objects.create(user=cls.user)
        cls.category = Category.objects.create(name='Category', type='Arıza Kodu')
        cls.brand = Brand.objects.create(name='Brand', category=cls.category)
        cls.models = [
            Model.objects.create(name=f'Model {index}', brand=cls.brand, category=cls.category)
            for index in range(21)
        ]
        cls.faults = [
            FaultCodes.objects.create(
                model=model, brand=cls.brand, category=cls.category, code='F01',
                fault_description=f'Protected description {model.id}',
            )
            for model in cls.models
        ]

    def setUp(self):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')

    def open_model(self, model):
        return self.client.get('/api/faults/fault-codes-list/', {'model_id': model.pk, 'lang': 'tr'})

    @patch('faults.trial_quota.timezone.now')
    def test_distinct_models_limit_repeat_and_midnight_reset(self, now):
        now.return_value = self.now
        for index, model in enumerate(self.models[:-1]):
            response = self.open_model(model)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['X-Trial-Model-Remaining'], str(19 - index))

        second_device = APIClient()
        second_device.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')
        blocked = second_device.get(
            '/api/faults/fault-codes-list/', {'model_id': self.models[-1].pk, 'lang': 'tr'},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.data['code'], 'trial_model_limit_reached')
        self.assertEqual(blocked.data['resets_at'], '2026-12-02T00:00:00+03:00')
        self.assertNotIn('Protected description', str(blocked.data))
        self.assertEqual(self.open_model(self.models[0]).status_code, 200)
        self.assertEqual(len(TrialFaultCodeDailyUsage.objects.get().model_ids), 20)
        self.assertTrue(AuditLog.objects.filter(details__http_status=429).exists())

        now.return_value = self.now + timedelta(minutes=5)
        response = self.open_model(self.models[-1])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-Trial-Model-Remaining'], '19')
        self.assertEqual(TrialFaultCodeDailyUsage.objects.count(), 2)

    @patch('faults.trial_quota.timezone.now')
    def test_previews_and_favorites_do_not_bypass_or_spend_quota(self, now):
        now.return_value = self.now
        FavoriteFaultCode.objects.create(user=self.user, fault=self.faults[0])
        FavoriteFaultCode.objects.create(user=self.user, fault=self.faults[1])
        search_url = '/api/faults/search-fault-codes/'
        favorites_url = '/api/faults/favorite-fault-code/'
        quota_url = '/api/faults/trial-model-quota/'
        response = self.client.get(quota_url)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response['X-Trial-Model-Remaining'], '20')
        self.assertEqual(self.client.get(favorites_url).data, [])
        results = self.client.get(search_url, {'search': 'F01', 'lang': 'tr'}).data
        self.assertEqual(len(results), 21)
        self.assertTrue(all(item['model_preview'] for item in results))
        self.assertTrue(all('fault_description' not in item and 'image' not in item for item in results))
        self.assertFalse(TrialFaultCodeDailyUsage.objects.exists())
        self.assertEqual(self.client.head('/api/faults/fault-codes-list/', {'model_id': self.models[0].pk}).status_code, 200)
        empty_model = Model.objects.create(name='Empty', brand=self.brand, category=self.category)
        self.assertEqual(self.open_model(empty_model).data, [])
        self.assertFalse(TrialFaultCodeDailyUsage.objects.exists())

        self.assertEqual(self.open_model(self.models[0]).status_code, 200)
        favorites = self.client.get(favorites_url).data
        self.assertEqual(len(favorites), 1)
        self.assertEqual(favorites[0]['fault']['id'], self.faults[0].pk)

    @patch('faults.trial_quota.timezone.now')
    def test_paid_accounts_bypass_quota_and_expired_trial_is_denied(self, now):
        now.return_value = self.now + timedelta(days=2)
        self.assertEqual(self.open_model(self.models[0]).status_code, 403)

        User.objects.filter(pk=self.user.pk).update(
            membership_status='PREMIUM', membership_expires_at=now.return_value + timedelta(days=1),
        )
        for model in self.models:
            response = self.open_model(model)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('X-Trial-Model-Remaining', response)
        self.assertFalse(TrialFaultCodeDailyUsage.objects.exists())


    @patch('faults.trial_quota.timezone.now')
    def test_concurrent_model_claim_does_not_exceed_limit(self, now):
        now.return_value = self.now
        TrialModelQuotaSetting.objects.filter(pk=1).update(daily_model_limit=1)
        update = QuerySet.update

        def claim_after_other_device(queryset, **kwargs):
            if queryset.model is TrialFaultCodeDailyUsage:
                update(queryset, model_ids=[self.models[1].pk], revision=1)
            return update(queryset, **kwargs)

        with patch.object(QuerySet, 'update', autospec=True, side_effect=claim_after_other_device):
            self.assertEqual(self.open_model(self.models[0]).status_code, 429)
        self.assertEqual(self.open_model(self.models[1]).status_code, 200)
        self.assertEqual(TrialFaultCodeDailyUsage.objects.get().model_ids, [self.models[1].pk])


    @patch('faults.trial_quota.timezone.now')
    def test_admin_changes_limit_without_resetting_usage(self, now):
        now.return_value = self.now
        self.assertEqual(TrialModelQuotaSetting.objects.get(pk=1).daily_model_limit, 20)
        self.assertEqual(self.open_model(self.models[0])['X-Trial-Model-Remaining'], '19')

        admin_user = User.objects.create_superuser(
            username='quota-admin', email='quota-admin@example.com', password='test-admin-password',
        )
        admin = Client()
        admin.force_login(admin_user)
        path = reverse('admin:faults_trialmodelquotasetting_change', args=[1])
        response = admin.post(path, {'daily_model_limit': 0, '_save': 'Save'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('daily_model_limit', response.context['adminform'].form.errors)
        self.assertEqual(TrialModelQuotaSetting.objects.get(pk=1).daily_model_limit, 20)

        response = admin.post(path, {'daily_model_limit': 1, '_save': 'Save'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.open_model(self.models[0]).status_code, 200)
        self.assertEqual(self.open_model(self.models[1]).status_code, 429)

        response = admin.post(path, {'daily_model_limit': 30, '_save': 'Save'})
        self.assertEqual(response.status_code, 302)
        metadata = self.client.get('/api/faults/trial-model-quota/')
        self.assertEqual(metadata['X-Trial-Model-Limit'], '30')
        self.assertEqual(metadata['X-Trial-Model-Remaining'], '29')
        self.assertEqual(self.open_model(self.models[1])['X-Trial-Model-Remaining'], '28')


    @patch('faults.trial_quota.timezone.now')
    def test_admin_can_search_and_read_daily_model_usage(self, now):
        now.return_value = self.now
        self.assertEqual(self.open_model(self.models[0]).status_code, 200)
        current = TrialFaultCodeDailyUsage.objects.get(user=self.user)
        past = TrialFaultCodeDailyUsage.objects.create(
            user=self.user, day=current.day - timedelta(days=1), model_ids=[self.models[1].pk],
        )
        other_user = User.objects.create_user(username='other-quota-user', email='other@example.com')
        TrialFaultCodeDailyUsage.objects.create(user=other_user, day=current.day, model_ids=[self.models[2].pk])

        admin_user = User.objects.create_superuser(
            username='usage-admin', email='usage-admin@example.com', password='test-admin-password',
        )
        admin = Client()
        admin.force_login(admin_user)
        changelist = reverse('admin:faults_trialfaultcodedailyusage_changelist')
        for search in (self.user.username, self.user.email):
            response = admin.get(changelist, {'q': search})
            self.assertEqual(response.status_code, 200)
            table = response.context['cl']
            self.assertEqual([obj.pk for obj in table.result_list], [current.pk, past.pk])
            self.assertEqual(table.model_admin.used_models(table.result_list[0]), 1)
            self.assertEqual(table.model_admin.remaining_today(table.result_list[0]), 19)
            self.assertIsNone(table.model_admin.remaining_today(table.result_list[1]))

        detail = reverse('admin:faults_trialfaultcodedailyusage_change', args=[current.pk])
        self.assertContains(admin.get(detail), f'{self.brand.name} · {self.models[0].name}')
        self.assertEqual(admin.post(detail, {'day': '2025-01-01', '_save': 'Save'}).status_code, 403)
        add = reverse('admin:faults_trialfaultcodedailyusage_add')
        delete = reverse('admin:faults_trialfaultcodedailyusage_delete', args=[current.pk])
        self.assertEqual(admin.get(add).status_code, 403)
        self.assertEqual(admin.get(delete).status_code, 403)
        current.refresh_from_db()
        self.assertEqual(current.model_ids, [self.models[0].pk])
