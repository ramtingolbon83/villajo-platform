"""
تست‌های اپ properties.

لایه‌ها:
  1) مدل و قیدهای دیتابیس
  2) توابع validation.py
  3) API: دید عمومی، مالک (IDOR، ساخت، ارسال برای بررسی)، ادمین (تایید، رد، انتشار)
"""

from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.test import TestCase
from rest_framework import serializers
from rest_framework.test import APIClient

from accounts.models import Account

from .models import (
    AccommodationType,
    AttributeDataType,
    AttributeDefinition,
    City,
    Country,
    County,
    District,
    Property,
    PropertyImage,
    PropertyLocation,
    PropertyVerification,
    Province,
    RentalUnit,
    RentalUnitType,
    VerificationStatus,
)
from .validation import (
    coerce_attribute_value,
    validate_cancellation_hours_range,
    validate_postal_code,
    validate_publishable,
    validate_rejection_reason,
    validate_rule_payload,
    validate_submittable,
    validate_unique_priorities,
)

PASSWORD = "Str0ng-pass-for-tests"
BASE = "/api/properties/"


# ==================================================
#                      Helpers
# ==================================================
class BaseDataMixin:
    """داده‌های مشترک: کاربران، نوع اقامتگاه و یک شهر کامل."""

    @classmethod
    def setUpTestData(cls):
        cls.owner = Account.objects.create_user(
            "owner@example.com", PASSWORD, role=Account.Role.OWNER
        )
        cls.other_owner = Account.objects.create_user(
            "other-owner@example.com", PASSWORD, role=Account.Role.OWNER
        )
        cls.customer = Account.objects.create_user("customer@example.com", PASSWORD)
        cls.admin = Account.objects.create_superuser("admin@example.com", PASSWORD)

        cls.villa = AccommodationType.objects.create(
            name="ویلا", name_en="Villa", code="villa"
        )
        cls.suite_type = RentalUnitType.objects.create(
            name="سوئیت", name_en="Suite", code="suite"
        )
        cls.suite_type.accommodation_types.add(cls.villa)

        country = Country.objects.create(name="ایران", code="IR")
        province = Province.objects.create(country=country, name="مازندران", code="MZ")
        county = County.objects.create(province=province, name="نوشهر", code="NS")
        district = District.objects.create(county=county, name="مرکزی", code="MR")
        cls.city = City.objects.create(
            province=province,
            county=county,
            district=district,
            name="نوشهر",
            code="NSH",
        )

    def make_property(self, owner=None, status="draft", **overrides):
        data = {
            "title": "ویلای تست",
            "owner": owner or self.owner,
            "accommodation_type": self.villa,
            "max_guests": 4,
            "bathrooms": 1,
            "toilets": 1,
            "nightly_price": Decimal("600000.00"),
            "status": status,
        }
        data.update(overrides)
        return Property.objects.create(**data)

    def add_location(self, prop):
        return PropertyLocation.objects.create(
            property_obj=prop,
            city=self.city,
            address="خیابان اصلی، پلاک ۱",
            postal_code="1234567890",
            latitude=Decimal("36.123456"),
            longitude=Decimal("52.654321"),
        )

    def add_image(self, prop):
        return PropertyImage.objects.create(
            property_obj=prop, image="properties/images/test.jpg", is_cover=True
        )

    def make_submittable(self, prop):
        self.add_location(prop)
        self.add_image(prop)
        return prop

    def client_for(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user=user)
        return client


# ==================================================
#                    1) Models
# ==================================================
class AccommodationTypeModelTest(TestCase):
    def test_creation_generates_slug(self):
        obj = AccommodationType.objects.create(
            name="ویلا", name_en="Villa", code="villa"
        )
        self.assertTrue(obj.slug)
        self.assertEqual(str(obj), "ویلا")

    def test_code_must_be_lowercase(self):
        with self.assertRaises(DjangoValidationError):
            AccommodationType.objects.create(name="ویلا", name_en="Villa", code="Villa")

    def test_code_is_immutable(self):
        obj = AccommodationType.objects.create(
            name="ویلا", name_en="Villa", code="villa"
        )
        obj.code = "villa-2"
        with self.assertRaises(DjangoValidationError):
            obj.save()

    def test_parent_cannot_be_itself(self):
        obj = AccommodationType.objects.create(
            name="ویلا", name_en="Villa", code="villa"
        )
        obj.parent = obj
        with self.assertRaises(DjangoValidationError):
            obj.save()


