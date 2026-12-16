"""Whitelisted API of Internal Call.

Every function here can be called by any logged-in user with any arguments, so each one:
- takes the acting user from frappe.session.user, never from an argument;
- checks that this user is a party of the call or conversation it touches;
- sends realtime events with user=... only (never to a broad room).
The rules themselves live in logic.py.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime

from internal_call import logic

CALL_LOG = "Internal Call Log"
MESSAGE = "Internal Message"
SETTINGS = "Internal Call Settings"
PRESENCE_KEY = "internal_call_presence"

EVENT_INCOMING = "internal_call_incoming"
EVENT_UPDATE = "internal_call_update"
EVENT_SIGNAL = "internal_call_signal"
EVENT_MESSAGE = "internal_call_message"
EVENT_READ = "internal_call_read"

CALL_FIELDS = [
	"name",
	"caller",
	"callee",
	"call_type",
	"status",
	"started_at",
	"answered_at",
	"ended_at",
	"duration",
	"caller_client",
	"callee_client",
]
MESSAGE_FIELDS = [
	"name",
	"sender",
	"receiver",
	"message_type",
	"content",
	"attachment",
	"file_name",
	"voice_duration",
	"read_at",
	"creation",
]


# ---------------------------------------------------------------- helpers


def get_settings():
	return frappe.get_cached_doc(SETTINGS)


def _ensure_enabled():
	if not cint(get_settings().enabled):
		frappe.throw(_("Internal Call is turned off."), title=_("Internal Call"))


def _me():
	user = frappe.session.user
	if user in ("Guest", None) or frappe.get_cached_value("User", user, "user_type") != "System User":
		frappe.throw(_("Only system users can use Internal Call."), frappe.PermissionError)
	return user


def _target(user, allow_disabled=False):
	"""The other person, checked: an existing system user who is not the session user."""
	user = str(user or "").strip()
	info = frappe.db.get_value("User", user, ["name", "full_name", "enabled", "user_type"], as_dict=True)
	if not info or user in ("Guest", "Administrator") or info.user_type != "System User":
		frappe.throw(_("User {0} cannot be contacted.").format(frappe.bold(user)), title=_("Internal Call"))
	if not allow_disabled and not cint(info.enabled):
		frappe.throw(_("User {0} is disabled.").format(frappe.bold(info.full_name or user)))
	if user == frappe.session.user:
		frappe.throw(_("You cannot call or message yourself."))
	return info


def _full_name(user):
	return frappe.db.get_value("User", user, "full_name") or user


def _presence():
	try:
		return frappe.cache.hgetall(PRESENCE_KEY) or {}
	except Exception:
		return {}


def _online(user, presence=None, now_ts=None):
	presence = _presence() if presence is None else presence
	now_ts = now_ts if now_ts is not None else now_datetime().timestamp()
	return logic.is_online(presence.get(user), now_ts)


def _user_lang(user):
	try:
		from frappe.translate import get_user_lang

		return get_user_lang(user)
	except Exception:
		return None


def _notify_missed(log):
	"""Bell notification for the callee, so a call is not lost when their browser was closed."""
	try:
		lang = _user_lang(log.callee)
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": log.callee,
				"from_user": log.caller,
				"type": "Alert",
				"document_type": CALL_LOG,
				"document_name": log.name,
				"subject": _("Missed call from {0}", lang=lang).format(_full_name(log.caller)),
			}
		).insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="Internal Call: missed call notification failed")


def _call_payload(log):
	return {
		"call": log.name,
		"caller": log.caller,
		"callee": log.callee,
		"call_type": log.call_type,
		"status": log.status,
		"caller_client": log.caller_client,
		"callee_client": log.callee_client,
		"duration": cint(log.duration),
	}


def _publish_call_update(log):
	payload = _call_payload(log)
	for user in {log.caller, log.callee}:
		frappe.publish_realtime(EVENT_UPDATE, payload, user=user, after_commit=True)


def _load_call(call, for_update=False):
	log = frappe.db.get_value(CALL_LOG, call, CALL_FIELDS, as_dict=True, for_update=for_update)
	if not log:
		frappe.throw(_("Call {0} was not found.").format(call))
	if frappe.session.user not in (log.caller, log.callee):
		frappe.throw(_("This call is not yours."), frappe.PermissionError)
	return log


def _finish(log, action, actor=None):
	"""Move a call with `action`; returns the updated log, or the unchanged one when not allowed."""
	is_caller = actor == log.caller
	new_status = logic.next_status(log.status, action, is_caller)
	if not new_status:
		return log
	now = now_datetime()
	values = {"status": new_status}
	if new_status == logic.ANSWERED:
		values["answered_at"] = now
	else:
		values.update(
			ended_at=now,
			ended_by=actor,
			duration=logic.call_duration(get_datetime(log.answered_at) if log.answered_at else None, now),
		)
	frappe.db.set_value(CALL_LOG, log.name, values)
	log.update(values)
	if new_status == logic.MISSED:
		_notify_missed(log)
	_publish_call_update(log)
	return log


def _new_call(caller, callee, call_type, status, client_id):
	now = now_datetime()
	doc = frappe.get_doc(
		{
			"doctype": CALL_LOG,
			"caller": caller,
			"callee": callee,
			"call_type": call_type,
			"status": status,
			"started_at": now,
			"ended_at": None if status in logic.ACTIVE_STATUSES else now,
			"caller_client": client_id,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def _unread_summary(user):
	messages = frappe.db.count(MESSAGE, {"receiver": user, "read_at": ["is", "not set"]})
	missed = frappe.db.count(
		CALL_LOG, {"callee": user, "status": ["in", list(logic.UNSEEN_FOR_CALLEE)], "seen_by_callee": 0}
	)
	return {"messages": messages, "missed_calls": missed}


# ---------------------------------------------------------------- start-up and presence


@frappe.whitelist()
def get_bootstrap():
	"""What the phone panel needs when the Desk opens."""
	settings = get_settings()
	user = frappe.session.user
	if not cint(settings.enabled) or frappe.get_cached_value("User", user, "user_type") != "System User":
		return {"enabled": 0}
	info = frappe.db.get_value("User", user, ["full_name", "user_image"], as_dict=True) or {}
	return {
		"enabled": 1,
		"allow_video": cint(settings.allow_video),
		"ring_timeout": logic.positive_int(settings.ring_timeout, 30),
		"me": {"user": user, "full_name": info.get("full_name") or user, "image": info.get("user_image")},
		"unread": _unread_summary(user),
	}


@frappe.whitelist(methods=["POST"])
def heartbeat():
	"""Mark the session user online and return the badge counts (in case a realtime event was lost)."""
	user = _me()
	frappe.cache.hset(PRESENCE_KEY, user, now_datetime().timestamp())
	return _unread_summary(user)


@frappe.whitelist()
def get_contacts(search=None, online_only=0, limit=100):
	"""System users with their employee number, sorted by best match, then online, then name."""
	me = _me()
	limit = min(logic.positive_int(limit, 100), 500)
	users = frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest", me]]},
		fields=["name", "full_name", "user_image"],
		limit_page_length=0,
	)
	employees = {}
	if frappe.db.exists("DocType", "Employee"):
		for emp in frappe.get_all(
			"Employee",
			filters={"user_id": ["is", "set"], "status": "Active"},
			fields=["name", "employee_name", "user_id", "designation"],
			limit_page_length=0,
		):
			employees.setdefault(emp.user_id, emp)

	presence = _presence()
	now_ts = now_datetime().timestamp()
	out = []
	for user in users:
		emp = employees.get(user.name) or {}
		full_name = user.full_name or emp.get("employee_name") or user.name
		score = logic.match_score(search, emp.get("name"), full_name, user.name)
		if not score:
			continue
		online = logic.is_online(presence.get(user.name), now_ts)
		if cint(online_only) and not online:
			continue
		out.append(
			{
				"user": user.name,
				"full_name": full_name,
				"image": user.user_image,
				"employee": emp.get("name"),
				"designation": emp.get("designation"),
				"online": online,
				"score": score,
			}
		)
	return logic.sort_contacts(out)[:limit]


# ---------------------------------------------------------------- calls


@frappe.whitelist()
def get_ice_servers():
	"""STUN/TURN list for RTCPeerConnection. A shared TURN secret becomes a temporary password here."""
	me = _me()
	settings = get_settings()
	auth = settings.turn_auth or "None"
	username = password = None
	if auth == "Static":
		username = settings.turn_username
		password = settings.get_password("turn_password", raise_exception=False)
	elif auth == "Shared Secret":
		secret = settings.get_password("turn_secret", raise_exception=False)
		if secret:
			username, password = logic.turn_credentials(
				secret, me, settings.turn_credential_ttl, now_datetime().timestamp()
			)
	return logic.ice_servers(settings.stun_urls, settings.turn_urls, auth, username, password)


@frappe.whitelist(methods=["POST"])
def start_call(callee, video=0, client_id=None):
	"""Ring `callee`. Returns {"call", "result"} where result is ringing, busy or offline."""
	_ensure_enabled()
	me = _me()
	target = _target(callee)
	settings = get_settings()
	video = cint(video) and cint(settings.allow_video)
	call_type = "Video" if video else "Voice"
	client_id = logic.clean_client_id(client_id)
	ring_timeout = logic.positive_int(settings.ring_timeout, 30)
	now = now_datetime()

	if not _online(target.name):
		log = _new_call(me, target.name, call_type, logic.MISSED, client_id)
		_notify_missed(log)
		return {"call": log.name, "result": "offline", "status": log.status}

	active = frappe.get_all(
		CALL_LOG,
		filters={"status": ["in", list(logic.ACTIVE_STATUSES)]},
		or_filters={"caller": target.name, "callee": target.name},
		fields=["status", "started_at", "answered_at"],
	)
	if logic.is_busy(active, now, ring_timeout):
		log = _new_call(me, target.name, call_type, logic.BUSY, client_id)
		_notify_missed(log)
		return {"call": log.name, "result": "busy", "status": log.status}

	log = _new_call(me, target.name, call_type, logic.RINGING, client_id)
	frappe.publish_realtime(
		EVENT_INCOMING,
		{
			"call": log.name,
			"caller": me,
			"caller_name": _full_name(me),
			"call_type": call_type,
			"ring_timeout": ring_timeout,
		},
		user=target.name,
		after_commit=True,
	)
	return {"call": log.name, "result": "ringing", "status": log.status, "ring_timeout": ring_timeout}


@frappe.whitelist(methods=["POST"])
def accept_call(call, client_id=None):
	"""The callee picks up. Only the first tab that accepts gets the call."""
	_ensure_enabled()
	me = _me()
	log = _load_call(call, for_update=True)
	if me != log.callee:
		frappe.throw(_("Only the person being called can answer."), frappe.PermissionError)
	client_id = logic.clean_client_id(client_id)
	if logic.next_status(log.status, "accept", False) != logic.ANSWERED:
		return _call_payload(log)
	frappe.db.set_value(CALL_LOG, log.name, "callee_client", client_id)
	log.callee_client = client_id
	return _call_payload(_finish(log, "accept", me))


@frappe.whitelist(methods=["POST"])
def end_call(call, reason="end", client_id=None):
	"""Hang up, decline, time out or report a failure. Safe to call twice."""
	me = _me()
	log = _load_call(call, for_update=True)
	reason = reason if reason in ("end", "decline", "timeout", "fail") else "end"
	return _call_payload(_finish(log, reason, me))


@frappe.whitelist(methods=["POST"])
def send_signal(call, signal, client_id=None):
	"""Relay one WebRTC message (offer, answer, ICE candidates) to the other party's tab."""
	me = _me()
	raw = signal if isinstance(signal, str) else json.dumps(signal)
	try:
		parsed = json.loads(raw)
	except (TypeError, ValueError):
		frappe.throw(_("Invalid call data."))
	error = logic.signal_error((parsed or {}).get("type"), len(raw.encode()))
	if error:
		frappe.throw(_("Invalid call data."))
	log = _load_call(call)
	if log.status != logic.ANSWERED:
		return {"ok": 0, "status": log.status}
	if me == log.caller:
		target, to_client = log.callee, log.callee_client
	else:
		target, to_client = log.caller, log.caller_client
	frappe.publish_realtime(
		EVENT_SIGNAL,
		{"call": log.name, "from_client": logic.clean_client_id(client_id), "to_client": to_client, "data": parsed},
		user=target,
	)
	return {"ok": 1}


