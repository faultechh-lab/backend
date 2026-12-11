from django.contrib import admin
from django.contrib.admin.views.main import ChangeList
from django.template.loader import render_to_string
from django.utils import timezone

from .models import MembershipChoices, TrialUsageIdentity, User
from .trial_access import is_active_trial
from .trial_identity import trial_identity_digests


def trial_report(email, device_id, account):
    digests = trial_identity_digests(email, device_id)
    usage = dict(TrialUsageIdentity.objects.filter(
        digest__in=digests.values()
    ).values_list("digest", "first_used_at"))
    rows = [
        (label, kind in digests, usage.get(digests.get(kind)))
        for kind, label in TrialUsageIdentity.Kind.choices
    ]
    if is_active_trial(account, timezone.now()):
        result = "Yok. Mevcut deneme devam ediyor."
    elif (account.membership_status == MembershipChoices.PREMIUM
                      or account.first_membership_date or account.renewal_count):
        result = "Yok. Premium üyelik geçmişi var."
    elif account.trial_started_at:
        result = "Yok. Bu hesapta deneme daha önce başladı."
    elif usage:
        result = "Yok. E-posta veya cihaz daha önce kullanılmış."
    elif (account.has_used_trial or account.membership_status != MembershipChoices.FREE):
        result = "Yok. Hesap yeni denemeye uygun değil."
    elif len(digests) < 2:
        result = "Belirlenemedi. Hem e-posta hem cihaz kimliği gerekli."
    else:
        result = "Var."
    return render_to_string("admin/accounts/trial_report.html", {"rows": rows, "result": result})


class TrialHistoryList(ChangeList):
    def get_results(self, request):
        super().get_results(request)
        if not request.user.has_perm("accounts.view_user"):
            return

        # Match only the original trial, never a later account reusing its email.
        records = {(row.first_used_at, row.digest): row for row in self.result_list}
        accounts = User.objects.filter(
            trial_started_at__in={date for date, _ in records}
        ).values_list("trial_started_at", "username", "email", "device_id")
        for started_at, username, email, device in accounts:
            for kind, digest in trial_identity_digests(email, device).items():
                row = records.get((started_at, digest))
                if row is not None and row.kind == kind:
                    row.trial_username = username
                    row.trial_value = email if kind == "email" else device


@admin.register(TrialUsageIdentity)
class TrialUsageIdentityAdmin(admin.ModelAdmin):
    change_list_template = "admin/accounts/trial_lookup.html"
    list_display = ("first_use", "username", "identity_type", "identity_value")
    list_display_links = None
    list_filter = ("kind", "first_used_at")
    ordering = ("-first_used_at", "-pk")
    list_per_page = 50
    actions = None

    def get_changelist(self, request, **kwargs):
        return TrialHistoryList

    def get_list_display(self, request):
        if not request.user.has_perm("accounts.view_user"):
            return ("first_use", "identity_type")
        return self.list_display

    @admin.display(description="İlk kullanım", ordering="first_used_at")
    def first_use(self, obj):
        return obj.first_used_at

    @admin.display(description="Kullanıcı adı")
    def username(self, obj):
        return getattr(obj, "trial_username", "Hesap eşleşmedi")

    @admin.display(description="Kayıt türü", ordering="kind")
    def identity_type(self, obj):
        return obj.get_kind_display()

    @admin.display(description="E-posta / Cihaz kimliği")
    def identity_value(self, obj):
        return getattr(obj, "trial_value", "—")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return obj is None and request.user.has_perm("accounts.view_trialusageidentity")
