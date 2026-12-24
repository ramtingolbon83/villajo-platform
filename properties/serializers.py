from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from .models import (
    AccommodationType,
    AccommodationTypeAttribute,
    Amenity,
    AttributeDataType,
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
    VerificationStatus,
)
from .validation import (
    KIND_PERMISSION,
    KIND_QUANTITY,
    KIND_TIME,
    RULE_KIND,
    coerce_attribute_value,
    get_image_parent_filter,
    validate_accommodation_type_unchanged,
    validate_attribute_values,
    validate_cancellation_hours_range,
    validate_image_limit,
    validate_image_size,
    validate_postal_code,
    validate_property_editable,
    validate_property_rules,
    validate_publishable,
    validate_rejection_reason,
    validate_rental_unit_type_allowed,
    validate_rule_key_unchanged,
    validate_rule_payload,
    validate_submittable,
    validate_unique_priorities,
    validate_unit_code_unique,
)

PUBLIC_COORD_PRECISION = 2


# ==================================================
#                      Helpers
# ==================================================
def active_amenities():
    return Amenity.objects.filter(is_active=True, category__is_active=True)


def _only_active(manager):
    """فیلتر در پایتون تا prefetch_related بی‌اثر نشود."""
    return [obj for obj in manager.all() if obj.is_active]


def _image_url(image_field, request):
    if not image_field:
        return None
    url = image_field.url
    return request.build_absolute_uri(url) if request else url


# ==================================================
#                1) Reference (public)
# ==================================================
class CountrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Country
        fields = ("id", "slug", "name", "code")
        read_only_fields = fields


class ProvinceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Province
        fields = ("id", "slug", "name", "code", "country")
        read_only_fields = fields


class CountySerializer(serializers.ModelSerializer):
    class Meta:
        model = County
        fields = ("id", "slug", "name", "code", "province")
        read_only_fields = fields


class DistrictSerializer(serializers.ModelSerializer):
    class Meta:
        model = District
        fields = ("id", "slug", "name", "code", "county")
        read_only_fields = fields


class RuralDistrictSerializer(serializers.ModelSerializer):
    class Meta:
        model = RuralDistrict
        fields = ("id", "slug", "name", "code", "district")
        read_only_fields = fields


class CitySerializer(serializers.ModelSerializer):
    class Meta:
        model = City
        fields = ("id", "slug", "name", "code", "province", "county", "district")
        read_only_fields = fields


class CityBriefSerializer(serializers.ModelSerializer):
    """select_related('province', 'county') لازم است."""

    province_name = serializers.CharField(source="province.name", read_only=True)
    county_name = serializers.CharField(source="county.name", read_only=True)

    class Meta:
        model = City
        fields = ("id", "slug", "name", "province_name", "county_name")
        read_only_fields = fields


class AccommodationTypeSerializer(serializers.ModelSerializer):
    """select_related('parent') لازم است."""

    parent = serializers.SlugRelatedField(slug_field="code", read_only=True)

    class Meta:
        model = AccommodationType
        fields = (
            "id",
            "slug",
            "code",
            "name",
            "name_en",
            "description",
            "sort_order",
            "parent",
        )
        read_only_fields = fields


class AttributeDefinitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttributeDefinition
        fields = ("id", "code", "name", "data_type")
        read_only_fields = fields


class AccommodationTypeAttributeSerializer(serializers.ModelSerializer):
    """select_related('attribute_definition') لازم است."""

    attribute = AttributeDefinitionSerializer(
        source="attribute_definition", read_only=True
    )
    is_required_now = serializers.SerializerMethodField()

    class Meta:
        model = AccommodationTypeAttribute
        fields = (
            "attribute",
            "is_required",
            "required_from",
            "is_required_now",
            "sort_order",
        )
        read_only_fields = fields

    def get_is_required_now(self, obj):
        return bool(
            obj.is_required
            and obj.required_from is not None
            and obj.required_from <= timezone.now()
        )


class RentalUnitTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = RentalUnitType
        fields = ("id", "slug", "code", "name", "name_en", "description")
        read_only_fields = fields


