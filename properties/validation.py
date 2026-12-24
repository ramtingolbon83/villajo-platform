import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone
from rest_framework import exceptions, serializers, status

from .models import (
    AccommodationTypeAttribute,
    AttributeDataType,
    GeneralRule,
    PropertyImage,
    PropertyStatus,
    VerificationStatus,
)

# ==================================================
#                      Constants
# ==================================================
MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5MB
MAX_IMAGES_PER_PARENT = 30
MAX_ATTRIBUTE_TEXT = 2000

LOCKED_STATUSES = {"suspended", "archived"}  # مالک اجازه‌ی ویرایش ندارد
SUBMITTABLE_STATUSES = {"draft", "rejected"}
# توقف‌شده هم شامل است، وگرنه مالک با «توقف ← ویرایش ← ازسرگیری» تأیید را دور می‌زند
REVERIFY_STATUSES = {"published", "paused"}

KIND_PERMISSION, KIND_TIME, KIND_QUANTITY = "permission", "time", "quantity"

# هر قانون کلی دقیقاً یکی از سه نوع مقدار را دارد
RULE_KIND = {
    GeneralRule.PARTY: KIND_PERMISSION,
    GeneralRule.SMOKING: KIND_PERMISSION,
    GeneralRule.PETS: KIND_PERMISSION,
    GeneralRule.VISITORS: KIND_PERMISSION,
    GeneralRule.FILMING: KIND_PERMISSION,
    GeneralRule.EVENT: KIND_PERMISSION,
    GeneralRule.QUIET_HOURS: KIND_TIME,
    GeneralRule.CHECK_IN: KIND_TIME,
    GeneralRule.CHECK_OUT: KIND_TIME,
    GeneralRule.EXTRA_GUESTS: KIND_QUANTITY,
    GeneralRule.AGE_RESTRICTION: KIND_QUANTITY,
}
RULE_FIELDS = {
    KIND_PERMISSION: ("allowed",),
    KIND_TIME: ("start_time", "end_time"),
    KIND_QUANTITY: ("value",),
}
ALL_RULE_FIELDS = ("allowed", "start_time", "end_time", "value")

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _error(message, field=None):
    return serializers.ValidationError({field: message} if field else message)


# ==================================================
#                      Generic
# ==================================================
def normalize_digits(value):
    return value.translate(_DIGITS)


def validate_postal_code(value):
    value = normalize_digits(value.strip())
    if not re.fullmatch(r"\d{10}", value):  # در صورت باز شدن به کشورهای دیگر تغییر کند
        raise _error("کد پستی باید ۱۰ رقم باشد.")
    return value


# ==================================================
#                      Images
# ==================================================
def validate_image_size(value):
    if value.size > MAX_IMAGE_SIZE:
        raise _error("حجم تصویر نباید بیشتر از ۵ مگابایت باشد.")
    return value


def get_image_parent_filter(property_obj, rental_unit):
    """دقیقاً یک والد؛ فیلتر خواهرهای تصویر را برمی‌گرداند."""
    if bool(property_obj) == bool(rental_unit):
        raise _error("تصویر باید دقیقاً به یک اقامتگاه یا یک واحد تعلق داشته باشد.")
    return (
        {"property_obj": property_obj} if property_obj else {"rental_unit": rental_unit}
    )


def validate_image_limit(parent_filter):
    if PropertyImage.objects.filter(**parent_filter).count() >= MAX_IMAGES_PER_PARENT:
        raise _error(f"حداکثر {MAX_IMAGES_PER_PARENT} تصویر مجاز است.")


# ==================================================
#                      Rules
# ==================================================
def validate_rule_payload(attrs):
    """هر نوع قانون فقط فیلدهای مخصوص خودش را باید داشته باشد."""
    key = attrs.get("rule_key")
    if key is None:
        raise _error("این فیلد الزامی است.", "rule_key")

    kind = RULE_KIND[key]
    required = RULE_FIELDS[kind]

    missing = [f for f in required if f not in attrs]
    if missing:
        raise serializers.ValidationError(
            {f: "برای این نوع قانون الزامی است." for f in missing}
        )

    extra = [f for f in ALL_RULE_FIELDS if f not in required and f in attrs]
    if extra:
        raise serializers.ValidationError(
            {f: "برای این نوع قانون مجاز نیست." for f in extra}
        )

    if kind == KIND_TIME and attrs["start_time"] == attrs["end_time"]:
        raise _error("ساعت پایان نمی‌تواند با ساعت شروع برابر باشد.", "end_time")
    return attrs


