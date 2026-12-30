from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User


class AdminLoginViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_superuser(
            username="admin-test",
            email="admin-test@example.com",
            password="correct-horse-battery-staple",
        )

    def test_admin_login_rejects_missing_or_invalid_password(self):
        for payload in (
            {"username": self.user.username},
            {"username": self.user.username, "password": "wrong-password"},
        ):
            response = self.client.post("/api/config/admin-login/", payload, format="json")
            self.assertIn(response.status_code, (400, 401))
            self.assertNotIn("token", response.data)

    def test_admin_login_returns_token_only_after_password_verification(self):
        response = self.client.post(
            "/api/config/admin-login/",
            {"username": self.user.username, "password": "correct-horse-battery-staple"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data.get("token"))


class UserDeviceRenewalCodeTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_superuser(
            username="renewal-admin",
            email="renewal-admin@example.com",
            password="correct-horse-battery-staple",
        )
        self.user = User.objects.create_user(
            username="renewal-user",
            email="renewal-user@example.com",
            password="user-test-password",
        )
        self.user.device_renewals_code = "4821"
        self.user.device_renewals_code_sent_at = timezone.now()
        self.user.verification_code = "1111"
        self.user.password_reset_code = "2222"
        self.user.save(
            update_fields=[
                "device_renewals_code",
                "device_renewals_code_sent_at",
                "verification_code",
                "password_reset_code",
            ]
        )

    def test_only_explicit_superuser_request_reveals_active_code(self):
        from accounts.models import AuditLog
        url = f"/api/config/user-list/{self.user.pk}/renewal-code/"
        self.client.force_authenticate(self.admin)
        rows = self.client.get("/api/config/user-list/").data
        detail = self.client.get(f"/api/config/user-list/{self.user.pk}/").data
        for row in [*rows, detail]:
            self.assertTrue(row["can_view_renewal_code"])
            for field in ("device_renewals_code", "password", "verification_code", "password_reset_code"):
                self.assertNotIn(field, row)
        response = self.client.post(url)
        self.assertEqual(response.data["code"], "4821")
        self.assertIn("no-store", response["Cache-Control"])
        audit = AuditLog.objects.get(details__event="DEVICE_RENEWAL_CODE_VIEWED")
        self.assertEqual(audit.user, self.user)
        self.assertNotIn("4821", str(audit.details))
        User.objects.filter(pk=self.user.pk).update(device_renewals_code_sent_at=timezone.now()-timedelta(hours=25))
        self.assertEqual(self.client.post(url).data["state"], "expired")
        self.assertNotIn("code", self.client.post(url).data)
        User.objects.filter(pk=self.user.pk).update(device_renewals_code=None)
        self.assertEqual(self.client.post(url).data, {"state": "missing"})

    def test_staff_cannot_reveal_codes(self):
        self.admin.is_superuser = False
        self.client.force_authenticate(self.admin)
        url = f"/api/config/user-list/{self.user.pk}/"
        self.assertFalse(self.client.get(url).data["can_view_renewal_code"])
        self.assertEqual(self.client.post(url + "renewal-code/").status_code, 403)

    def test_admin_patch_cannot_overwrite_device_renewal_code(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f"/api/config/user-list/{self.user.pk}/",
            {"device_renewals_code": "9999"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.device_renewals_code, "4821")

    def test_non_admin_cannot_access_device_renewal_code(self):
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get("/api/config/user-list/").status_code, 403)
        self.assertEqual(self.client.get(f"/api/config/user-list/{self.user.pk}/").status_code, 403)

        accounts_list = self.client.get("/api/accounts/user-list/")
        self.assertEqual(accounts_list.status_code, 200)
        for row in accounts_list.data:
            self.assertNotIn("device_renewals_code", row)
            self.assertNotIn("device_renewals_code_sent_at", row)
            self.assertNotIn("device_renewals_code_expired", row)
