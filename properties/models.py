import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator,
    MinValueValidator,
    validate_slug,
)
from django.db import IntegrityError, models, transaction
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils.text import slugify

from accounts.models import TimeStampedModel

ACCOMMODATION = "اقامتگاه"
REGULATION = "قانون"

# ==================================================
#                  Abstract Base Model
# ==================================================
"""An abstract model that adds a unique, automatic slug field to any model inheriting from it."""


class SluggedModel(models.Model):
    slug = models.SlugField(
        max_length=255,
        unique=True,
        allow_unicode=True,
        blank=True,
        verbose_name="اسلاگ",
    )

    class Meta:
        abstract = True

    def auto_filler(self):
        source = getattr(self, "name", None) or getattr(self, "title", None)

        if not source:
            return None

        base_slug = slugify(source, allow_unicode=True)

        if not base_slug:
            return None

        max_length = self._meta.get_field("slug").max_length
        counter = 0

        while True:
            suffix = f"-{counter}" if counter else ""
            available_length = max_length - len(suffix)
            candidate = f"{base_slug[:available_length]}{suffix}"

            queryset = self.__class__.objects.filter(slug=candidate)

            if self.pk:
                queryset = queryset.exclude(pk=self.pk)

            if not queryset.exists():
                return candidate

            counter += 1

    def _is_slug_unique_error(self, exc):
        cause = exc.__cause__

        if not cause or not cause.args or cause.args[0] != 1062:
            return False

        error_message = str(cause)

        return (
            f"{self._meta.db_table}.slug" in error_message
            or f"{self._meta.db_table}_slug" in error_message
        )

    def save(self, *args, **kwargs):
        auto_generated = not self.slug

        if auto_generated:
            self.slug = self.auto_filler()

        max_attempts = 5

        for attempt in range(max_attempts):
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)

            except IntegrityError as exc:
                if not auto_generated or not self._is_slug_unique_error(exc):
                    raise

                if attempt == max_attempts - 1:
                    raise

                self.slug = self.auto_filler()


# ==================================================
#              Shared Choice Definitions
# ==================================================
"""Possible statuses for the approval of a property by an inspector."""


class VerificationStatus(models.TextChoices):
    UNVERIFIED = "unverified", "تاییدنشده"
    PENDING = "pending", "در انتظار بررسی"
    VERIFIED = "verified", "تاییدشده"
    REJECTED = "rejected", "ردشده"


"""Types of general rules definable for a property."""


class PropertyStatus(models.TextChoices):
    DRAFT = "draft", "پیش نویس"
    PENDING_REVIEW = "pending_review", "در انتظار بررسی"
    PUBLISHED = "published", "منتشر شده"
    REJECTED = "rejected", "رد شده"
    PAUSED = "paused", "متوقف شده"
    SUSPENDED = "suspended", "تعلیق شده"
    ARCHIVED = "archived", "بایگانی شده"


class GeneralRule(models.TextChoices):
    PARTY = "party", "مهمانی"
    SMOKING = "smoking", "سیگار"
    PETS = "pets", "حیوانات خانگی"
    QUIET_HOURS = "quiet_hours", "ساعات سکوت"
    CHECK_IN = "check_in", "ورود"
    CHECK_OUT = "check_out", "خروج"
    EXTRA_GUESTS = "extra_guests", "مهمان اضافه"
    VISITORS = "visitors", "مراجعه‌کننده"
    AGE_RESTRICTION = "age_restriction", "محدودیت سنی"
    FILMING = "filming", "فیلم‌برداری و عکاسی"
    EVENT = "event", "برگزاری مراسم"


