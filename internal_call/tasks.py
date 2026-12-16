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
