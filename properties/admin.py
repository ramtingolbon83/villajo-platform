# properties/admin.py
from django import forms
from django.contrib import admin
from django.utils.html import format_html
from jalali_date.admin import ModelAdminJalaliMixin
from unfold.admin import ModelAdmin, StackedInline

from .models import (
    AccommodationType,
    AccommodationTypeAttribute,
    Amenity,
    AttributeDefinition,
    CancellationPolicy,
    CancellationRule,
    Category,
    City,
    Country,
    County,
    District,
    PermissionRule,
    Property,
    PropertyAttributeValue,
    PropertyImage,
    PropertyLocation,
    PropertyPriceHistory,
    PropertyRule,
    PropertyVerification,
    Province,
    QuantityRule,
    RentalUnit,
    RentalUnitType,
    RuralDistrict,
    TimeRule,
)
from .validation import get_price_change


# ---------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------
class PropertyImageAdminForm(forms.ModelForm):
    """فایل تصویرِ رکورد موجود قابل جایگزینی نیست (فایل قبلی روی دیسک یتیم می‌شد).

    برای تغییر تصویر: رکورد حذف و تصویر جدید آپلود می‌شود؛ سیگنال `post_delete`
    فایل قدیمی را پاک می‌کند (D-15).
    """

    class Meta:
        model = PropertyImage
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and "image" in self.fields:
            self.fields["image"].disabled = True


class PriceHistoryAdminMixin:
    """تغییر `nightly_price` از پنل ادمین هم مثل API در `PropertyPriceHistory` ثبت می‌شود.

    `changeform_view` ادمین خودش داخل `transaction.atomic` است؛ پس ثبت تاریخچه با
    ذخیره‌ی خود شیء یک‌جا commit یا rollback می‌شود. مقدار قبلی از دیتابیس (با قفل
    ردیف) خوانده می‌شود، چون `obj` در این نقطه قبلاً مقدار جدید فرم را گرفته است.
    """

    history_parent_field = None  # "property" یا "rental_unit"

    def save_model(self, request, obj, form, change):
        price_change = None
        if change and "nightly_price" in form.changed_data:
            current = type(obj).objects.select_for_update().get(pk=obj.pk)
            price_change = get_price_change(
                current, {"nightly_price": obj.nightly_price}
            )
        super().save_model(request, obj, form, change)
        if price_change:
            PropertyPriceHistory.objects.create(
                **{self.history_parent_field: obj},
                changed_by=request.user,
                **price_change,
            )


# ---------------------------------------------------------------------
# Inlines
# ---------------------------------------------------------------------
class PropertyImageInline(admin.TabularInline):
    model = PropertyImage

    form = PropertyImageAdminForm

    extra = 0
    fields = ("image_preview", "image", "alt_text", "is_cover", "order")
    readonly_fields = ("image_preview",)
    verbose_name = "تصویر"
    verbose_name_plural = "تصاویر"

    @admin.display(description="پیش‌نمایش")
    def image_preview(self, obj):
        if obj.pk and obj.image:
            return format_html(
                '<img src="{}" style="width: 80px; height: 80px; '
                'object-fit: cover; border-radius: 6px;" />',
                obj.image.url,
            )
        return "—"


class CancellationRuleInline(admin.TabularInline):
    model = CancellationRule
    extra = 0
    fields = (
        "priority",
        "hours_before_checkin",
        "hours_before_checkin_max",
        "refund_percentage",
        "charge_first_night",
        "note",
    )
    ordering = ("priority",)
    verbose_name = "قانون لغو"
    verbose_name_plural = "قوانین لغو"


class PropertyVerificationInline(StackedInline):
    """فقط `admin_note` از ادمین قابل ویرایش است.

    تغییر وضعیت تأیید/رد (و قفلِ ردیف و جدول انتقال) فقط از طریق API انجام می‌شود
    (`AdminPropertyViewSet.verification`)؛ ساخت رکورد هم با `_reset_verification` است.
    """

    model = PropertyVerification
    max_num = 1
    can_delete = False
    extra = 0

    fields = (
        "status",
        "verified_at",
        "verified_by",
        "rejection_reason",
        "admin_note",
        "created_at",
        "updated_at",
    )
    readonly_fields = (
        "status",
        "verified_at",
        "verified_by",
        "rejection_reason",
        "created_at",
        "updated_at",
    )

    readonly_fields = ("created_at", "updated_at")


    def has_add_permission(self, request, obj=None):
        return False