class AttributeDefinitionModelTest(TestCase):
    def test_code_must_be_lowercase(self):
        with self.assertRaises(DjangoValidationError):
            AttributeDefinition.objects.create(
                code="POOL", name="استخر", data_type=AttributeDataType.BOOLEAN
            )

    def test_code_is_immutable(self):
        obj = AttributeDefinition.objects.create(
            code="pool", name="استخر", data_type=AttributeDataType.BOOLEAN
        )
        obj.code = "pool2"
        with self.assertRaises(DjangoValidationError):
            obj.save()


class PropertyModelTest(BaseDataMixin, TestCase):
    def test_defaults_and_lifecycle_field(self):
        prop = self.make_property()
        self.assertEqual(prop.status, "draft")
        self.assertIsNone(prop.published_at)
        self.assertIsNotNone(prop.public_id)
        # status تنها فیلد چرخه‌ی عمر است
        self.assertFalse(hasattr(prop, "is_active"))

    def test_price_must_be_above_minimum(self):
        with self.assertRaises(DatabaseError), transaction.atomic():
            self.make_property(nightly_price=Decimal("500000.00"))

    def test_image_needs_exactly_one_parent(self):
        with self.assertRaises(DatabaseError), transaction.atomic():
            PropertyImage.objects.create(image="properties/images/orphan.jpg")


# ==================================================
#                  2) Validation
# ==================================================
class ValidationFunctionsTest(BaseDataMixin, TestCase):
    def test_postal_code_normalizes_persian_digits(self):
        self.assertEqual(validate_postal_code("۱۲۳۴۵۶۷۸۹۰"), "1234567890")

    def test_postal_code_rejects_wrong_length(self):
        with self.assertRaises(serializers.ValidationError):
            validate_postal_code("12345")

    def test_rule_payload_requires_its_own_fields(self):
        with self.assertRaises(serializers.ValidationError):
            validate_rule_payload({"rule_key": "smoking"})

    def test_rule_payload_rejects_foreign_fields(self):
        with self.assertRaises(serializers.ValidationError):
            validate_rule_payload({"rule_key": "smoking", "allowed": True, "value": 1})

    def test_rule_payload_rejects_equal_times(self):
        with self.assertRaises(serializers.ValidationError):
            validate_rule_payload(
                {"rule_key": "check_in", "start_time": "14:00", "end_time": "14:00"}
            )

    def test_rule_payload_accepts_valid_input(self):
        attrs = {"rule_key": "smoking", "allowed": False}
        self.assertEqual(validate_rule_payload(attrs), attrs)

    def test_cancellation_hours_range(self):
        with self.assertRaises(serializers.ValidationError):
            validate_cancellation_hours_range(
                {"hours_before_checkin": 48, "hours_before_checkin_max": 24}
            )

    def test_unique_priorities(self):
        with self.assertRaises(serializers.ValidationError):
            validate_unique_priorities([{"priority": 1}, {"priority": 1}])

    def test_coerce_integer(self):
        self.assertEqual(coerce_attribute_value(AttributeDataType.INTEGER, 5), 5)
        for bad in (True, "5", 5.5):
            with self.assertRaises(serializers.ValidationError):
                coerce_attribute_value(AttributeDataType.INTEGER, bad)

    def test_coerce_decimal(self):
        self.assertEqual(
            coerce_attribute_value(AttributeDataType.DECIMAL, 1.234), Decimal("1.23")
        )
        with self.assertRaises(serializers.ValidationError):
            coerce_attribute_value(AttributeDataType.DECIMAL, True)

    def test_coerce_text_and_boolean(self):
        self.assertEqual(
            coerce_attribute_value(AttributeDataType.TEXT, "  سلام "), "سلام"
        )
        with self.assertRaises(serializers.ValidationError):
            coerce_attribute_value(AttributeDataType.TEXT, "   ")
        self.assertIs(coerce_attribute_value(AttributeDataType.BOOLEAN, True), True)
        with self.assertRaises(serializers.ValidationError):
            coerce_attribute_value(AttributeDataType.BOOLEAN, 1)

    def test_rejection_reason_required_only_for_rejected(self):
        with self.assertRaises(serializers.ValidationError):
            validate_rejection_reason(VerificationStatus.REJECTED, "  ")
        validate_rejection_reason(VerificationStatus.REJECTED, "دلیل")
        validate_rejection_reason(VerificationStatus.VERIFIED, "")

    def test_submittable_requires_location_and_image(self):
        prop = self.make_property()
        with self.assertRaises(serializers.ValidationError):
            validate_submittable(prop)
        self.make_submittable(prop)
        prop.refresh_from_db()
        validate_submittable(prop)  # نباید خطا بدهد

    def test_submittable_rejects_wrong_status(self):
        prop = self.make_submittable(self.make_property(status="published"))
        with self.assertRaises(serializers.ValidationError):
            validate_submittable(prop)

    def test_publishable_requires_verified(self):
        prop = self.make_property()
        with self.assertRaises(serializers.ValidationError):
            validate_publishable(prop, "published")
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.PENDING
        )
        prop = Property.objects.get(pk=prop.pk)
        with self.assertRaises(serializers.ValidationError):
            validate_publishable(prop, "published")
        validate_publishable(prop, "paused")  # فقط انتشار محدود است

        prop.verification.status = VerificationStatus.VERIFIED
        prop.verification.save()
        validate_publishable(prop, "published")


