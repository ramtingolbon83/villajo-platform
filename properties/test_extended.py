import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest import mock

from django.contrib import admin
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .admin import PropertyImageAdminForm, PropertyVerificationInline
from .models import (
    AccommodationTypeAttribute,
    Amenity,
    AttributeDataType,
    AttributeDefinition,
    CancellationPolicy,
    Category,
    GeneralRule,
    PermissionRule,
    Property,
    PropertyAttributeValue,
    PropertyImage,
    PropertyLocation,
    PropertyPriceHistory,
    PropertyRule,
    PropertyStatus,
    PropertyVerification,
    QuantityRule,
    RentalUnit,
    TimeRule,
    VerificationStatus,
)
from .tests import BASE, BaseDataMixin
from .validation import (
    ACTOR_ADMIN,
    ACTOR_OWNER,
    ACTOR_SYSTEM,
    STATUS_TRANSITIONS,
    InvalidStatusTransition,
    validate_status_transition,
)

MEDIA_TMP = tempfile.mkdtemp()


def png_bytes():
    buf = BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    return buf.getvalue()


def png_upload(name="a.png"):
    return SimpleUploadedFile(name, png_bytes(), content_type="image/png")


def make_unit(prop, suite_type, code="u1"):
    return RentalUnit.objects.create(
        property=prop,
        rental_unit_type=suite_type,
        title="واحد تست",
        code=code,
        nightly_price=Decimal("600000.00"),
        max_guests=2,
    )


# ==================================================
#              1) Database constraints
# ==================================================
class DatabaseConstraintTest(BaseDataMixin, TestCase):
    def assert_db_rejects(self, func, *args, **kwargs):
        with self.assertRaises(IntegrityError), transaction.atomic():
            func(*args, **kwargs)

    def test_invalid_property_status_rejected(self):
        self.assert_db_rejects(self.make_property, status="bogus")

    def test_invalid_unit_status_rejected(self):
        prop = self.make_property()
        unit = make_unit(prop, self.suite_type)
        self.assert_db_rejects(
            RentalUnit.objects.filter(pk=unit.pk).update, status="bogus"
        )

    def test_invalid_verification_status_rejected(self):
        prop = self.make_property()
        self.assert_db_rejects(
            PropertyVerification.objects.create, property_obj=prop, status="bogus"
        )

    def test_capacity_and_price_checks_bypassing_validators(self):
        prop = self.make_property()
        qs = Property.objects.filter(pk=prop.pk)
        self.assert_db_rejects(qs.update, max_guests=0)
        self.assert_db_rejects(qs.update, nightly_price=Decimal("500000.00"))
        self.assert_db_rejects(qs.update, building_area=Decimal(0))

    def test_coordinates_out_of_range_rejected(self):
        prop = self.make_property()
        location = self.add_location(prop)
        qs = PropertyLocation.objects.filter(pk=location.pk)
        self.assert_db_rejects(qs.update, latitude=Decimal(91))
        self.assert_db_rejects(qs.update, longitude=Decimal(-181))

    def test_duplicate_rule_without_amenity_rejected(self):
        prop = self.make_property()
        PropertyRule.objects.create(property_obj=prop, rule_key=GeneralRule.PARTY)
        self.assert_db_rejects(
            PropertyRule.objects.create, property_obj=prop, rule_key=GeneralRule.PARTY
        )

    def test_duplicate_rule_with_same_amenity_rejected(self):
        prop = self.make_property()
        amenity = Amenity.objects.create(
            name="استخر", category=Category.objects.create(name="تفریحی")
        )
        PropertyRule.objects.create(
            property_obj=prop, rule_key=GeneralRule.PETS, amenity=amenity
        )
        self.assert_db_rejects(
            PropertyRule.objects.create,
            property_obj=prop,
            rule_key=GeneralRule.PETS,
            amenity=amenity,
        )

    def test_same_rule_allowed_for_other_property_or_amenity(self):
        prop, other = self.make_property(), self.make_property()
        amenity = Amenity.objects.create(
            name="استخر", category=Category.objects.create(name="تفریحی")
        )
        PropertyRule.objects.create(property_obj=prop, rule_key=GeneralRule.PARTY)
        PropertyRule.objects.create(property_obj=other, rule_key=GeneralRule.PARTY)
        PropertyRule.objects.create(
            property_obj=prop, rule_key=GeneralRule.PARTY, amenity=amenity
        )
        self.assertEqual(PropertyRule.objects.count(), 3)

    def test_time_rule_equal_times_rejected(self):
        prop = self.make_property()
        rule = PropertyRule.objects.create(
            property_obj=prop, rule_key=GeneralRule.CHECK_IN
        )
        noon = timezone.now().time().replace(hour=12, minute=0, second=0)
        self.assert_db_rejects(
            TimeRule.objects.create, rule=rule, start_time=noon, end_time=noon
        )


# ==================================================
#            2) Status transition table
# ==================================================
# جدول مصوب D-10 به‌صورت مستقل از کد؛ تغییر جدول بدون تغییرِ آگاهانه‌ی این تست قرمز می‌شود
APPROVED_TRANSITIONS = {
    ("draft", "pending_review"): {ACTOR_OWNER},
    ("rejected", "pending_review"): {ACTOR_OWNER},
    ("pending_review", "published"): {ACTOR_ADMIN},
    ("pending_review", "rejected"): {ACTOR_ADMIN},
    ("published", "paused"): {ACTOR_OWNER, ACTOR_ADMIN},
    ("paused", "published"): {ACTOR_OWNER, ACTOR_ADMIN},
    ("published", "pending_review"): {ACTOR_SYSTEM},
    ("paused", "pending_review"): {ACTOR_SYSTEM},
    ("published", "suspended"): {ACTOR_ADMIN},
    ("paused", "suspended"): {ACTOR_ADMIN},
    ("pending_review", "suspended"): {ACTOR_ADMIN},
    ("suspended", "paused"): {ACTOR_ADMIN},
    ("suspended", "published"): {ACTOR_ADMIN},
    ("draft", "archived"): {ACTOR_OWNER, ACTOR_ADMIN},
    ("rejected", "archived"): {ACTOR_OWNER, ACTOR_ADMIN},
    ("paused", "archived"): {ACTOR_OWNER, ACTOR_ADMIN},
    ("published", "archived"): {ACTOR_ADMIN},
    ("pending_review", "archived"): {ACTOR_ADMIN},
    ("suspended", "archived"): {ACTOR_ADMIN},
    ("archived", "draft"): {ACTOR_ADMIN},
}


