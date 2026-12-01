from django.contrib import admin
from django.db.models import Value
from django.utils import timezone
from django.utils.html import format_html_join
from modeltranslation.admin import TranslationAdmin
from import_export.admin import ImportExportModelAdmin
from import_export import resources, fields, widgets

from accounts.trial_access import is_active_trial
from .trial_quota import QUOTA_TIMEZONE, get_trial_model_daily_limit
from .models import (
    Category,
    Brand,
    Model,
    Parameter,
    ParameterImage,
    FaultCodes,
    SparePartImage,
    BoilerRepairGuide,
    BoilerPart,
    BoilerPartImage,
    SparePartsDefinitions,
    SparePartsDefinitionsImage,
    BoilerWorkingPrinciple,
    BoilerCardRepair,
    BoilerCardRepairImage,
    BoilerBoardRepairer,
    InstrumentUsage,
    Video,
    RoomTermostat,
    RoomTermostatImage,
    FavoriteBrand,
    FavoriteModel,
    FavoriteFaultCode,
    TrialFaultCodeDailyUsage,
    TrialModelQuotaSetting,
)


class FaultCodesResource(resources.ModelResource):
    image = fields.Field(column_name='image', attribute='image', widget=widgets.CharWidget())
    
    # Çeviri alanlarını açıkça tanımla
    code_tr = fields.Field(column_name='code_tr', attribute='code_tr')
    code_en = fields.Field(column_name='code_en', attribute='code_en')
    code_de = fields.Field(column_name='code_de', attribute='code_de')
    code_ru = fields.Field(column_name='code_ru', attribute='code_ru')
    code_es = fields.Field(column_name='code_es', attribute='code_es')
    code_it = fields.Field(column_name='code_it', attribute='code_it')
    code_fr = fields.Field(column_name='code_fr', attribute='code_fr')
    code_ar = fields.Field(column_name='code_ar', attribute='code_ar')
    
    fault_description_tr = fields.Field(column_name='fault_description_tr', attribute='fault_description_tr')
    fault_description_en = fields.Field(column_name='fault_description_en', attribute='fault_description_en')
    fault_description_de = fields.Field(column_name='fault_description_de', attribute='fault_description_de')
    fault_description_ru = fields.Field(column_name='fault_description_ru', attribute='fault_description_ru')
    fault_description_es = fields.Field(column_name='fault_description_es', attribute='fault_description_es')
    fault_description_it = fields.Field(column_name='fault_description_it', attribute='fault_description_it')
    fault_description_fr = fields.Field(column_name='fault_description_fr', attribute='fault_description_fr')
    fault_description_ar = fields.Field(column_name='fault_description_ar', attribute='fault_description_ar')

    class Meta:
        model = FaultCodes
        skip_diff = True  # Diff hesaplamayı atla (Hızlandırır)
        skip_unchanged = True  # Değişmemiş kayıtları atla
        report_skipped = False  # Atlanan kayıtları raporlama
        use_bulk = True  # Bulk insert kullan (Çok daha hızlı)
        batch_size = 500  # Her seferde 500 kayıt işle
        use_transactions = True  # Transaction kullan
        # Tüm alanları (çeviriler dahil) açıkça belirtiyoruz
        fields = (
            'id', 'category', 'brand', 'model', 'active', 'image',
            'code', 
            'code_tr', 'code_en', 'code_de', 'code_ru', 'code_es', 'code_it', 'code_fr', 'code_ar',
            'fault_description', 
            'fault_description_tr', 'fault_description_en', 'fault_description_de', 'fault_description_ru', 'fault_description_es', 'fault_description_it', 'fault_description_fr', 'fault_description_ar'
        )
        export_order = (
            'id', 'category', 'brand', 'model', 'active', 'image',
            'code', 
            'code_tr', 'code_en', 'code_de', 'code_ru', 'code_es', 'code_it', 'code_fr', 'code_ar',
            'fault_description', 
            'fault_description_tr', 'fault_description_en', 'fault_description_de', 'fault_description_ru', 'fault_description_es', 'fault_description_it', 'fault_description_fr', 'fault_description_ar'
        )