class AccommodationTypeDetailSerializer(AccommodationTypeSerializer):
    """برای ساخت فرم داینامیک ثبت اقامتگاه در فرانت."""

    attributes = serializers.SerializerMethodField()
    rental_unit_types = serializers.SerializerMethodField()

    class Meta(AccommodationTypeSerializer.Meta):
        fields = (
            *AccommodationTypeSerializer.Meta.fields,
            "attributes",
            "rental_unit_types",
        )
        read_only_fields = fields

    def get_attributes(self, obj):
        configs = [
            c
            for c in obj.attribute_configurations.all()
            if c.attribute_definition.is_active
        ]
        return AccommodationTypeAttributeSerializer(
            configs, many=True, context=self.context
        ).data

    def get_rental_unit_types(self, obj):
        return RentalUnitTypeSerializer(
            _only_active(obj.rental_unit_types), many=True, context=self.context
        ).data


class AmenitySerializer(serializers.ModelSerializer):
    """select_related('category') لازم است."""

    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Amenity
        fields = ("id", "slug", "name", "category", "category_name")
        read_only_fields = fields


class CategoryWithAmenitiesSerializer(serializers.ModelSerializer):
    amenities = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = ("id", "slug", "name", "amenities")
        read_only_fields = fields

    def get_amenities(self, obj):
        return [
            {"id": a.id, "slug": a.slug, "name": a.name}
            for a in obj.amenities.all()
            if a.is_active
        ]


# ==================================================
#                      Images
# ==================================================
class PropertyImageSerializer(serializers.ModelSerializer):
    """خواندن (عمومی و مالک)."""

    class Meta:
        model = PropertyImage
        fields = ("id", "image", "alt_text", "is_cover", "order")
        read_only_fields = fields


class PropertyImageWriteSerializer(serializers.ModelSerializer):
    """
    والد از View: serializer.save(property_obj=...) یا serializer.save(rental_unit=...)
    تعویض فایل تصویر مجاز نیست؛ حذف و آپلود مجدد.
    """

    class Meta:
        model = PropertyImage
        fields = ("id", "image", "alt_text", "is_cover", "order")
        read_only_fields = ("id",)

    def validate_image(self, value):
        return validate_image_size(value)

    @transaction.atomic
    def create(self, validated_data):
        parent_filter = get_image_parent_filter(
            validated_data.get("property_obj"), validated_data.get("rental_unit")
        )
        validate_image_limit(parent_filter)

        siblings = PropertyImage.objects.filter(**parent_filter)
        if validated_data.get("is_cover"):
            siblings.filter(is_cover=True).update(is_cover=False)
        elif not siblings.filter(is_cover=True).exists():
            validated_data["is_cover"] = True  # اولین تصویر خودکار کاور می‌شود
        return super().create(validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        validated_data.pop("image", None)
        if validated_data.get("is_cover") and not instance.is_cover:
            PropertyImage.objects.filter(
                property_obj_id=instance.property_obj_id,
                rental_unit_id=instance.rental_unit_id,
                is_cover=True,
            ).update(is_cover=False)
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        return PropertyImageSerializer(instance, context=self.context).data


# ==================================================
#                     Location
# ==================================================
class PropertyLocationPublicSerializer(serializers.ModelSerializer):
    """عمومی: بدون آدرس و کد پستی، مختصات تقریبی."""

    city = CityBriefSerializer(read_only=True)
    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()

    class Meta:
        model = PropertyLocation
        fields = ("city", "latitude", "longitude")
        read_only_fields = fields

    def get_latitude(self, obj):
        return round(float(obj.latitude), PUBLIC_COORD_PRECISION)

    def get_longitude(self, obj):
        return round(float(obj.longitude), PUBLIC_COORD_PRECISION)

class AttributeDefinitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttributeDefinition
        fields = ("id", "code", "name", "data_type")
        read_only_fields = fields

class PropertyLocationSerializer(serializers.ModelSerializer):
    """مالک/ادمین: خواندن و نوشتن کامل."""

    city = serializers.PrimaryKeyRelatedField(queryset=City.objects.all())
    city_detail = CityBriefSerializer(source="city", read_only=True)
    postal_code = serializers.CharField(max_length=10)
    latitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, min_value=Decimal(-90), max_value=Decimal(90)
    )
    longitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, min_value=Decimal(-180), max_value=Decimal(180)
    )

    class Meta:
        model = AccommodationTypeAttribute
        fields = (
            "city",
            "city_detail",
            "address",
            "postal_code",
            "latitude",
            "longitude",
        )

    def validate_postal_code(self, value):
        return validate_postal_code(value)

    def validate_address(self, value):
        return value.strip()