class StatusTransitionTableTest(SimpleTestCase):
    def test_table_equals_the_approved_decision(self):
        self.assertEqual(STATUS_TRANSITIONS, APPROVED_TRANSITIONS)

    def test_owner_has_no_way_out_of_locked_statuses(self):
        for old in ("suspended", "archived"):
            for new in PropertyStatus.values:
                with self.subTest(old=old, new=new):
                    self.assertNotIn(
                        ACTOR_OWNER, STATUS_TRANSITIONS.get((old, new), set())
                    )

    def test_only_system_returns_published_to_review(self):
        for old in ("published", "paused"):
            self.assertEqual(
                STATUS_TRANSITIONS[(old, "pending_review")], {ACTOR_SYSTEM}
            )

    def test_every_pair_and_actor_matches_the_table(self):
        statuses = PropertyStatus.values
        for old in statuses:
            for new in statuses:
                for actor in (ACTOR_OWNER, ACTOR_ADMIN, ACTOR_SYSTEM):
                    with self.subTest(old=old, new=new, actor=actor):
                        prop = SimpleNamespace(status=old)
                        allowed = old != new and actor in STATUS_TRANSITIONS.get(
                            (old, new), set()
                        )
                        if allowed:
                            validate_status_transition(prop, new, actor)
                        else:
                            with self.assertRaises(InvalidStatusTransition):
                                validate_status_transition(prop, new, actor)


# ==================================================
#                3) Owner lifecycle
# ==================================================
class OwnerLifecycleApiTest(BaseDataMixin, TestCase):
    def published(self):
        prop = self.make_submittable(self.make_property(status="published"))
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.VERIFIED
        )
        return prop

    def url(self, prop, suffix=""):
        return f"{BASE}my/{prop.public_id}/{suffix}"

    def test_pause_then_unpause(self):
        prop = self.published()
        client = self.client_for(self.owner)
        self.assertEqual(client.post(self.url(prop, "pause/")).status_code, 200)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "paused")
        self.assertEqual(client.post(self.url(prop, "unpause/")).status_code, 200)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "published")

    def test_owner_cannot_archive_published_directly(self):
        prop = self.published()
        response = self.client_for(self.owner).post(self.url(prop, "archive/"))
        self.assertEqual(response.status_code, 409)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "published")

    def test_owner_can_archive_draft(self):
        prop = self.make_property(status="draft")
        response = self.client_for(self.owner).post(self.url(prop, "archive/"))
        self.assertEqual(response.status_code, 200)

    def test_other_owner_cannot_change_status(self):
        prop = self.published()
        response = self.client_for(self.other_owner).post(self.url(prop, "pause/"))
        self.assertEqual(response.status_code, 404)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "published")

    def test_put_and_delete_are_not_allowed(self):
        prop = self.make_property()
        client = self.client_for(self.owner)
        self.assertEqual(client.put(self.url(prop), {}, format="json").status_code, 405)
        self.assertEqual(client.delete(self.url(prop)).status_code, 405)

    def test_patch_ignores_owner_and_status(self):
        prop = self.make_property()
        response = self.client_for(self.owner).patch(
            self.url(prop),
            {"owner": self.other_owner.pk, "status": "published", "title": "جدید"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.owner, self.owner)
        self.assertEqual(prop.status, "draft")
        self.assertEqual(prop.title, "جدید")

    def test_sensitive_edit_returns_published_to_review(self):
        prop = self.published()
        response = self.client_for(self.owner).patch(
            self.url(prop), {"title": "عنوان تازه"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "pending_review")
        self.assertEqual(prop.verification.status, VerificationStatus.PENDING)

    def test_price_edit_keeps_published_and_records_history(self):
        prop = self.published()
        response = self.client_for(self.owner).patch(
            self.url(prop), {"nightly_price": "700000.00"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "published")
        self.assertEqual(PropertyPriceHistory.objects.filter(property=prop).count(), 1)

    def test_suspended_property_cannot_be_edited_by_owner(self):
        prop = self.make_property(status="suspended")
        response = self.client_for(self.owner).patch(
            self.url(prop), {"title": "x"}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        prop.refresh_from_db()
        self.assertNotEqual(prop.title, "x")

    def test_owner_cannot_pause_suspended_and_gets_409_not_403(self):
        prop = self.make_property(status="suspended")
        client = self.client_for(self.owner)
        for action in ("pause", "unpause", "archive"):
            with self.subTest(action=action):
                response = client.post(self.url(prop, f"{action}/"))
                self.assertEqual(response.status_code, 409, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "suspended")

    def test_invalid_owner_transitions_return_409(self):
        client = self.client_for(self.owner)
        draft = self.make_property(status="draft")
        self.assertEqual(client.post(self.url(draft, "pause/")).status_code, 409)
        pending = self.make_property(status="pending_review")
        self.assertEqual(client.post(self.url(pending, "unpause/")).status_code, 409)
        self.assertEqual(client.post(self.url(pending, "archive/")).status_code, 409)

    def test_unpause_requires_verified_property(self):
        prop = self.make_property(status="paused")
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.PENDING
        )
        response = self.client_for(self.owner).post(self.url(prop, "unpause/"))
        self.assertEqual(response.status_code, 400, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "paused")

    def test_unpause_publishes_draft_units_and_keeps_published_at(self):
        prop = self.make_property(status="paused", published_at=timezone.now())
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.VERIFIED
        )
        prop.refresh_from_db()
        first_published = prop.published_at
        draft_unit = make_unit(prop, self.suite_type, code="d1")
        paused_unit = make_unit(prop, self.suite_type, code="p1")
        RentalUnit.objects.filter(pk=paused_unit.pk).update(status="paused")

        response = self.client_for(self.owner).post(self.url(prop, "unpause/"))

        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        draft_unit.refresh_from_db()
        paused_unit.refresh_from_db()
        self.assertEqual(prop.status, "published")
        self.assertEqual(prop.published_at, first_published)
        self.assertEqual(draft_unit.status, "published")
        self.assertEqual(paused_unit.status, "paused")  # فقط draft/pending_review

    def test_put_is_not_allowed_on_units_and_policies(self):
        prop = self.make_property()
        unit = make_unit(prop, self.suite_type)
        policy = CancellationPolicy.objects.create(
            property_obj=prop, title="سیاست", description="توضیح"
        )
        client = self.client_for(self.owner)
        for url in (
            f"{BASE}my/units/{unit.pk}/",
            f"{BASE}my/cancellation-policies/{policy.pk}/",
        ):
            with self.subTest(url=url):
                self.assertEqual(client.put(url, {}, format="json").status_code, 405)


# ==================================================
#     3b) Admin verification lock (D-10, review fix)
# ==================================================
class AdminVerificationLockApiTest(BaseDataMixin, TestCase):
    def published_with_verification(self):
        prop = self.make_submittable(self.make_property(status="published"))
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.VERIFIED
        )
        return prop

    def patch(self, prop, payload):
        return self.client_for(self.admin).patch(
            f"{BASE}admin/{prop.public_id}/verification/", payload, format="json"
        )

    def test_result_cannot_change_once_property_is_published(self):
        prop = self.published_with_verification()
        response = self.patch(
            prop, {"status": "rejected", "rejection_reason": "دیرهنگام"}
        )
        self.assertEqual(response.status_code, 409, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.status, "published")
        self.assertEqual(prop.verification.status, VerificationStatus.VERIFIED)

    def test_admin_note_is_always_editable(self):
        prop = self.published_with_verification()
        response = self.patch(prop, {"admin_note": "بازدید حضوری انجام شد"})
        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.verification.admin_note, "بازدید حضوری انجام شد")
        self.assertEqual(prop.verification.status, VerificationStatus.VERIFIED)

    def test_resending_the_same_value_keeps_original_stamp(self):
        prop = self.published_with_verification()
        stamped_at = timezone.now().replace(microsecond=0)
        PropertyVerification.objects.filter(property_obj=prop).update(
            verified_at=stamped_at, verified_by=None
        )
        response = self.patch(prop, {"status": "verified"})
        self.assertEqual(response.status_code, 200, response.content)
        prop.refresh_from_db()
        self.assertEqual(prop.verification.verified_at, stamped_at)
        self.assertIsNone(prop.verification.verified_by)

    def test_result_cannot_change_while_suspended_or_paused(self):
        for status in ("suspended", "paused", "draft"):
            with self.subTest(status=status):
                prop = self.make_property(status=status)
                PropertyVerification.objects.create(
                    property_obj=prop, status=VerificationStatus.PENDING
                )
                response = self.patch(prop, {"status": "verified"})
                self.assertEqual(response.status_code, 409, response.content)


