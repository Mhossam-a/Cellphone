import frappe
from frappe.model.document import Document


class InternalCallLog(Document):
	pass


def on_doctype_update():
	frappe.db.add_index("Internal Call Log", ["callee", "status"])
	frappe.db.add_index("Internal Call Log", ["caller", "creation"])
