import frappe
from frappe.model.document import Document

from internal_call import logic


class InternalMessage(Document):
	def validate(self):
		# Messages are created by internal_call.api.send_message; keep the conversation key right
		# even if a record is created another way (data import, console).
		self.conversation = logic.conversation_key(self.sender, self.receiver)


def on_doctype_update():
	frappe.db.add_index("Internal Message", ["conversation", "creation"])
	frappe.db.add_index("Internal Message", ["receiver", "read_at"])