# ==================================================
#       4) Public list: filters, paging, privacy
# ==================================================
class PublicListApiTest(BaseDataMixin, TestCase):
    def listing(self, query=""):
        return self.client_for().get(f"{BASE}{query}")

    def titles(self, response):
        return [r["title"] for r in response.json()["results"]]

    def test_only_published_are_listed(self):
        self.make_property(status="published", title="منتشر")
        for status in ("draft", "pending_review", "paused", "suspended", "archived"):
            self.make_property(status=status, title=status)
        self.assertEqual(self.titles(self.listing()), ["منتشر"])

    def test_price_and_guest_filters(self):
        self.make_property(status="published", title="ارزان", nightly_price="600000")
        self.make_property(
            status="published", title="گران", nightly_price="900000", max_guests=10
        )
        self.assertEqual(self.titles(self.listing("?min_price=800000")), ["گران"])
        self.assertEqual(self.titles(self.listing("?max_price=700000")), ["ارزان"])
        self.assertEqual(self.titles(self.listing("?min_guests=8")), ["گران"])

    def test_accommodation_type_filter(self):
        self.make_property(status="published", title="ویلا")
        response = self.listing(f"?accommodation_type={self.villa.pk}")
        self.assertEqual(self.titles(response), ["ویلا"])

    def test_invalid_filter_values_return_400(self):
        for query in ("?min_price=abc", "?min_guests=0", "?ordering=owner"):
            with self.subTest(query=query):
                self.assertEqual(self.listing(query).status_code, 400)

    def test_ordering_by_price(self):
        self.make_property(status="published", title="a", nightly_price="900000")
        self.make_property(status="published", title="b", nightly_price="600000")
        self.assertEqual(
            self.titles(self.listing("?ordering=nightly_price")), ["b", "a"]
        )
        self.assertEqual(
            self.titles(self.listing("?ordering=-nightly_price")), ["a", "b"]
        )

    def test_page_size_is_respected_and_capped(self):
        for i in range(3):
            self.make_property(status="published", title=f"p{i}")
        body = self.listing("?page_size=2").json()
        self.assertEqual((body["count"], len(body["results"])), (3, 2))
        self.assertIsNotNone(body["next"])
        self.assertEqual(self.listing("?page_size=1000").status_code, 200)
        self.assertEqual(self.listing("?page=99").status_code, 404)

    def test_public_list_and_detail_hide_private_fields(self):
        prop = self.make_submittable(self.make_property(status="published"))
        card = self.listing().json()["results"][0]
        detail = self.client_for().get(f"{BASE}{prop.public_id}/").json()
        for payload in (card, detail):
            for private in ("owner", "owner_id", "status", "verification", "id"):
                self.assertNotIn(private, payload)
        self.assertNotIn("postal_code", detail["location"])
        self.assertNotIn("address", detail["location"])

    def test_list_query_count_does_not_grow_with_rows(self):
        def build(n):
            for _ in range(n):
                self.make_submittable(self.make_property(status="published"))

        def count_queries():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.listing().status_code, 200)
            return len(ctx)

        build(2)
        few = count_queries()
        build(4)
        self.assertEqual(count_queries(), few)


