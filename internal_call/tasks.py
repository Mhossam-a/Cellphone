"""Scheduled cleanup: calls left Ringing or Answered because a browser closed, and old presence entries."""

import frappe
from frappe.utils import get_datetime, now_datetime

from internal_call import api, logic


def cleanup():
	settings = api.get_settings()
	now = now_datetime()
	rows = frappe.get_all(
		api.CALL_LOG,
		filters={"status": ["in", list(logic.ACTIVE_STATUSES)]},
		fields=["name", "status", "started_at", "answered_at"],
	)
	for row in rows:
		action = logic.stale_action(
			row.status,
			get_datetime(row.started_at) if row.started_at else None,
			get_datetime(row.answered_at) if row.answered_at else None,
			now,
			settings.ring_timeout,
		)
		if not action:
			continue
		log = frappe.db.get_value(api.CALL_LOG, row.name, api.CALL_FIELDS, as_dict=True, for_update=True)
		if log and log.status in logic.ACTIVE_STATUSES:
			# The system acts as neither party: "timeout" gives Missed, "end" gives Ended.
			api._finish(log, action, actor=None)
		frappe.db.commit()

	try:
		presence = logic.presence_map(frappe.cache.hgetall(api.PRESENCE_KEY))
		for user in logic.stale_presence(presence, now.timestamp()):
			frappe.cache.hdel(api.PRESENCE_KEY, user)
	except Exception:
		frappe.log_error(title="Internal Call: presence cleanup failed")


# ---------------------------------------------------------------- data retention (daily)

FILE_BATCH = 500  # files are deleted one by one (the file on disk too), so fewer per run
ROW_BATCH = 5000


def apply_retention():
	"""Delete what is older than the days set in Internal Call Settings > Data Retention.
	0 keeps everything. Runs daily and deletes in batches, so a large backlog takes a few days."""
	settings = api.get_settings()
	now = now_datetime()
	for step, days in (
		(_delete_old_attachments, settings.get("delete_attachments_after")),
		(_delete_old_recordings, settings.get("delete_recordings_after")),
		(_delete_old_messages, settings.get("delete_messages_after")),
		(_delete_old_call_logs, settings.get("delete_call_logs_after")),
	):
		cutoff = logic.retention_cutoff(now, days)
		if not cutoff:
			continue
		try:
			step(cutoff)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Internal Call: retention step {step.__name__} failed")


def _delete_files(filters):
	"""Delete File records and their files on disk; returns the names of the documents they were on."""
	rows = frappe.get_all("File", filters=filters, fields=["name", "attached_to_name"], limit_page_length=FILE_BATCH)
	owners = []
	for row in rows:
		frappe.delete_doc("File", row.name, ignore_permissions=True, delete_permanently=True)
		owners.append(row.attached_to_name)
	return [o for o in owners if o]


def _clear_field(doctype, field, names):
	if not names:
		return
	table = frappe.qb.DocType(doctype)
	frappe.qb.update(table).set(table[field], None).where(table.name.isin(list(set(names)))).run()


def _delete_old_attachments(cutoff):
	names = _delete_files({"attached_to_doctype": api.MESSAGE, "creation": ["<", cutoff]})
	_clear_field(api.MESSAGE, "attachment", names)


def _delete_old_recordings(cutoff):
	names = _delete_files({"attached_to_doctype": api.CALL_LOG, "creation": ["<", cutoff]})
	_clear_field(api.CALL_LOG, "recording", names)


def _delete_old_messages(cutoff):
	# Files first, so no file is left pointing at a deleted message.
	_clear_field(
		api.MESSAGE,
		"attachment",
		_delete_files({"attached_to_doctype": api.MESSAGE, "creation": ["<", cutoff]}),
	)
	names = frappe.get_all(
		api.MESSAGE,
		filters={"creation": ["<", cutoff], "attachment": ["is", "not set"]},
		pluck="name",
		limit_page_length=ROW_BATCH,
	)
	if names:
		frappe.db.delete(api.MESSAGE, {"name": ["in", names]})
	# 1:1 conversations with nothing left disappear from the list; groups stay.
	old = frappe.get_all(
		api.THREAD,
		filters={"conversation_type": logic.DIRECT, "last_at": ["<", cutoff]},
		pluck="name",
		limit_page_length=ROW_BATCH,
	)
	if old:
		frappe.db.delete(api.MEMBER, {"thread": ["in", old]})
		frappe.db.delete(api.THREAD, {"name": ["in", old]})


def _delete_old_call_logs(cutoff):
	names = frappe.get_all(
		api.CALL_LOG,
		filters={"creation": ["<", cutoff], "status": ["not in", list(logic.ACTIVE_STATUSES)]},
		pluck="name",
		limit_page_length=ROW_BATCH,
	)
	if not names:
		return
	_delete_files({"attached_to_doctype": api.CALL_LOG, "attached_to_name": ["in", names]})
	if frappe.db.exists("File", {"attached_to_doctype": api.CALL_LOG, "attached_to_name": ["in", names]}):
		return  # more recordings than one batch: delete the logs on a later run
	frappe.db.delete(api.CALL_LOG, {"name": ["in", names]})