# ======================================================
#           Accommodation Types
# ======================================================
class AccommodationType(SluggedModel, TimeStampedModel):
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="children",
        verbose_name="نوع بالادستی ",
    )
    name = models.CharField(max_length=150, verbose_name="نام فارسی")
    name_en = models.CharField(max_length=150, verbose_name="نام انگلیسی")
    code = models.SlugField(
        max_length=100, unique=True, allow_unicode=False, verbose_name="شناسه پایدار"
    )
    description = models.TextField(blank=True, verbose_name="توضیحات")
    is_active = models.BooleanField(default=True, db_index=True, verbose_name="فعال")
    sort_order = models.PositiveIntegerField(default=0, verbose_name="ترتیب نمایش")

    class Meta:
        verbose_name = "نوع اقامتگاه"
        verbose_name_plural = "نوع‌های اقامتگاه"
        ordering = ("sort_order", "name", "id")

    def clean(self):
        super().clean()
        if self.parent_id is None:
            return
        if self.pk and self.parent_id == self.pk:
            raise ValidationError(
                {"parent": "یک نوع اقامتگاه نمی تواند والد خودش باشد "}
            )
        ancestor = self.parent
        visited_ids = set()
        while ancestor is not None:
            if self.pk and ancestor.pk == self.pk:
                raise ValidationError(
                    {"parent": "نمی توان یک زیر شاخه را به عنوان والد انتخاب کرد"}
                )
            if ancestor.pk in visited_ids:
                raise ValidationError({"parent": "ساختار والدها از پیش دارای چرخه است"})
            visited_ids.add(ancestor.pk)
            ancestor = ancestor.parent

    def save(self, *args, **kwargs):
        if self.pk:
            original_code = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("code", flat=True)
                .first()
            )
            if original_code is not None and original_code != self.code:
                raise ValidationError(
                    {"code": "شناسه پایدار نوع اقامتگاه پس از ایجاد قابل تغییر نیست"}
                )
        if self.code != self.code.lower():
            raise ValidationError(
                {"code": "شناسه پایدار باید با حروف کوچک انگلیسی نوشته شود"}
            )

        try:
            validate_slug(self.code)
        except ValidationError as exc:
            raise ValidationError(
                {"code": "شناسه پایدار باید یک slug معتبر انگلیسی باشد"}
            ) from exc

        self.clean()

        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


# ==================================================
#     Key Accommodation Information
# ==================================================
class Property(SluggedModel, TimeStampedModel):
    # Ownership
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="properties",
        verbose_name="مالک",
    )

    # Shared amenities of the whole property
    amenities = models.ManyToManyField(
        "Amenity", related_name="properties", blank=True, verbose_name="امکانات رفاهی"
    )
    public_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        verbose_name="شناسه عمومی",
    )
    # Identity
    title = models.CharField(max_length=150, verbose_name="عنوان")
    description = models.TextField(blank=True, verbose_name="توضیحات")
    accommodation_type = models.ForeignKey(
        AccommodationType,
        on_delete=models.PROTECT,
        related_name="properties",
        verbose_name="نوع اقامتگاه",
    )

    # Capacity & physical information
    max_guests = models.PositiveIntegerField(
        validators=[MinValueValidator(1)], verbose_name="ظرفیت معمول مهمان"
    )
    bathrooms = models.PositiveIntegerField(
        validators=[MinValueValidator(1)], verbose_name="تعداد حمام"
    )
    toilets = models.PositiveIntegerField(
        validators=[MinValueValidator(1)], verbose_name="تعداد سرویس بهداشتی"
    )
    building_area = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="مساحت کل بنا (مترمربع)",
    )
    land_area = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="مساحت زمین (مترمربع)",
    )
    floor = models.IntegerField(null=True, blank=True, verbose_name="طبقه اقامتگاه")

    # Price
    nightly_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("500000.01"))],
        verbose_name="قیمت هر شب (تومان)",
    )

    # Lifecycle
    status = models.CharField(
        max_length=30,
        choices=PropertyStatus.choices,
        default=PropertyStatus.DRAFT,
        db_index=True,
        verbose_name="وضعیت اقامتگاه",
    )
    published_at = models.DateTimeField(
        null=True, blank=True, verbose_name="نخستین زمان انتشار"
    )

    class Meta:
        verbose_name = "اقامتگاه"
        verbose_name_plural = "اقامتگاه‌ها"
        constraints = (
            models.CheckConstraint(
                condition=models.Q(max_guests__gte=1),
                name="property_max_guests_gte_1",
            ),
            models.CheckConstraint(
                condition=models.Q(bathrooms__gte=1),
                name="property_bathrooms_gte_1",
            ),
            models.CheckConstraint(
                condition=models.Q(toilets__gte=1),
                name="property_toilets_gte_1",
            ),
            models.CheckConstraint(
                condition=models.Q(building_area__isnull=True)
                | models.Q(building_area__gt=0),
                name="property_building_area_gt_0_or_null",
            ),
            models.CheckConstraint(
                condition=models.Q(land_area__isnull=True) | models.Q(land_area__gt=0),
                name="property_land_area_gt_0_or_null",
            ),
            models.CheckConstraint(
                condition=models.Q(floor__isnull=True) | models.Q(floor__gte=0),
                name="property_floor_gte_0_or_null",
            ),
            models.CheckConstraint(
                condition=models.Q(nightly_price__gt=500000),
                name="property_nightly_price_gt_500000",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=PropertyStatus.values),
                name="property_status_valid",
            ),
        )

    def __str__(self):
        return self.title


