import uuid

from django.db import transaction
from django.db.models import Prefetch, ProtectedError, Q
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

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
    PropertySubmitForReviewSerializer,
    PropertyVerificationAdminSerializer,
    PropertyWriteSerializer,
    ProvinceSerializer,
    RentalUnitOwnerSerializer,
    RentalUnitTypeSerializer,
    RuralDistrictSerializer,
)
from .validation import validate_property_editable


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

# اکشن‌های تغییر وضعیت عمداً IsPropertyEditable ندارند: برای اقامتگاه suspended/archived
# باید جدول وضعیت‌ها (409 invalid_status_transition) تصمیم بگیرد، نه یک 403 زودهنگام.
# ویرایش محتوا (update/partial_update) همچنان زیر IsPropertyEditable است.
STATUS_ACTION_PERMISSIONS = (IsOwnerRole, IsPropertyOwner)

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
class ReferenceViewSet(viewsets.ReadOnlyModelViewSet):
    """داده‌های پایه فقط خواندنی‌اند؛ مدیریتشان از پنل ادمین انجام می‌شود."""

    permission_classes = (AllowAny,)

def parse_uuid(value, field="property"):
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise ValidationError({field: "شناسه نامعتبر است."}) from None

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
class PropertyViewSet(viewsets.ReadOnlyModelViewSet):
    """فقط اقامتگاه‌های published و فعال؛ مالک و وضعیت‌های داخلی هرگز دیده نمی‌شوند."""

    permission_classes = (AllowAny,)
    lookup_field = "public_id"
    filterset_fields = (
        "accommodation_type",
        "location__city",
        "location__city__province",
    )

    def get_queryset(self):
        queryset = Property.objects.filter(status="published").order_by("-id")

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
class MyPropertyViewSet(viewsets.ModelViewSet):
    """
    اقامتگاه‌های خودِ مالک (همه‌ی وضعیت‌ها).
    حذف ندارد (واحدها PROTECT هستند)؛ برای کنار گذاشتن اقامتگاه از وضعیت‌ها استفاده می‌شود.
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    lookup_field = "public_id"
    http_method_names = ("get", "post", "put", "patch", "head", "options")
    filterset_fields = ("status",)

    def get_queryset(self):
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

    def perform_update(self, serializer):
        instance = serializer.save()
        serializer.instance = self._fresh(instance)

    @action(detail=True, methods=["post"], url_path="submit")
    def submit(self, request, public_id=None):
        """ارسال برای بررسی ادمین (draft / rejected -> pending_review)."""
        prop = self.get_object()
        serializer = PropertySubmitForReviewSerializer(
            instance=prop, data={}, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            PropertyOwnerSerializer(
                self._fresh(prop), context=self.get_serializer_context()
            ).data
        )


class MyRentalUnitViewSet(OwnedParentMixin, viewsets.ModelViewSet):
    """
    ساخت: POST با فیلد `property` (public_id اقامتگاه).
    واحد تازه‌ساخته: اگر اقامتگاه منتشر شده باشد منتشر، وگرنه پیش‌نویس.
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    serializer_class = RentalUnitOwnerSerializer
    http_method_names = ("get", "post", "put", "patch", "delete", "head", "options")
    filterset_fields = ("status", "rental_unit_type")

    def get_queryset(self):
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


class MyPropertyImageViewSet(OwnedParentMixin, viewsets.ModelViewSet):
    """
    آپلود: multipart با فیلد `property` (public_id) یا `rental_unit` (id) — دقیقاً یکی.
    تعویض فایل مجاز نیست؛ حذف و آپلود مجدد.
    """

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    throttle_scope = "upload"  # rate comes from DEFAULT_THROTTLE_RATES["upload"]
    parser_classes = (MultiPartParser, FormParser)
    http_method_names = ("get", "post", "patch", "delete", "head", "options")
    filterset_fields = ("property_obj", "rental_unit", "is_cover")

    def get_queryset(self):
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


class MyCancellationPolicyViewSet(OwnedParentMixin, viewsets.ModelViewSet):
    """ساخت: POST با فیلد `property` (public_id). rules در ویرایش جایگزین کامل می‌شود."""

    permission_classes = (IsOwnerRole, IsPropertyOwner, IsPropertyEditable)
    parser_classes = (JSONParser,)
    serializer_class = CancellationPolicySerializer
    http_method_names = ("get", "post", "put", "patch", "delete", "head", "options")
    filterset_fields = ("is_active",)

    def get_queryset(self):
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
class AdminPropertyViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = PropertyAdminSerializer
    lookup_field = "public_id"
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
        prop = self.get_object()
        record = PropertyVerification.objects.filter(property_obj=prop).first()
        if record is None:
            raise NotFound("این اقامتگاه هنوز برای بررسی ارسال نشده است.")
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
        prop = self.get_object()
        serializer = PropertyAdminStatusSerializer(
            prop, data=request.data, partial=True, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return self._fresh_response(prop)