# ==================================================
#                3) API: public
# ==================================================
class PublicApiTest(BaseDataMixin, TestCase):
    def test_list_shows_only_published(self):
        published = self.make_property(status="published", title="منتشرشده")
        self.make_property(status="draft", title="پیش‌نویس")
        self.make_property(status="suspended", title="تعلیق")

        response = self.client_for().get(BASE)

        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertEqual([r["public_id"] for r in results], [str(published.public_id)])
        for key in ("owner", "status", "verification"):
            self.assertNotIn(key, results[0])

    def test_detail_by_public_id_hides_internal_fields(self):
        prop = self.make_property(status="published")
        self.add_location(prop)

        response = self.client_for().get(f"{BASE}{prop.public_id}/")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        for key in ("owner", "status", "verification", "admin_note"):
            self.assertNotIn(key, data)
        # آدرس دقیق و کد پستی عمومی نیست، مختصات تقریبی است
        self.assertNotIn("address", data["location"])
        self.assertNotIn("postal_code", data["location"])
        self.assertEqual(data["location"]["latitude"], 36.12)
        self.assertEqual(data["location"]["longitude"], 52.65)

    def test_unpublished_detail_is_404(self):
        for status in ("draft", "pending_review", "rejected", "paused", "suspended"):
            prop = self.make_property(status=status)
            response = self.client_for().get(f"{BASE}{prop.public_id}/")
            self.assertEqual(response.status_code, 404, status)

    def test_numeric_id_is_not_a_valid_lookup(self):
        prop = self.make_property(status="published")
        response = self.client_for().get(f"{BASE}{prop.pk}/")
        self.assertEqual(response.status_code, 404)

    def test_only_published_units_are_visible(self):
        prop = self.make_property(status="published")
        common = {
            "property": prop,
            "rental_unit_type": self.suite_type,
            "nightly_price": Decimal("700000.00"),
            "max_guests": 2,
        }
        RentalUnit.objects.create(
            title="منتشر", code="A1", status="published", **common
        )
        RentalUnit.objects.create(title="پیش‌نویس", code="A2", status="draft", **common)

        response = self.client_for().get(f"{BASE}{prop.public_id}/")

        titles = [u["title"] for u in response.json()["rental_units"]]
        self.assertEqual(titles, ["منتشر"])

    def test_reference_data_is_public_and_read_only(self):
        client = self.client_for()
        self.assertEqual(client.get(f"{BASE}countries/").status_code, 200)
        self.assertEqual(client.get(f"{BASE}cities/").status_code, 200)
        self.assertEqual(client.post(f"{BASE}countries/", {}).status_code, 405)


