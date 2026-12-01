from rest_framework import viewsets, filters, permissions
from accounts.models import AuditLog, MembershipChoices
from accounts.permissions import HasPremiumContentAccess
from accounts.trial_access import TRIAL_DURATION
from accounts.utils import create_audit_log
from django.db import DatabaseError, transaction
from django.utils import timezone
import logging
from rest_framework.exceptions import PermissionDenied
from rest_framework.views import APIView
from rest_framework.response import Response
from django.db.models import Q, Value
from django.db.models.functions import Replace
from .models import (
    Category,
    Brand,
    Model,
    FaultCodes,
    SparePartImage,
    Parameter,
    ParameterImage,
    BoilerRepairGuide,
    BoilerPart,
    SparePartsDefinitions,
    BoilerWorkingPrinciple,
    BoilerCardRepair,
    BoilerCardRepairImage,
    BoilerBoardRepairer,
    InstrumentUsage,
    Video,
    RoomTermostat,
    FavoriteBrand,
    FavoriteModel,
    FavoriteFaultCode
)
from .serializers import (
    CategorySerializer,
    BrandSerializer,
    ModelSerializer,
    FaultCodesSerializer,
    SparePartImageSerializer,
    ParameterSerializer,
    ParameterImageSerializer,
    BoilerRepairGuideSerializer,
    BoilerPartSerializer,
    SparePartsDefinitionsSerializer,
    BoilerWorkingPrincipleSerializer,
    BoilerCardRepairSerializer,
    BoilerCardRepairImageSerializer,
    BoilerBoardRepairerSerializer,
    InstrumentUsageSerializer,
    VideoSerializer,
    RoomTermostatSerializer,
    FavoriteBrandSerializer,
    FavoriteBrandCreateSerialier,
    FavoriteModelSerializer,
    FavoriteModelCreateSerialier,
    FavoriteFaultCodeSerializer,
    FavoriteFaultCodeCreateSerialier,
    SearchFaultCodesSerializer,
    TrialFaultCodeSearchSerializer,
)
from rest_framework import status
from django.utils import translation
from django.db.models import Q
from .services import clone_model_with_children, clone_brand_with_children
from .translation_cache import get_all_completed_translations
from .trial_quota import trial_model_quota
import re

from rest_framework.decorators import api_view, permission_classes


logger = logging.getLogger(__name__)


class TranslationStatusView(APIView):
    """
    Tamamlanan çevirileri döndürür.
    Frontend bu endpoint'i polling ile çağırarak çeviri tamamlanma bildirimlerini alır.
    """
    permission_classes = [permissions.IsAdminUser]
    
    def get(self, request):
        completed = get_all_completed_translations()
        return Response({
            "completed": completed,
            "count": len(completed)
        }, status=status.HTTP_200_OK)


def natural_sort_key(s):
    """
    Doğal sıralama için anahtar fonksiyonu.
    Örnek: 'F1', 'F2', 'F10' sıralamasını sağlar.
    Hem harf hem rakam içeren stringleri (örn: 'FL1', 'F1') düzgün sıralar.
    """
    if not s:
        return []
    # Sayıları ve metin parçalarını ayır
    return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]

class CategoryListView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self, request):
        categories = Category.objects.filter(active=True).order_by('main_page_order', 'name')
        serializer = CategorySerializer(categories, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([permissions.IsAdminUser])
def clone_model_view(request, pk):
    try:
        source = Model.objects.get(pk=pk)
    except Model.DoesNotExist:
        return Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)
    name_suffix = request.data.get("name_suffix", " (kopya)")
    make_inactive = bool(request.data.get("make_inactive", False))

    override_brand_id = request.data.get("override_brand_id")
    override_brand = None
    if override_brand_id:
        try:
            override_brand = Brand.objects.get(pk=override_brand_id)
        except Brand.DoesNotExist:
            return Response({"detail": "Hedef marka bulunamadı"}, status=status.HTTP_400_BAD_REQUEST)

    new_model = clone_model_with_children(source, name_suffix=name_suffix, make_inactive=make_inactive, override_brand=override_brand)
    return Response({"id": new_model.id, "name": new_model.name}, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([permissions.IsAdminUser])
def clone_brand_view(request, pk):
    try:
        source = Brand.objects.get(pk=pk)
    except Brand.DoesNotExist:
        return Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)
    name_suffix = request.data.get("name_suffix", " (kopya)")
    make_inactive = bool(request.data.get("make_inactive", False))
    new_brand = clone_brand_with_children(source, name_suffix=name_suffix, make_inactive=make_inactive)
    return Response({"id": new_brand.id, "name": new_brand.name}, status=status.HTTP_201_CREATED)