class RentalUnitType(SluggedModel, TimeStampedModel):
    accommodation_types = models.ManyToManyField(
        AccommodationType,
        blank=True,
        related_name="rental_unit_types",
        verbose_name="نوع‌های اقامتگاه مجاز",
    )

    code = models.SlugField(
        max_length=100,
        unique=True,
        verbose_name="کد نوع واحد",
    )
    name = models.CharField(
        max_length=150,
        verbose_name="نام فارسی",
    )
    name_en = models.CharField(
        max_length=150,
        verbose_name="نام انگلیسی",
    )
    description = models.TextField(
        blank=True,
        verbose_name="توضیحات",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="فعال",
    )

    def save(self, *args, **kwargs):
        if self.pk:
            old_code = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("code", flat=True)
                .first()
            )
            if old_code is not None and old_code != self.code:
                raise ValidationError(
                    {"code": "کد نوع واحد پس از ایجاد قابل تغییر نیست."}
                )

        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "نوع واحد اقامتگاه"
        verbose_name_plural = "نوع‌های واحد اقامتگاه"
        ordering = ("name",)

    def __str__(self):
        return self.name


class RentalUnit(SluggedModel, TimeStampedModel):
    property = models.ForeignKey(
        Property,
        on_delete=models.PROTECT,
        related_name="rental_units",
        verbose_name="اقامتگاه",
    )

    rental_unit_type = models.ForeignKey(
        RentalUnitType,
        on_delete=models.PROTECT,
        related_name="rental_units",
        verbose_name="نوع واحد",
    )

    amenities = models.ManyToManyField(
        "Amenity",
        blank=True,
        related_name="rental_units",
        verbose_name="امکانات رفاهی",
    )
    title = models.CharField(
        max_length=150,
        verbose_name="عنوان واحد",
    )
    code = models.CharField(
        max_length=150,
        verbose_name="کد واحد",
    )
    description = models.TextField(
        blank=True,
        verbose_name="توضیحات",
    )
    nightly_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("500000.01")),),
        verbose_name="قیمت هر شب",
    )
    max_guests = models.PositiveIntegerField(
        verbose_name="ظرفیت معمول واحد",
    )
    bathrooms = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="تعداد حمام",
    )
    toilets = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="تعداد سرویس بهداشتی",
    )
    building_area = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="زیربنا (مترمربع)",
    )
    floor = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="طبقه",
    )
    status = models.CharField(
        max_length=20,
        choices=PropertyStatus.choices,
        default=PropertyStatus.DRAFT,
        db_index=True,
        verbose_name="وضعیت",
    )

    class Meta:
        verbose_name = "واحد اقامتگاه"
        verbose_name_plural = "واحدهای اقامتگاه"

        constraints = (
            models.UniqueConstraint(
                fields=("property", "code"), name="unique_rental_unit_code_per_property"
            ),
            models.CheckConstraint(
                condition=models.Q(nightly_price__gt=500000),
                name="rental_unit_price_gt_500000",
            ),
            models.CheckConstraint(
                condition=models.Q(max_guests__gte=1),
                name="rental_unit_max_guests_gte_1",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(building_area__isnull=True) | models.Q(building_area__gt=0)
                ),
                name="rental_unit_area_positive_or_null",
            ),
            models.CheckConstraint(
                condition=(models.Q(floor__isnull=True) | models.Q(floor__gte=0)),
                name="rental_unit_floor_nonnegative_or_null",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=PropertyStatus.values),
                name="rental_unit_status_valid",
            ),
        )

    def __str__(self):
        return self.title