class PropertyLocationInline(StackedInline):
    model = PropertyLocation
    max_num = 1
    extra = 0
    autocomplete_fields = ("city",)


class PropertyRuleInline(admin.TabularInline):
    model = PropertyRule
    extra = 0
    autocomplete_fields = ("amenity",)


class PermissionRuleInline(StackedInline):
    model = PermissionRule
    max_num = 1
    extra = 0


class TimeRuleInline(StackedInline):
    model = TimeRule
    max_num = 1
    extra = 0


class QuantityRuleInline(StackedInline):
    model = QuantityRule
    max_num = 1
    extra = 0


class AccommodationTypeAttributeInline(admin.TabularInline):
    model = AccommodationTypeAttribute
    extra = 0
    autocomplete_fields = ("attribute_definition",)
    fields = ("attribute_definition", "is_required", "required_from", "sort_order")



class PropertyAttributeValueInline(admin.TabularInline):
    model = PropertyAttributeValue
    extra = 0
    autocomplete_fields = ("attribute_definition",)
    fields = (
        "attribute_definition",
        "integer_value",
        "decimal_value",
        "text_value",
        "boolean_value",
    )





class PropertyAttributeValueInline(admin.TabularInline):
    model = PropertyAttributeValue
    extra = 0
    autocomplete_fields = ("attribute_definition",)
    fields = (
        "attribute_definition",
        "integer_value",
        "decimal_value",
        "text_value",
        "boolean_value",
    )