@frappe.whitelist()
def get_call(call):
	"""Current state of one call, used after a reconnect."""
	_me()
	return _call_payload(_load_call(call))


@frappe.whitelist()
def get_recent_calls(limit=50):
	me = _me()
	limit = min(logic.positive_int(limit, 50), 200)
	rows = frappe.get_all(
		CALL_LOG,
		or_filters={"caller": me, "callee": me},
		fields=["name", "caller", "callee", "call_type", "status", "duration", "creation"],
		order_by="creation desc",
		limit_page_length=limit,
	)
	names = _names({r.caller for r in rows} | {r.callee for r in rows})
	out = []
	for row in rows:
		view = logic.call_view(row, me)
		out.append(
			dict(
				row,
				**view,
				counterpart_name=names.get(view["counterpart"], view["counterpart"]),
				creation=str(row.creation),
			)
		)
	return out


@frappe.whitelist(methods=["POST"])
def mark_calls_seen():
	me = _me()
	log = frappe.qb.DocType(CALL_LOG)
	(
		frappe.qb.update(log)
		.set(log.seen_by_callee, 1)
		.where((log.callee == me) & (log.seen_by_callee == 0) & log.status.isin(list(logic.UNSEEN_FOR_CALLEE)))
	).run()
	return _unread_summary(me)