class ChildCategoryInline(admin.TabularInline):  # veya admin.StackedInline
    model = Category
    fk_name = "parent"
    extra = 1

class CategoryAdmin(ImportExportModelAdmin):
    list_display = ("id","name", "parent", "active", "children_count_display", "has_children","type", "main_page_order")
    list_editable = ("main_page_order",)
    list_filter = ("active",)
    search_fields = ("name",)
    autocomplete_fields = ("parent",)
    

    def children_count_display(self, obj):
        return obj.children.count()
    children_count_display.short_description = "Alt Kategori Sayısı"

    def has_children(self, obj):
        return obj.children.exists()
    has_children.boolean = True

class BrandAdmin(ImportExportModelAdmin):
    list_display = ("name", "category", "active")
    list_filter = ("category", "active")
    search_fields = ("name",)
    autocomplete_fields = ("category",)

class ModelAdmin_(ImportExportModelAdmin):
    list_display = ("name",'id', "category", "brand", "active")
    list_filter = ("category", "brand", "active")
    search_fields = ("name",)
    autocomplete_fields = ("category", "brand")

class SparePartImageInline(admin.TabularInline):
    model = SparePartImage
    extra = 1

class FaultCodesAdmin(ImportExportModelAdmin):
    resource_class = FaultCodesResource
    list_display = ("code", "category", "brand", "model", "active")
    list_filter = ("category", "brand", "model", "active")
    search_fields = ("code", "fault_description", "brand__name", "model__name", "category__name")
    autocomplete_fields = ("category", "brand", "model")
    inlines = [SparePartImageInline]

class ParameterImageInline(admin.TabularInline):
    model = ParameterImage
    extra = 1

class ParameterAdmin(ImportExportModelAdmin):
    list_display = ("name", "category", "brand", "model", "active")
    list_filter = ("category", "brand", "model", "active")
    search_fields = ("name", "description")
    autocomplete_fields = ("category", "brand", "model")
    inlines = [ParameterImageInline]

class BoilerCardRepairImageInline(admin.TabularInline):
    model = BoilerCardRepairImage
    extra = 1

class BoilerCardRepairAdmin(ImportExportModelAdmin):
    list_display = ("title", "category", "brand", "model", "active")
    list_filter = ("category", "brand", "model", "active")
    search_fields = ("title", "description")
    autocomplete_fields = ("category", "brand", "model")
    inlines = [BoilerCardRepairImageInline]

class BoilerRepairGuideAdmin(ImportExportModelAdmin):
    list_display = ("__str__", "active",'title')
    list_filter = ("active",)
    search_fields = ("title",)

class BoilerPartImageInline(admin.TabularInline):
    model = BoilerPartImage
    extra = 1

class BoilerPartAdmin(ImportExportModelAdmin):
    list_display = ("name", "category", "brand", "model", "active")
    list_filter = ("category", "brand", "model", "active")
    search_fields = ("name",)
    autocomplete_fields = ("category", "brand", "model")
    inlines = [BoilerPartImageInline]


class SparePartsDefinitionsImageInline(admin.TabularInline):
    model = SparePartsDefinitionsImage
    extra = 1

class SparePartsDefinitionsAdmin(ImportExportModelAdmin):
    list_display = ("name", "active")
    list_filter = ("active",)
    search_fields = ("name",)
    inlines = [SparePartsDefinitionsImageInline]

class BoilerWorkingPrincipleAdmin(ImportExportModelAdmin):
    list_display = ("title", "active")
    list_filter = ("active",)
    search_fields = ("title", "description")

class BoilerBoardRepairerAdmin(ImportExportModelAdmin):
    list_display = ("name", "business_type", "city", "phone_number", "active")
    list_filter = ("business_type", "city", "active")
    search_fields = ("name", "address", "phone_number", "email", "website")

class InstrumentUsageAdmin(ImportExportModelAdmin):
    list_display = ("__str__", "active")
    list_filter = ("active",)
    search_fields = ("content",)

class VideoAdmin(ImportExportModelAdmin):
    list_display = ("title", "category", "brand", "model", "active")
    list_filter = ("category", "brand", "model", "active")
    search_fields = ("title", "description")
    autocomplete_fields = ("category", "brand", "model")

