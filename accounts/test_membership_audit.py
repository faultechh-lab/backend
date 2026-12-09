from datetime import timedelta
from unittest.mock import patch

from django.contrib import admin
from django.test import RequestFactory, TestCase
from django.utils import timezone

from config.serializers import OrderNotificationSerializer
from orders.models import OrderNotification, OrderStatus, Product

from .models import AuditLog, Company, MembershipChoices, User


class MembershipAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='member', email='member@example.com')
        cls.actor = User.objects.create_superuser(username='operator', email='operator@example.com')
        cls.start = timezone.now().replace(microsecond=0)
        cls.expiry = cls.start + timedelta(days=365)

    def request(self):
        request = RequestFactory().post('/')
        request.user = self.actor
        return request

    def test_activation_extension_renewal_and_unchanged_save(self):
        user = self.user
        model_admin = admin.site.get_model_admin(User)

        user.membership_status = MembershipChoices.PREMIUM
        user.membership_created_at = self.start
        user.membership_expires_at = self.expiry
        model_admin.save_model(self.request(), user, None, True)
        activation = AuditLog.objects.get(action=AuditLog.ActionChoices.PREMIUM_ACTIVATED)
        self.assertEqual(activation.user, user)
        self.assertEqual(activation.details['previous_status'], 'FREE')
        self.assertEqual(activation.details['current_status'], 'PREMIUM')
        self.assertEqual(activation.details['current_started_at'], self.start.isoformat())
        self.assertEqual(activation.details['source'], 'django_admin')
        self.assertEqual(activation.details['actor_username'], self.actor.username)

        user.membership_expires_at += timedelta(days=10)
        user.save(update_fields=['membership_expires_at'])
        extension = AuditLog.objects.get(action=AuditLog.ActionChoices.MEMBERSHIP_EXTENDED)
        self.assertEqual(extension.details['previous_expires_at'], self.expiry.isoformat())
        self.assertEqual(extension.details['current_expires_at'], user.membership_expires_at.isoformat())
        self.assertEqual(extension.details['source'], 'system')

        user.membership_created_at += timedelta(days=365)
        user.membership_expires_at += timedelta(days=365)
        user.save(update_fields=['membership_created_at', 'membership_expires_at'])
        user.save()
        user.membership_expires_at += timedelta(days=30)
        user.first_name = 'Updated'
        user.save(update_fields=['first_name'])
        self.assertEqual(AuditLog.objects.filter(user=user).count(), 3)
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.ActionChoices.MEMBERSHIP_RENEWED).exists())

    def test_company_action_is_linked_to_owner_and_actor(self):
        company = Company.objects.create(
            user=self.user, service_name='Test Service',
            membership_created_at=self.start, membership_expires_at=self.expiry,
        )
        company.membership_expires_at += timedelta(days=5)
        admin.site.get_model_admin(Company).save_model(self.request(), company, None, True)
        result = AuditLog.objects.get(action=AuditLog.ActionChoices.MEMBERSHIP_EXTENDED)
        self.assertEqual(result.user, self.user)
        self.assertEqual(result.details['entity'], 'company')
        self.assertEqual(result.details['company_id'], str(company.pk))
        self.assertEqual(result.details['company_name'], company.service_name)
        self.assertEqual(result.details['actor_id'], str(self.actor.pk))

    def test_order_confirmation_is_idempotent_and_atomic(self):
        product = Product.objects.create(title='Premium', price=100, discount_price=0)
        order = OrderNotification.objects.create(user=self.user, product=product, order_number='000001')

        def confirm():
            serializer = OrderNotificationSerializer(
                order, data={'status': OrderStatus.COMPLETED},
                partial=True, context={'request': self.request()},
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()

        with patch('accounts.membership_audit.create_audit_log', side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                confirm()
        order.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.PENDING)
        self.assertEqual(self.user.membership_status, MembershipChoices.FREE)

        confirm()
        confirm()
        audit = AuditLog.objects.get(user=self.user)
        self.assertEqual(audit.action, AuditLog.ActionChoices.PREMIUM_ACTIVATED)
        self.assertEqual(audit.details['source'], 'order_confirmation')
        self.assertEqual(audit.details['actor_username'], self.actor.username)
