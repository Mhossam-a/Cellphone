import frappe
from frappe.model.document import Document

from internal_call import logic


class InternalConversation(Document):
	"""A 1:1 conversation or a group. Created by internal_call.api, never from the Desk."""

	def autoname(self):
		# A fixed name for a 1:1 thread, so two first messages at the same moment cannot make two.
		if self.conversation_type == logic.DIRECT and self.direct_key:
			self.name = logic.direct_thread_name(self.direct_key)


def on_doctype_update():
	frappe.db.add_index("Internal Conversation", ["conversation_type", "last_at"])
