import ast
import inspect
import uuid

from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from . import services
from .models import PropertyStatus
from .services import NotBookable, get_bookable_property
from .tests import BaseDataMixin

NOT_PUBLISHED = [s for s in PropertyStatus.values if s != PropertyStatus.PUBLISHED]


class BookablePropertyTest(BaseDataMixin, TestCase):
    def test_published_property_is_returned(self):
        prop = self.make_property(status=PropertyStatus.PUBLISHED)
        self.assertEqual(get_bookable_property(prop.public_id), prop)
        self.assertEqual(get_bookable_property(str(prop.public_id)), prop)

    def test_returned_property_exposes_contract_fields(self):
        prop = self.make_property(status=PropertyStatus.PUBLISHED, max_guests=7)
        found = get_bookable_property(prop.public_id)
        self.assertEqual(found.max_guests, 7)
        self.assertEqual(found.nightly_price, prop.nightly_price)
        self.assertEqual(found.title, prop.title)

    def test_every_non_published_status_is_not_bookable(self):
        for status in NOT_PUBLISHED:
            with self.subTest(status=status):
                prop = self.make_property(status=status)
                with self.assertRaises(NotBookable):
                    get_bookable_property(prop.public_id)

    def test_unknown_or_invalid_ids_are_not_bookable(self):
        for value in (uuid.uuid4(), "not-a-uuid", "", None, 12):
            with self.subTest(value=value), self.assertRaises(NotBookable):
                get_bookable_property(value)

    def test_lock_works_inside_transaction(self):
        prop = self.make_property(status=PropertyStatus.PUBLISHED)
        with transaction.atomic():
            self.assertEqual(get_bookable_property(prop.public_id, lock=True), prop)

    def test_lock_does_not_make_unpublished_bookable(self):
        prop = self.make_property(status=PropertyStatus.PAUSED)
        with transaction.atomic(), self.assertRaises(NotBookable):
            get_bookable_property(prop.public_id, lock=True)


class ContractBoundaryTest(BaseDataMixin, TestCase):
    def test_functions_only_read(self):
        prop = self.make_property(status=PropertyStatus.PUBLISHED)
        before = (prop.updated_at, prop.status)
        with CaptureQueriesContext(connection) as queries:
            get_bookable_property(prop.public_id)
        for query in queries:
            self.assertTrue(query["sql"].lstrip().upper().startswith("SELECT"))
        prop.refresh_from_db()
        self.assertEqual(before, (prop.updated_at, prop.status))

    def test_services_import_nothing_from_other_apps(self):
        tree = ast.parse(inspect.getsource(services))
        modules = [
            node.module or ""
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        ] + [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        for forbidden in ("bookings", "payments", "wallet", "accounts"):
            self.assertFalse(
                [m for m in modules if forbidden in m],
                f"services.py must not import {forbidden}",
            )