class PropertyPriceHistory(models.Model):
    property = models.ForeignKey(
        Property,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="price_history",
        verbose_name="اقامتگاه",
    )
    rental_unit = models.ForeignKey(
        RentalUnit,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="price_history",
        verbose_name="واحد اقامتگاه",
    )
    old_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name="قیمت قبلی (تومان)",
    )
    new_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name="قیمت جدید (تومان)",
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="property_price_changes",
        verbose_name="تغییردهنده",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="تاریخ ثبت تغییر",
    )

    class Meta:
        verbose_name = "تاریخچه قیمت"
        verbose_name_plural = "تاریخچه قیمت‌ها"
        ordering = ("-created_at", "-id")
        constraints = (
            models.CheckConstraint(
                condition=(
                    models.Q(property__isnull=False, rental_unit__isnull=True)
                    | models.Q(property__isnull=True, rental_unit__isnull=False)
                ),
                name="prop_price_hist_xor_parent",
            ),
        )
        indexes = (
            models.Index(
                fields=("property", "-created_at"),
                name="prop_price_hist_prop_idx",
            ),
            models.Index(
                fields=("rental_unit", "-created_at"),
                name="prop_price_hist_unit_idx",
            ),
        )

    def __str__(self):
        target = self.property_id or self.rental_unit_id
        return f"{target}: {self.old_price} -> {self.new_price}"


# ===================================================
#                   Location
# ===================================================
class Country(SluggedModel):
    # Identity
    name = models.CharField(max_length=60, verbose_name="نام کشور", unique=True)
    code = models.CharField(max_length=6, verbose_name="کد کشور", unique=True)

    class Meta:
        verbose_name = "کشور"
        verbose_name_plural = "کشور ها"

    def __str__(self):
        return self.name


class Province(SluggedModel):
    # Relationship
    country = models.ForeignKey(
        Country, on_delete=models.CASCADE, related_name="provinces", verbose_name="کشور"
    )
    # Identity
    name = models.CharField(max_length=200, verbose_name="نام استان")
    code = models.CharField(max_length=6, verbose_name="کد استان")

    class Meta:
        verbose_name = "استان/ایالت"
        verbose_name_plural = "استان ها / ایالت ها"

    def __str__(self):
        return self.name


class County(SluggedModel):
    # Relationship
    province = models.ForeignKey(
        Province,
        on_delete=models.CASCADE,
        related_name="counties",
        verbose_name="استان",
    )
    # Identity
    name = models.CharField(max_length=200, verbose_name="نام شهرستان")
    code = models.CharField(max_length=6, verbose_name="کد شهرستان")

    class Meta:
        verbose_name = "شهرستان/ناحیه"
        verbose_name_plural = "شهرستان ها/ناحیه ها"

    def __str__(self):
        return self.name


class District(SluggedModel):
    # Relationship
    county = models.ForeignKey(
        County,
        on_delete=models.CASCADE,
        related_name="districts",
        verbose_name="شهرستان",
    )
    # Identity
    name = models.CharField(max_length=200, verbose_name="نام بخش")
    code = models.CharField(max_length=6, verbose_name="کد بخش")

    class Meta:
        verbose_name = "بخش"
        verbose_name_plural = "بخش ها"

    def __str__(self):
        return self.name