class RoomTermostatImageInline(admin.TabularInline):
    model = RoomTermostatImage
    extra = 1

    
class RoomTermostatAdmin(ImportExportModelAdmin):
    list_display = ("title", "active")
    list_filter = ("active",)
    search_fields = ("title", "description")
    inlines = [RoomTermostatImageInline]

class FavoriteBrandAdmin(ImportExportModelAdmin):
    list_display = ("user", "brand")
    list_filter = ("user", "brand")
    search_fields = ("user__username", "brand__name")
    

class FavoriteModelAdmin(ImportExportModelAdmin):
    list_display = ("user", "model")
    list_filter = ("user", "model")
    search_fields = ("user__username", "model__name")

class FavoriteFaultCodeAdmin(ImportExportModelAdmin):
    list_display = ("user", "fault")
    list_filter = ("user", "fault")
    search_fields = ("user__username", "fault__code")
    


admin.site.register(Category, CategoryAdmin)
admin.site.register(Brand, BrandAdmin)
admin.site.register(Model, ModelAdmin_)
admin.site.register(FaultCodes, FaultCodesAdmin)
admin.site.register(Parameter, ParameterAdmin)
admin.site.register(BoilerRepairGuide, BoilerRepairGuideAdmin)
admin.site.register(BoilerPart, BoilerPartAdmin)
admin.site.register(SparePartsDefinitions, SparePartsDefinitionsAdmin)
admin.site.register(BoilerWorkingPrinciple, BoilerWorkingPrincipleAdmin)
admin.site.register(BoilerCardRepair, BoilerCardRepairAdmin)
admin.site.register(BoilerBoardRepairer, BoilerBoardRepairerAdmin)
admin.site.register(InstrumentUsage, InstrumentUsageAdmin)
admin.site.register(Video, VideoAdmin)
admin.site.register(RoomTermostat, RoomTermostatAdmin)
admin.site.register(FavoriteBrand, FavoriteBrandAdmin)
admin.site.register(FavoriteModel, FavoriteModelAdmin)
admin.site.register(FavoriteFaultCode, FavoriteFaultCodeAdmin)



@admin.register(TrialModelQuotaSetting)
class TrialModelQuotaSettingAdmin(admin.ModelAdmin):
    fields = ('daily_model_limit',)
    list_display = ('__str__', 'daily_model_limit')

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not self.model.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False



@admin.register(TrialFaultCodeDailyUsage)
class TrialFaultCodeDailyUsageAdmin(admin.ModelAdmin):
    list_display = ('user', 'user_email', 'day', 'used_models', 'remaining_today')
    list_select_related = ('user',)
    search_fields = ('user__username', 'user__email')
    list_filter = ('day',)
    date_hierarchy = 'day'
    ordering = ('-day', '-pk')
    fields = ('user', 'user_email', 'day', 'used_models', 'remaining_today', 'opened_models')
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            quota_limit=Value(get_trial_model_daily_limit()),
            quota_checked_at=Value(timezone.now()),
        )

    @admin.display(description='E-posta', ordering='user__email')
    def user_email(self, obj):
        return obj.user.email

    @admin.display(description='Kullanılan model')
    def used_models(self, obj):
        return len(obj.model_ids)

    @admin.display(description='Bugün kalan')
    def remaining_today(self, obj):
        now = obj.quota_checked_at
        if obj.day != timezone.localdate(now, QUOTA_TIMEZONE) or not is_active_trial(obj.user, now):
            return None
        return max(0, obj.quota_limit - self.used_models(obj))

    @admin.display(description='Açılan modeller')
    def opened_models(self, obj):
        models_by_id = Model.objects.select_related('brand').in_bulk(obj.model_ids)

        def label(model_id):
            model = models_by_id.get(model_id)
            if model is None:
                return f'Model #{model_id} (kaldırılmış)'
            return f'{model.brand.name} · {model.name}' if model.brand else model.name

        return format_html_join('', '<div>{}</div>', ((label(model_id),) for model_id in obj.model_ids))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
