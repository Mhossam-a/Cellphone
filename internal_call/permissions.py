"""Messages and call logs are private to the two people in them.

These hooks make list views, reports, search, links and private attachments respect that.
Administrator still sees everything (Frappe skips permission checks for Administrator).
"""

import frappe


def _parties_condition(table, first, second, user):
	user = user or frappe.session.user
	if user == "Administrator":
		return ""
	who = frappe.db.escape(user)
	return f"(`tab{table}`.`{first}` = {who} or `tab{table}`.`{second}` = {who})"


def message_query(user=None, **kwargs):
	return _parties_condition("Internal Message", "sender", "receiver", user)


def call_query(user=None, **kwargs):
	return _parties_condition("Internal Call Log", "caller", "callee", user)


def message_has_permission(doc, ptype=None, user=None, **kwargs):
	user = user or frappe.session.user
	return user == "Administrator" or user in (doc.sender, doc.receiver)


def call_has_permission(doc, ptype=None, user=None, **kwargs):
	user = user or frappe.session.user
	return user == "Administrator" or user in (doc.caller, doc.callee)