class RuralDistrict(SluggedModel):
    # Relationship
    district = models.ForeignKey(
        District,
        on_delete=models.CASCADE,
        related_name="rural_districts",
        verbose_name="بخش",
    )
    # Identity
    name = models.CharField(max_length=200, verbose_name="نام دهستان")
    code = models.CharField(max_length=6, verbose_name="کد دهستان")

    class Meta:
        verbose_name = "دهستان/روستا"
        verbose_name_plural = "دهستان ها/روستا ها"

    def __str__(self):
        return self.name


class City(SluggedModel):
    # Relationship
    province = models.ForeignKey(
        Province, on_delete=models.CASCADE, related_name="cities", verbose_name="استان"
    )
    county = models.ForeignKey(
        County, on_delete=models.CASCADE, related_name="cities", verbose_name="شهرستان"
    )
    district = models.ForeignKey(
        District, on_delete=models.CASCADE, related_name="cities", verbose_name="بخش"
    )
    # Identity
    name = models.CharField(max_length=200, verbose_name="نام شهر")
    code = models.CharField(max_length=6, verbose_name="کد شهر")

    class Meta:
        verbose_name = "شهر"
        verbose_name_plural = "شهر ها"

    def __str__(self):
        return self.name


class PropertyLocation(models.Model):
    # Relationship
    property_obj = models.OneToOneField(
        Property,
        on_delete=models.CASCADE,
        related_name="location",
        verbose_name="موقعیت مکانی",
    )

    city = models.ForeignKey(
        City, on_delete=models.CASCADE, related_name="properties", verbose_name="شهر"
    )
    # Address
    address = models.CharField(max_length=350, blank=True, verbose_name="آدرس تکمیلی")
    postal_code = models.CharField(max_length=10, verbose_name="کد پستی")

    # Geographic Coordinates
    latitude = models.DecimalField(
        max_digits=9, decimal_places=6, verbose_name="عرض جغرافیایی"
    )
    longitude = models.DecimalField(
        max_digits=9, decimal_places=6, verbose_name="طول جغرافیایی"
    )

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90),
                name="property_latitude_valid_range",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180),
                name="property_longitude_valid_range",
            ),
        )


# ==================================================
#                       Amenity
# ==================================================
class Category(SluggedModel):
    name = models.CharField(max_length=200, verbose_name="نام طبقه بندی")
    is_active = models.BooleanField(default=False, verbose_name="وضعیت")

    class Meta:
        verbose_name = "دسته بندی"
        verbose_name_plural = "مدیریت دسته بندی ها"

    def __str__(self):
        return self.name


class Amenity(SluggedModel):
    # Relationship
    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name="amenities",
        verbose_name="طبقه بندی ",
    )

    # Identity
    name = models.CharField(max_length=50, verbose_name="نام امکانات رفاهی")

    # Status
    is_active = models.BooleanField(default=False, verbose_name="وضعیت")

    class Meta:
        verbose_name = "امکانات رفاهی"
        verbose_name_plural = "مدیریت امکانات رفاهی"

    def __str__(self):
        return self.name


# ==================================================
#                       Images
# ==================================================
class PropertyImage(models.Model):
    # Relationship
    property_obj = models.ForeignKey(
        Property,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="images",
        verbose_name=ACCOMMODATION,
    )

    rental_unit = models.ForeignKey(
        RentalUnit,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="images",
        verbose_name="واحد اقامتگاه",
    )
    # Image
    image = models.ImageField(
        upload_to="properties/images/",
        validators=(
            FileExtensionValidator(allowed_extensions=("jpg", "jpeg", "png", "webp")),
        ),
        verbose_name="تصویر",
    )
    alt_text = models.CharField(max_length=255, blank=True, verbose_name="متن جایگزین")

    # Display
    is_cover = models.BooleanField(default=False, verbose_name="تصویر اصلی")
    order = models.PositiveIntegerField(default=0, verbose_name="ترتیب نمایش")

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="تاریخ ثبت")
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name="تاریخ اخرین بروزرسانی"
    )

    class Meta:
        verbose_name = "تصویر اقامتگاه"
        verbose_name_plural = "تصاویر اقامتگاه‌ها"
        ordering = ("order", "id")
        constraints = [  # noqa: RUF012
            models.CheckConstraint(
                condition=(
                    models.Q(property_obj__isnull=False, rental_unit__isnull=True)
                    | models.Q(property_obj__isnull=True, rental_unit__isnull=False)
                ),
                name="property_image_exactly_one_parent",
            ),
        ]

    def __str__(self):
        parent = self.property_obj or self.rental_unit
        return f"{parent} - {self.order}"