# ==================================================
#                  Rules (flattened)
# ==================================================
def _write_rule_value(rule, data):
    kind = RULE_KIND[rule.rule_key]
    if kind == KIND_PERMISSION:
        PermissionRule.objects.update_or_create(
            rule=rule, defaults={"allowed": data["allowed"]}
        )
    elif kind == KIND_TIME:
        TimeRule.objects.update_or_create(
            rule=rule,
            defaults={"start_time": data["start_time"], "end_time": data["end_time"]},
        )
    else:
        QuantityRule.objects.update_or_create(
            rule=rule, defaults={"value": data["value"]}
        )


def create_rule(property_obj, data):
    rule = PropertyRule.objects.create(
        property_obj=property_obj,
        rule_key=data["rule_key"],
        amenity=data.get("amenity"),
    )
    _write_rule_value(rule, data)
    return rule


class PropertyRuleSerializer(serializers.ModelSerializer):
    """
    فرمت یکپارچه برای فرانت:
      {"rule_key": "smoking", "allowed": false}
      {"rule_key": "check_in", "start_time": "14:00", "end_time": "20:00"}
      {"rule_key": "extra_guests", "value": 2}
    در خروجی «kind» و «rule_label» هم برگردانده می‌شود.
    """

    amenity = serializers.PrimaryKeyRelatedField(
        queryset=Amenity.objects.all(), required=False, allow_null=True
    )
    allowed = serializers.BooleanField(write_only=True, required=False)
    start_time = serializers.TimeField(write_only=True, required=False)
    end_time = serializers.TimeField(write_only=True, required=False)
    value = serializers.IntegerField(
        write_only=True, required=False, allow_null=True, min_value=0, max_value=1000
    )

    class Meta:
        model = PropertyRule
        fields = (
            "id",
            "rule_key",
            "amenity",
            "allowed",
            "start_time",
            "end_time",
            "value",
        )
        read_only_fields = ("id",)

    def validate(self, attrs):
        return validate_rule_payload(attrs)

    @transaction.atomic
    def create(self, validated_data):
        property_obj = validated_data.pop(
            "property_obj"
        )  # serializer.save(property_obj=...)
        return create_rule(property_obj, validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        validate_rule_key_unchanged(instance, validated_data["rule_key"])
        if "amenity" in validated_data:
            instance.amenity = validated_data["amenity"]
            instance.save(update_fields=["amenity"])
        _write_rule_value(instance, validated_data)
        return instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        kind = RULE_KIND.get(instance.rule_key)
        data["kind"] = kind
        data["rule_label"] = instance.get_rule_key_display()
        if kind == KIND_PERMISSION:
            sub = getattr(instance, "permission", None)
            data["allowed"] = sub.allowed if sub else None
        elif kind == KIND_TIME:
            sub = getattr(instance, "time", None)
            data["start_time"] = sub.start_time.strftime("%H:%M") if sub else None
            data["end_time"] = sub.end_time.strftime("%H:%M") if sub else None
        elif kind == KIND_QUANTITY:
            sub = getattr(instance, "quantity", None)
            data["value"] = sub.value if sub else None
        return data

# ==================================================
#                     Location
# ==================================================
class PropertyLocationPublicSerializer(serializers.ModelSerializer):
    """عمومی: بدون آدرس و کد پستی، مختصات تقریبی."""

    city = CityBriefSerializer(read_only=True)
    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()

# ==================================================
#                Cancellation policy
# ==================================================
class CancellationRuleSerializer(serializers.ModelSerializer):
    refund_percentage = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=Decimal(0), max_value=Decimal(100)
    )

    class Meta:
        model = CancellationRule
        fields = (
            "id",
            "hours_before_checkin",
            "hours_before_checkin_max",
            "refund_percentage",
            "charge_first_night",
            "note",
            "priority",
        )
        read_only_fields = ("id",)

    def validate(self, attrs):
        return validate_cancellation_hours_range(attrs)


