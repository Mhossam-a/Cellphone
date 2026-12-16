import frappe
from frappe import _
from frappe.model.document import Document


class InternalCallProfile(Document):
	def validate(self):
		# Rules go to internal_call/logic.py as pure functions; call them from here.
		pass
