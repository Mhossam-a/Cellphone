"""Shared test base class that works on Frappe v15 and v16."""

try:  # v16 (and recent v15)
	from frappe.tests import IntegrationTestCase as _Base
except ImportError:  # older v15
	from frappe.tests.utils import FrappeTestCase as _Base


class InternalCallTestCase(_Base):
	"""Use for tests that need a site. Pure-logic tests use plain unittest.TestCase (see test_logic.py)."""


__all__ = ["InternalCallTestCase"]
