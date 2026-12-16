"""Messages, conversations and call logs are private to the people in them.

These hooks make list views, reports, search, links and private attachments respect that.
Administrator still sees everything (Frappe skips permission checks for Administrator).
A recorded call can also be opened by the roles in Internal Call Settings > Roles That Can
Listen to Recordings.
"""

import frappe

MEMBER = "Internal Conversation Member"


def _user(user):
	return user or frappe.session.user


def _is_member(thread, user):
	return bool(thread and frappe.db.exists(MEMBER, {"thread": thread, "user": user}))


def _member_threads_sql(who):
	return f"(select `thread` from `tab{MEMBER}` where `user` = {who})"


def message_query(user=None, **kwargs):
	user = _user(user)
	if user == "Administrator":
		return ""
	who = frappe.db.escape(user)
	table = "`tabInternal Message`"
	return (
		f"({table}.`sender` = {who} or {table}.`receiver` = {who}"
		f" or {table}.`thread` in {_member_threads_sql(who)})"
	)


def message_has_permission(doc, ptype=None, user=None, **kwargs):
	user = _user(user)
	if user == "Administrator" or user in (doc.sender, doc.receiver):
		return True
	return _is_member(doc.get("thread"), user)


def thread_query(user=None, **kwargs):
	user = _user(user)
	if user == "Administrator":
		return ""
	return f"`tabInternal Conversation`.`name` in {_member_threads_sql(frappe.db.escape(user))}"


def thread_has_permission(doc, ptype=None, user=None, **kwargs):
	user = _user(user)
	return user == "Administrator" or _is_member(doc.name, user)


def member_query(user=None, **kwargs):
	user = _user(user)
	if user == "Administrator":
		return ""
	return f"`tab{MEMBER}`.`user` = {frappe.db.escape(user)}"


def member_has_permission(doc, ptype=None, user=None, **kwargs):
	user = _user(user)
	return user in ("Administrator", doc.user)


def _recording_roles():
	try:
		settings = frappe.get_cached_doc("Internal Call Settings")
	except Exception:
		return set()
	return {row.role for row in (settings.get("recording_access_roles") or []) if row.role}


def _listens_to_recordings(user):
	return bool(_recording_roles() & set(frappe.get_roles(user)))


def call_query(user=None, **kwargs):
	user = _user(user)
	if user == "Administrator":
		return ""
	who = frappe.db.escape(user)
	table = "`tabInternal Call Log`"
	condition = f"{table}.`caller` = {who} or {table}.`callee` = {who}"
	if _listens_to_recordings(user):
		condition += f" or {table}.`recorded` = 1"
	return f"({condition})"


def call_has_permission(doc, ptype=None, user=None, **kwargs):
	user = _user(user)
	if user == "Administrator" or user in (doc.caller, doc.callee):
		return True
	return bool(doc.get("recorded")) and ptype in (None, "read", "print", "report") and _listens_to_recordings(user)
