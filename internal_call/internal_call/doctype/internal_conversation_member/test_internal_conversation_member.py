import frappe

from internal_call.tests import InternalCallTestCase

# Link fields make Frappe build test records for the linked doctypes down the ERPNext chain.
# List the ones this test does not need so a missing app does not break setUpClass.
test_ignore = []
IGNORE_TEST_RECORD_DEPENDENCIES = test_ignore


class TestInternalConversationMember(InternalCallTestCase):
	def test_can_insert(self):
		# Fill the required fields, then:
		# doc = frappe.get_doc({"doctype": "Internal Conversation Member", ...}).insert()
		# self.assertTrue(doc.name)
		pass
