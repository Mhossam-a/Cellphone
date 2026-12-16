import frappe
from frappe import _
from frappe.model.document import Document

from internal_call import logic


class InternalCallSettings(Document):
	def validate(self):
		if not 10 <= logic.positive_int(self.ring_timeout, 30) <= 120:
			frappe.throw(
				_("Ring Timeout must be between 10 and 120 seconds, not {0}.").format(self.ring_timeout),
				title=_("Internal Call Settings"),
			)
		for url in logic.split_urls(self.stun_urls):
			if not url.startswith(("stun:", "stuns:")):
				frappe.throw(_("STUN URL {0} must start with stun: or stuns:.").format(frappe.bold(url)))
		for url in logic.split_urls(self.turn_urls):
			if not url.startswith(("turn:", "turns:")):
				frappe.throw(_("TURN URL {0} must start with turn: or turns:.").format(frappe.bold(url)))
		if self.turn_urls and self.turn_auth == "Static" and not self.turn_username:
			frappe.throw(_("Enter the TURN Username, or change TURN Authentication."))