class BrandListView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self, request):
        id = request.query_params.get('category_id')
        brands = Brand.objects.filter(active=True,category_id=id).order_by('name')
        serializer = BrandSerializer(brands, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)



class ModelListView(APIView):
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    def get(self, request):
        brand_id = request.query_params.get('brand_id')
        queryset = Model.objects.filter(active=True,brand_id=brand_id).order_by('name')
        serializer = ModelSerializer(queryset, many=True, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)


class FaultCodesAccessAuditMixin:
    audit_source = 'list'

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        if response.status_code in (200, 401, 403, 429, 500):
            count = len(response.data) if response.status_code == 200 and isinstance(response.data, list) else 0
            self._audit_access(request, response.status_code, count)
        return response

    def handle_exception(self, exc):
        try:
            return super().handle_exception(exc)
        except Exception:
            self._audit_access(self.request, 500)
            raise

    def _audit_access(self, request, http_status, record_count=0):
        if request.method != 'GET':
            return

        user = request.user
        if not user.is_authenticated:
            if http_status != 401:
                return
            user = None
            trial_status = 'unknown'
        else:
            if user.is_staff or user.membership_status != MembershipChoices.FREE:
                return
            started_at = user.trial_started_at
            now = timezone.now()
            if not user.has_used_trial or not started_at:
                trial_status = 'none'
            elif now < started_at:
                trial_status = 'not_started'
            elif now < started_at + TRIAL_DURATION:
                trial_status = 'active'
            else:
                trial_status = 'expired'

        try:
            with transaction.atomic():
                create_audit_log(
                    user,
                    AuditLog.ActionChoices.FAULT_CODES_ACCESS,
                    request=request,
                    details={
                        'source': self.audit_source,
                        'http_status': http_status,
                        'record_count': record_count,
                        'trial_status': trial_status,
                        'model_id': request.query_params.get('model_id', '')[:80],
                    },
                )
        except DatabaseError:
            logger.exception('Could not record fault codes access')


class TrialFaultCodeQuotaView(APIView):
    permission_classes = [HasPremiumContentAccess]

    def get(self, request):
        quota = trial_model_quota(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT, headers=quota.headers if quota else None)


class FaultCodesListView(FaultCodesAccessAuditMixin, APIView):
    permission_classes = [HasPremiumContentAccess]

    def get(self, request):
        lang = request.GET.get("lang")
        translation.activate(lang)
        request.LANGUAGE_CODE = lang

        if request.method == 'HEAD':
            return Response(status=status.HTTP_200_OK)

        try:
            model_id = int(request.query_params.get('model_id', ''))
        except (ValueError, TypeError):
            return Response([], status=status.HTTP_200_OK)
        if model_id <= 0:
            return Response([], status=status.HTTP_200_OK)

        queryset = FaultCodes.objects.filter(active=True, model_id=model_id, model__active=True)
        records = sorted(queryset, key=lambda fault: natural_sort_key(fault.code))
        data = FaultCodesSerializer(records, many=True, context={'request': request}).data

        quota = trial_model_quota(request.user, model_id if records else None)
        if quota and not quota.allowed:
            return Response(
                {
                    'code': 'trial_model_limit_reached',
                    'detail': 'Your trial model allowance resets at midnight (Türkiye time).',
                    'remaining': quota.remaining,
                    'resets_at': quota.resets_at.isoformat(),
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
                headers=quota.headers,
            )
        return Response(data, headers=quota.headers if quota else None)



class ParameterListView(APIView):
    permission_classes = [HasPremiumContentAccess]
    def get(self, request):
        id = request.query_params.get('model_id')
        queryset = Parameter.objects.filter(active=True,model_id=id)
        serializer = ParameterSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

#kombi kart tamircileri yada kombi yedek parçacıları
class BoilerBoardRepairerView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self, request):
        queryset = BoilerBoardRepairer.objects.filter(active=True)
        serializer = BoilerBoardRepairerSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

class SparePartsDefinitionsView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self, request):
        queryset = SparePartsDefinitions.objects.filter(active=True)
        serializer = SparePartsDefinitionsSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

class BoilerWorkingPrincipleView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self, request):
        queryset = BoilerWorkingPrinciple.objects.filter(active=True)
        serializer = BoilerWorkingPrincipleSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)