# ==================================================
#                 4) API: owner
# ==================================================
class OwnerApiTest(BaseDataMixin, TestCase):
    def create_payload(self, **overrides):
        payload = {
            "title": "ویلای جنگلی",
            "description": "ویلا نزدیک دریا",
            "accommodation_type": "villa",
            "max_guests": 6,
            "bathrooms": 2,
            "toilets": 2,
            "nightly_price": "800000.00",
            "location": {
                "city": self.city.pk,
                "address": "جاده ساحلی",
                "postal_code": "۱۲۳۴۵۶۷۸۹۰",
                "latitude": "36.500000",
                "longitude": "52.300000",
            },
        }
        payload.update(overrides)
        return payload

    def test_anonymous_gets_401(self):
        self.assertEqual(self.client_for().get(f"{BASE}my/").status_code, 401)

    def test_non_owner_role_gets_403(self):
        response = self.client_for(self.customer).get(f"{BASE}my/")
        self.assertEqual(response.status_code, 403)

    def test_list_contains_only_own_properties(self):
        mine = self.make_property(title="مال من")
        self.make_property(owner=self.other_owner, title="مال دیگری")

        response = self.client_for(self.owner).get(f"{BASE}my/")

        self.assertEqual(response.status_code, 200)
        ids = [r["public_id"] for r in response.json()["results"]]
        self.assertEqual(ids, [str(mine.public_id)])

    def test_other_owners_property_is_404(self):
        theirs = self.make_property(owner=self.other_owner)
        client = self.client_for(self.owner)

        self.assertEqual(client.get(f"{BASE}my/{theirs.public_id}/").status_code, 404)
        response = client.patch(
            f"{BASE}my/{theirs.public_id}/", {"title": "هک"}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        theirs.refresh_from_db()
        self.assertNotEqual(theirs.title, "هک")

    def test_create_sets_server_side_fields(self):
        payload = self.create_payload(
            owner=self.other_owner.pk, status="published", public_id="x"
        )

        response = self.client_for(self.owner).post(
            f"{BASE}my/", payload, format="json"
        )

        self.assertEqual(response.status_code, 201, response.content)
        prop = Property.objects.get(title="ویلای جنگلی")
        self.assertEqual(prop.owner, self.owner)
        self.assertEqual(prop.status, "draft")
        self.assertIsNone(prop.published_at)
        self.assertEqual(prop.location.postal_code, "1234567890")

    def test_create_rejects_invalid_price_and_location(self):
        client = self.client_for(self.owner)
        bad_price = self.create_payload(nightly_price="100.00")
        self.assertEqual(
            client.post(f"{BASE}my/", bad_price, format="json").status_code, 400
        )

        bad_location = self.create_payload()
        bad_location["location"]["postal_code"] = "123"
        self.assertEqual(
            client.post(f"{BASE}my/", bad_location, format="json").status_code, 400
        )

    def test_owner_cannot_change_status_directly(self):
        prop = self.make_property()
        response = self.client_for(self.owner).patch(
            f"{BASE}my/{prop.public_id}/", {"status": "published"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "draft")

    def test_locked_property_cannot_be_edited(self):
        prop = self.make_property(status="suspended")
        response = self.client_for(self.owner).patch(
            f"{BASE}my/{prop.public_id}/", {"title": "تغییر"}, format="json"
        )
        self.assertEqual(response.status_code, 403)

    def test_submit_needs_complete_property(self):
        prop = self.make_property()
        response = self.client_for(self.owner).post(
            f"{BASE}my/{prop.public_id}/submit/", {}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "draft")

    def test_submit_moves_to_pending_review(self):
        prop = self.make_submittable(self.make_property())

        response = self.client_for(self.owner).post(
            f"{BASE}my/{prop.public_id}/submit/", {}, format="json"
        )

        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "pending_review")
        self.assertEqual(prop.verification.status, VerificationStatus.PENDING)

    def test_cannot_submit_twice(self):
        prop = self.make_submittable(self.make_property(status="pending_review"))
        response = self.client_for(self.owner).post(
            f"{BASE}my/{prop.public_id}/submit/", {}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_create_unit_for_own_property(self):
        prop = self.make_property()
        payload = {
            "property": str(prop.public_id),
            "rental_unit_type": "suite",
            "title": "سوئیت ۱",
            "code": "A1",
            "nightly_price": "700000.00",
            "max_guests": 2,
            "status": "published",
        }
        client = self.client_for(self.owner)

        response = client.post(f"{BASE}my/units/", payload, format="json")

        self.assertEqual(response.status_code, 201, response.content)
        unit = RentalUnit.objects.get(code="A1")
        self.assertEqual(unit.property, prop)
        self.assertEqual(unit.status, "draft")  # status از کلاینت پذیرفته نمی‌شود

        duplicate = client.post(f"{BASE}my/units/", payload, format="json")
        self.assertEqual(duplicate.status_code, 400)

    def test_create_unit_for_other_owners_property_is_404(self):
        theirs = self.make_property(owner=self.other_owner)
        payload = {
            "property": str(theirs.public_id),
            "rental_unit_type": "suite",
            "title": "سوئیت",
            "code": "A1",
            "nightly_price": "700000.00",
            "max_guests": 2,
        }
        response = self.client_for(self.owner).post(
            f"{BASE}my/units/", payload, format="json"
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(RentalUnit.objects.exists())


# ==================================================
#                 5) API: admin
# ==================================================
class AdminApiTest(BaseDataMixin, TestCase):
    def submitted_property(self):
        prop = self.make_submittable(self.make_property(status="pending_review"))
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.PENDING
        )
        return prop

    def test_admin_area_is_closed_to_non_admins(self):
        for user in (None, self.owner, self.customer):
            response = self.client_for(user).get(f"{BASE}admin/")
            self.assertIn(response.status_code, (401, 403), user)

    def test_admin_list_sees_all_statuses(self):
        self.make_property(status="draft")
        self.make_property(status="published")

        response = self.client_for(self.admin).get(f"{BASE}admin/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["results"]), 2)

    def test_cannot_publish_unverified_property(self):
        prop = self.submitted_property()
        response = self.client_for(self.admin).patch(
            f"{BASE}admin/{prop.public_id}/set-status/",
            {"status": "published"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "pending_review")

    def test_verification_requires_submitted_property(self):
        prop = self.make_property()
        response = self.client_for(self.admin).patch(
            f"{BASE}admin/{prop.public_id}/verification/",
            {"status": "verified"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_verify_then_publish(self):
        prop = self.submitted_property()
        unit = RentalUnit.objects.create(
            property=prop,
            rental_unit_type=self.suite_type,
            title="واحد",
            code="A1",
            nightly_price=Decimal("700000.00"),
            max_guests=2,
            status="draft",
        )
        client = self.client_for(self.admin)

        verified = client.patch(
            f"{BASE}admin/{prop.public_id}/verification/",
            {"status": "verified"},
            format="json",
        )
        self.assertEqual(verified.status_code, 200, verified.content)
        prop.refresh_from_db()
        self.assertEqual(prop.verification.verified_by, self.admin)
        self.assertIsNotNone(prop.verification.verified_at)

        published = client.patch(
            f"{BASE}admin/{prop.public_id}/set-status/",
            {"status": "published"},
            format="json",
        )
        self.assertEqual(published.status_code, 200, published.content)
        prop.refresh_from_db()
        unit.refresh_from_db()
        self.assertEqual(prop.status, "published")
        self.assertIsNotNone(prop.published_at)
        self.assertEqual(unit.status, "published")

        public = self.client_for().get(f"{BASE}{prop.public_id}/")
        self.assertEqual(public.status_code, 200)

    def test_reject_requires_reason_and_returns_property_to_owner(self):
        prop = self.submitted_property()
        client = self.client_for(self.admin)
        url = f"{BASE}admin/{prop.public_id}/verification/"

        no_reason = client.patch(url, {"status": "rejected"}, format="json")
        self.assertEqual(no_reason.status_code, 400)

        rejected = client.patch(
            url,
            {"status": "rejected", "rejection_reason": "تصاویر نامناسب"},
            format="json",
        )
        self.assertEqual(rejected.status_code, 200, rejected.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "rejected")

        # مالک دلیل رد را می‌بیند، یادداشت داخلی ادمین را نه
        owner_view = self.client_for(self.owner).get(f"{BASE}my/{prop.public_id}/")
        verification = owner_view.json()["verification"]
        self.assertEqual(verification["rejection_reason"], "تصاویر نامناسب")
        self.assertNotIn("admin_note", verification)

        # و می‌تواند اصلاح کند و دوباره بفرستد
        again = self.client_for(self.owner).post(
            f"{BASE}my/{prop.public_id}/submit/", {}, format="json"
        )
        self.assertEqual(again.status_code, 200, again.content)
