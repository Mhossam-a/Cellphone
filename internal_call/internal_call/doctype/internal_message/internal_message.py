import frappe
from frappe.model.document import Document

from internal_call import logic


class InternalMessage(Document):
	def validate(self):
		# Messages are created by internal_call.api.send_message. A 1:1 message keeps the old
		# conversation key; a group message has no receiver and uses its group as the key.
		if self.receiver:
			self.conversation = logic.conversation_key(self.sender, self.receiver)
			if not self.thread:
				self.thread = logic.direct_thread_name(self.conversation)
		elif self.thread:
			self.conversation = self.thread


def on_doctype_update():
	frappe.db.add_index("Internal Message", ["conversation", "creation"])
	frappe.db.add_index("Internal Message", ["thread", "creation"])
	frappe.db.add_index("Internal Message", ["receiver", "read_at"])