# ===================================================
#                Laws and regulations
# ===================================================
class PropertyRule(models.Model):
    # Relations
    property_obj = models.ForeignKey(
        Property, on_delete=models.CASCADE, related_name="rules", verbose_name="ملک"
    )
    amenity = models.ForeignKey(
        Amenity,
        on_delete=models.CASCADE,
        related_name="rules",
        null=True,
        blank=True,
        verbose_name="امکانات",
    )

    # Classification
    rule_key = models.CharField(
        max_length=50,
        choices=GeneralRule.choices,
        verbose_name="نوع قانون",
    )

    class Meta:
        verbose_name = "قانون ملک"
        verbose_name_plural = "قوانین ملک"
        constraints = (
            # MySQL: قید شرط‌دار پشتیبانی نمی‌شود و NULLها در unique یکتا حساب نمی‌شوند؛
            # پس یک ایندکس تابعی (Coalesce) هر دو حالتِ با و بدون امکانات را پوشش می‌دهد.
            models.UniqueConstraint(
                "property_obj",
                "rule_key",
                Coalesce("amenity", Value(0), output_field=models.BigIntegerField()),
                name="unique_property_rule_amenity_or_null",
            ),
        )

    def __str__(self):
        return f"{self.property_obj} - {self.rule_key}"


class PermissionRule(models.Model):
    # Relation
    rule = models.OneToOneField(
        PropertyRule,
        on_delete=models.CASCADE,
        related_name="permission",
        verbose_name=REGULATION,
    )

    # Value
    allowed = models.BooleanField(default=False, verbose_name="مجوز")

    class Meta:
        verbose_name = "مجوز قانون"
        verbose_name_plural = "مجوز قوانین"

    def __str__(self):
        return f"{self.rule}"


class TimeRule(models.Model):
    # Relation
    rule = models.OneToOneField(
        PropertyRule,
        on_delete=models.CASCADE,
        related_name="time",
        verbose_name=REGULATION,
    )

    # Time
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        verbose_name = "محدودیت زمانی قانون"
        verbose_name_plural = "محدودیت‌های زمانی قوانین"
        constraints = (
            models.CheckConstraint(
                condition=~models.Q(start_time=models.F("end_time")),
                name="time_rule_start_ne_end",
            ),
        )

    def __str__(self):
        return f"{self.rule}"


class QuantityRule(models.Model):
    # Relation
    rule = models.OneToOneField(
        PropertyRule,
        on_delete=models.CASCADE,
        related_name="quantity",
        verbose_name=REGULATION,
    )

    # Value
    value = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="تعداد مجاز"
    )

    class Meta:
        verbose_name = "محدودیت تعدادی قانون"
        verbose_name_plural = "محدودیت‌های تعدادی قوانین"

    def __str__(self):
        return f"{self.rule}"


