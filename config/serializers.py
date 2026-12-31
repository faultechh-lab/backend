from rest_framework import serializers
from .models import OnboardModel
from accounts.models import User,Company,DefinedDevice,DeviceRenewal,MembershipHistory
from accounts.membership_audit import MembershipAuditSerializerMixin
from accounts.trial_access import TRIAL_DURATION
from accounts.membership import membership_access_ends_at
from accounts.expiry import sync_user
from .trial_report import trial_reports, can_view_matches
from django.db import transaction, models
from faults.models import (Category,Brand,Model,FaultCodes,SparePartImage,Parameter,ParameterImage,BoilerCardRepairImage,
                            BoilerCardRepair,BoilerPartImage,BoilerPart,Video,RoomTermostat,
                            RoomTermostatImage,BoilerWorkingPrinciple,InstrumentUsage,SparePartsDefinitions,
                            SparePartsDefinitionsImage,BoilerRepairGuide,BoilerBoardRepairer)


from forms.models import FormImage,Form
from news.models import News
from notifications.models import Notification
from orders.models import Product,OrderNotification, OrderStatus
from orders.membership_checkout import apply_membership_payment, approval_preview
from accounts.models import MembershipChoices,FCMPushToken
from django.utils import timezone
from datetime import timedelta

class OnboardSerializer(serializers.ModelSerializer):
    class Meta:
        model = OnboardModel
        fields ='__all__'

class UserListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        users = list(data.all() if isinstance(data, models.manager.BaseManager) else data)
        if can_view_matches(self.context):
            self.context['trial_reports'] = trial_reports(users, self.context['request'].user)
        return super().to_representation(users)


class UserSerializer(MembershipAuditSerializerMixin, serializers.ModelSerializer):
    trial_info = serializers.SerializerMethodField()
    membership_access_ends_at = serializers.SerializerMethodField()

    def get_membership_access_ends_at(self, obj):
        return obj.access_end if hasattr(obj, 'access_end') else membership_access_ends_at(obj)

    def update(self, instance, validated_data):
        expiry = validated_data.get('membership_expires_at')
        if (instance.premium_lapsed_at and instance.membership_type != 'TEAM'
                and expiry and expiry > timezone.now()):
            validated_data.setdefault('membership_status', MembershipChoices.PREMIUM)
        user = super().update(instance, validated_data)
        sync_user(user)
        return user


    def get_trial_info(self, obj):
        if obj.trial_started_at:
            return {'ends_at': (obj.trial_started_at + TRIAL_DURATION).isoformat()}
        if not obj.has_used_trial:
            return {}
        if not can_view_matches(self.context):
            return {'restricted': True}
        reports = self.context.get('trial_reports')
        if reports is None:
            reports = trial_reports([obj], self.context['request'].user)
        return reports.get(obj.pk, {})

    platform = serializers.SerializerMethodField()
    can_view_renewal_code = serializers.SerializerMethodField()

    def get_can_view_renewal_code(self, obj):
        actor = getattr(self.context.get('request'), 'user', None)
        return bool(actor and actor.is_staff and actor.is_superuser)

    class Meta:
        model = User
        list_serializer_class = UserListSerializer
        exclude =('trial_denial_reason','password','groups','user_permissions','verification_code',
        'verification_code_sent_at','device_renewals_code','device_renewals_code_sent_at','password_reset_code',
        'password_reset_code_sent_at',
        )

    def get_platform(self, obj):
        token = FCMPushToken.objects.filter(user=obj).order_by('-updated_at').first()
        return token.platform if token else None

