from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from .models import TrialUsageIdentity, User
from .trial_access import ensure_trial


class TrialAdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username="root", email="root@example.org", password="test")
        self.client.force_login(self.admin)
        self.url = reverse("admin:accounts_trialusageidentity_changelist")
        self.user = User.objects.create_user(username="sample", email="sample@example.org", device_id="Device1")
        self.detail = reverse("admin:accounts_user_change", args=[self.user.pk])

    def test_deleted_account_matches_either_identifier(self):
        ensure_trial(self.user)
        digest = TrialUsageIdentity.objects.first().digest
        self.user.delete()
        for email, device in [("Sample@example.org", "other"), ("new@example.org", "device1")]:
            response = self.client.post(self.url, {"email": email, "device_id": device})
            self.assertContains(response, "Daha önce kullanılmış", count=1)
            self.assertContains(response, "Kullanım kaydı yok", count=1)
            self.assertContains(response, "Yok. E-posta veya cihaz")
            self.assertNotContains(response, digest)
        self.assertEqual(TrialUsageIdentity.objects.count(), 2)

    def test_incomplete_and_fresh_search_are_read_only(self):
        self.assertContains(self.client.get(self.url), "Sorgula")
        self.assertContains(self.client.post(self.url, {"device_id": "unknown"}), "Belirlenemedi")
        self.assertContains(self.client.post(self.url, {"email": "x@example.org", "device_id": "unknown"}), "E-posta ve cihaz uygun")
        self.assertContains(self.client.get(self.detail), "Var.")
        self.assertFalse(TrialUsageIdentity.objects.exists())

    def test_active_trial_and_blocked_account(self):
        ensure_trial(self.user)
        self.assertContains(self.client.get(self.detail), "Mevcut deneme devam ediyor")
        User.objects.filter(pk=self.user.pk).update(trial_started_at=None, device_id="new", email="new@example.org")
        self.assertContains(self.client.get(self.detail), "Hesap yeni denemeye uygun değil")

    def test_permissions(self):
        self.user.is_staff = True
        self.user.save()
        self.user.user_permissions.add(Permission.objects.get(codename="view_user", content_type__app_label="accounts"))
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(self.url, {"device_id": "unknown"}).status_code, 403)
        self.assertNotContains(self.client.get(self.detail), "Deneme kontrolü")
