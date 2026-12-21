from django.db import transaction
from django import forms
from .membership_checkout import apply_membership_payment, approval_preview
from django.contrib import admin
from import_export.admin import ImportExportModelAdmin
from .models import Product,  Payment, Order,OrderNotification,IbanNumber,OrderStatus
# Register your models here.

class ProductAdmin(ImportExportModelAdmin):
    list_display = ('title', 'type', 'is_active', 'is_renewal', 'price', 'discount_price', 'promotion_ends_on')
    list_filter = ('type', 'is_active', 'is_renewal')

class PaymentAdmin(ImportExportModelAdmin):
    pass

class OrderAdmin(ImportExportModelAdmin):
    pass

class OrderApprovalForm(forms.ModelForm):
    approval_years = forms.TypedChoiceField(
        label='Onaylanacak süre', choices=[(n, f'{n} yıl') for n in range(1, 6)],
        coerce=int, initial=1, required=False, help_text='Sadece ilk onayda uygulanır.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk or self.instance.membership_applied_at:
            self.fields['approval_years'].disabled = True
            self.fields['approval_years'].initial = self.instance.membership_years or 1

    def clean(self):
        data = super().clean()
        if data.get('status') == OrderStatus.COMPLETED and not self.instance.membership_applied_at:
            if not self.instance.pk:
                raise forms.ValidationError('Önce ödeme bildirimini oluşturun.')
            preview = approval_preview(self.instance)
            if preview and preview.get('error'):
                raise forms.ValidationError(preview['error'])
        return data


class OrderNotificationAdmin(admin.ModelAdmin):
    form = OrderApprovalForm
    list_display = ('order_number', 'user', 'product', 'is_renewal', 'amount', 'membership_years', 'status', 'created_at')
    list_filter = ('is_renewal', 'status')
    readonly_fields = ('is_renewal', 'amount', 'membership_applied_at', 'membership_years')

    def get_readonly_fields(self, request, obj=None):
        if obj:
            return (*self.readonly_fields, 'user', 'product', 'order_number', 'quantity')
        return self.readonly_fields

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        previous_status = None
        if change:
            previous = OrderNotification.objects.select_for_update().get(pk=obj.pk)
            previous_status = previous.status
            obj.membership_applied_at = previous.membership_applied_at
            obj.membership_years = previous.membership_years
        super().save_model(request, obj, form, change)
        if change:
            years = form.cleaned_data.get('approval_years') or 1
            apply_membership_payment(obj, previous_status, years=years, request=request)

class IbanNumberAdmin(ImportExportModelAdmin):
    pass

admin.site.register(Product, ProductAdmin)
admin.site.register(Payment, PaymentAdmin)
admin.site.register(Order, OrderAdmin)
admin.site.register(OrderNotification, OrderNotificationAdmin)
admin.site.register(IbanNumber, IbanNumberAdmin)