class CompanySerializer(MembershipAuditSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = Company
        fields ='__all__'
    def validate(self, attrs):
        # Ensure provided user exists
        user = attrs.get('user')
        if Company.objects.filter(user=user).exists() and not self.instance:
            raise serializers.ValidationError({
                "detail": ("Bir Kullanıcı sadece bir şirket oluşturabilir.")
            })

        if isinstance(user, (str, int)):
            user = User.objects.filter(id=user).first()
            if not user:
                raise serializers.ValidationError({"user": _("User not found. Please check your information.")})
            attrs['user'] = user
        return attrs

    def create(self, validated_data):
        now = timezone.now()
        validated_data['membership_created_at'] = now
        validated_data['membership_expires_at'] = now + timedelta(days=365)

        return super().create(validated_data)    
    def update(self, instance, validated_data):
        user = validated_data.get('user')
        if Company.objects.filter(user=user).exclude(id=instance.id).exists():
            raise serializers.ValidationError({
                "detail": ("Bir Kullanıcı sadece bir şirket oluşturabilir.")
            })
        instance.user = validated_data.get('user', instance.user)
        instance.service_name = validated_data.get('service_name', instance.service_name)
        instance.max_users = validated_data.get('max_users', instance.max_users)
        instance.password = validated_data.get('password', instance.password)
        instance.membership_expires_at = validated_data.get('membership_expires_at', instance.membership_expires_at)
        instance.save()
        return instance

    def validate_status(self, value):
        # Normalize early so choices validation passes
        return self._normalize_status(value)

class DefinedDeviceSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    avatar = serializers.ImageField(source='user.avatar', read_only=True)
    company_name = serializers.CharField(source='company.service_name', read_only=True)

    class Meta:
        model = DefinedDevice
        fields ='__all__'

class DeviceRenewalSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    avatar = serializers.ImageField(source='user.avatar', read_only=True)
    class Meta:
        model = DeviceRenewal
        fields ='__all__'

class MembershipHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = MembershipHistory
        fields ='__all__'


#####CategorySerializer#####
class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields ='__all__'

#####BrandSerializer#####
class BrandSerializer(serializers.ModelSerializer):
    class Meta:
        model = Brand
        fields ='__all__'

#####ModelSerializer#####
class ModelSerializer(serializers.ModelSerializer):
    class Meta:
        model = Model
        fields ='__all__'

#####FaultCodesSerializer#####
class SparePartImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = SparePartImage
        fields = '__all__'


class FaultCodesSerializer(serializers.ModelSerializer):
    spare_part_images = SparePartImageSerializer(many=True, read_only=True)
    class Meta:
        model = FaultCodes
        fields ='__all__'

#####ParameterSerializer#####
class ParameterImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ParameterImage
        fields = ['id','image']

class ParameterSerializer(serializers.ModelSerializer):
    images = ParameterImageSerializer(many=True, read_only=True)
    class Meta:
        model = Parameter
        fields ='__all__'

class BoilerCardRepairImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = BoilerCardRepairImage
        fields ='__all__'

class BoilerCardRepairSerializer(serializers.ModelSerializer):
    images = BoilerCardRepairImageSerializer(many=True, read_only=True)
    class Meta:
        model = BoilerCardRepair
        fields ='__all__'

class BoilerPartImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = BoilerPartImage
        fields ='__all__'

class BoilerPartSerializer(serializers.ModelSerializer):
    images = BoilerPartImageSerializer(many=True, read_only=True, source='boiler_part_images')
    class Meta:
        model = BoilerPart
        fields = '__all__'

class VideoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Video
        fields = '__all__'

class RoomTermostatImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoomTermostatImage
        fields = '__all__'

class RoomTermostatSerializer(serializers.ModelSerializer):
    images = RoomTermostatImageSerializer(many=True,read_only=True)
    class Meta:
        model = RoomTermostat
        fields = '__all__'

class BoilerWorkingPrincipleSerializer(serializers.ModelSerializer):
    class Meta:
        model = BoilerWorkingPrinciple
        fields = '__all__'

class InstrumentUsageSerializer(serializers.ModelSerializer):
    class Meta:
        model = InstrumentUsage
        fields = '__all__'

class SparePartsDefinitionsImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = SparePartsDefinitionsImage
        fields = '__all__'

class SparePartsDefinitionsSerializer(serializers.ModelSerializer):
    images = SparePartsDefinitionsImageSerializer(many=True, read_only=True, source='spare_parts_definitions_images')
    class Meta:
        model = SparePartsDefinitions
        fields = '__all__'

class BoilerRepairGuideSerializer(serializers.ModelSerializer):
    class Meta:
        model = BoilerRepairGuide
        fields = '__all__'


class BoilerBoardRepairerSerializer(serializers.ModelSerializer):
    class Meta:
        model = BoilerBoardRepairer
        fields = '__all__'


class FormImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = FormImage
        fields = '__all__'

class FormSerializer(serializers.ModelSerializer):
    images = FormImageSerializer(many=True, read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)
    avatar = serializers.ImageField(source='user.avatar', read_only=True)
    company = serializers.CharField(source='user.company', read_only=True)
    class Meta:
        model = Form
        fields = '__all__'

class NewsSerializer(serializers.ModelSerializer):
    user = serializers.PrimaryKeyRelatedField(read_only=True)
    class Meta:
        model = News
        fields = '__all__'

class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = '__all__'

class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = '__all__'

class OrderNotificationSerializer(MembershipAuditSerializerMixin, serializers.ModelSerializer):
    membership_audit_source = 'order_confirmation'
    approval = serializers.SerializerMethodField()
    approval_years = serializers.IntegerField(min_value=1, max_value=5, required=False, write_only=True)
    expected_end_date = serializers.DateField(required=False, write_only=True)
    expected_expiry = serializers.DateTimeField(required=False, allow_null=True, write_only=True)

    def get_approval(self, obj):
        return approval_preview(obj)

    def validate(self, attrs):
        if self.instance is None and attrs.get('status') == OrderStatus.COMPLETED:
            raise serializers.ValidationError({'detail': 'Önce ödeme bildirimini oluşturun.'})
        approval_fields = {'approval_years', 'expected_expiry', 'expected_end_date'}
        if approval_fields.intersection(attrs) and attrs.get('status') != OrderStatus.COMPLETED:
            raise serializers.ValidationError({'detail': 'Süre yalnızca ödeme onayında seçilebilir.'})
        return attrs

    username = serializers.CharField(source='user.username', read_only=True)
    avatar = serializers.ImageField(source='user.avatar', read_only=True)
    company = serializers.CharField(source='user.company', read_only=True)
    user_email = serializers.EmailField(source='user.email', read_only=True)
    user_phone = serializers.CharField(source='user.phone_number', read_only=True)
    product_title = serializers.CharField(source='product.title', read_only=True)
    product_price = serializers.DecimalField(source='product.price', read_only=True,max_digits=10, decimal_places=2)
    product_discount_price = serializers.DecimalField(source='product.discount_price', read_only=True,max_digits=10, decimal_places=2)
    # Override to allow TR labels; will normalize in validate_status
    status = serializers.CharField(required=False)

    class Meta:
        model = OrderNotification
        fields = '__all__'

    def validate_status(self, value):
        labels = {
            'Bekliyor': OrderStatus.PENDING,
            'Tamamlandı': OrderStatus.COMPLETED,
            'İptal Edildi': OrderStatus.CANCELLED,
        }
        value = labels.get(value, value)
        if value not in OrderStatus.values:
            raise serializers.ValidationError('Geçersiz sipariş durumu.')
        return value

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = OrderNotification.objects.select_for_update().get(pk=instance.pk)
        if instance.amount is not None:
            for field in ('user', 'product', 'quantity', 'order_number'):
                if field in validated_data and validated_data[field] != getattr(instance, field):
                    raise serializers.ValidationError({field: 'Kayıtlı ödeme bilgisi değiştirilemez.'})

        previous_status = instance.status
        if instance.membership_applied_at and 'approval_years' in validated_data:
            if validated_data['approval_years'] != (instance.membership_years or 1):
                raise serializers.ValidationError({'detail': 'Bu ödeme daha önce farklı süreyle onaylanmış.'})
        years = validated_data.pop('approval_years', 1)
        preview = {key: validated_data.pop(key) for key in ('expected_expiry', 'expected_end_date')
                   if key in validated_data}
        instance = super().update(instance, validated_data)

        apply_membership_payment(instance, previous_status, years=years,
                                 request=self.context.get('request'), **preview)

        return instance