# ---------------------------------------------------------------------
# Accommodation types and units
# ---------------------------------------------------------------------
@admin.register(AccommodationType)
class AccommodationTypeAdmin(ModelAdmin):
    list_display = ("name", "name_en", "code", "parent", "sort_order", "is_active")
    list_display_links = ("name",)
    list_editable = ("sort_order", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "name_en", "code")
    autocomplete_fields = ("parent",)
    list_select_related = ("parent",)
    readonly_fields = ("created_at", "updated_at")
    inlines = (AccommodationTypeAttributeInline,)
    fieldsets = (
        (
            "اطلاعات نوع اقامتگاه",
            {"fields": ("name", "name_en", "code", "description")},
        ),
        (
            "ساختار و نمایش",
            {"fields": ("parent", "sort_order", "is_active")},
        ),
        ("تاریخ‌ها", {"fields": ("created_at", "updated_at")}),
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj:
            fields.append("code")
        return tuple(fields)


@admin.register(RentalUnitType)
class RentalUnitTypeAdmin(ModelAdmin):
    list_display = ("name", "name_en", "code", "is_active")
    list_display_links = ("name",)
    list_filter = ("is_active", "accommodation_types")
    search_fields = ("name", "name_en", "code")
    filter_horizontal = ("accommodation_types",)
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        (
            "اطلاعات نوع واحد",
            {"fields": ("name", "name_en", "code", "description")},
        ),
        ("انواع اقامتگاه مجاز", {"fields": ("accommodation_types",)}),
        ("وضعیت و تاریخ‌ها", {"fields": ("is_active", "created_at", "updated_at")}),
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj:
            fields.append("code")
        return tuple(fields)


@admin.register(RentalUnit)

class RentalUnitAdmin(PriceHistoryAdminMixin, ModelAdmin):
    history_parent_field = "rental_unit"

class RentalUnitAdmin(ModelAdmin):

    list_display = (
        "title",
        "property",
        "rental_unit_type",
        "status",
        "max_guests",
        "nightly_price",
    )
    list_filter = ("status", "rental_unit_type")
    search_fields = ("title", "code", "property__title", "slug")
    autocomplete_fields = ("property", "rental_unit_type")
    filter_horizontal = ("amenities",)
    list_select_related = ("property", "rental_unit_type")
    readonly_fields = ("created_at", "updated_at")
    inlines = (PropertyImageInline,)
    fieldsets = (
        (
            "اطلاعات واحد",
            {
                "fields": (
                    "property",
                    "rental_unit_type",
                    "title",
                    "code",
                    "slug",
                    "description",
                )
            },
        ),
        (
            "ظرفیت و مشخصات",
            {
                "fields": (
                    "max_guests",
                    "bathrooms",
                    "toilets",
                    "building_area",
                    "floor",
                )
            },
        ),
        ("قیمت و امکانات", {"fields": ("nightly_price", "amenities")}),
        ("وضعیت", {"fields": ("status",)}),
        ("تاریخ‌ها", {"fields": ("created_at", "updated_at")}),
    )


# ---------------------------------------------------------------------
# Property
# ---------------------------------------------------------------------
@admin.register(Property)
class PropertyAdmin(PriceHistoryAdminMixin, ModelAdminJalaliMixin, ModelAdmin):
    history_parent_field = "property"
    filter_horizontal = ("amenities",)
    raw_id_fields = ("owner",)
    list_select_related = ("owner", "accommodation_type")
    inlines = (
        PropertyRuleInline,
        PropertyVerificationInline,
        PropertyLocationInline,
        PropertyImageInline,
        PropertyAttributeValueInline,
    )
    list_display = (
        "title",
        "owner",
        "accommodation_type",
        "status",
        "max_guests",
        "nightly_price",
        "created_at",
    )
    list_filter = ("accommodation_type", "status")
    search_fields = ("title", "description", "slug", "public_id", "owner__email")

    # status/published_at فقط از مسیر API (جدول انتقال D-10 + validate_publishable +
    # _apply_property_status) تغییر می‌کنند؛ ادمین فقط نمایش می‌دهد.
    readonly_fields = (
        "public_id",
        "status",
        "published_at",
        "created_at",
        "updated_at",
    )

    readonly_fields = ("public_id", "created_at", "updated_at")

    fieldsets = (
        (
            "اطلاعات هویتی",
            {
                "fields": (
                    "public_id",
                    "owner",
                    "title",
                    "slug",
                    "description",
                    "accommodation_type",
                )
            },
        ),
        (
            "ظرفیت و مشخصات فیزیکی",
            {
                "fields": (
                    "max_guests",
                    "bathrooms",
                    "toilets",
                    "building_area",
                    "land_area",
                    "floor",
                )
            },
        ),
        ("قیمت و امکانات رفاهی", {"fields": ("nightly_price", "amenities")}),
        ("وضعیت انتشار", {"fields": ("status", "published_at")}),
        ("تاریخ‌ها", {"fields": ("created_at", "updated_at")}),
    )

    def has_delete_permission(self, request, obj=None):
        # D-11: حذف سخت Property ممنوع است (تاریخچه‌ی رزرو/نظر/قیمت از بین می‌رفت)؛
        # برای خارج‌کردن از دسترس از وضعیت «archived» استفاده می‌شود.
        return False


# ---------------------------------------------------------------------
# Geography
# ---------------------------------------------------------------------
@admin.register(Country)
class CountryAdmin(ModelAdmin):
    list_display = ("name", "code", "slug")
    search_fields = ("name", "code", "slug")
    readonly_fields = ("slug",)


@admin.register(Province)
class ProvinceAdmin(ModelAdmin):
    list_display = ("name", "code", "country")
    list_filter = ("country",)
    search_fields = ("name", "code", "country__name")
    autocomplete_fields = ("country",)
    list_select_related = ("country",)


@admin.register(County)
class CountyAdmin(ModelAdmin):
    list_display = ("name", "code", "province")
    list_filter = ("province",)
    search_fields = ("name", "code", "province__name")
    autocomplete_fields = ("province",)
    list_select_related = ("province",)


@admin.register(District)
class DistrictAdmin(ModelAdmin):
    list_display = ("name", "code", "county")
    list_filter = ("county",)
    search_fields = ("name", "code", "county__name")
    autocomplete_fields = ("county",)
    list_select_related = ("county",)


@admin.register(RuralDistrict)
class RuralDistrictAdmin(ModelAdmin):
    list_display = ("name", "code", "district")
    list_filter = ("district",)
    search_fields = ("name", "code", "district__name")
    autocomplete_fields = ("district",)
    list_select_related = ("district",)


@admin.register(City)
class CityAdmin(ModelAdmin):
    list_display = ("name", "code", "province", "county", "district")
    list_filter = ("province", "county", "district")
    search_fields = (
        "name",
        "code",
        "province__name",
        "county__name",
        "district__name",
    )
    autocomplete_fields = ("province", "county", "district")
    list_select_related = ("province", "county", "district")



@admin.register(PropertyLocation)
class PropertyLocationAdmin(ModelAdmin):
    list_display = ("property_obj", "city", "postal_code", "latitude", "longitude")
    search_fields = ("property_obj__title", "postal_code", "city__name")
    autocomplete_fields = ("property_obj", "city")
    list_select_related = ("property_obj", "city")





@admin.register(PropertyLocation)
class PropertyLocationAdmin(ModelAdmin):
    list_display = ("property_obj", "city", "postal_code", "latitude", "longitude")
    search_fields = ("property_obj__title", "postal_code", "city__name")
    autocomplete_fields = ("property_obj", "city")
    list_select_related = ("property_obj", "city")


# ---------------------------------------------------------------------
# Categories and amenities
# ---------------------------------------------------------------------
@admin.register(Category)
class CategoryAdmin(ModelAdmin):
    list_display = ("name", "is_active", "slug")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")


@admin.register(Amenity)
class AmenityAdmin(ModelAdmin):
    list_display = ("name", "category", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("name", "category__name")
    autocomplete_fields = ("category",)
    list_select_related = ("category",)


@admin.register(PropertyImage)
class PropertyImageAdmin(ModelAdmin):

    form = PropertyImageAdminForm

    list_display = (
        "image_label",
        "property_obj",
        "rental_unit",
        "is_cover",
        "order",
        "created_at",
    )
    list_filter = ("is_cover", "created_at")
    search_fields = ("alt_text", "property_obj__title", "rental_unit__title")
    autocomplete_fields = ("property_obj", "rental_unit")
    readonly_fields = ("created_at", "updated_at")
    list_select_related = ("property_obj", "rental_unit")

    @admin.display(description="تصویر")
    def image_label(self, obj):
        return str(obj)


# ---------------------------------------------------------------------
# Rules and cancellation policies
# ---------------------------------------------------------------------
@admin.register(PropertyRule)
class PropertyRuleAdmin(ModelAdmin):
    list_display = ("property_obj", "rule_key", "amenity")
    list_filter = ("rule_key",)
    search_fields = ("property_obj__title", "amenity__name")
    autocomplete_fields = ("property_obj", "amenity")
    list_select_related = ("property_obj", "amenity")
    inlines = (PermissionRuleInline, TimeRuleInline, QuantityRuleInline)


@admin.register(PermissionRule)
class PermissionRuleAdmin(ModelAdmin):
    list_display = ("rule", "allowed")
    list_filter = ("allowed",)
    search_fields = ("rule__property_obj__title", "rule__rule_key")
    autocomplete_fields = ("rule",)
    list_select_related = ("rule",)


@admin.register(TimeRule)
class TimeRuleAdmin(ModelAdmin):
    list_display = ("rule", "start_time", "end_time")
    search_fields = ("rule__property_obj__title", "rule__rule_key")
    autocomplete_fields = ("rule",)
    list_select_related = ("rule",)


@admin.register(QuantityRule)
class QuantityRuleAdmin(ModelAdmin):
    list_display = ("rule", "value")
    search_fields = ("rule__property_obj__title", "rule__rule_key")
    autocomplete_fields = ("rule",)
    list_select_related = ("rule",)


@admin.register(CancellationPolicy)
class CancellationPolicyAdmin(ModelAdmin):
    inlines = (CancellationRuleInline,)
    list_display = ("title", "property_obj", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("title", "property_obj__title", "slug")
    autocomplete_fields = ("property_obj",)
    list_select_related = ("property_obj",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(CancellationRule)
class CancellationRuleAdmin(ModelAdmin):
    list_display = (
        "policy",
        "priority",
        "hours_before_checkin",
        "hours_before_checkin_max",
        "refund_percentage",
        "charge_first_night",
    )
    list_filter = ("charge_first_night",)
    search_fields = ("policy__title", "policy__property_obj__title", "note")
    autocomplete_fields = ("policy",)
    list_select_related = ("policy",)


# ---------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------
@admin.register(PropertyVerification)
class PropertyVerificationAdmin(ModelAdmin):
    list_display = (
        "property_obj",
        "status",
        "verified_at",
        "verified_by",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("property_obj__title", "verified_by__email", "rejection_reason")

    list_select_related = ("property_obj", "verified_by")
    # فقط `admin_note` قابل ویرایش است؛ بقیه‌ی فیلدها فقط از API (با قفل ردیف و
    # validate_verification_editable) تغییر می‌کنند.
    readonly_fields = (
        "property_obj",
        "status",
        "verified_at",
        "verified_by",
        "rejection_reason",
        "created_at",
        "updated_at",
    )

    autocomplete_fields = ("property_obj",)
    raw_id_fields = ("verified_by",)
    list_select_related = ("property_obj", "verified_by")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("اطلاعات ملک", {"fields": ("property_obj",)}),
        ("وضعیت تأیید", {"fields": ("status", "verified_at", "verified_by")}),
        ("دلیل رد و یادداشت", {"fields": ("rejection_reason", "admin_note")}),
        ("تاریخ‌ها", {"fields": ("created_at", "updated_at")}),
    )


    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ---------------------------------------------------------------------
# Price history (read-only)
# ---------------------------------------------------------------------
@admin.register(PropertyPriceHistory)
class PropertyPriceHistoryAdmin(ModelAdmin):
    list_display = (
        "property",
        "rental_unit",
        "old_price",
        "new_price",
        "changed_by",
        "created_at",
    )
    list_filter = ("created_at",)
    search_fields = ("property__title", "rental_unit__title", "changed_by__email")
    list_select_related = ("property", "rental_unit", "changed_by")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False



# ---------------------------------------------------------------------
# Dynamic attributes
# ---------------------------------------------------------------------
@admin.register(AttributeDefinition)
class AttributeDefinitionAdmin(ModelAdmin):
    list_display = (
        "name",
        "code",
        "data_type",
        "is_active",
        "created_by",
        "created_at",
    )
    list_filter = ("data_type", "is_active")
    search_fields = ("name", "code")
    raw_id_fields = ("created_by",)
    list_select_related = ("created_by",)
    readonly_fields = ("created_by", "created_at", "updated_at")

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj:
            fields.append("code")
        return tuple(fields)

    def save_model(self, request, obj, form, change):
        if not change and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(AccommodationTypeAttribute)
class AccommodationTypeAttributeAdmin(ModelAdmin):
    list_display = (
        "accommodation_type",
        "attribute_definition",
        "is_required",
        "required_from",
        "sort_order",
    )
    list_filter = ("accommodation_type", "is_required")
    search_fields = (
        "accommodation_type__name",
        "attribute_definition__name",
        "attribute_definition__code",
    )
    autocomplete_fields = ("accommodation_type", "attribute_definition")
    list_select_related = ("accommodation_type", "attribute_definition")


@admin.register(PropertyAttributeValue)
class PropertyAttributeValueAdmin(ModelAdmin):
    list_display = ("property_obj", "attribute_definition")
    search_fields = (
        "property_obj__title",
        "attribute_definition__name",
        "attribute_definition__code",
    )
    autocomplete_fields = ("property_obj", "attribute_definition")
    list_select_related = ("property_obj", "attribute_definition")