def validate_property_rules(rules, amenity_ids):
    """بدون تکرار، و امکانات مرتبط باید جزو امکانات خود اقامتگاه باشد."""
    seen = set()
    for rule in rules:
        amenity = rule.get("amenity")
        key = (rule["rule_key"], amenity.pk if amenity else None)
        if key in seen:
            raise _error("قانون تکراری ارسال شده است.", "rules")
        seen.add(key)
        if amenity and amenity.pk not in amenity_ids:
            raise _error(
                "امکانات مرتبط با قانون باید جزو امکانات اقامتگاه باشد.", "rules"
            )


# ==================================================
#                Cancellation policy
# ==================================================
def validate_cancellation_hours_range(attrs):
    low = attrs.get("hours_before_checkin")
    high = attrs.get("hours_before_checkin_max")
    if low is not None and high is not None and high < low:
        raise _error(
            "حداکثر ساعت نمی‌تواند کمتر از حداقل ساعت باشد.", "hours_before_checkin_max"
        )
    return attrs


def validate_unique_priorities(rules):
    priorities = [r["priority"] for r in rules]
    if len(priorities) != len(set(priorities)):
        raise _error("اولویت قوانین نباید تکراری باشد.")
    return rules


# ==================================================
#                Dynamic attributes
# ==================================================
def coerce_attribute_value(data_type, raw):
    """مقدار خام JSON را مطابق data_type ویژگی، سخت‌گیرانه تبدیل می‌کند."""
    if data_type == AttributeDataType.INTEGER:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise _error("مقدار باید عدد صحیح باشد.", "value")
        if abs(raw) > 2_147_483_647:
            raise _error("عدد خارج از محدوده است.", "value")
        return raw

    if data_type == AttributeDataType.DECIMAL:
        if isinstance(raw, bool):
            raise _error("مقدار باید عدد باشد.", "value")
        try:
            number = Decimal(str(raw)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            raise _error("مقدار باید عدد باشد.", "value") from None
        if not number.is_finite() or abs(number) >= Decimal(10) ** 10:
            raise _error("عدد خارج از محدوده است.", "value")
        return number

    if data_type == AttributeDataType.TEXT:
        if not isinstance(raw, str) or not raw.strip():
            raise _error("مقدار متنی نباید خالی باشد.", "value")
        if len(raw) > MAX_ATTRIBUTE_TEXT:
            raise _error(f"حداکثر {MAX_ATTRIBUTE_TEXT} کاراکتر مجاز است.", "value")
        return raw.strip()

    if data_type == AttributeDataType.BOOLEAN:
        if not isinstance(raw, bool):
            raise _error("مقدار باید true یا false باشد.", "value")
        return raw

    raise _error("نوع ویژگی نامعتبر است.", "attribute")


def validate_attribute_values(values, accommodation_type):
    """بدون تکرار، و فقط ویژگی‌های تعریف‌شده برای همین نوع اقامتگاه."""
    ids = [v["attribute_definition"].pk for v in values]
    if len(ids) != len(set(ids)):
        raise _error("ویژگی تکراری ارسال شده است.", "attribute_values")

    allowed = set(
        AccommodationTypeAttribute.objects.filter(
            accommodation_type=accommodation_type
        ).values_list("attribute_definition_id", flat=True)
    )
    if any(i not in allowed for i in ids):
        raise _error(
            "برخی ویژگی‌ها برای این نوع اقامتگاه مجاز نیستند.", "attribute_values"
        )


# ==================================================
#                Property / Rental unit
# ==================================================
def validate_property_editable(prop):
    if prop.status in LOCKED_STATUSES:
        raise _error("ویرایش در وضعیت فعلی اقامتگاه مجاز نیست.")


def validate_accommodation_type_unchanged(instance, new_type):
    if new_type is not None and new_type.pk != instance.accommodation_type_id:
        raise _error("نوع اقامتگاه پس از ثبت قابل تغییر نیست.", "accommodation_type")


def validate_rental_unit_type_allowed(unit_type, prop):
    if (
        unit_type
        and not unit_type.accommodation_types.filter(
            pk=prop.accommodation_type_id
        ).exists()
    ):
        raise _error(
            "این نوع واحد برای نوع اقامتگاه شما مجاز نیست.", "rental_unit_type"
        )


def validate_unit_code_unique(prop, code, instance=None):
    from .models import RentalUnit

    clash = RentalUnit.objects.filter(property=prop, code=code)
    if instance is not None:
        clash = clash.exclude(pk=instance.pk)
    if clash.exists():
        raise _error("این کد قبلاً برای واحد دیگری استفاده شده است.", "code")


# ==================================================
#            Review / verification / publish
# ==================================================
def validate_submittable(prop):
    """آیا اقامتگاه برای ارسال به بررسی کامل است؟"""
    if prop.status not in SUBMITTABLE_STATUSES:
        raise _error("اقامتگاه در وضعیت فعلی قابل ارسال برای بررسی نیست.")

    errors = []
    if not hasattr(prop, "location"):
        errors.append("موقعیت مکانی تکمیل نشده است.")
    if not prop.images.exists():
        errors.append("حداقل یک تصویر برای اقامتگاه لازم است.")

    required = AccommodationTypeAttribute.objects.filter(
        accommodation_type_id=prop.accommodation_type_id,
        is_required=True,
        required_from__lte=timezone.now(),
        attribute_definition__is_active=True,
    ).select_related("attribute_definition")
    filled = set(
        prop.attribute_values.values_list("attribute_definition_id", flat=True)
    )
    for config in required:
        if config.attribute_definition_id not in filled:
            errors.append(f"ویژگی «{config.attribute_definition.name}» الزامی است.")

    if errors:
        raise serializers.ValidationError(errors)


def validate_rejection_reason(verification_status, reason):
    if (
        verification_status == VerificationStatus.REJECTED
        and not (reason or "").strip()
    ):
        raise _error("برای رد کردن، ذکر دلیل الزامی است.", "rejection_reason")


def validate_publishable(prop, new_status):
    if new_status != "published":
        return
    verification = getattr(prop, "verification", None)
    if verification is None or verification.status != VerificationStatus.VERIFIED:
        raise _error("انتشار فقط برای اقامتگاه تاییدشده مجاز است.", "status")


def validate_verification_editable(verification, attrs):
    """
    نتیجه‌ی بررسی (status و rejection_reason) فقط وقتی قابل تغییر است که اقامتگاه در
    pending_review باشد؛ یادداشت ادمین (admin_note) همیشه آزاد است. فقط تغییرِ واقعی مقدار
    مسدود می‌شود، پس ارسال دوباره‌ی همان مقدار خطا نمی‌دهد.
    برای جلوگیری از نمایش اقامتگاه منتشرشده مسیر استاندارد «تعلیق» است، نه برگرداندن تأییدیه.
    """
    if verification.property_obj.status == "pending_review":
        return
    for field in ("status", "rejection_reason"):
        if field in attrs and attrs[field] != getattr(verification, field):
            raise InvalidStatusTransition(
                "نتیجه‌ی بررسی فقط برای اقامتگاه «در انتظار بررسی» قابل تغییر است؛ "
                "برای جلوگیری از نمایش اقامتگاه منتشرشده، آن را تعلیق کنید."
            )


# ==================================================
#            Status transitions (D-10, PROP-010)
# ==================================================
ACTOR_OWNER, ACTOR_ADMIN, ACTOR_SYSTEM = "owner", "admin", "system"
_OWNER = {ACTOR_OWNER}
_ADMIN = {ACTOR_ADMIN}
_OWNER_ADMIN = {ACTOR_OWNER, ACTOR_ADMIN}

# (از وضعیت، به وضعیت) -> بازیگران مجاز؛ خارج از جدول = 409 Conflict
STATUS_TRANSITIONS = {
    # ارسال برای بررسی و نتیجه‌ی آن
    ("draft", "pending_review"): _OWNER,
    ("rejected", "pending_review"): _OWNER,
    ("pending_review", "published"): _ADMIN,
    ("pending_review", "rejected"): _ADMIN,
    # توقف و ازسرگیری
    ("published", "paused"): _OWNER_ADMIN,
    ("paused", "published"): _OWNER_ADMIN,
    # بازگشت خودکار به بررسی پس از ویرایش فیلدهای حساس (توسط سیستم)
    ("published", "pending_review"): {ACTOR_SYSTEM},
    ("paused", "pending_review"): {ACTOR_SYSTEM},
    # تعلیق و رفع تعلیق: فقط ادمین
    ("published", "suspended"): _ADMIN,
    ("paused", "suspended"): _ADMIN,
    ("pending_review", "suspended"): _ADMIN,
    ("suspended", "paused"): _ADMIN,
    ("suspended", "published"): _ADMIN,
    # بایگانی (جایگزین حذف، D-11): مالک فقط از وضعیت‌های غیرفعال
    ("draft", "archived"): _OWNER_ADMIN,
    ("rejected", "archived"): _OWNER_ADMIN,
    ("paused", "archived"): _OWNER_ADMIN,
    ("published", "archived"): _ADMIN,
    ("pending_review", "archived"): _ADMIN,
    ("suspended", "archived"): _ADMIN,
    ("archived", "draft"): _ADMIN,
}

# قیمت عمداً جزو فیلدهای حساس نیست تا در اوج تقاضا (مثل نوروز) ادمین قفل نشود
# و ویلاها از سایت نیفتند؛ تغییر قیمت در PropertyPriceHistory ثبت می‌شود.
SENSITIVE_PROPERTY_FIELDS = ("title",)
SENSITIVE_LOCATION_FIELDS = ("city", "address", "latitude", "longitude")


class InvalidStatusTransition(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invalid_status_transition"
    default_detail = "تغییر وضعیت مجاز نیست."


def validate_status_transition(prop, new_status, actor):
    """اعتبارسنجی مرکزی انتقال وضعیت؛ در صورت نامعتبر بودن 409 می‌دهد."""
    old_status = prop.status
    if new_status == old_status:
        raise InvalidStatusTransition("اقامتگاه از قبل در همین وضعیت است.")
    allowed = STATUS_TRANSITIONS.get((old_status, new_status))
    if allowed is None or actor not in allowed:
        labels = dict(PropertyStatus.choices)
        raise InvalidStatusTransition(
            f"انتقال از «{labels.get(old_status, old_status)}» "
            f"به «{labels.get(new_status, new_status)}» مجاز نیست."
        )


def changes_sensitive_fields(prop, data, location=None):
    """آیا این ویرایش عنوان، شهر، آدرس یا مختصاتِ اقامتگاه منتشرشده/متوقف را عوض می‌کند؟"""
    if prop.status not in REVERIFY_STATUSES:
        return False
    if any(
        f in data and data[f] != getattr(prop, f) for f in SENSITIVE_PROPERTY_FIELDS
    ):
        return True
    current = getattr(prop, "location", None)
    if location and current is not None:
        return any(
            f in location and location[f] != getattr(current, f)
            for f in SENSITIVE_LOCATION_FIELDS
        )
    return False


def get_price_change(obj, data):
    """اگر قیمت شبانه تغییر کرده باشد {"old_price", "new_price"} را برمی‌گرداند؛ بدون اثر جانبی.
    برای Property و RentalUnit هر دو کار می‌کند."""
    if "nightly_price" not in data:
        return None
    new_price = data["nightly_price"]
    old_price = getattr(obj, "nightly_price", None)
    if new_price == old_price:
        return None
    return {"old_price": old_price, "new_price": new_price}
