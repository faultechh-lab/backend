from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from notifications.models import Notification
from .models import Form


class FormReplyTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user(username='owner', email='owner@example.com')
        self.other = users.create_user(username='other', email='other@example.com')
        self.admin = users.create_user(username='admin', email='admin@example.com', is_staff=True)
        self.form = Form.objects.create(user=self.owner, title='Bakım', message='Bir sorum var')
        self.reply_url = reverse('admin-form-reply', args=[self.form.pk])
        self.detail_url = reverse('form-my-detail', args=[self.form.pk])
        self.client = APIClient()

    @patch('config.views.UserNotificationPush')
    def test_admin_reply_notifies_owner_once_and_is_private(self, push):
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(self.reply_url, {'reply': 'Yetkisiz'}).status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(self.reply_url, {'reply': '   '}).status_code, 400)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                self.assertEqual(self.client.post(self.reply_url, {'reply': 'Yanıt metni'}).status_code, 200)
        notification = Notification.objects.get(user=self.owner)
        push.return_value.send.assert_called_once_with(
            notification, {'kind': 'form_reply', 'form_id': str(self.form.pk)},
        )

        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self.detail_url).data['reply'], 'Yanıt metni')
        self.assertEqual(self.client.get('/api/forms/forms/my/').data['results'][0]['reply'], 'Yanıt metni')
        self.assertFalse(self.client.get(self.detail_url).data['verified'])
        self.form.verified = True
        self.form.save(update_fields=['verified'])
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        self.assertNotIn('reply', self.client.get('/api/forms/forms/').data['results'][0])
        self.assertEqual(self.client.delete(reverse('notification-delete', args=[notification.pk])).status_code, 404)
