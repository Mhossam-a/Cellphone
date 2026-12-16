"""Phase 2: every 1:1 conversation gets an Internal Conversation with two members, so the
conversation list reads one row per conversation instead of every message."""

import frappe
from frappe.utils import cint

from internal_call import api, logic


def execute():
	conversations = frappe.db.sql(
		"""select conversation from `tabInternal Message`
		where ifnull(receiver, '') != '' and ifnull(thread, '') = ''
		group by conversation""",
		pluck=True,
	)
	for key in conversations:
		users = str(key).split("::")
		if len(users) != 2 or not all(frappe.db.exists("User", u) for u in users):
			continue
		try:
			_build(key, users)
		except Exception:
			frappe.log_error(title=f"Internal Call: could not build the conversation {key}")


def _build(key, users):
	thread = api._ensure_direct_thread(users[0], users[1])
	message = frappe.qb.DocType(api.MESSAGE)
	frappe.qb.update(message).set(message.thread, thread).where(message.conversation == key).run()
	last = frappe.get_all(
		api.MESSAGE,
		filters={"conversation": key},
		fields=["name", "sender", "message_type", "creation"],
		order_by="creation desc",
		limit_page_length=1,
	)
	if not last:
		return
	last = last[0]
	frappe.db.set_value(
		api.THREAD,
		thread,
		{"last_at": last.creation, "last_message": last.name, "last_sender": last.sender, "last_type": last.message_type},
		update_modified=False,
	)
	for user in users:
		unread = frappe.db.count(api.MESSAGE, {"conversation": key, "receiver": user, "read_at": ["is", "not set"]})
		# v16 refuses SQL functions in get_value fields, so plain SQL here.
		last_read = frappe.db.sql(
			"select max(read_at) from `tabInternal Message` where conversation = %s and receiver = %s",
			(key, user),
		)[0][0]
		frappe.db.set_value(
			api.MEMBER,
			logic.member_name(thread, user),
			{"unread": cint(unread), "last_at": last.creation, "last_read_at": last_read},
			update_modified=False,
		)