class CancellationPolicySerializer(serializers.ModelSerializer):
    """
    ساخت: serializer.save(property_obj=property)
    ویرایش rules به صورت جایگزینی کامل است (در صورت ارسال).
    """

    rules = CancellationRuleSerializer(many=True, allow_empty=False)

    class Meta:
        model = CancellationPolicy
        fields = ("id", "slug", "title", "description", "is_active", "rules")
        read_only_fields = ("id", "slug")

    def validate_rules(self, rules):
        return validate_unique_priorities(rules)

    @transaction.atomic
    def create(self, validated_data):
        rules = validated_data.pop("rules")
        policy = CancellationPolicy.objects.create(**validated_data)
        CancellationRule.objects.bulk_create(
            CancellationRule(policy=policy, **r) for r in rules
        )
        return policy

    @transaction.atomic
    def update(self, instance, validated_data):
        rules = validated_data.pop("rules", None)
        validated_data.pop("property_obj", None)  # انتقال سیاست بین اقامتگاه‌ها ممنوع
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if rules is not None:
            instance.rules.all().delete()
            CancellationRule.objects.bulk_create(
                CancellationRule(policy=instance, **r) for r in rules
            )
        return instance


# ==================================================
#                 Dynamic attributes
# ==================================================
_COLUMN_BY_TYPE = {
    AttributeDataType.INTEGER: "integer_value",
    AttributeDataType.DECIMAL: "decimal_value",
    AttributeDataType.TEXT: "text_value",
    AttributeDataType.BOOLEAN: "boolean_value",
}
_VALUE_COLUMNS = tuple(_COLUMN_BY_TYPE.values())


def _read_attribute_value(obj):
    column = _COLUMN_BY_TYPE.get(obj.attribute_definition.data_type)
    value = getattr(obj, column) if column else None
    return str(value) if isinstance(value, Decimal) else value


class PropertyAttributeValueSerializer(serializers.ModelSerializer):
    """
    ورودی : {"attribute": "<code>", "value": ...}
    خروجی  : {"attribute": "<code>", "name": "...", "data_type": "...", "value": ...}
    select_related('attribute_definition') لازم است.
    """

    attribute = serializers.SlugRelatedField(
        source="attribute_definition",
        slug_field="code",
        queryset=AttributeDefinition.objects.filter(is_active=True),
    )
    name = serializers.CharField(source="attribute_definition.name", read_only=True)
    data_type = serializers.CharField(
        source="attribute_definition.data_type", read_only=True
    )
    value = serializers.JSONField(write_only=True)

    class Meta:
        model = PropertyAttributeValue
        fields = ("attribute", "name", "data_type", "value")

    def validate(self, attrs):
        definition = attrs["attribute_definition"]
        coerced = coerce_attribute_value(definition.data_type, attrs.pop("value"))
        attrs.update({col: None for col in _VALUE_COLUMNS})
        attrs[_COLUMN_BY_TYPE[definition.data_type]] = coerced
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["value"] = _read_attribute_value(instance)
        return data


def _replace_attribute_values(property_obj, items):
    keep = [i["attribute_definition"].pk for i in items]
    property_obj.attribute_values.exclude(attribute_definition_id__in=keep).delete()
    for item in items:
        PropertyAttributeValue.objects.update_or_create(
            property_obj=property_obj,
            attribute_definition=item["attribute_definition"],
            defaults={col: item[col] for col in _VALUE_COLUMNS},
        )


# ==================================================
#                   Verification
# ==================================================
class PropertyVerificationOwnerSerializer(serializers.ModelSerializer):
    """مالک: فقط وضعیت و دلیل رد. بدون admin_note و verified_by."""

    class Meta:
        model = PropertyVerification
        fields = ("status", "verified_at", "rejection_reason", "updated_at")
        read_only_fields = fields


class PropertyVerificationAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = PropertyVerification
        fields = (
            "id",
            "property_obj",
            "status",
            "verified_at",
            "verified_by",
            "rejection_reason",
            "admin_note",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "property_obj",
            "verified_at",
            "verified_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id",)

    def validate(self, attrs):
        status = attrs.get("status", getattr(self.instance, "status", None))
        reason = attrs.get(
            "rejection_reason", getattr(self.instance, "rejection_reason", "")
        )
        validate_rejection_reason(status, reason)
        if status != VerificationStatus.REJECTED:
            attrs["rejection_reason"] = ""
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        request = self.context.get("request")
        if validated_data.get("status") == VerificationStatus.VERIFIED:
            validated_data["verified_at"] = timezone.now()
            validated_data["verified_by"] = getattr(request, "user", None)
        elif "status" in validated_data:
            validated_data["verified_at"] = None
            validated_data["verified_by"] = None
        instance = super().update(instance, validated_data)

        # اقامتگاه ردشده باید به مالک برگردد تا بتواند اصلاح و دوباره ارسال کند
        prop = instance.property_obj
        if (
            instance.status == VerificationStatus.REJECTED
            and prop.status == "pending_review"
        ):
            prop.status = "rejected"
            prop.save(update_fields=["status"])
        return instance