# ---------------------------------------------------------------- messages


def _names(users):
	users = [u for u in users if u]
	if not users:
		return {}
	return {
		u.name: u.full_name or u.name
		for u in frappe.get_all("User", filters={"name": ["in", users]}, fields=["name", "full_name"])
	}


def _message_payload(row):
	out = {field: row.get(field) for field in MESSAGE_FIELDS}
	for field in ("read_at", "creation"):
		if out.get(field):
			out[field] = str(out[field])
	return out


@frappe.whitelist()
def get_conversations(limit=30):
	"""Latest message per person, with the unread count."""
	me = _me()
	limit = min(logic.positive_int(limit, 30), 100)
	heads = frappe.db.sql(
		"""select conversation, max(creation) as last_at,
			sum(case when receiver = %(me)s and read_at is null then 1 else 0 end) as unread
		from `tabInternal Message`
		where sender = %(me)s or receiver = %(me)s
		group by conversation
		order by last_at desc
		limit %(limit)s""",
		{"me": me, "limit": limit},
		as_dict=True,
	)
	if not heads:
		return []
	pairs = ", ".join(["(%s, %s)"] * len(heads))
	params = []
	for head in heads:
		params += [head.conversation, head.last_at]
	last_rows = frappe.db.sql(
		f"""select {", ".join(MESSAGE_FIELDS)}, conversation from `tabInternal Message`
		where (conversation, creation) in ({pairs})""",
		params,
		as_dict=True,
	)
	last_by_conv = {row.conversation: row for row in last_rows}
	others = []
	for head in heads:
		row = last_by_conv.get(head.conversation)
		if row:
			others.append(row.receiver if row.sender == me else row.sender)
	names = _names(others)
	presence = _presence()
	now_ts = now_datetime().timestamp()
	out = []
	for head in heads:
		row = last_by_conv.get(head.conversation)
		if not row:
			continue
		other = row.receiver if row.sender == me else row.sender
		out.append(
			{
				"user": other,
				"full_name": names.get(other, other),
				"online": logic.is_online(presence.get(other), now_ts),
				"unread": cint(head.unread),
				"last": _message_payload(row),
				"preview": logic.preview(row.message_type, row.content),
			}
		)
	return out