#kombi kart tamirleri
class BoilerCardRepairView(APIView):
    permission_classes = [HasPremiumContentAccess]
    def get(self, request):
        id = request.query_params.get('model_id')
        queryset = BoilerCardRepair.objects.filter(active=True,model_id=id)
        serializer = BoilerCardRepairSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

#kombide kullanılan parçalar
class BoilerPartView(APIView):
    permission_classes = [HasPremiumContentAccess]
    def get(self, request):
        lang = request.GET.get("lang")
        translation.activate(lang)
        request.LANGUAGE_CODE = lang

        model_id = request.query_params.get('model_id')
        if model_id:
            queryset = BoilerPart.objects.filter(active=True, model_id=model_id)
        else:
            queryset = BoilerPart.objects.filter(active=True)

        serializer = BoilerPartSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

#kombi tamiri nasıl yapılır
class BoilerRepairGuideView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self,request):
        lang = request.GET.get("lang")
        translation.activate(lang)
        request.LANGUAGE_CODE = lang
        queryset = BoilerRepairGuide.objects.filter(active=True)
        serializer = BoilerRepairGuideSerializer(queryset,many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

class InstrumentUsageView(APIView):
    permission_classes=[permissions.IsAuthenticatedOrReadOnly]
    def get(self, request):
        queryset = InstrumentUsage.objects.filter(active=True)
        serializer = InstrumentUsageSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

class VideoListView(APIView):
    permission_classes = [HasPremiumContentAccess]
    def get(self, request):
        id= request.query_params.get('model_id')
        queryset = Video.objects.filter(active=True,model_id=id)
        serializer = VideoSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

class RoomTermostatView(APIView):
    permission_classes = [HasPremiumContentAccess]
    def get(self, request):
        id = request.query_params.get('model_id')
        queryset = RoomTermostat.objects.filter(active=True,model_id=id)
        serializer = RoomTermostatSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)

class CatalogFavoritesView(APIView):
    permission_classes = [HasPremiumContentAccess]

    def handle_exception(self, exc):
        if (
            self.request.method == 'GET'
            and isinstance(exc, PermissionDenied)
            and isinstance(exc.detail, dict)
            and exc.detail.get('code') == 'premium_required'
        ):
            return Response([], status=status.HTTP_200_OK)
        return super().handle_exception(exc)


