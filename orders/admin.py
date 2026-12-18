from django.db import transaction
from accounts.membership_audit import membership_audit_context
from .membership_checkout import apply_membership_payment
from django.contrib import admin
from import_export.admin import ImportExportModelAdmin
from .models import Product,  Payment, Order,OrderNotification,IbanNumber
# Register your models here.

class ProductAdmin(ImportExportModelAdmin):
    list_display = ('title', 'type', 'is_active', 'is_renewal', 'price', 'discount_price', 'promotion_ends_on')
    list_filter = ('type', 'is_active', 'is_renewal')

class PaymentAdmin(ImportExportModelAdmin):
    pass

class OrderAdmin(ImportExportModelAdmin):
    pass

class OrderNotificationAdmin(admin.ModelAdmin):
    list_display = ('order_number', 'user', 'product', 'is_renewal', 'amount', 'status', 'created_at')
    list_filter = ('is_renewal', 'status')
    readonly_fields = ('is_renewal', 'amount', 'membership_applied_at')

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.amount is not None:
            return (*self.readonly_fields, 'user', 'product', 'order_number', 'quantity')
        return self.readonly_fields

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        previous_status = None
        if change:
            previous = OrderNotification.objects.select_for_update().get(pk=obj.pk)
            previous_status = previous.status
            obj.membership_applied_at = previous.membership_applied_at
        super().save_model(request, obj, form, change)
        if change:
            with membership_audit_context(request, 'order_confirmation'):
                apply_membership_payment(obj, previous_status)

class IbanNumberAdmin(ImportExportModelAdmin):
    pass

admin.site.register(Product, ProductAdmin)
admin.site.register(Payment, PaymentAdmin)
admin.site.register(Order, OrderAdmin)
admin.site.register(OrderNotification, OrderNotificationAdmin)
admin.site.register(IbanNumber, IbanNumberAdmin)
