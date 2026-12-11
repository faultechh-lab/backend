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

    def test_list_displays_used_identities_and_filters(self):
        ensure_trial(self.user)
        response = self.client.get(self.url)
        self.assertContains(response, "sample@example.org")
        self.assertContains(response, "Device1")
        self.assertContains(response, ">sample<")
        self.assertNotContains(response, "Sorgula")
        self.assertEqual(response.context["cl"].result_count, 2)
        response = self.client.get(self.url, {"kind__exact": "device"})
        self.assertContains(response, "Device1")
        self.assertNotContains(response, "sample@example.org")

    def test_deleted_account_is_not_attributed_to_replacement(self):
        ensure_trial(self.user)
        digest = TrialUsageIdentity.objects.first().digest
        self.user.delete()
        replacement = User.objects.create_user(username="replacement", email="sample@example.org", device_id="Device1")
        ensure_trial(replacement)
        response = self.client.get(self.url)
        self.assertContains(response, "Hesap eşleşmedi", count=2)
        self.assertNotContains(response, "replacement")
        self.assertNotContains(response, digest)
        self.assertNotContains(response, "sample@example.org")

    def test_history_permission_alone_does_not_show_user_details(self):
        ensure_trial(self.user)
        self.user.is_staff = True
        self.user.save()
        self.user.user_permissions.add(Permission.objects.get(codename="view_trialusageidentity"))
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.context["cl"].result_count, 2)
        self.assertNotContains(response, "sample@example.org")
        self.assertNotContains(response, "Device1")

    def test_empty_list_and_user_details_do_not_start_trial(self):
        self.assertEqual(self.client.get(self.url).context["cl"].result_count, 0)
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
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertNotContains(self.client.get(self.detail), "Deneme kontrolü")