# ==================================================
#                   Rental units
# ==================================================
class RentalUnitPublicSerializer(serializers.ModelSerializer):
    rental_unit_type = RentalUnitTypeSerializer(read_only=True)
    amenities = serializers.SerializerMethodField()
    images = PropertyImageSerializer(many=True, read_only=True)

    class Meta:
        model = RentalUnit
        fields = (
            "id",
            "slug",
            "rental_unit_type",
            "title",
            "code",
            "description",
            "nightly_price",
            "max_guests",
            "bathrooms",
            "toilets",
            "building_area",
            "floor",
            "amenities",
            "images",
        )
        read_only_fields = fields

    def get_amenities(self, obj):
        items = [a for a in obj.amenities.all() if a.is_active]
        return AmenitySerializer(items, many=True, context=self.context).data

    def validate(self, attrs):
        return validate_cancellation_hours_range(attrs)


class CancellationPolicySerializer(serializers.ModelSerializer):
    """
    ساخت: serializer.save(property_obj=property)
    ویرایش rules به صورت جایگزینی کامل است (در صورت ارسال).
    """

    rules = CancellationRuleSerializer(many=True, allow_empty=False)

    class Meta:
        model = CancellationPolicy
        fields = ("id", "slug", "title", "description", "is_active", "rules")
        read_only_fields = ("id", "slug")

    def validate_rules(self, rules):
        return validate_unique_priorities(rules)

    @transaction.atomic
    def create(self, validated_data):
        rules = validated_data.pop("rules")
        policy = CancellationPolicy.objects.create(**validated_data)
        CancellationRule.objects.bulk_create(
            CancellationRule(policy=policy, **r) for r in rules
        )
        return policy

    @transaction.atomic
    def update(self, instance, validated_data):
        rules = validated_data.pop("rules", None)
        validated_data.pop("property_obj", None)  # انتقال سیاست بین اقامتگاه‌ها ممنوع
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if rules is not None:
            instance.rules.all().delete()
            CancellationRule.objects.bulk_create(
                CancellationRule(policy=instance, **r) for r in rules
            )
        return instance


# ==================================================
#                 Dynamic attributes
# ==================================================
_COLUMN_BY_TYPE = {
    AttributeDataType.INTEGER: "integer_value",
    AttributeDataType.DECIMAL: "decimal_value",
    AttributeDataType.TEXT: "text_value",
    AttributeDataType.BOOLEAN: "boolean_value",
}
_VALUE_COLUMNS = tuple(_COLUMN_BY_TYPE.values())


def _read_attribute_value(obj):
    column = _COLUMN_BY_TYPE.get(obj.attribute_definition.data_type)
    value = getattr(obj, column) if column else None
    return str(value) if isinstance(value, Decimal) else value


class PropertyAttributeValueSerializer(serializers.ModelSerializer):
    """
    ورودی : {"attribute": "<code>", "value": ...}
    خروجی  : {"attribute": "<code>", "name": "...", "data_type": "...", "value": ...}
    select_related('attribute_definition') لازم است.
    """

    attribute = serializers.SlugRelatedField(
        source="attribute_definition",
        slug_field="code",
        queryset=AttributeDefinition.objects.filter(is_active=True),
    )
    name = serializers.CharField(source="attribute_definition.name", read_only=True)
    data_type = serializers.CharField(
        source="attribute_definition.data_type", read_only=True
    )
    value = serializers.JSONField(write_only=True)

    class Meta:
        model = PropertyAttributeValue
        fields = ("attribute", "name", "data_type", "value")

    def validate(self, attrs):
        definition = attrs["attribute_definition"]
        coerced = coerce_attribute_value(definition.data_type, attrs.pop("value"))
        attrs.update({col: None for col in _VALUE_COLUMNS})
        attrs[_COLUMN_BY_TYPE[definition.data_type]] = coerced
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["value"] = _read_attribute_value(instance)
        return data


