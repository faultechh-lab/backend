from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.utils import timezone

from .models import MembershipChoices, TrialUsageIdentity
from .trial_access import is_active_trial
from .trial_identity import trial_identity_digests


class TrialLookupForm(forms.Form):
    email = forms.EmailField(label="E-posta", required=False)
    device_id = forms.CharField(label="Cihaz kimliği", required=False, max_length=50)

    def clean(self):
        data = super().clean()
        if not self.errors and not any(data.values()):
            raise forms.ValidationError("E-posta veya cihaz kimliği girin.")
        return data


def trial_report(email, device_id, account=None):
    digests = trial_identity_digests(email, device_id)
    usage = dict(TrialUsageIdentity.objects.filter(
        digest__in=digests.values()
    ).values_list("digest", "first_used_at"))
    rows = [
        (label, kind in digests, usage.get(digests.get(kind)))
        for kind, label in TrialUsageIdentity.Kind.choices
    ]
    if account and is_active_trial(account, timezone.now()):
        result = "Yok. Mevcut deneme devam ediyor."
    elif account and (account.membership_status == MembershipChoices.PREMIUM
                      or account.first_membership_date or account.renewal_count):
        result = "Yok. Premium üyelik geçmişi var."
    elif account and account.trial_started_at:
        result = "Yok. Bu hesapta deneme daha önce başladı."
    elif usage:
        result = "Yok. E-posta veya cihaz daha önce kullanılmış."
    elif account and (account.has_used_trial or account.membership_status != MembershipChoices.FREE):
        result = "Yok. Hesap yeni denemeye uygun değil."
    elif len(digests) < 2:
        result = "Belirlenemedi. Hem e-posta hem cihaz kimliği gerekli."
    elif account:
        result = "Var."
    else:
        result = "E-posta ve cihaz uygun. Hesabın üyelik geçmişi ayrıca kontrol edilir."
    return render_to_string("admin/accounts/trial_report.html", {"rows": rows, "result": result})


@admin.register(TrialUsageIdentity)
class TrialUsageIdentityAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return obj is None and request.user.has_perm("accounts.view_trialusageidentity")

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        form = TrialLookupForm(request.POST if request.method == "POST" else None)
        report = trial_report(**form.cleaned_data) if form.is_valid() else None
        return TemplateResponse(request, "admin/accounts/trial_lookup.html", {
            **self.admin_site.each_context(request),
            "opts": self.model._meta, "title": "Deneme Kullanım Geçmişi",
            "form": form, "report": report,
        })