# ==================================================
#            5) Images and file cleanup
# ==================================================
@override_settings(MEDIA_ROOT=MEDIA_TMP)
class ImageApiTest(BaseDataMixin, TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TMP, ignore_errors=True)

    def upload(self, client, prop, file):
        return client.post(
            f"{BASE}my/images/",
            {"property": str(prop.public_id), "image": file},
            format="multipart",
        )

    def stored_image(self, prop):
        return PropertyImage.objects.create(
            property_obj=prop,
            image=ContentFile(png_bytes(), name="a.png"),
            is_cover=True,
        )

    def test_valid_upload_and_first_image_becomes_cover(self):
        prop = self.make_property()
        response = self.upload(self.client_for(self.owner), prop, png_upload())
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(prop.images.get().is_cover)

    def test_fake_image_is_rejected(self):
        prop = self.make_property()
        fake = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
        response = self.upload(self.client_for(self.owner), prop, fake)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(prop.images.count(), 0)

    def test_disallowed_extension_is_rejected(self):
        prop = self.make_property()
        gif = SimpleUploadedFile("x.exe", png_bytes(), content_type="image/png")
        response = self.upload(self.client_for(self.owner), prop, gif)
        self.assertEqual(response.status_code, 400)

    def test_oversized_image_is_rejected(self):
        prop = self.make_property()
        with mock.patch("properties.validation.MAX_IMAGE_SIZE", 10):
            response = self.upload(self.client_for(self.owner), prop, png_upload())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(prop.images.count(), 0)

    def test_other_owner_cannot_upload(self):
        prop = self.make_property()
        response = self.upload(self.client_for(self.other_owner), prop, png_upload())
        self.assertEqual(response.status_code, 404)
        self.assertEqual(prop.images.count(), 0)

    def test_anonymous_cannot_upload(self):
        prop = self.make_property()
        response = self.upload(self.client_for(), prop, png_upload())
        self.assertEqual(response.status_code, 401)

    def test_other_owner_cannot_delete_image(self):
        image = self.stored_image(self.make_property())
        response = self.client_for(self.other_owner).delete(
            f"{BASE}my/images/{image.pk}/"
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(PropertyImage.objects.filter(pk=image.pk).exists())

    def test_file_is_removed_when_image_is_deleted(self):
        image = self.stored_image(self.make_property())
        storage, name = image.image.storage, image.image.name
        self.assertTrue(storage.exists(name))
        with self.captureOnCommitCallbacks(execute=True):
            image.delete()
        self.assertFalse(storage.exists(name))

    def test_file_is_kept_when_transaction_rolls_back(self):
        image = self.stored_image(self.make_property())
        storage, name = image.image.storage, image.image.name
        with (
            self.captureOnCommitCallbacks(execute=True) as callbacks,
            self.assertRaises(RuntimeError),
            transaction.atomic(),
        ):
            image.delete()
            raise RuntimeError
        self.assertEqual(callbacks, [])
        self.assertTrue(storage.exists(name))

    def test_deleting_unit_removes_its_image_files(self):
        prop = self.make_property()
        unit = make_unit(prop, self.suite_type)
        image = PropertyImage.objects.create(
            rental_unit=unit, image=ContentFile(png_bytes(), name="u.png")
        )
        storage, name = image.image.storage, image.image.name
        with self.captureOnCommitCallbacks(execute=True):
            unit.delete()
        self.assertFalse(storage.exists(name))


# ==================================================
#   6) Parent deletion (MySQL: nullable CASCADE + CHECK)
# ==================================================
class ParentDeletionTest(BaseDataMixin, TestCase):
    """حذف والد با فرزندِ دارای قید «دقیقاً یک والد» نباید IntegrityError بدهد."""

    def add_price_history(self, **parent):
        return PropertyPriceHistory.objects.create(
            old_price=Decimal("600000.00"), new_price=Decimal("700000.00"), **parent
        )

    def test_delete_unit_with_images_and_price_history(self):
        unit = make_unit(self.make_property(), self.suite_type)
        PropertyImage.objects.create(rental_unit=unit, image="properties/images/u.jpg")
        self.add_price_history(rental_unit=unit)
        unit.delete()
        self.assertFalse(PropertyImage.objects.exists())
        self.assertFalse(PropertyPriceHistory.objects.exists())

    def test_delete_property_with_images_and_price_history(self):
        prop = self.make_submittable(self.make_property())
        self.add_price_history(property=prop)
        prop.delete()
        self.assertFalse(Property.objects.filter(pk=prop.pk).exists())
        self.assertFalse(PropertyImage.objects.exists())
        self.assertFalse(PropertyPriceHistory.objects.exists())

    def test_owner_can_delete_unit_with_images_via_api(self):
        unit = make_unit(self.make_property(), self.suite_type)
        PropertyImage.objects.create(rental_unit=unit, image="properties/images/u.jpg")
        self.add_price_history(rental_unit=unit)
        response = self.client_for(self.owner).delete(f"{BASE}my/units/{unit.pk}/")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(RentalUnit.objects.filter(pk=unit.pk).exists())
        self.assertFalse(PropertyImage.objects.exists())

    def test_delete_amenity_with_conflicting_rules(self):
        prop = self.make_property()
        amenity = Amenity.objects.create(
            name="استخر", category=Category.objects.create(name="تفریحی")
        )
        PropertyRule.objects.create(
            property_obj=prop, rule_key=GeneralRule.PARTY, amenity=amenity
        )
        keep = PropertyRule.objects.create(
            property_obj=prop, rule_key=GeneralRule.PARTY
        )
        amenity.delete()
        self.assertEqual(list(PropertyRule.objects.all()), [keep])


# ==================================================
#            7) Error format (D-18)
# ==================================================
class ErrorFormatApiTest(BaseDataMixin, TestCase):
    """همه‌ی خطاها {"code", "message", "errors"?} هستند و کلید «detail» ندارند."""

    def assert_error(self, response, status_code, code):
        self.assertEqual(response.status_code, status_code, response.content)
        body = response.json()
        self.assertEqual(body["code"], code)
        self.assertTrue(body["message"])
        self.assertNotIn("detail", body)
        self.assertLessEqual(set(body), {"code", "message", "errors"})
        return body

    def test_conflict_keeps_specific_code_and_persian_message(self):
        prop = self.make_property(status="published")
        response = self.client_for(self.owner).post(
            f"{BASE}my/{prop.public_id}/archive/"
        )
        body = self.assert_error(response, 409, "invalid_status_transition")
        self.assertNotIn("errors", body)
        self.assertIn("مجاز نیست", body["message"])

    def test_validation_error_has_field_errors(self):
        response = self.client_for().get(f"{BASE}?min_price=abc")
        body = self.assert_error(response, 400, "validation_error")
        self.assertIn("min_price", body["errors"])

    def test_nested_validation_error_is_keyed_by_field(self):
        payload = {
            "title": "ویلا",
            "accommodation_type": "villa",
            "max_guests": 4,
            "bathrooms": 1,
            "toilets": 1,
            "nightly_price": "800000.00",
            "location": {
                "city": self.city.pk,
                "postal_code": "123",
                "latitude": "36.5",
                "longitude": "52.3",
            },
        }
        response = self.client_for(self.owner).post(
            f"{BASE}my/", payload, format="json"
        )
        body = self.assert_error(response, 400, "validation_error")
        self.assertIn("location", body["errors"])

    def test_non_field_validation_error_is_wrapped(self):
        prop = self.make_property()  # بدون موقعیت و تصویر
        response = self.client_for(self.owner).post(
            f"{BASE}my/{prop.public_id}/submit/", {}, format="json"
        )
        body = self.assert_error(response, 400, "validation_error")
        self.assertIn("non_field_errors", body["errors"])

    def test_authentication_and_permission_errors(self):
        self.assert_error(self.client_for().get(f"{BASE}my/"), 401, "not_authenticated")
        body = self.assert_error(
            self.client_for(self.customer).get(f"{BASE}my/"), 403, "permission_denied"
        )
        self.assertNotEqual(
            body["message"], "You do not have permission to perform this action."
        )

    def test_not_found_and_method_not_allowed(self):
        prop = self.make_property()
        body = self.assert_error(
            self.client_for(self.other_owner).get(f"{BASE}my/{prop.public_id}/"),
            404,
            "not_found",
        )
        self.assertNotEqual(body["message"], "Not found.")
        self.assert_error(
            self.client_for(self.owner).put(
                f"{BASE}my/{prop.public_id}/", {}, format="json"
            ),
            405,
            "method_not_allowed",
        )


# ==================================================
#        8) Django admin (D-10, D-11, D-15, price history)
# ==================================================
class AdminSiteTest(BaseDataMixin, TestCase):
    """
    قواعد API از پنل ادمین دور زده نمی‌شوند: status/published_at، نتیجه‌ی تأیید و فایل تصویر
    فقط‌خواندنی‌اند، حذف Property بسته است و تغییر قیمت در تاریخچه ثبت می‌شود.
    """

    def setUp(self):
        self.request = RequestFactory().post("/")
        self.request.user = self.admin

    def model_admin(self, model):
        return admin.site._registry[model]

    def form_fields(self, model, obj):
        return set(self.model_admin(model).get_form(self.request, obj).base_fields)

    # ---------- Property ----------
    def test_property_status_and_published_at_are_read_only(self):
        prop = self.make_property()
        model_admin = self.model_admin(Property)
        readonly = model_admin.get_readonly_fields(self.request, prop)
        self.assertIn("status", readonly)
        self.assertIn("published_at", readonly)
        fields = self.form_fields(Property, prop)
        self.assertNotIn("status", fields)
        self.assertNotIn("published_at", fields)

    def test_property_cannot_be_deleted_from_admin(self):
        prop = self.make_property()
        model_admin = self.model_admin(Property)
        self.assertFalse(model_admin.has_delete_permission(self.request, prop))
        self.client.force_login(self.admin)
        url = reverse("admin:properties_property_delete", args=(prop.pk,))
        self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.assertTrue(Property.objects.filter(pk=prop.pk).exists())

    # ---------- Verification ----------
    def test_only_admin_note_is_editable_on_verification(self):
        prop = self.make_property(status="pending_review")
        verification = PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.PENDING
        )
        self.assertEqual(
            self.form_fields(PropertyVerification, verification), {"admin_note"}
        )
        model_admin = self.model_admin(PropertyVerification)
        self.assertFalse(model_admin.has_add_permission(self.request))
        self.assertFalse(model_admin.has_delete_permission(self.request, verification))

    def test_verification_inline_is_note_only_and_cannot_add(self):
        prop = self.make_property(status="pending_review")
        inline = PropertyVerificationInline(Property, admin.site)
        fields = set(inline.get_formset(self.request, prop).form.base_fields)
        self.assertEqual(fields - {"id", "property_obj", "DELETE"}, {"admin_note"})
        self.assertFalse(inline.has_add_permission(self.request, prop))

    # ---------- Images ----------
    def test_image_file_is_locked_for_existing_rows_only(self):
        image = self.add_image(self.make_property())
        self.assertTrue(PropertyImageAdminForm(instance=image).fields["image"].disabled)
        self.assertFalse(PropertyImageAdminForm().fields["image"].disabled)

    # ---------- Price history ----------
    def save_with_price(self, model, obj, price):
        obj.nightly_price = Decimal(price)
        form = SimpleNamespace(changed_data=["nightly_price"])
        self.model_admin(model).save_model(self.request, obj, form, change=True)

    def test_property_price_change_is_recorded(self):
        prop = self.make_property()
        self.save_with_price(Property, prop, "700000.00")
        record = PropertyPriceHistory.objects.get(property=prop)
        self.assertEqual(
            (record.old_price, record.new_price, record.changed_by),
            (Decimal("600000.00"), Decimal("700000.00"), self.admin),
        )
        prop.refresh_from_db()
        self.assertEqual(prop.nightly_price, Decimal("700000.00"))

    def test_unit_price_change_is_recorded(self):
        unit = make_unit(self.make_property(), self.suite_type)
        self.save_with_price(RentalUnit, unit, "650000.00")
        record = PropertyPriceHistory.objects.get(rental_unit=unit)
        self.assertEqual(record.old_price, Decimal("600000.00"))
        self.assertEqual(record.new_price, Decimal("650000.00"))

    def test_same_price_or_other_edit_records_nothing(self):
        prop = self.make_property()
        self.save_with_price(Property, prop, "600000.00")
        prop.title = "عنوان تازه"
        form = SimpleNamespace(changed_data=["title"])
        self.model_admin(Property).save_model(self.request, prop, form, change=True)
        self.assertFalse(PropertyPriceHistory.objects.exists())

    def test_price_history_admin_is_read_only(self):
        model_admin = self.model_admin(PropertyPriceHistory)
        self.assertTrue(model_admin.has_view_permission(self.request))
        self.assertFalse(model_admin.has_add_permission(self.request))
        self.assertFalse(model_admin.has_change_permission(self.request))
        self.assertFalse(model_admin.has_delete_permission(self.request))

    # ---------- Pages render ----------
    def test_admin_pages_render(self):
        prop = self.make_submittable(self.make_property(status="pending_review"))
        PropertyVerification.objects.create(
            property_obj=prop, status=VerificationStatus.PENDING
        )
        make_unit(prop, self.suite_type)
        self.client.force_login(self.admin)
        urls = [
            reverse(f"admin:properties_{name}_changelist")
            for name in (
                "property",
                "rentalunit",
                "propertyverification",
                "propertypricehistory",
                "propertyimage",
            )
        ]
        urls.append(reverse("admin:properties_property_change", args=(prop.pk,)))
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