def _replace_attribute_values(property_obj, items):
    keep = [i["attribute_definition"].pk for i in items]
    property_obj.attribute_values.exclude(attribute_definition_id__in=keep).delete()
    for item in items:
        PropertyAttributeValue.objects.update_or_create(
            property_obj=property_obj,
            attribute_definition=item["attribute_definition"],
            defaults={col: item[col] for col in _VALUE_COLUMNS},
        )


# ==================================================
#                   Verification
# ==================================================
class PropertyVerificationOwnerSerializer(serializers.ModelSerializer):
    """مالک: فقط وضعیت و دلیل رد. بدون admin_note و verified_by."""

class RentalUnitOwnerSerializer(serializers.ModelSerializer):
    """
    ساخت: RentalUnitOwnerSerializer(data=..., context={"property": prop, "request": request})
          سپس serializer.save(property=prop)
    """

    rental_unit_type = serializers.SlugRelatedField(
        slug_field="code", queryset=RentalUnitType.objects.filter(is_active=True)
    )
    amenities = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Amenity.objects.none(), required=False
    )
    property_public_id = serializers.UUIDField(
        source="property.public_id", read_only=True
    )
    max_guests = serializers.IntegerField(min_value=1)
    building_area = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )
    images = PropertyImageSerializer(many=True, read_only=True)

    class Meta:
        model = RentalUnit
        fields = (
            "id",
            "slug",
            "property_public_id",
            "rental_unit_type",
            "title",
            "code",
            "description",
            "nightly_price",
            "max_guests",
            "bathrooms",
            "toilets",
            "building_area",
            "floor",
            "status",
            "amenities",
            "images",
        )
        read_only_fields = ("id", "slug", "status")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["amenities"].child_relation.queryset = active_amenities()

    def _property(self):
        prop = self.context.get("property") or getattr(self.instance, "property", None)
        if prop is None:
            raise RuntimeError(
                "context['property'] برای RentalUnitOwnerSerializer الزامی است."
            )
        return prop

    def validate_code(self, value):
        return value.strip()

    def validate(self, attrs):
        prop = self._property()
        validate_property_editable(prop)
        validate_rental_unit_type_allowed(attrs.get("rental_unit_type"), prop)
        if attrs.get("code"):
            validate_unit_code_unique(prop, attrs["code"], self.instance)
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        amenities = validated_data.pop("amenities", [])
        unit = RentalUnit.objects.create(
            **validated_data
        )  # property از save(property=...)
        unit.amenities.set(amenities)
        return unit

    @transaction.atomic
    def update(self, instance, validated_data):
        amenities = validated_data.pop("amenities", None)
        validated_data.pop("property", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if amenities is not None:
            instance.amenities.set(amenities)
        return instance


# ==================================================
#            Property — public (read-only)
# ==================================================
class PropertyListSerializer(serializers.ModelSerializer):
    """
    کارت لیست/جستجو.
    queryset: select_related('accommodation_type','location__city__province') + prefetch_related('images')
    """

    accommodation_type = serializers.CharField(
        source="accommodation_type.name", read_only=True
    )
    city_name = serializers.SerializerMethodField()
    province_name = serializers.SerializerMethodField()
    cover_image = serializers.SerializerMethodField()

    class Meta:
        model = Property
        fields = (
            "public_id",
            "slug",
            "title",
            "accommodation_type",
            "city_name",
            "province_name",
            "nightly_price",
            "max_guests",
            "bathrooms",
            "cover_image",
        )
        read_only_fields = fields

    def _city(self, obj):
        loc = getattr(obj, "location", None)
        return loc.city if loc else None

    def get_city_name(self, obj):
        city = self._city(obj)
        return city.name if city else None

    def get_province_name(self, obj):
        city = self._city(obj)
        return city.province.name if city else None

    def get_cover_image(self, obj):
        images = list(obj.images.all())
        if not images:
            return None
        cover = next((i for i in images if i.is_cover), images[0])
        return _image_url(cover.image, self.context.get("request"))


class PropertyDetailSerializer(serializers.ModelSerializer):
    """
    جزئیات عمومی. مالک، وضعیت‌ها، آدرس دقیق و کد پستی در خروجی نیست.
    اینکه چه اقامتگاهی قابل دیدن است را permission.IsPublishedOrOwnerOrAdmin و queryset تعیین می‌کنند.
    """

    accommodation_type = AccommodationTypeSerializer(read_only=True)
    location = PropertyLocationPublicSerializer(read_only=True)
    amenities = serializers.SerializerMethodField()
    images = PropertyImageSerializer(many=True, read_only=True)
    rental_units = serializers.SerializerMethodField()
    rules = PropertyRuleSerializer(many=True, read_only=True)
    cancellation_policies = serializers.SerializerMethodField()
    attribute_values = PropertyAttributeValueSerializer(many=True, read_only=True)

    class Meta:
        model = Property
        fields = (
            "public_id",
            "slug",
            "title",
            "description",
            "accommodation_type",
            "max_guests",
            "bathrooms",
            "toilets",
            "building_area",
            "land_area",
            "floor",
            "nightly_price",
            "published_at",
            "location",
            "amenities",
            "images",
            "rental_units",
            "rules",
            "cancellation_policies",
            "attribute_values",
        )
        read_only_fields = fields

    def get_amenities(self, obj):
        items = [a for a in obj.amenities.all() if a.is_active]
        return AmenitySerializer(items, many=True, context=self.context).data

    def get_rental_units(self, obj):
        units = [u for u in obj.rental_units.all() if u.status == "published"]
        return RentalUnitPublicSerializer(units, many=True, context=self.context).data

    def get_cancellation_policies(self, obj):
        return CancellationPolicySerializer(
            _only_active(obj.cancellation_policies), many=True, context=self.context
        ).data


# ==================================================
#            Property — owner (read / write)
# ==================================================
class PropertyOwnerSerializer(serializers.ModelSerializer):
    """نمایش کامل برای مالک (همه‌ی وضعیت‌ها، آدرس دقیق، دلیل رد)."""

    accommodation_type = AccommodationTypeSerializer(read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    location = PropertyLocationSerializer(read_only=True)
    amenities = AmenitySerializer(many=True, read_only=True)
    images = PropertyImageSerializer(many=True, read_only=True)
    rental_units = RentalUnitOwnerSerializer(many=True, read_only=True)
    rules = PropertyRuleSerializer(many=True, read_only=True)
    cancellation_policies = CancellationPolicySerializer(many=True, read_only=True)
    attribute_values = PropertyAttributeValueSerializer(many=True, read_only=True)
    verification = serializers.SerializerMethodField()

    class Meta:
        model = Property
        fields = (
            "public_id",
            "slug",
            "title",
            "description",
            "accommodation_type",
            "max_guests",
            "bathrooms",
            "toilets",
            "building_area",
            "land_area",
            "floor",
            "nightly_price",
            "status",
            "status_display",
            "published_at",
            "location",
            "amenities",
            "images",
            "rental_units",
            "rules",
            "cancellation_policies",
            "attribute_values",
            "verification",
        )
        read_only_fields = fields

    def get_verification(self, obj):
        verification = getattr(obj, "verification", None)
        if verification is None:
            return None
        return PropertyVerificationOwnerSerializer(
            verification, context=self.context
        ).data


class PropertyWriteSerializer(serializers.ModelSerializer):
    """
    ساخت  : PropertyWriteSerializer(data=..., context={"request": request}).save(owner=request.user)
    ویرایش: partial=True؛ فیلدهای تو در تو (location, rules, attribute_values, amenities)
            در صورت ارسال، جایگزین مقدار قبلی می‌شوند.
    تصاویر، واحدها و سیاست لغو endpoint جدا دارند.
    """

    accommodation_type = serializers.SlugRelatedField(
        slug_field="code", queryset=AccommodationType.objects.filter(is_active=True)
    )
    amenities = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Amenity.objects.none(), required=False
    )
    location = PropertyLocationSerializer()
    rules = PropertyRuleSerializer(many=True, required=False)
    attribute_values = PropertyAttributeValueSerializer(many=True, required=False)
    max_guests = serializers.IntegerField(min_value=1)
    bathrooms = serializers.IntegerField(min_value=1)
    toilets = serializers.IntegerField(min_value=1)
    floor = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    building_area = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )
    land_area = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Property
        fields = (
            "title",
            "description",
            "accommodation_type",
            "max_guests",
            "bathrooms",
            "toilets",
            "building_area",
            "land_area",
            "floor",
            "nightly_price",
            "amenities",
            "location",
            "rules",
            "attribute_values",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["amenities"].child_relation.queryset = active_amenities()

    def validate(self, attrs):
        instance = self.instance
        if instance is not None:
            validate_property_editable(instance)
            validate_accommodation_type_unchanged(
                instance, attrs.get("accommodation_type")
            )

        acc_type = attrs.get("accommodation_type") or getattr(
            instance, "accommodation_type", None
        )

        if attrs.get("attribute_values") is not None:
            validate_attribute_values(attrs["attribute_values"], acc_type)

        if attrs.get("rules") is not None:
            if "amenities" in attrs:
                amenity_ids = {a.pk for a in attrs["amenities"]}
            elif instance is not None:
                amenity_ids = set(instance.amenities.values_list("pk", flat=True))
            else:
                amenity_ids = set()
            validate_property_rules(attrs["rules"], amenity_ids)
        return attrs

    def _save_children(self, prop, rules, attribute_values):
        if rules is not None:
            prop.rules.all().delete()
            for rule in rules:
                create_rule(prop, rule)
        if attribute_values is not None:
            _replace_attribute_values(prop, attribute_values)

    @transaction.atomic
    def create(self, validated_data):
        amenities = validated_data.pop("amenities", [])
        location = validated_data.pop("location")
        rules = validated_data.pop("rules", None)
        attribute_values = validated_data.pop("attribute_values", None)

        prop = Property.objects.create(**validated_data)  # owner از save(owner=...)
        prop.amenities.set(amenities)
        PropertyLocation.objects.create(property_obj=prop, **location)
        self._save_children(prop, rules, attribute_values)
        return prop

    @transaction.atomic
    def update(self, instance, validated_data):
        amenities = validated_data.pop("amenities", None)
        location = validated_data.pop("location", None)
        rules = validated_data.pop("rules", None)
        attribute_values = validated_data.pop("attribute_values", None)
        validated_data.pop("owner", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if amenities is not None:
            instance.amenities.set(amenities)
        if location is not None:
            PropertyLocation.objects.update_or_create(
                property_obj=instance, defaults=location
            )
        self._save_children(instance, rules, attribute_values)
        return instance

    def to_representation(self, instance):
        return PropertyOwnerSerializer(instance, context=self.context).data


class PropertySubmitForReviewSerializer(serializers.Serializer):
    """
    serializer = PropertySubmitForReviewSerializer(instance=prop, data={})
    serializer.is_valid(raise_exception=True); serializer.save()
    """

    def validate(self, attrs):
        validate_submittable(self.instance)
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        instance.status = "pending_review"
        instance.save(update_fields=["status"])
        PropertyVerification.objects.update_or_create(
            property_obj=instance,
            defaults={
                "status": VerificationStatus.PENDING,
                "rejection_reason": "",
                "verified_at": None,
                "verified_by": None,
            },
        )
        return instance

    def to_representation(self, instance):
        return PropertyOwnerSerializer(instance, context=self.context).data


# ==================================================
#                Property — admin
# ==================================================
class PropertyAdminSerializer(PropertyOwnerSerializer):
    """اطلاعات اقامتگاه برای ادمین، همراه با شناسه مالک."""

    owner_id = serializers.IntegerField(read_only=True)

    class Meta(PropertyOwnerSerializer.Meta):
        fields = (*PropertyOwnerSerializer.Meta.fields, "owner_id")
        read_only_fields = fields

    def get_verification(self, obj):
        verification = getattr(obj, "verification", None)
        if verification is None:
            return None

        return PropertyVerificationAdminSerializer(
            verification,
            context=self.context,
        ).data


class PropertyAdminStatusSerializer(serializers.ModelSerializer):
    """تغییر وضعیت توسط ادمین. انتشار فقط با تاییدشده بودن اقامتگاه."""

    class Meta:
        model = Property
        fields = ("status",)

    def validate(self, attrs):
        validate_publishable(self.instance, attrs.get("status", self.instance.status))
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        publishing = validated_data.get("status") == "published"
        if publishing and instance.published_at is None:
            validated_data["published_at"] = timezone.now()
        instance = super().update(instance, validated_data)
        if publishing:
            instance.rental_units.filter(status__in=("draft", "pending_review")).update(
                status="published"
            )
        return instance

    def to_representation(self, instance):
        return PropertyAdminSerializer(instance, context=self.context).data
