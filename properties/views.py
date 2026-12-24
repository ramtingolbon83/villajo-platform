import uuid

import django_filters
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.signals import got_request_exception
from django.db import transaction
from django.db.models import Prefetch, ProtectedError, Q
from django.http import Http404
from django.utils.log import log_response
from rest_framework import exceptions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .models import (
    AccommodationType,
    AccommodationTypeAttribute,
    Amenity,
    CancellationPolicy,
    Category,
    City,
    Country,
    County,
    District,
    Property,
    PropertyAttributeValue,
    PropertyImage,
    PropertyRule,
    PropertyVerification,
    Province,
    RentalUnit,
    RentalUnitType,
    RuralDistrict,
)
from .permission import (
    IsAdmin,
    IsOwnerRole,
    IsPropertyEditable,
    IsPropertyOwner,
)
from .serializers import (
    AccommodationTypeDetailSerializer,
    AmenitySerializer,
    CancellationPolicySerializer,
    CategoryWithAmenitiesSerializer,
    CitySerializer,
    CountrySerializer,
    CountySerializer,
    DistrictSerializer,
    PropertyAdminSerializer,
    PropertyAdminStatusSerializer,
    PropertyDetailSerializer,
    PropertyImageSerializer,
    PropertyImageWriteSerializer,
    PropertyListSerializer,
    PropertyOwnerSerializer,
    PropertyOwnerStatusSerializer,
    PropertySubmitForReviewSerializer,
    PropertyVerificationAdminSerializer,
    PropertyWriteSerializer,
    ProvinceSerializer,
    RentalUnitOwnerSerializer,
    RentalUnitTypeSerializer,
    RuralDistrictSerializer,
)
from .validation import validate_property_editable

# اکشن‌های تغییر وضعیت عمداً IsPropertyEditable ندارند: برای اقامتگاه suspended/archived
# باید جدول وضعیت‌ها (409 invalid_status_transition) تصمیم بگیرد، نه یک 403 زودهنگام.
# ویرایش محتوا (update/partial_update) همچنان زیر IsPropertyEditable است.
STATUS_ACTION_PERMISSIONS = (IsOwnerRole, IsPropertyOwner)