class FavoriteBrandView(CatalogFavoritesView):
    def get(self, request):
        queryset = FavoriteBrand.objects.filter(user=request.user)
        serializer = FavoriteBrandSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)
    def post(self, request):
        serializer = FavoriteBrandCreateSerialier(data=request.data)
        if serializer.is_valid():
            serializer.save(user=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        print(serializer.errors)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    def delete(self, request):
        id = request.query_params.get('id')
        favorite_brand = FavoriteBrand.objects.get(pk=id)
        favorite_brand.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

class FavoriteModelView(CatalogFavoritesView):
    def get(self, request):
        queryset = FavoriteModel.objects.filter(user=request.user)
        serializer = FavoriteModelSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)
    def post(self, request):
        serializer = FavoriteModelCreateSerialier(data=request.data)
        if serializer.is_valid():
            serializer.save(user=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    def delete(self, request):
        id = request.query_params.get('id')
        favorite_model = FavoriteModel.objects.get(pk=id)
        favorite_model.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FavoriteFaultCodeView(APIView):
    permission_classes = [HasPremiumContentAccess]
    def get(self, request):
        lang = request.GET.get("lang")
        translation.activate(lang)
        request.LANGUAGE_CODE = lang

        queryset = FavoriteFaultCode.objects.filter(user=request.user)
        quota = trial_model_quota(request.user)
        if quota:
            queryset = queryset.filter(
                fault__active=True, fault__model__active=True, fault__model_id__in=quota.model_ids,
            )
        serializer = FavoriteFaultCodeSerializer(queryset, many=True,context={'request':request})
        return Response(serializer.data, status=status.HTTP_200_OK)
    def post(self, request):
        serializer = FavoriteFaultCodeCreateSerialier(data=request.data)
        if serializer.is_valid():
            serializer.save(user=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    def delete(self, request):
        id = request.query_params.get('id')
        favorite_fault_code = FavoriteFaultCode.objects.get(pk=id)
        favorite_fault_code.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)



class SearchFaultCodesAPIView(FaultCodesAccessAuditMixin, APIView):
    permission_classes = [HasPremiumContentAccess]
    audit_source = 'search'

    def get(self, request):
        lang = request.GET.get("lang")
        translation.activate(lang)
        request.LANGUAGE_CODE = lang
        search = request.query_params.get('search', '')
        try:
            limit = int(request.query_params.get('limit', 125))
        except Exception:
            limit = 25
        limit = max(1, min(limit, 125))

        quota = trial_model_quota(request.user)
        headers = quota.headers if quota else None
        if not search or len(search.strip()) < 2:
            return Response([], headers=headers)

        queryset = FaultCodes.objects.select_related('brand', 'model', 'category').filter(active=True)

        # 🔍 Search özelliği
        if search:
            normalized = ''.join(search.split())
            queryset = queryset.annotate(
                code_nospace=Replace('code', Value(' '), Value(''))
            ).filter(
                Q(code_nospace__icontains=normalized)
            )


        serializer_class = SearchFaultCodesSerializer
        if quota:
            queryset = queryset.filter(model__active=True)
            serializer_class = TrialFaultCodeSearchSerializer
        serializer = serializer_class(queryset.order_by('code', 'pk')[:limit], many=True, context={'request': request})
        return Response(serializer.data, headers=headers)





##### admin işlemleri #####


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.select_related("parent").all()
    serializer_class = CategorySerializer
    search_fields = ["name", "parent__name"]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params

        parent = params.get("parent", None)

        category = params.get("category",None)
        # Varsayılan: sadece root (parent'ı olmayan) kategoriler
        if category is None or str(category).strip().lower() in ("", "null", "none"):
            qs = qs.filter(parent__isnull=True)
        else:
            qs = qs.filter(parent_id=category)


        return qs.order_by('main_page_order', 'name')


class BrandViewSet(viewsets.ModelViewSet):
    queryset = Brand.objects.select_related("category").all()
    serializer_class = BrandSerializer
    search_fields = ["name", "name", "category__name"]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params

        category = params.get("category", None)

        # Kategori parametresi yoksa boş dön
        if category is None or str(category).strip().lower() in ("", "null", "none"):
            return qs.none()

        qs = qs.filter(category_id=category)


        return qs


class ModelViewSet_(viewsets.ModelViewSet):
    queryset = Model.objects.select_related("category", "brand",).all()
    serializer_class = ModelSerializer
    search_fields = ["name", "name", "category__name", "brand__name"]


class FaultCodesViewSet(viewsets.ModelViewSet):
    queryset = FaultCodes.objects.select_related( "category", "brand", "model").prefetch_related("spare_part_images").all()
    serializer_class = FaultCodesSerializer
    search_fields = [
        "code",
        "fault_description",
        "technical_solution",
        "brand__name",
        "model__name",
    ]


class SparePartImageViewSet(viewsets.ModelViewSet):
    queryset = SparePartImage.objects.select_related("error").all()
    serializer_class = SparePartImageSerializer
    search_fields = ["error__code"]


class ParameterViewSet(viewsets.ModelViewSet):
    queryset = Parameter.objects.select_related("category", "brand", "model").prefetch_related("images").all()
    serializer_class = ParameterSerializer
    search_fields = ["name", "description", "brand__name", "model__name"]


class ParameterImageViewSet(viewsets.ModelViewSet):
    queryset = ParameterImage.objects.select_related("parameter").all()
    serializer_class = ParameterImageSerializer
    search_fields = ["parameter__name"]


class BoilerRepairGuideViewSet(viewsets.ModelViewSet):
    queryset = BoilerRepairGuide.objects.all()
    serializer_class = BoilerRepairGuideSerializer
    search_fields = ["content"]


class BoilerPartViewSet(viewsets.ModelViewSet):
    queryset = BoilerPart.objects.select_related("category", "brand", "model").all()
    serializer_class = BoilerPartSerializer
    search_fields = ["name", "description", "brand__name", "model__name"]


class SparePartsDefinitionsViewSet(viewsets.ModelViewSet):
    queryset = SparePartsDefinitions.objects.select_related("category", "brand", "model").all()
    serializer_class = SparePartsDefinitionsSerializer
    search_fields = ["name", "what_is", "how_works", "which_fault", "located"]


class BoilerWorkingPrincipleViewSet(viewsets.ModelViewSet):
    queryset = BoilerWorkingPrinciple.objects.all()
    serializer_class = BoilerWorkingPrincipleSerializer
    search_fields = ["title", "description"]


class BoilerCardRepairViewSet(viewsets.ModelViewSet):
    queryset = BoilerCardRepair.objects.select_related("category", "brand", "model").prefetch_related("images").all()
    serializer_class = BoilerCardRepairSerializer
    search_fields = ["title", "description", "brand__name", "model__name"]


class BoilerCardRepairImageViewSet(viewsets.ModelViewSet):
    queryset = BoilerCardRepairImage.objects.select_related("boiler_card_repair").all()
    serializer_class = BoilerCardRepairImageSerializer
    search_fields = ["boiler_card_repair__title"]


class BoilerBoardRepairerViewSet(viewsets.ModelViewSet):
    queryset = BoilerBoardRepairer.objects.all()
    serializer_class = BoilerBoardRepairerSerializer
    search_fields = ["name", "city", "business_type"]


class InstrumentUsageViewSet(viewsets.ModelViewSet):
    queryset = InstrumentUsage.objects.all()
    serializer_class = InstrumentUsageSerializer
    search_fields = ["content"]


class VideoViewSet(viewsets.ModelViewSet):
    queryset = Video.objects.select_related("category", "brand", "model").all()
    serializer_class = VideoSerializer
    search_fields = ["title", "description", "brand__name", "model__name", "category__name"]


class RoomTermostatViewSet(viewsets.ModelViewSet):
    queryset = RoomTermostat.objects.all()
    serializer_class = RoomTermostatSerializer
    search_fields = ["title", "description"]


class FavoriteBrandViewSet(viewsets.ModelViewSet):
    queryset = FavoriteBrand.objects.select_related("user", "brand").all()
    serializer_class = FavoriteBrandSerializer
    search_fields = ["user__username", "brand__name"]


class QuickSearchView(APIView):
    permission_classes = [HasPremiumContentAccess]

    def get(self, request, *args, **kwargs):
        q = request.query_params.get("search") or request.query_params.get("q") or ""
        if not q or len(q.strip()) < 2:
            return Response({
                "categories": [],
                "brands": [],
                "models": [],
                "errors": [],
            })

        try:
            limit_cat = int(request.query_params.get("limit_categories", 5))
            limit_brand = int(request.query_params.get("limit_brands", 5))
            limit_model = int(request.query_params.get("limit_models", 5))
            limit_err = int(request.query_params.get("limit_errors", 10))
        except Exception:
            limit_cat, limit_brand, limit_model, limit_err = 5, 5, 5, 10

        # Arızalarda arama (çok alanlı)
        err_qs = Error.objects.select_related("brand", "model", "category").all().filter(
            Q(code__icontains=q)
            | Q(fault_description__icontains=q)
            | Q(technical_solution__icontains=q)
            | Q(brand__name__icontains=q)
            | Q(model__name__icontains=q)
        )[:limit_err]

        # Metne göre doğrudan eşleşenler
        cat_qs = Category.objects.filter(Q(name__icontains=q))[:limit_cat]
        brand_qs = Brand.objects.select_related("category").filter(Q(name__icontains=q))[:limit_brand]
        model_qs = Model.objects.select_related("brand", "category").filter(Q(name__icontains=q))[:limit_model]

        # Eğer sadece arıza bulunmuşsa, ilişkili kategori/marka/model'i de sonuçlara ekle
        if (not cat_qs.exists()) or (not brand_qs.exists()) or (not model_qs.exists()):
            related_brand_ids = [e.brand_id for e in err_qs if e.brand_id]
            related_model_ids = [e.model_id for e in err_qs if e.model_id]
            related_category_ids = [e.category_id for e in err_qs if e.category_id]

            if not brand_qs.exists() and related_brand_ids:
                brand_qs = Brand.objects.select_related("category").filter(id__in=set(related_brand_ids))[:limit_brand]
            if not model_qs.exists() and related_model_ids:
                model_qs = Model.objects.select_related("brand", "category").filter(id__in=set(related_model_ids))[:limit_model]
            if not cat_qs.exists() and related_category_ids:
                cat_qs = Category.objects.filter(id__in=set(related_category_ids))[:limit_cat]

        data = {
            "categories": CategorySerializer(cat_qs, many=True, context={"request": request}).data,
            "brands": BrandSerializer(brand_qs, many=True, context={"request": request}).data,
            "models": ModelSerializer(model_qs, many=True, context={"request": request}).data,
            "errors": ErrorSerializer(err_qs, many=True, context={"request": request}).data,
        }
        return Response(data)