# ===================================================
#               Cancellation Policies
# ===================================================
class CancellationPolicy(SluggedModel):
    # Relations
    property_obj = models.ForeignKey(
        Property,
        on_delete=models.CASCADE,
        related_name="cancellation_policies",
        verbose_name=ACCOMMODATION,
    )

    # Identity & Basic Information
    title = models.CharField(max_length=350, verbose_name="عنوان سیاست")
    description = models.TextField(verbose_name="توضیحات تکمیلی")

    # Status & Timestamps
    is_active = models.BooleanField(default=False, verbose_name="وضعیت فعالیت")

    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="تاریخ و زمان ثبت"
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name="تاریخ و زمان آخرین بروزرسانی"
    )

    class Meta:
        verbose_name = "سیاست لغو"
        verbose_name_plural = "سیاست‌های لغو"

    def __str__(self):
        return self.title


# ======================================================
#           Cancellation Rules
# ======================================================
class CancellationRule(models.Model):
    # Relation
    policy = models.ForeignKey(
        CancellationPolicy,
        on_delete=models.CASCADE,
        related_name="rules",
        verbose_name="سیاست لغو",
    )

    # Conditions
    hours_before_checkin = models.PositiveIntegerField(
        verbose_name="تعداد ساعت های باقی مانده"
    )
    hours_before_checkin_max = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="حداکثر ساعت باقی مانده "
    )
    # Values
    refund_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, verbose_name="درصد بازگشت وجه"
    )

    # Additional Rules
    charge_first_night = models.BooleanField(
        default=False, verbose_name="کسر هزینه شب اول"
    )

    # Display & Ordering
    note = models.CharField(
        max_length=1000, verbose_name="توضیحات کوتاه برای نمایش در فاکتور"
    )

    priority = models.PositiveIntegerField(verbose_name="ترتیب برسی قانون")

    class Meta:
        ordering = ("priority", "id")
        constraints = (
            models.CheckConstraint(
                condition=models.Q(
                    refund_percentage__gte=0,
                    refund_percentage__lte=100,
                ),
                name="cancellation_refund_percentage_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(hours_before_checkin_max__isnull=True)
                    | models.Q(
                        hours_before_checkin_max__gte=models.F("hours_before_checkin")
                    )
                ),
                name="cancellation_hours_range_valid",
            ),
        )


# ====================================================
#         Accommodation Verification Status
# ====================================================
class PropertyVerification(models.Model):
    # Relation
    property_obj = models.OneToOneField(
        Property,
        on_delete=models.CASCADE,
        related_name="verification",
        verbose_name=ACCOMMODATION,
    )

    # Verification Status
    status = models.CharField(
        max_length=20, choices=VerificationStatus.choices, verbose_name="وضعیت تایید"
    )

    # Verification Information
    verified_at = models.DateTimeField(
        null=True, blank=True, verbose_name="تاریخ و زمان تأیید"
    )

    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="property_verifications_verified",
        verbose_name="تأییدکننده",
    )

    # Rejection
    rejection_reason = models.CharField(
        max_length=1000, blank=True, verbose_name="دلیل رد "
    )

    # Notes
    admin_note = models.CharField(
        max_length=1000, blank=True, verbose_name="یادداشت مدیر"
    )

    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name="تاریخ و زمان ثبت"
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name="تاریخ و زمان آخرین بروزرسانی"
    )

    class Meta:
        verbose_name = "وضعیت تایید ملک"
        verbose_name_plural = "وضعیت های تایید ملک"
        ordering = ("-created_at",)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(status__in=VerificationStatus.values),
                name="property_verification_status_valid",
            ),
        )

    def __str__(self):
        return f"{self.property_obj}-{self.get_status_display()}"


# ======================================================
#           Attribute Definitions
# ======================================================
class AttributeDataType(models.TextChoices):
    INTEGER = "integer", "عدد صحیح"
    DECIMAL = "decimal", "عدد اعشاری"
    TEXT = "text", "متن"
    BOOLEAN = "boolean", "بله / خیر"