# ==================================================
#              Filter & pagination (D-13, D-14)
# ==================================================
class PropertiesPagination(PageNumberPagination):
    """صفحه‌بندی فهرست‌های اپ: پیش‌فرض ۲۰ و با `page_size` تا سقف ۵۰."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 50


class PropertyFilter(django_filters.FilterSet):
    """
    فیلتر و ترتیب فهرست عمومی. مقدار نامعتبر 400 می‌دهد (رفتار پیش‌فرض django-filter).

    accommodation_type, location__city, location__city__province : برابری با شناسه
    min_price / max_price : بازه‌ی قیمت هر شب
    min_guests            : حداقل ظرفیت مهمان
    ordering              : فقط published_at و nightly_price (پیشوند - برای نزولی)
    """

    min_price = django_filters.NumberFilter(
        field_name="nightly_price", lookup_expr="gte", min_value=0
    )
    max_price = django_filters.NumberFilter(
        field_name="nightly_price", lookup_expr="lte", min_value=0
    )
    min_guests = django_filters.NumberFilter(
        field_name="max_guests", lookup_expr="gte", min_value=1
    )
    ordering = django_filters.OrderingFilter(fields=("published_at", "nightly_price"))

    class Meta:
        model = Property
        fields = ("accommodation_type", "location__city", "location__city__province")

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        # `-id` همیشه آخر ترتیب می‌آید تا صفحه‌بندی پایدار بماند (بدون تکرار/جاافتادن بین صفحه‌ها)
        terms = list(queryset.query.order_by)
        if not any(str(term).lstrip("-") in {"id", "pk"} for term in terms):
            queryset = queryset.order_by(*terms, "-id")
        return queryset


# ==================================================
#                Error format (D-18)
# ==================================================
SERVER_ERROR_MESSAGE = "خطای داخلی سرور؛ لطفاً کمی بعد دوباره تلاش کنید."
VALIDATION_MESSAGE = "اطلاعات ارسالی نامعتبر است."
DEFAULT_ERROR_MESSAGE = "درخواست قابل انجام نیست."
ERROR_MESSAGES = {
    status.HTTP_400_BAD_REQUEST: "درخواست نامعتبر است.",
    status.HTTP_401_UNAUTHORIZED: "برای ادامه وارد حساب کاربری شوید.",
    status.HTTP_403_FORBIDDEN: "شما اجازه‌ی انجام این کار را ندارید.",
    status.HTTP_404_NOT_FOUND: "مورد درخواستی پیدا نشد.",
    status.HTTP_405_METHOD_NOT_ALLOWED: "این روش درخواست مجاز نیست.",
    status.HTTP_406_NOT_ACCEPTABLE: "قالب پاسخ درخواستی پشتیبانی نمی‌شود.",
    status.HTTP_409_CONFLICT: "این عملیات با وضعیت فعلی سازگار نیست.",
    status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: "نوع محتوای ارسالی پشتیبانی نمی‌شود.",
    status.HTTP_429_TOO_MANY_REQUESTS: "تعداد درخواست‌ها زیاد است؛ کمی بعد دوباره تلاش کنید.",
}
# فقط برای این وضعیت‌ها متن خودِ view/permission (فارسی) نمایش داده می‌شود؛
# پیام پیش‌فرض DRF و متن خطای parser انگلیسی است و جایش پیام ثابت فارسی می‌آید.
CUSTOM_MESSAGE_STATUSES = frozenset(
    {
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_404_NOT_FOUND,
        status.HTTP_409_CONFLICT,
    }
)


def _error_message(exc, http_status):
    detail = getattr(exc, "detail", None)
    if (
        http_status in CUSTOM_MESSAGE_STATUSES
        and isinstance(detail, str)
        and str(detail) != str(exc.default_detail)
    ):
        return str(detail)
    return ERROR_MESSAGES.get(http_status, DEFAULT_ERROR_MESSAGE)


def _unexpected_error_response(exc, context):
    """
    خطای پیش‌بینی‌نشده: پاسخ 500 با همان قالب {"code", "message"} و بدون جزئیات داخلی.
    مثل مسیر خودِ Django لاگ می‌شود (django.request) و سیگنال got_request_exception هم
    فرستاده می‌شود تا ابزارهای پایش خطا (مثل Sentry) آن را از دست ندهند.
    در حالت DEBUG همان صفحه‌ی اشکال‌زدایی Django می‌ماند.
    """
    if settings.DEBUG:
        return None
    request = context.get("request")
    response = Response(
        {"code": "server_error", "message": SERVER_ERROR_MESSAGE},
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
    log_response(
        "Internal Server Error: %s",
        getattr(request, "path", ""),
        response=response,
        request=request,
        exception=exc,
    )
    got_request_exception.send(sender=None, request=request)
    return response


def properties_exception_handler(exc, context):
    """
    همه‌ی خطاهای API اپ در قالب {"code", "message", "errors"?}: `errors` فقط برای 400 اعتبارسنجی
    (کلید = نام فیلد) و `code` برای خطای عمومی همان کد DRF است (مثلاً invalid_status_transition).
    خطای غیرمنتظره 500 با همان قالب است (_unexpected_error_response).
    """
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(
            exc.message_dict if hasattr(exc, "error_dict") else exc.messages
        )
    elif isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    if response is None:
        return _unexpected_error_response(exc, context)

    if isinstance(exc, exceptions.ValidationError):
        data = response.data
        response.data = {
            "code": "validation_error",
            "message": VALIDATION_MESSAGE,
            "errors": data if isinstance(data, dict) else {"non_field_errors": data},
        }
        return response

    code = getattr(getattr(exc, "detail", None), "code", None) or exc.default_code
    response.data = {
        "code": code,
        "message": _error_message(exc, response.status_code),
    }
    return response


class PropertiesErrorsMixin:
    """
    فقط viewهای این اپ را به قالب خطای D-18 می‌برد؛ عمداً در settings سراسری نشده تا
    قالب خطای اپ‌های دیگر (accounts و ...) تغییر نکند.
    """

    def get_exception_handler(self):
        return properties_exception_handler


# ==================================================
#                      Helpers
# ==================================================
def with_detail_relations(queryset):
    """همه‌ی رابطه‌های لازم برای جزئیات اقامتگاه؛ بدون N+1."""
    return queryset.select_related(
        "accommodation_type__parent",
        "location__city__province",
        "location__city__county",
        "verification",
    ).prefetch_related(
        "amenities__category",
        "images",
        Prefetch(
            "rules",
            queryset=PropertyRule.objects.select_related(
                "amenity", "permission", "time", "quantity"
            ),
        ),
        Prefetch(
            "cancellation_policies",
            queryset=CancellationPolicy.objects.prefetch_related("rules"),
        ),
        Prefetch(
            "attribute_values",
            queryset=PropertyAttributeValue.objects.select_related(
                "attribute_definition"
            ),
        ),
        Prefetch(
            "rental_units",
            queryset=RentalUnit.objects.select_related(
                "rental_unit_type", "property"
            ).prefetch_related("amenities__category", "images"),
        ),
    )


def lock_property(pk, **filters):
    """
    ردیف اقامتگاه را تا پایان تراکنشِ جاری قفل می‌کند (SELECT ... FOR UPDATE) و نمونه‌ی تازه برمی‌گرداند.

    قواعد استفاده (وگرنه قفل جلوی race را نمی‌گیرد):
    - داخل transaction.atomic() و به‌عنوان اولین خواندنِ آن بلوک صدا زده شود؛
    - اعتبارسنجی انتقال (is_valid) و ذخیره هم با همین نمونه و داخل همان بلوک انجام شوند؛
    - ترتیب ثابت قفل‌ها برای جلوگیری از deadlock: Property ← PropertyVerification.
    نمونه‌ی خواندن‌شده پیش از قفل (get_object) فقط برای 404 و بررسی دسترسی است.
    """
    return get_object_or_404(Property.objects.select_for_update(), pk=pk, **filters)


def parse_uuid(value, field="property"):
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise ValidationError({field: "شناسه نامعتبر است."}) from None


class OwnedParentMixin:
    """
    پیدا کردن «اقامتگاه والد» برای ساخت زیرمجموعه‌ها (واحد، تصویر، سیاست لغو).
    کلاینت فیلد `property` (public_id) را می‌فرستد و فقط اقامتگاه‌های خود مالک پذیرفته می‌شود.
    """

    def get_body(self):
        data = self.request.data
        if not hasattr(data, "get"):
            raise ValidationError("بدنه‌ی درخواست نامعتبر است.")
        return data

    def get_parent_property(self):
        raw = self.get_body().get("property")
        if not raw:
            raise ValidationError({"property": "این فیلد الزامی است."})
        prop = Property.objects.filter(
            public_id=parse_uuid(raw), owner=self.request.user
        ).first()
        if prop is None:
            raise NotFound("اقامتگاه یافت نشد.")
        validate_property_editable(prop)
        return prop


# ==================================================
#                1) Reference (public)
# ==================================================
class ReferenceViewSet(PropertiesErrorsMixin, viewsets.ReadOnlyModelViewSet):
    """داده‌های پایه فقط خواندنی‌اند؛ مدیریتشان از پنل ادمین انجام می‌شود."""

    permission_classes = (AllowAny,)


class CountryViewSet(ReferenceViewSet):
    queryset = Country.objects.order_by("name", "id")
    serializer_class = CountrySerializer
    pagination_class = None


class ProvinceViewSet(ReferenceViewSet):
    queryset = Province.objects.order_by("name", "id")
    serializer_class = ProvinceSerializer
    pagination_class = None
    filterset_fields = ("country",)


class CountyViewSet(ReferenceViewSet):
    queryset = County.objects.order_by("name", "id")
    serializer_class = CountySerializer
    pagination_class = None
    filterset_fields = ("province",)


class DistrictViewSet(ReferenceViewSet):
    queryset = District.objects.order_by("name", "id")
    serializer_class = DistrictSerializer
    filterset_fields = ("county",)


class RuralDistrictViewSet(ReferenceViewSet):
    queryset = RuralDistrict.objects.order_by("name", "id")
    serializer_class = RuralDistrictSerializer
    filterset_fields = ("district",)


class CityViewSet(ReferenceViewSet):
    queryset = City.objects.order_by("name", "id")
    serializer_class = CitySerializer
    filterset_fields = ("province", "county", "district")


class CategoryViewSet(ReferenceViewSet):
    """دسته‌بندی‌های فعال همراه با امکانات فعالشان (برای فرم و فیلتر)."""

    queryset = (
        Category.objects.filter(is_active=True)
        .prefetch_related("amenities")
        .order_by("id")
    )
    serializer_class = CategoryWithAmenitiesSerializer
    pagination_class = None


class AmenityViewSet(ReferenceViewSet):
    queryset = (
        Amenity.objects.filter(is_active=True, category__is_active=True)
        .select_related("category")
        .order_by("id")
    )
    serializer_class = AmenitySerializer
    pagination_class = None
    filterset_fields = ("category",)


class RentalUnitTypeViewSet(ReferenceViewSet):
    queryset = RentalUnitType.objects.filter(is_active=True).order_by("name", "id")
    serializer_class = RentalUnitTypeSerializer
    pagination_class = None
    filterset_fields = ("accommodation_types",)


class AccommodationTypeViewSet(ReferenceViewSet):
    """برای ساخت فرم داینامیک ثبت اقامتگاه: ویژگی‌ها و انواع واحد مجاز هر نوع."""

    queryset = (
        AccommodationType.objects.filter(is_active=True)
        .select_related("parent")
        .prefetch_related(
            "rental_unit_types",
            Prefetch(
                "attribute_configurations",
                queryset=AccommodationTypeAttribute.objects.select_related(
                    "attribute_definition"
                ),
            ),
        )
    )
    serializer_class = AccommodationTypeDetailSerializer
    pagination_class = None
    lookup_field = "code"


# ==================================================
#            2) Public properties (read-only)
# ==================================================
class PropertyViewSet(PropertiesErrorsMixin, viewsets.ReadOnlyModelViewSet):
    """
    فقط اقامتگاه‌های published و فعال؛ مالک و وضعیت‌های داخلی هرگز دیده نمی‌شوند.
    فیلتر و ترتیب طبق D-13 و صفحه‌بندی طبق D-14.
    """

    permission_classes = (AllowAny,)
    lookup_field = "public_id"
    pagination_class = PropertiesPagination
    filterset_class = PropertyFilter  # بک‌اند DjangoFilterBackend پیش‌فرض settings است

    def get_queryset(self):
        # ترتیب پیش‌فرض: جدیدترین؛ با `ordering` در PropertyFilter عوض می‌شود
        queryset = Property.objects.filter(status="published").order_by(
            "-published_at", "-id"
        )

        if self.action == "retrieve":
            return with_detail_relations(queryset)

        return queryset.select_related(
            "accommodation_type", "location__city__province"
        ).prefetch_related("images")

    def get_serializer_class(self):
        return (
            PropertyDetailSerializer
            if self.action == "retrieve"
            else PropertyListSerializer
        )


# ==================================================
#                  3) Owner (private)
# ==================================================
class MyPropertyViewSet(PropertiesErrorsMixin, viewsets.ModelViewSet):
    """
    اقامتگاه‌های خودِ مالک (همه‌ی وضعیت‌ها).
    ویرایش فقط با PATCH (D-18). حذف ندارد (D-11)؛ کنار گذاشتن اقامتگاه با اکشن `archive` است.

    اکشن‌های تغییر وضعیت (POST، بدون بدنه):
    submit  : draft / rejected -> pending_review
    pause   : published -> paused
    unpause : paused -> published
    archive : draft / rejected / paused -> archived
    انتقال نامعتبر 409 (invalid_status_transition) می‌دهد.
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    lookup_field = "public_id"
    http_method_names = ("get", "post", "patch", "head", "options")
    pagination_class = PropertiesPagination
    filterset_fields = ("status",)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # تولید schema بدون کاربر واقعی
            return Property.objects.none()
        queryset = Property.objects.filter(owner=self.request.user).order_by("-id")
        return with_detail_relations(queryset)

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return PropertyWriteSerializer
        return PropertyOwnerSerializer

    def _fresh(self, instance):
        # select_related/prefetch بعد از ذخیره کهنه است؛ نمونه‌ی تازه می‌خوانیم
        return self.get_queryset().get(pk=instance.pk)

    def perform_create(self, serializer):
        instance = serializer.save(owner=self.request.user)
        serializer.instance = self._fresh(instance)

    def update(self, request, *args, **kwargs):
        """
        ویرایش محتوا با قفل ردیف. ذخیره‌ی ویرایش کل ردیف را می‌نویسد (از جمله status)؛
        بدون قفل، تعلیق هم‌زمان ادمین با مقدار کهنه‌ی status رونویسی می‌شد.
        """
        partial = kwargs.pop("partial", False)
        prop = self.get_object()  # 404 و دسترسی روی نمونه‌ی فعلی
        with transaction.atomic():
            locked = lock_property(prop.pk, owner=request.user)
            # وضعیت ممکن است بین get_object و قفل عوض شده باشد
            self.check_object_permissions(request, locked)
            serializer = self.get_serializer(locked, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
        # خواندن تازه بعد از commit و آزاد شدن قفل (مثل _transition)؛ آن همه prefetch زیر قفل نمی‌ماند
        serializer.instance = self._fresh(instance)
        return Response(serializer.data)

    def _transition(self, serializer_class, data=None):
        """
        تغییر وضعیت با قفل ردیف: واکشیِ قفل‌شده، اعتبارسنجی انتقال و ذخیره همه داخل یک تراکنش
        و روی یک نمونه‌اند؛ پاسخ از نمونه‌ی تازه (با واحدهای منتشرشده) ساخته می‌شود.
        """
        prop = self.get_object()  # 404 و IsPropertyOwner
        with transaction.atomic():
            locked = lock_property(prop.pk, owner=self.request.user)
            serializer = serializer_class(
                instance=locked,
                data=data or {},
                context=self.get_serializer_context(),
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response(
            PropertyOwnerSerializer(
                self._fresh(prop), context=self.get_serializer_context()
            ).data
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="submit",
        permission_classes=STATUS_ACTION_PERMISSIONS,
    )
    def submit(self, request, public_id=None):
        """ارسال برای بررسی ادمین (draft / rejected -> pending_review)."""
        return self._transition(PropertySubmitForReviewSerializer)

    @action(
        detail=True,
        methods=["post"],
        url_path="pause",
        permission_classes=STATUS_ACTION_PERMISSIONS,
    )
    def pause(self, request, public_id=None):
        """توقف موقت نمایش عمومی (published -> paused)."""
        return self._transition(PropertyOwnerStatusSerializer, {"status": "paused"})

    @action(
        detail=True,
        methods=["post"],
        url_path="unpause",
        permission_classes=STATUS_ACTION_PERMISSIONS,
    )
    def unpause(self, request, public_id=None):
        """ازسرگیری انتشار (paused -> published)."""
        return self._transition(PropertyOwnerStatusSerializer, {"status": "published"})

    @action(
        detail=True,
        methods=["post"],
        url_path="archive",
        permission_classes=STATUS_ACTION_PERMISSIONS,
    )
    def archive(self, request, public_id=None):
        """بایگانی (draft / rejected / paused -> archived)؛ جایگزین حذف."""
        return self._transition(PropertyOwnerStatusSerializer, {"status": "archived"})


class MyRentalUnitViewSet(
    PropertiesErrorsMixin, OwnedParentMixin, viewsets.ModelViewSet
):
    """
    ساخت: POST با فیلد `property` (public_id اقامتگاه).
    واحد تازه‌ساخته: اگر اقامتگاه منتشر شده باشد منتشر، وگرنه پیش‌نویس.
    ویرایش فقط با PATCH (D-18).
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    serializer_class = RentalUnitOwnerSerializer
    http_method_names = ("get", "post", "patch", "delete", "head", "options")
    pagination_class = PropertiesPagination
    filterset_fields = ("status", "rental_unit_type")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # تولید schema بدون کاربر واقعی
            return RentalUnit.objects.none()
        queryset = (
            RentalUnit.objects.filter(property__owner=self.request.user)
            .select_related("rental_unit_type", "property")
            .prefetch_related("amenities__category", "images")
            .order_by("-id")
        )
        prop = self.request.query_params.get("property")
        if prop:
            queryset = queryset.filter(property__public_id=parse_uuid(prop))
        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.action == "create":
            context["property"] = self.get_parent_property()
        return context

    def perform_create(self, serializer):
        prop = serializer.context["property"]
        initial_status = "published" if prop.status == "published" else "draft"
        serializer.save(property=prop, status=initial_status)

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError(
                "این واحد دارای سوابق وابسته است و قابل حذف نیست."
            ) from None


class MyPropertyImageViewSet(
    PropertiesErrorsMixin, OwnedParentMixin, viewsets.ModelViewSet
):
    """
    آپلود: multipart با فیلد `property` (public_id) یا `rental_unit` (id) — دقیقاً یکی.
    تعویض فایل مجاز نیست؛ حذف و آپلود مجدد.
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    throttle_scope = "upload"  # rate comes from DEFAULT_THROTTLE_RATES["upload"]
    parser_classes = (MultiPartParser, FormParser)
    http_method_names = ("get", "post", "patch", "delete", "head", "options")
    pagination_class = PropertiesPagination
    filterset_fields = ("property_obj", "rental_unit", "is_cover")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # تولید schema بدون کاربر واقعی
            return PropertyImage.objects.none()
        user = self.request.user
        return (
            PropertyImage.objects.filter(
                Q(property_obj__owner=user) | Q(rental_unit__property__owner=user)
            )
            .select_related("property_obj", "rental_unit__property")
            .order_by("order", "id")
        )

    def get_serializer_class(self):
        if self.action in ("list", "retrieve"):
            return PropertyImageSerializer
        return PropertyImageWriteSerializer

    def _resolve_parent(self):
        body = self.get_body()
        prop_raw, unit_raw = body.get("property"), body.get("rental_unit")
        if bool(prop_raw) == bool(unit_raw):
            raise ValidationError(
                "دقیقاً یکی از «property» یا «rental_unit» باید ارسال شود."
            )
        if prop_raw:
            return {"property_obj": self.get_parent_property()}

        try:
            unit_id = int(unit_raw)
        except (TypeError, ValueError):
            raise ValidationError({"rental_unit": "شناسه نامعتبر است."}) from None
        unit = (
            RentalUnit.objects.filter(pk=unit_id, property__owner=self.request.user)
            .select_related("property")
            .first()
        )
        if unit is None:
            raise NotFound("واحد یافت نشد.")
        validate_property_editable(unit.property)
        return {"rental_unit": unit}

    def perform_create(self, serializer):
        serializer.save(**self._resolve_parent())

    def perform_destroy(self, instance):
        was_cover = instance.is_cover
        parent = {
            "property_obj_id": instance.property_obj_id,
            "rental_unit_id": instance.rental_unit_id,
        }
        with transaction.atomic():
            instance.delete()
            if was_cover:  # با حذف کاور، اولین تصویر باقی‌مانده کاور می‌شود
                nxt = (
                    PropertyImage.objects.filter(**parent)
                    .order_by("order", "id")
                    .first()
                )
                if nxt:
                    nxt.is_cover = True
                    nxt.save(update_fields=["is_cover"])


class MyCancellationPolicyViewSet(
    PropertiesErrorsMixin, OwnedParentMixin, viewsets.ModelViewSet
):
    """
    ساخت: POST با فیلد `property` (public_id). rules در ویرایش جایگزین کامل می‌شود.
    ویرایش فقط با PATCH (D-18).
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    parser_classes = (JSONParser,)
    serializer_class = CancellationPolicySerializer
    http_method_names = ("get", "post", "patch", "delete", "head", "options")
    pagination_class = PropertiesPagination
    filterset_fields = ("is_active",)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # تولید schema بدون کاربر واقعی
            return CancellationPolicy.objects.none()
        queryset = (
            CancellationPolicy.objects.filter(property_obj__owner=self.request.user)
            .select_related("property_obj")
            .prefetch_related("rules")
            .order_by("-id")
        )
        prop = self.request.query_params.get("property")
        if prop:
            queryset = queryset.filter(property_obj__public_id=parse_uuid(prop))
        return queryset

    def perform_create(self, serializer):
        serializer.save(property_obj=self.get_parent_property())


# ==================================================
#                  4) Admin (private)
# ==================================================
class AdminPropertyViewSet(PropertiesErrorsMixin, viewsets.ReadOnlyModelViewSet):
    """
    فهرست و جزئیات همه‌ی اقامتگاه‌ها + دو اکشن PATCH:
    verification : نتیجه‌ی بررسی (تأیید/رد با دلیل)
    set-status   : تغییر وضعیت طبق جدول مصوب
    هر دو با قفل ردیف (اول Property، بعد PropertyVerification) و با انتقال نامعتبر 409.
    """

    permission_classes = (IsAdmin,)
    serializer_class = PropertyAdminSerializer
    lookup_field = "public_id"
    pagination_class = PropertiesPagination
    filterset_fields = ("status", "owner", "accommodation_type")

    def get_queryset(self):
        return with_detail_relations(Property.objects.order_by("-id"))

    def _fresh_response(self, prop):
        fresh = self.get_queryset().get(pk=prop.pk)
        return Response(
            PropertyAdminSerializer(fresh, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["patch"], url_path="verification")
    def verification(self, request, public_id=None):
        prop = self.get_object()  # 404 و دسترسی
        with transaction.atomic():
            locked = lock_property(prop.pk)  # ۱) Property
            record = (  # ۲) PropertyVerification
                PropertyVerification.objects.select_for_update()
                .filter(property_obj=locked)
                .first()
            )
            if record is None:
                raise NotFound("این اقامتگاه هنوز برای بررسی ارسال نشده است.")
            # همان نمونه‌ی قفل‌شده؛ validate_verification_editable وضعیتِ تازه‌ی اقامتگاه را می‌بیند
            record.property_obj = locked
            serializer = PropertyVerificationAdminSerializer(
                record,
                data=request.data,
                partial=True,
                context=self.get_serializer_context(),
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return self._fresh_response(prop)

    @action(detail=True, methods=["patch"], url_path="set-status")
    def set_status(self, request, public_id=None):
        prop = self.get_object()  # 404 و دسترسی
        with transaction.atomic():
            locked = lock_property(prop.pk)
            serializer = PropertyAdminStatusSerializer(
                locked,
                data=request.data,
                partial=True,
                context=self.get_serializer_context(),
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return self._fresh_response(prop)