@frappe.whitelist()
def get_messages(with_user, before=None, limit=50):
	"""One conversation, oldest first. Pass `before` (a creation time) to load older messages."""
	me = _me()
	other = _target(with_user, allow_disabled=True)
	limit = min(logic.positive_int(limit, 50), 200)
	filters = {"conversation": logic.conversation_key(me, other.name)}
	if before:
		filters["creation"] = ["<", get_datetime(before)]
	rows = frappe.get_all(
		MESSAGE, filters=filters, fields=MESSAGE_FIELDS, order_by="creation desc", limit_page_length=limit
	)
	rows.reverse()
	return {
		"user": other.name,
		"full_name": other.full_name or other.name,
		"online": _online(other.name),
		"messages": [_message_payload(r) for r in rows],
		"has_more": len(rows) == limit,
	}


@frappe.whitelist(methods=["POST"])
def send_message(to_user, content=None, message_type="Text", file_url=None, voice_duration=None, client_ref=None):
	"""Send a text, a file or a voice note. Files are uploaded first with upload_file (private),
	then linked to the message here so only the two people can open them."""
	_ensure_enabled()
	me = _me()
	target = _target(to_user)
	message_type = message_type if message_type in logic.MESSAGE_TYPES else "Text"

	text, error = logic.prepare_text(content)
	if message_type == "Text" and error == "empty":
		frappe.throw(_("Write a message first."))
	if error == "too_long":
		frappe.throw(
			_("The message is too long: {0} characters. The limit is {1}.").format(len(text), logic.MAX_MESSAGE_LENGTH)
		)

	file_row = None
	if message_type in ("File", "Voice"):
		file_row = frappe.db.get_value(
			"File",
			{"file_url": file_url, "owner": me, "attached_to_name": ["is", "not set"]},
			["name", "file_name", "file_url"],
			as_dict=True,
		)
		if not file_row:
			frappe.throw(_("The attached file was not found. Upload it again."))

	doc = frappe.get_doc(
		{
			"doctype": MESSAGE,
			"sender": me,
			"receiver": target.name,
			"conversation": logic.conversation_key(me, target.name),
			"message_type": message_type,
			"content": text or None,
			"attachment": file_row.file_url if file_row else None,
			"file_name": file_row.file_name if file_row else None,
			"voice_duration": cint(voice_duration) if message_type == "Voice" else None,
		}
	)
	doc.insert(ignore_permissions=True)
	if file_row:
		frappe.db.set_value(
			"File",
			file_row.name,
			{"attached_to_doctype": MESSAGE, "attached_to_name": doc.name, "attached_to_field": "attachment"},
			update_modified=False,
		)

	payload = _message_payload(doc.as_dict())
	payload["sender_name"] = _full_name(me)
	payload["client_ref"] = client_ref
	for user in (target.name, me):
		frappe.publish_realtime(EVENT_MESSAGE, payload, user=user, after_commit=True)
	return payload


@frappe.whitelist(methods=["POST"])
def mark_read(with_user):
	"""Mark the messages from `with_user` as read and tell them (the double tick)."""
	me = _me()
	other = _target(with_user, allow_disabled=True)
	key = logic.conversation_key(me, other.name)
	unread = frappe.db.count(MESSAGE, {"conversation": key, "receiver": me, "read_at": ["is", "not set"]})
	if unread:
		now = now_datetime()
		msg = frappe.qb.DocType(MESSAGE)
		(
			frappe.qb.update(msg)
			.set(msg.read_at, now)
			.where((msg.conversation == key) & (msg.receiver == me) & msg.read_at.isnull())
		).run()
		payload = {"by": me, "with": other.name, "read_at": str(now)}
		for user in (other.name, me):
			frappe.publish_realtime(EVENT_READ, payload, user=user, after_commit=True)
	return _unread_summary(me)
