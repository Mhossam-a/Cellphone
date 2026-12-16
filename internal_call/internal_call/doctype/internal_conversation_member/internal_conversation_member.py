import frappe
from frappe.model.document import Document

from internal_call import logic


class InternalConversationMember(Document):
	"""One person in one conversation: their unread count and when they last read it."""

	def autoname(self):
		self.name = logic.member_name(self.thread, self.user)


def on_doctype_update():
	# The conversation list of a user, newest first, and "is this user a member".
	frappe.db.add_index("Internal Conversation Member", ["user", "last_at"])
	frappe.db.add_index("Internal Conversation Member", ["thread", "user"])
