from decimal import Decimal
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from .models import CancellationPolicy, PropertyStatus, RentalUnit
from .tests import BASE, BaseDataMixin
from .views import PropertyViewSet

SECRET = "secret-internal-detail"


class OwnedChildrenSecurityBase(BaseDataMixin):
    def make_unit(self, prop, code="u1"):
        return RentalUnit.objects.create(
            property=prop,
            rental_unit_type=self.suite_type,
            title="واحد تست",
            code=code,
            nightly_price=Decimal("600000.00"),
            max_guests=2,
        )

    def make_policy(self, prop, user=None):
        response = self.client_for(user or self.owner).post(
            f"{BASE}my/cancellation-policies/",
            {
                "property": str(prop.public_id),
                "title": "سیاست تست",
                "description": "توضیحات سیاست لغو رزرو",
                "rules": [
                    {
                        "hours_before_checkin": 48,
                        "refund_percentage": "100.00",
                        "priority": 1,
                        "note": "لغو رزرو طبق شرایط تعیین‌شده",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        return CancellationPolicy.objects.get(pk=response.json()["id"])

    def unit_url(self, unit):
        return f"{BASE}my/units/{unit.pk}/"

    def policy_url(self, policy):
        return f"{BASE}my/cancellation-policies/{policy.pk}/"


class UnitAndPolicyIdorTest(OwnedChildrenSecurityBase, TestCase):
    def test_other_owner_cannot_read_edit_or_delete_unit(self):
        unit = self.make_unit(self.make_property())
        client = self.client_for(self.other_owner)
        self.assertEqual(client.get(self.unit_url(unit)).status_code, 404)
        self.assertEqual(
            client.patch(
                self.unit_url(unit), {"title": "هک"}, format="json"
            ).status_code,
            404,
        )
        self.assertEqual(client.delete(self.unit_url(unit)).status_code, 404)
        unit.refresh_from_db()
        self.assertEqual(unit.title, "واحد تست")

    def test_other_owner_list_does_not_include_unit(self):
        self.make_unit(self.make_property())
        response = self.client_for(self.other_owner).get(f"{BASE}my/units/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)

    def test_other_owner_cannot_read_edit_or_delete_policy(self):
        policy = self.make_policy(self.make_property())
        client = self.client_for(self.other_owner)
        self.assertEqual(client.get(self.policy_url(policy)).status_code, 404)
        self.assertEqual(
            client.patch(
                self.policy_url(policy), {"title": "هک"}, format="json"
            ).status_code,
            404,
        )
        self.assertEqual(client.delete(self.policy_url(policy)).status_code, 404)
        policy.refresh_from_db()
        self.assertEqual(policy.title, "سیاست تست")

    def test_other_owner_list_does_not_include_policy(self):
        self.make_policy(self.make_property())
        response = self.client_for(self.other_owner).get(
            f"{BASE}my/cancellation-policies/"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)

    def test_create_policy_for_other_owners_property_is_404(self):
        theirs = self.make_property(owner=self.other_owner)
        response = self.client_for(self.owner).post(
            f"{BASE}my/cancellation-policies/",
            {
                "property": str(theirs.public_id),
                "title": "x",
                "description": "Test cancellation policy",
                "rules": [
                    {
                        "hours_before_checkin": 24,
                        "refund_percentage": "50.00",
                        "priority": 1,
                        "note": "Test cancellation rule",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(CancellationPolicy.objects.exists())

    def test_anonymous_gets_401_on_every_unit_and_policy_route(self):
        unit = self.make_unit(self.make_property())
        policy = self.make_policy(self.make_property())
        client = self.client_for()
        for method, url in (
            ("get", f"{BASE}my/units/"),
            ("post", f"{BASE}my/units/"),
            ("get", self.unit_url(unit)),
            ("patch", self.unit_url(unit)),
            ("delete", self.unit_url(unit)),
            ("get", f"{BASE}my/cancellation-policies/"),
            ("post", f"{BASE}my/cancellation-policies/"),
            ("get", self.policy_url(policy)),
            ("patch", self.policy_url(policy)),
            ("delete", self.policy_url(policy)),
        ):
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(client, method)(url).status_code, 401)

    def test_non_owner_role_gets_403_on_unit_and_policy_routes(self):
        unit = self.make_unit(self.make_property())
        policy = self.make_policy(self.make_property())
        client = self.client_for(self.customer)
        for method, url in (
            ("get", f"{BASE}my/units/"),
            ("get", self.unit_url(unit)),
            ("delete", self.unit_url(unit)),
            ("get", f"{BASE}my/cancellation-policies/"),
            ("get", self.policy_url(policy)),
            ("delete", self.policy_url(policy)),
        ):
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(client, method)(url).status_code, 403)
        self.assertTrue(RentalUnit.objects.filter(pk=unit.pk).exists())
        self.assertTrue(CancellationPolicy.objects.filter(pk=policy.pk).exists())


class UnitAndPolicyMassAssignmentTest(OwnedChildrenSecurityBase, TestCase):
    def test_unit_patch_cannot_change_status_or_move_to_other_property(self):
        mine = self.make_property()
        theirs = self.make_property(owner=self.other_owner)
        unit = self.make_unit(mine)
        self.client_for(self.owner).patch(
            self.unit_url(unit),
            {
                "title": "عنوان جدید",
                "status": PropertyStatus.PUBLISHED,
                "property": str(theirs.public_id),
            },
            format="json",
        )
        unit.refresh_from_db()
        self.assertEqual(unit.property, mine)
        self.assertEqual(unit.status, PropertyStatus.DRAFT)

    def test_policy_patch_cannot_move_to_other_property(self):
        mine = self.make_property()
        theirs = self.make_property(owner=self.other_owner)
        policy = self.make_policy(mine)
        self.client_for(self.owner).patch(
            self.policy_url(policy),
            {"title": "عنوان جدید", "property": str(theirs.public_id)},
            format="json",
        )
        policy.refresh_from_db()
        self.assertEqual(policy.property_obj, mine)

    def test_locked_property_blocks_unit_and_policy_edits(self):
        for status in (PropertyStatus.SUSPENDED, PropertyStatus.ARCHIVED):
            with self.subTest(status=status):
                prop = self.make_property(status=status)
                unit = self.make_unit(prop)
                policy = self.make_policy(self.make_property())
                CancellationPolicy.objects.filter(pk=policy.pk).update(
                    property_obj=prop
                )
                client = self.client_for(self.owner)
                unit_response = client.patch(
                    self.unit_url(unit), {"title": "x"}, format="json"
                )
                policy_response = client.patch(
                    self.policy_url(policy), {"title": "x"}, format="json"
                )
                self.assertIn(unit_response.status_code, (400, 403))
                self.assertIn(policy_response.status_code, (400, 403))
                unit.refresh_from_db()
                policy.refresh_from_db()
                self.assertNotEqual(unit.title, "x")
                self.assertNotEqual(policy.title, "x")


class UnexpectedErrorTest(BaseDataMixin, TestCase):
    def test_unexpected_exception_returns_generic_500_and_is_logged(self):
        client = APIClient(raise_request_exception=False)
        with (
            mock.patch.object(
                PropertyViewSet, "list", side_effect=RuntimeError(SECRET)
            ),
            self.assertLogs("django.request", level="ERROR"),
        ):
            response = client.get(BASE)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["code"], "server_error")
        self.assertEqual(set(response.json()), {"code", "message"})
        body = response.content.decode()
        for leaked in (SECRET, "Traceback", "RuntimeError", "properties/views"):
            self.assertNotIn(leaked, body)