class AttributeDefinition(TimeStampedModel):
    code = models.SlugField(
        max_length=100, unique=True, allow_unicode=False, verbose_name="شناسه پایدار"
    )
    is_active = models.BooleanField(default=True, verbose_name="فعال")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_attribute_definitions",
        verbose_name="ایجاد کننده",
    )
    name = models.CharField(
        max_length=100,
        verbose_name="عنوان ویژگی",
    )
    data_type = models.CharField(
        max_length=20,
        choices=AttributeDataType.choices,
        verbose_name="نوع مقدار",
    )

    class Meta:
        verbose_name = "تعریف ویژگی ها"
        verbose_name_plural = "تعریف ویژگی ها"

    def save(self, *args, **kwargs):
        if self.pk:
            original_code = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("code", flat=True)
                .first()
            )
            if original_code is not None and original_code != self.code:
                raise ValidationError(
                    {"code": "شناسه پایدار ویژگی پس از ایجاد قابل تغییر نیست"}
                )

        if self.code != self.code.lower():
            raise ValidationError(
                {"code": "شناسه پایدار باید با حروف کوچک انگلیسی نوشته شود"}
            )
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.code


class AccommodationTypeAttribute(models.Model):
    accommodation_type = models.ForeignKey(
        AccommodationType,
        on_delete=models.PROTECT,
        related_name="attribute_configurations",
        verbose_name="نوع اقامتگاه",
    )

    attribute_definition = models.ForeignKey(
        AttributeDefinition,
        on_delete=models.PROTECT,
        related_name="accommodation_type_configurations",
        verbose_name="ویژگی",
    )

    is_required = models.BooleanField(
        default=False,
        verbose_name="اجباری",
    )

    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name="ترتیب نمایش",
    )
    required_from = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="زمان شروع اجباری بودن ویژگی",
    )

    class Meta:
        verbose_name = "ویژگی نوع اقامتگاه"
        verbose_name_plural = "ویژگی‌های نوع اقامتگاه"
        ordering = ("sort_order", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("accommodation_type", "attribute_definition"),
                name="unique_type_attribute",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(is_required=False, required_from__isnull=True)
                    | models.Q(is_required=True, required_from__isnull=False)
                ),
                name="attribute_required_from_consistent",
            ),
        )

    def __str__(self):
        return f"{self.accommodation_type} - {self.attribute_definition}"


class PropertyAttributeValue(models.Model):
    property_obj = models.ForeignKey(
        Property,
        on_delete=models.CASCADE,
        related_name="attribute_values",
        verbose_name="اقامتگاه",
    )

    attribute_definition = models.ForeignKey(
        AttributeDefinition,
        on_delete=models.PROTECT,
        related_name="property_values",
        verbose_name="ویژگی",
    )

    integer_value = models.IntegerField(
        null=True,
        blank=True,
        verbose_name="مقدار عدد صحیح",
    )

    decimal_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="مقدار عدد اعشاری",
    )

    text_value = models.TextField(
        null=True,
        blank=True,
        verbose_name="مقدار متنی",
    )

    boolean_value = models.BooleanField(
        null=True,
        blank=True,
        verbose_name="مقدار بله/خیر",
    )

    class Meta:
        verbose_name = "مقدار ویژگی اقامتگاه"
        verbose_name_plural = "مقادیر ویژگی‌های اقامتگاه"
        constraints = (
            models.UniqueConstraint(
                fields=("property_obj", "attribute_definition"),
                name="unique_property_attribute_value",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        integer_value__isnull=False,
                        decimal_value__isnull=True,
                        text_value__isnull=True,
                        boolean_value__isnull=True,
                    )
                    | models.Q(
                        integer_value__isnull=True,
                        decimal_value__isnull=False,
                        text_value__isnull=True,
                        boolean_value__isnull=True,
                    )
                    | models.Q(
                        integer_value__isnull=True,
                        decimal_value__isnull=True,
                        text_value__isnull=False,
                        boolean_value__isnull=True,
                    )
                    | models.Q(
                        integer_value__isnull=True,
                        decimal_value__isnull=True,
                        text_value__isnull=True,
                        boolean_value__isnull=False,
                    )
                ),
                name="property_attribute_exactly_one_value",
            ),
        )

    def __str__(self):
        return f"{self.property_obj} - {self.attribute_definition}"