def create_payload(city, **overrides):
    payload = {
        "title": "ویلای جنگلی",
        "description": "ویلا نزدیک دریا",
        "accommodation_type": "villa",
        "max_guests": 6,
        "bathrooms": 2,
        "toilets": 2,
        "nightly_price": "800000.00",
        "location": {
            "city": city.pk,
            "address": "جاده ساحلی",
            "postal_code": "1234567890",
            "latitude": "36.500000",
            "longitude": "52.300000",
        },
    }
    payload.update(overrides)
    return payload


# ==================================================
#                 9) Rules (API)
# ==================================================
class RulesApiTest(BaseDataMixin, TestCase):
    ALL_KINDS = (
        {"rule_key": "smoking", "allowed": False},
        {"rule_key": "check_in", "start_time": "14:00", "end_time": "20:00"},
        {"rule_key": "extra_guests", "value": 2},
    )

    def post_property(self, **overrides):
        return self.client_for(self.owner).post(
            f"{BASE}my/", create_payload(self.city, **overrides), format="json"
        )

    def make_amenity(self):
        category = Category.objects.create(name="تفریحی", is_active=True)
        return Amenity.objects.create(name="استخر", category=category, is_active=True)

    def test_create_with_permission_time_and_quantity_rules(self):
        response = self.post_property(rules=list(self.ALL_KINDS))
        self.assertEqual(response.status_code, 201, response.content)

        prop = Property.objects.get(title="ویلای جنگلی")
        self.assertEqual(PropertyRule.objects.filter(property_obj=prop).count(), 3)
        rules = {r.rule_key: r for r in PropertyRule.objects.filter(property_obj=prop)}
        self.assertFalse(rules["smoking"].permission.allowed)
        self.assertEqual(rules["check_in"].time.start_time.strftime("%H:%M"), "14:00")
        self.assertEqual(rules["check_in"].time.end_time.strftime("%H:%M"), "20:00")
        self.assertEqual(rules["extra_guests"].quantity.value, 2)

        body = {r["rule_key"]: r for r in response.json()["rules"]}
        self.assertEqual(body["smoking"]["kind"], "permission")
        self.assertIs(body["smoking"]["allowed"], False)
        self.assertEqual(body["check_in"]["kind"], "time")
        self.assertEqual(body["check_in"]["start_time"], "14:00")
        self.assertEqual(body["check_in"]["end_time"], "20:00")
        self.assertEqual(body["extra_guests"]["kind"], "quantity")
        self.assertEqual(body["extra_guests"]["value"], 2)
        self.assertTrue(body["smoking"]["rule_label"])

    def test_patch_replaces_all_rules(self):
        public_id = self.post_property(rules=list(self.ALL_KINDS)).json()["public_id"]
        response = self.client_for(self.owner).patch(
            f"{BASE}my/{public_id}/",
            {"rules": [{"rule_key": "pets", "allowed": True}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        prop = Property.objects.get(public_id=public_id)
        self.assertEqual(
            list(prop.rules.values_list("rule_key", flat=True)), [GeneralRule.PETS]
        )
        self.assertFalse(TimeRule.objects.exists())
        self.assertFalse(QuantityRule.objects.exists())
        self.assertEqual(PermissionRule.objects.count(), 1)

    def test_duplicate_rule_is_rejected(self):
        response = self.post_property(
            rules=[
                {"rule_key": "smoking", "allowed": False},
                {"rule_key": "smoking", "allowed": True},
            ]
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["code"], "validation_error")
        self.assertIn("rules", response.json()["errors"])
        self.assertFalse(Property.objects.exists())

    def test_rule_with_foreign_or_missing_fields_is_rejected(self):
        for rule in (
            {"rule_key": "smoking", "allowed": False, "value": 1},
            {"rule_key": "smoking"},
            {"rule_key": "check_in", "start_time": "14:00"},
            {"rule_key": "check_in", "start_time": "14:00", "end_time": "14:00"},
            {"rule_key": "extra_guests", "allowed": True},
        ):
            with self.subTest(rule=rule):
                response = self.post_property(rules=[rule])
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("rules", response.json()["errors"])
        self.assertFalse(Property.objects.exists())

    def test_rule_amenity_must_be_one_of_the_property_amenities(self):
        amenity = self.make_amenity()
        rules = [{"rule_key": "pets", "allowed": True, "amenity": amenity.pk}]

        rejected = self.post_property(rules=rules)
        self.assertEqual(rejected.status_code, 400, rejected.content)
        self.assertIn("rules", rejected.json()["errors"])

        accepted = self.post_property(rules=rules, amenities=[amenity.pk])
        self.assertEqual(accepted.status_code, 201, accepted.content)
        self.assertEqual(accepted.json()["rules"][0]["amenity"], amenity.pk)
        self.assertEqual(PropertyRule.objects.get().amenity, amenity)


# ==================================================
#            10) Dynamic attributes (API)
# ==================================================
class AttributeValuesApiTest(BaseDataMixin, TestCase):
    def setUp(self):
        definitions = {
            "pool": AttributeDataType.BOOLEAN,
            "rooms": AttributeDataType.INTEGER,
            "ratio": AttributeDataType.DECIMAL,
            "note": AttributeDataType.TEXT,
        }
        self.definitions = {}
        for code, data_type in definitions.items():
            definition = AttributeDefinition.objects.create(
                code=code, name=f"ویژگی {code}", data_type=data_type
            )
            AccommodationTypeAttribute.objects.create(
                accommodation_type=self.villa, attribute_definition=definition
            )
            self.definitions[code] = definition

    def post_property(self, values):
        return self.client_for(self.owner).post(
            f"{BASE}my/",
            create_payload(self.city, attribute_values=values),
            format="json",
        )

    def test_create_stores_each_value_in_its_own_typed_column(self):
        response = self.post_property(
            [
                {"attribute": "pool", "value": True},
                {"attribute": "rooms", "value": 3},
                {"attribute": "ratio", "value": 1.5},
                {"attribute": "note", "value": "  توضیح  "},
            ]
        )
        self.assertEqual(response.status_code, 201, response.content)

        body = {v["attribute"]: v for v in response.json()["attribute_values"]}
        self.assertIs(body["pool"]["value"], True)
        self.assertEqual(body["pool"]["data_type"], "boolean")
        self.assertEqual(body["rooms"]["value"], 3)
        self.assertEqual(body["ratio"]["value"], "1.50")
        self.assertEqual(body["note"]["value"], "توضیح")

        prop = Property.objects.get(title="ویلای جنگلی")
        row = PropertyAttributeValue.objects.get(
            property_obj=prop, attribute_definition=self.definitions["pool"]
        )
        self.assertIs(row.boolean_value, True)
        self.assertIsNone(row.integer_value)
        self.assertIsNone(row.text_value)

    def test_value_must_match_the_attribute_type(self):
        for code, value in (
            ("rooms", "3"),
            ("rooms", 3.5),
            ("pool", 1),
            ("note", "   "),
            ("ratio", True),
        ):
            with self.subTest(code=code, value=value):
                response = self.post_property([{"attribute": code, "value": value}])
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("attribute_values", response.json()["errors"])
        self.assertFalse(Property.objects.exists())

    def test_attribute_not_configured_for_the_type_is_rejected(self):
        AttributeDefinition.objects.create(
            code="sauna", name="سونا", data_type=AttributeDataType.BOOLEAN
        )
        response = self.post_property([{"attribute": "sauna", "value": True}])
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("attribute_values", response.json()["errors"])

    def test_duplicate_and_unknown_attributes_are_rejected(self):
        duplicate = self.post_property(
            [
                {"attribute": "pool", "value": True},
                {"attribute": "pool", "value": False},
            ]
        )
        self.assertEqual(duplicate.status_code, 400, duplicate.content)
        unknown = self.post_property([{"attribute": "nope", "value": True}])
        self.assertEqual(unknown.status_code, 400, unknown.content)

    def test_patch_replaces_the_whole_set_of_values(self):
        prop = self.make_property()
        PropertyAttributeValue.objects.create(
            property_obj=prop,
            attribute_definition=self.definitions["pool"],
            boolean_value=True,
        )
        PropertyAttributeValue.objects.create(
            property_obj=prop,
            attribute_definition=self.definitions["rooms"],
            integer_value=3,
        )
        response = self.client_for(self.owner).patch(
            f"{BASE}my/{prop.public_id}/",
            {"attribute_values": [{"attribute": "rooms", "value": 5}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        row = PropertyAttributeValue.objects.get(property_obj=prop)
        self.assertEqual(row.attribute_definition, self.definitions["rooms"])
        self.assertEqual(row.integer_value, 5)
        self.assertIsNone(row.boolean_value)

    def test_required_attribute_blocks_submit_until_filled(self):
        mandatory = AttributeDefinition.objects.create(
            code="mandatory", name="ویژگی اجباری", data_type=AttributeDataType.INTEGER
        )
        AccommodationTypeAttribute.objects.create(
            accommodation_type=self.villa,
            attribute_definition=mandatory,
            is_required=True,
            required_from=timezone.now() - timedelta(days=1),
        )
        prop = self.make_submittable(self.make_property())
        client = self.client_for(self.owner)
        url = f"{BASE}my/{prop.public_id}/submit/"

        blocked = client.post(url, {}, format="json")
        self.assertEqual(blocked.status_code, 400, blocked.content)
        self.assertIn("ویژگی اجباری", str(blocked.json()["errors"]))

        PropertyAttributeValue.objects.create(
            property_obj=prop, attribute_definition=mandatory, integer_value=1
        )
        self.assertEqual(client.post(url, {}, format="json").status_code, 200)


# ==================================================
#        11) Unit images, cover handling, lock
# ==================================================
@override_settings(MEDIA_ROOT=MEDIA_TMP)
class UnitImageApiTest(BaseDataMixin, TestCase):
    def stored(self, **parent):
        return PropertyImage.objects.create(
            image=ContentFile(png_bytes(), name="a.png"), **parent
        )

    def image_url(self, image):
        return f"{BASE}my/images/{image.pk}/"

    def test_deleting_the_cover_promotes_the_next_image(self):
        prop = self.make_property()
        first = self.stored(property_obj=prop, is_cover=True, order=0)
        second = self.stored(property_obj=prop, order=1)
        response = self.client_for(self.owner).delete(self.image_url(first))
        self.assertEqual(response.status_code, 204)
        second.refresh_from_db()
        self.assertTrue(second.is_cover)

    def test_deleting_a_non_cover_keeps_the_cover(self):
        prop = self.make_property()
        cover = self.stored(property_obj=prop, is_cover=True, order=0)
        other = self.stored(property_obj=prop, order=1)
        response = self.client_for(self.owner).delete(self.image_url(other))
        self.assertEqual(response.status_code, 204)
        cover.refresh_from_db()
        self.assertTrue(cover.is_cover)

    def test_making_another_image_cover_unsets_the_old_one(self):
        prop = self.make_property()
        first = self.stored(property_obj=prop, is_cover=True, order=0)
        second = self.stored(property_obj=prop, order=1)
        response = self.client_for(self.owner).patch(
            self.image_url(second),
            {"is_cover": True, "alt_text": "نما"},
            format="multipart",
        )
        self.assertEqual(response.status_code, 200, response.content)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_cover)
        self.assertTrue(second.is_cover)
        self.assertEqual(second.alt_text, "نما")

    def test_upload_image_for_own_unit(self):
        unit = make_unit(self.make_property(), self.suite_type)
        response = self.client_for(self.owner).post(
            f"{BASE}my/images/",
            {"rental_unit": unit.pk, "image": png_upload()},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(unit.images.get().is_cover)

    def test_upload_parent_must_be_exactly_one_valid_own_parent(self):
        prop = self.make_property()
        unit = make_unit(prop, self.suite_type)
        theirs = make_unit(
            self.make_property(owner=self.other_owner), self.suite_type, code="x1"
        )
        client = self.client_for(self.owner)
        url = f"{BASE}my/images/"

        both = client.post(
            url,
            {
                "property": str(prop.public_id),
                "rental_unit": unit.pk,
                "image": png_upload(),
            },
            format="multipart",
        )
        self.assertEqual(both.status_code, 400, both.content)
        bad_id = client.post(
            url, {"rental_unit": "abc", "image": png_upload()}, format="multipart"
        )
        self.assertEqual(bad_id.status_code, 400, bad_id.content)
        foreign = client.post(
            url, {"rental_unit": theirs.pk, "image": png_upload()}, format="multipart"
        )
        self.assertEqual(foreign.status_code, 404, foreign.content)
        self.assertFalse(PropertyImage.objects.exists())

    def test_locked_property_blocks_unit_image_changes(self):
        prop = self.make_property(status="suspended")
        unit = make_unit(prop, self.suite_type)
        image = self.stored(rental_unit=unit, is_cover=True)
        client = self.client_for(self.owner)

        patched = client.patch(
            self.image_url(image), {"alt_text": "x"}, format="multipart"
        )
        self.assertEqual(patched.status_code, 403, patched.content)
        self.assertEqual(client.delete(self.image_url(image)).status_code, 403)
        uploaded = client.post(
            f"{BASE}my/images/",
            {"rental_unit": unit.pk, "image": png_upload()},
            format="multipart",
        )
        self.assertEqual(uploaded.status_code, 400, uploaded.content)
        image.refresh_from_db()
        self.assertEqual(image.alt_text, "")
        self.assertEqual(PropertyImage.objects.count(), 1)

    def test_other_owner_cannot_touch_unit_image(self):
        unit = make_unit(self.make_property(), self.suite_type)
        image = self.stored(rental_unit=unit, is_cover=True)
        response = self.client_for(self.other_owner).delete(self.image_url(image))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(PropertyImage.objects.filter(pk=image.pk).exists())


# ==================================================
#        12) Parent filter on the "my" lists
# ==================================================
class ParentFilterApiTest(BaseDataMixin, TestCase):
    def test_invalid_property_filter_returns_400(self):
        client = self.client_for(self.owner)
        for path in ("my/units/", "my/cancellation-policies/"):
            with self.subTest(path=path):
                response = client.get(f"{BASE}{path}?property=zzz")
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.json()["code"], "validation_error")

    def test_property_filter_returns_only_that_property(self):
        mine, other = self.make_property(), self.make_property(title="دومی")
        make_unit(mine, self.suite_type, code="a")
        make_unit(other, self.suite_type, code="b")
        client = self.client_for(self.owner)
        everything = client.get(f"{BASE}my/units/").json()
        filtered = client.get(f"{BASE}my/units/?property={mine.public_id}").json()
        self.assertEqual(everything["count"], 2)
        self.assertEqual(filtered["count"], 1)

    def test_create_unit_needs_a_valid_property_field(self):
        client = self.client_for(self.owner)
        for payload in ({}, {"property": "zzz"}):
            with self.subTest(payload=payload):
                response = client.post(f"{BASE}my/units/", payload, format="json")
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("property", response.json()["errors"])
