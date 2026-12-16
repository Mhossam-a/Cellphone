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
PROFILE = "Internal Call Profile"
THREAD = "Internal Conversation"
MEMBER = "Internal Conversation Member"
PRESENCE_KEY = "internal_call_presence"

EVENT_INCOMING = "internal_call_incoming"
EVENT_UPDATE = "internal_call_update"
EVENT_SIGNAL = "internal_call_signal"
EVENT_MESSAGE = "internal_call_message"
EVENT_READ = "internal_call_read"
EVENT_THREAD = "internal_call_thread"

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
	"recorded",
	"recording",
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
	"thread",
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
	allowed = _policy()["allowed_roles"]
	if allowed and not logic.can_use(user, frappe.get_roles(user), allowed):
		frappe.throw(_("Your role cannot use Internal Call."), frappe.PermissionError)
	return user


# ---------------------------------------------------------------- who can contact whom


def _rows(settings, table, field):
	return [row.get(field) for row in (settings.get(table) or []) if row.get(field)]


def _policy(settings=None):
	"""The contact rules of the settings, as plain data for logic.can_contact."""
	s = settings or get_settings()
	return {
		"scope": s.get("contact_scope") or logic.EVERYONE,
		"allowed_roles": _rows(s, "allowed_roles", "role"),
		"unrestricted_roles": _rows(s, "unrestricted_roles", "role"),
		"reachable_users": _rows(s, "reachable_users", "user"),
		"reachable_roles": _rows(s, "reachable_roles", "role"),
		"rules": [
			{
				"effect": r.effect,
				"from_type": r.from_type,
				"from_value": r.from_value,
				"to_type": r.to_type,
				"to_value": r.to_value,
			}
			for r in (s.get("rules") or [])
		],
	}


EMPLOYEE_FIELDS = ("designation", "company", "department", "branch", "reports_to")


def _employees(users=None):
	"""{user: Employee row} for active employees linked to a user. Reads Employee only when it exists
	(ERPNext / HRMS), so the app also works without it."""
	if not frappe.db.exists("DocType", "Employee"):
		return {}
	meta = frappe.get_meta("Employee")
	fields = ["name", "employee_name", "user_id"] + [f for f in EMPLOYEE_FIELDS if meta.has_field(f)]
	filters = {"status": "Active", "user_id": ["is", "set"]}
	if users is not None:
		if not users:
			return {}
		filters["user_id"] = ["in", list(users)]
	out = {}
	for emp in frappe.get_all("Employee", filters=filters, fields=fields, limit_page_length=0):
		out.setdefault(emp.user_id, emp)
	return out


def _roles_of(users, wanted):
	"""{user: roles}, limited to the roles the rules mention (one query for everybody)."""
	out = {u: set() for u in users}
	if not wanted or not users:
		return out
	for row in frappe.get_all(
		"Has Role",
		filters={"parenttype": "User", "parent": ["in", list(users)], "role": ["in", list(wanted)]},
		fields=["parent", "role"],
		limit_page_length=0,
	):
		out.setdefault(row.parent, set()).add(row.role)
	return out


def _person(user, emp=None, roles=None):
	emp = emp or {}
	return {
		"user": user,
		"roles": set(roles or ()),
		"employee": emp.get("name"),
		"company": emp.get("company"),
		"department": emp.get("department"),
		"branch": emp.get("branch"),
		"reports_to": emp.get("reports_to"),
	}


def _whole_person(user):
	return _person(user, _employees([user]).get(user), frappe.get_roles(user))


def _started_by(other, me):
	"""Did `other` contact `me` first? Then `me` may always answer."""
	return bool(
		frappe.db.exists(MESSAGE, {"sender": other, "receiver": me})
		or frappe.db.exists(CALL_LOG, {"caller": other, "callee": me})
	)


def _may_contact(me, other, policy=None):
	policy = policy or _policy()
	them = _whole_person(other)
	if policy["allowed_roles"] and not logic.can_use(other, them["roles"], policy["allowed_roles"]):
		return False
	if logic.can_contact(_whole_person(me), them, policy):
		return True
	return _started_by(other, me)


def _ensure_may_contact(me, other):
	if not _may_contact(me, other):
		frappe.throw(
			_("You cannot contact {0}.").format(frappe.bold(_full_name(other))),
			frappe.PermissionError,
			title=_("Internal Call"),
		)


def _directory(me, policy):
	"""Everyone `me` may see: [(user row, employee row)], in four queries whatever the head count."""
	rows = frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Guest", me]]},
		fields=["name", "full_name", "user_image"],
		limit_page_length=0,
	)
	names = [r.name for r in rows]
	roles = _roles_of(names, logic.policy_roles(policy) | set(policy["allowed_roles"]))
	employees = _employees()
	mine = _whole_person(me)
	out = []
	for row in rows:
		if policy["allowed_roles"] and not logic.can_use(row.name, roles.get(row.name), policy["allowed_roles"]):
			continue
		emp = employees.get(row.name) or {}
		if logic.can_contact(mine, _person(row.name, emp, roles.get(row.name)), policy):
			out.append((row, emp))
	return out


def _dnd_users(users):
	users = [u for u in users if u]
	if not users:
		return set()
	return set(frappe.get_all(PROFILE, filters={"user": ["in", users], "do_not_disturb": 1}, pluck="user"))


@frappe.whitelist(methods=["POST"])
def set_do_not_disturb(enabled=0):
	"""Turn Do Not Disturb on or off for the session user."""
	me = _me()
	enabled = 1 if cint(enabled) else 0
	if frappe.db.exists(PROFILE, me):
		frappe.db.set_value(PROFILE, me, "do_not_disturb", enabled)
	else:
		frappe.get_doc({"doctype": PROFILE, "user": me, "do_not_disturb": enabled}).insert(ignore_permissions=True)
	return {"do_not_disturb": enabled}


def _target(user, allow_disabled=False):
	"""The other person, checked: an existing system user who is not the session user."""
	user = str(user or "").strip()
	info = frappe.db.get_value("User", user, ["name", "full_name", "enabled", "user_type"], as_dict=True)
	if not info or user == "Guest" or info.user_type != "System User":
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
		return logic.presence_map(frappe.cache.hgetall(PRESENCE_KEY))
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
		"recorded": cint(log.get("recorded")),
		"recording": log.get("recording"),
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


def _new_call(caller, callee, call_type, status, client_id, recorded=0):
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
			"recorded": 1 if recorded else 0,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def _unread_summary(user):
	messages = frappe.db.sql(
		"select coalesce(sum(unread), 0) from `tabInternal Conversation Member` where user = %s", user
	)[0][0]
	missed = frappe.db.count(
		CALL_LOG, {"callee": user, "status": ["in", list(logic.UNSEEN_FOR_CALLEE)], "seen_by_callee": 0}
	)
	return {"messages": cint(messages), "missed_calls": missed}


# ---------------------------------------------------------------- start-up and presence


@frappe.whitelist()
def get_bootstrap():
	"""What the phone panel needs when the Desk opens."""
	settings = get_settings()
	user = frappe.session.user
	if not cint(settings.enabled) or frappe.get_cached_value("User", user, "user_type") != "System User":
		return {"enabled": 0}
	policy = _policy(settings)
	roles = frappe.get_roles(user)
	if not logic.can_use(user, roles, policy["allowed_roles"]):
		return {"enabled": 0}
	creators = _rows(settings, "group_creator_roles", "role")
	info = frappe.db.get_value("User", user, ["full_name", "user_image"], as_dict=True) or {}
	return {
		"enabled": 1,
		"allow_video": cint(settings.allow_video),
		"ring_timeout": logic.positive_int(settings.ring_timeout, 30),
		"me": {"user": user, "full_name": info.get("full_name") or user, "image": info.get("user_image")},
		"unread": _unread_summary(user),
		"do_not_disturb": cint(frappe.db.get_value(PROFILE, user, "do_not_disturb")),
		"allow_groups": cint(settings.allow_groups),
		"can_create_groups": 1 if cint(settings.allow_groups) and logic.can_use(user, roles, creators) else 0,
		"max_group_members": logic.positive_int(settings.max_group_members, 50),
	}


@frappe.whitelist(methods=["POST"])
def heartbeat():
	"""Mark the session user online and return the badge counts (in case a realtime event was lost)."""
	user = _me()
	frappe.cache.hset(PRESENCE_KEY, user, now_datetime().timestamp())
	return _unread_summary(user)


@frappe.whitelist()
def get_contacts(search=None, online_only=0, limit=100):
	"""The people the session user may contact, sorted by best match, then online, then name."""
	me = _me()
	limit = min(logic.positive_int(limit, 100), 500)
	people = _directory(me, _policy())
	dnd = _dnd_users([row.name for row, _emp in people])
	presence = _presence()
	now_ts = now_datetime().timestamp()
	out = []
	for user, emp in people:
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
				"dnd": user.name in dnd,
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
	_ensure_may_contact(me, target.name)
	settings = get_settings()
	video = cint(video) and cint(settings.allow_video)
	call_type = "Video" if video else "Voice"
	client_id = logic.clean_client_id(client_id)
	ring_timeout = logic.positive_int(settings.ring_timeout, 30)
	recorded = logic.should_record(settings.record_calls, call_type)
	now = now_datetime()

	if not _online(target.name):
		log = _new_call(me, target.name, call_type, logic.MISSED, client_id)
		_notify_missed(log)
		return {"call": log.name, "result": "offline", "status": log.status}

	if target.name in _dnd_users([target.name]):
		# Do Not Disturb: no ringing at all; the callee finds it in Recents and the bell.
		log = _new_call(me, target.name, call_type, logic.MISSED, client_id)
		_notify_missed(log)
		return {"call": log.name, "result": "dnd", "status": log.status}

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

	log = _new_call(me, target.name, call_type, logic.RINGING, client_id, recorded)
	frappe.publish_realtime(
		EVENT_INCOMING,
		{
			"call": log.name,
			"caller": me,
			"caller_name": _full_name(me),
			"call_type": call_type,
			"ring_timeout": ring_timeout,
			"recorded": 1 if recorded else 0,
		},
		user=target.name,
		after_commit=True,
	)
	return {
		"call": log.name,
		"result": "ringing",
		"status": log.status,
		"ring_timeout": ring_timeout,
		"recorded": 1 if recorded else 0,
	}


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


@frappe.whitelist(methods=["POST"])
def attach_recording(call, file_url):
	"""The caller's tab uploads the recording (private) when the call ends; link it to the call log."""
	me = _me()
	log = _load_call(call)
	if me != log.caller or not cint(log.recorded):
		frappe.throw(_("This call is not being recorded."), frappe.PermissionError)
	file_row = _own_unattached_file(file_url, me)
	frappe.db.set_value(
		"File",
		file_row.name,
		{"attached_to_doctype": CALL_LOG, "attached_to_name": log.name, "attached_to_field": "recording"},
		update_modified=False,
	)
	frappe.db.set_value(CALL_LOG, log.name, "recording", file_row.file_url, update_modified=False)
	log.recording = file_row.file_url
	_publish_call_update(log)
	return {"recording": file_row.file_url}


def _own_unattached_file(file_url, me):
	file_row = frappe.db.get_value(
		"File",
		{"file_url": file_url, "owner": me, "attached_to_name": ["is", "not set"]},
		["name", "file_name", "file_url"],
		as_dict=True,
	)
	if not file_row:
		frappe.throw(_("The attached file was not found. Upload it again."))
	return file_row


@frappe.whitelist()
def get_recent_calls(limit=50):
	me = _me()
	limit = min(logic.positive_int(limit, 50), 200)
	rows = frappe.get_all(
		CALL_LOG,
		or_filters={"caller": me, "callee": me},
		fields=["name", "caller", "callee", "call_type", "status", "duration", "creation", "recorded", "recording"],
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


# ---------------------------------------------------------------- conversations (1:1 and groups)


def _names(users):
	users = [u for u in set(users) if u]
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


def _load_thread(thread):
	row = frappe.db.get_value(
		THREAD, thread, ["name", "conversation_type", "title", "direct_key", "created_by", "last_at"], as_dict=True
	)
	if not row:
		frappe.throw(_("This conversation was not found."))
	return row


def _member(thread, user):
	return frappe.db.get_value(
		MEMBER,
		logic.member_name(thread, user),
		["name", "user", "is_admin", "unread", "last_read_at", "creation"],
		as_dict=True,
	)


def _require_member(thread, user):
	member = _member(thread, user)
	if not member:
		frappe.throw(_("You are not in this conversation."), frappe.PermissionError)
	return member


def _require_group(thread, user, admin=False):
	row = _load_thread(thread)
	if row.conversation_type != logic.GROUP:
		frappe.throw(_("This conversation is not a group."))
	member = _require_member(thread, user)
	if admin and not cint(member.is_admin):
		frappe.throw(_("Only a group admin can do this."), frappe.PermissionError)
	return row, member


def _thread_users(thread):
	return frappe.get_all(MEMBER, filters={"thread": thread}, pluck="user")


def _ensure_member(thread, user, is_admin=0):
	name = logic.member_name(thread, user)
	if not frappe.db.exists(MEMBER, name):
		try:
			frappe.get_doc(
				{
					"doctype": MEMBER,
					"thread": thread,
					"user": user,
					"is_admin": 1 if is_admin else 0,
					"unread": 0,
					"last_at": now_datetime(),
				}
			).insert(ignore_permissions=True)
		except frappe.DuplicateEntryError:
			pass
	return name


def _ensure_direct_thread(a, b):
	"""The 1:1 thread of two people, created on their first message."""
	key = logic.conversation_key(a, b)
	name = logic.direct_thread_name(key)
	if not frappe.db.exists(THREAD, name):
		try:
			frappe.get_doc(
				{"doctype": THREAD, "conversation_type": logic.DIRECT, "direct_key": key, "created_by": a}
			).insert(ignore_permissions=True)
		except frappe.DuplicateEntryError:
			pass
	for user in (a, b):
		_ensure_member(name, user)
	return name


def _touch_thread(thread, doc, sender, count_unread=True):
	"""After a message: move the thread to the top for everyone, add one unread for the others."""
	at = get_datetime(doc.creation)
	frappe.db.set_value(
		THREAD,
		thread,
		{"last_at": at, "last_message": doc.name, "last_sender": sender, "last_type": doc.message_type},
		update_modified=False,
	)
	m = frappe.qb.DocType(MEMBER)
	others = frappe.qb.update(m).set(m.last_at, at).where((m.thread == thread) & (m.user != sender))
	if count_unread:
		others = others.set(m.unread, m.unread + 1)
	others.run()
	(
		frappe.qb.update(m)
		.set(m.last_at, at)
		.set(m.last_read_at, at)
		.where((m.thread == thread) & (m.user == sender))
	).run()


def _read_upto(thread, user, members=None):
	"""For `user`'s own messages in a group: everything up to this time was read by all the others."""
	members = members if members is not None else _member_rows(thread)
	return logic.group_read_upto(m.last_read_at for m in members if m.user != user)


def _member_rows(thread):
	return frappe.get_all(
		MEMBER,
		filters={"thread": thread},
		fields=["user", "is_admin", "last_read_at", "creation"],
		order_by="creation asc",
	)


def _publish(event, payload, users):
	for user in set(users):
		frappe.publish_realtime(event, payload, user=user, after_commit=True)


def _system_message(thread, event, by, users=None, title=None, also_tell=()):
	"""A line such as "Sara added Omar". Stored as data and worded in each reader's browser,
	so every member sees it in their own language."""
	content = json.dumps({"event": event, "by": by, "users": list(users or []), "title": title}, ensure_ascii=False)
	doc = frappe.get_doc(
		{
			"doctype": MESSAGE,
			"sender": by,
			"thread": thread,
			"conversation": thread,
			"message_type": logic.SYSTEM,
			"content": content,
		}
	)
	doc.insert(ignore_permissions=True)
	_touch_thread(thread, doc, by, count_unread=False)
	payload = _message_payload(doc.as_dict())
	payload.update(
		sender_name=_full_name(by),
		names=_names([by, *(users or [])]),
		thread_type=logic.GROUP,
		title=frappe.db.get_value(THREAD, thread, "title"),
	)
	_publish(EVENT_MESSAGE, payload, list(_thread_users(thread)) + list(also_tell))
	return doc


@frappe.whitelist()
def get_conversations(limit=30):
	"""The session user's conversations and groups, newest first, with unread counts."""
	me = _me()
	limit = min(logic.positive_int(limit, 30), 100)
	rows = frappe.db.sql(
		"""select m.thread, m.unread, m.last_at, t.conversation_type, t.title, t.direct_key,
			t.last_message, t.last_sender
		from `tabInternal Conversation Member` m
		join `tabInternal Conversation` t on t.name = m.thread
		where m.user = %(me)s and ifnull(t.last_message, '') != ''
		order by m.last_at desc
		limit %(limit)s""",
		{"me": me, "limit": limit},
		as_dict=True,
	)
	if not rows:
		return []
	last = {
		r.name: r
		for r in frappe.get_all(
			MESSAGE, filters={"name": ["in", [r.last_message for r in rows]]}, fields=MESSAGE_FIELDS
		)
	}
	others = {r.thread: logic.other_of(r.direct_key, me) for r in rows if r.conversation_type == logic.DIRECT}
	names = _names(list(others.values()) + [r.last_sender for r in rows])
	presence = _presence()
	now_ts = now_datetime().timestamp()
	dnd = _dnd_users(others.values())
	out = []
	for r in rows:
		message = last.get(r.last_message)
		item = {
			"thread": r.thread,
			"type": r.conversation_type,
			"unread": cint(r.unread),
			"last": _message_payload(message) if message else None,
			"preview": logic.preview(message.message_type, message.content) if message else "",
			"last_sender": r.last_sender,
			"last_sender_name": names.get(r.last_sender, r.last_sender),
		}
		if r.conversation_type == logic.DIRECT:
			other = others.get(r.thread)
			if not other:
				continue
			item.update(
				user=other,
				full_name=names.get(other, other),
				online=logic.is_online(presence.get(other), now_ts),
				dnd=other in dnd,
			)
		else:
			item.update(user=None, full_name=r.title, title=r.title)
		out.append(item)
	return out


@frappe.whitelist()
def get_messages(with_user=None, before=None, limit=50, thread=None):
	"""One conversation, oldest first. Pass `before` (a creation time) to load older messages.
	A 1:1 conversation is opened with `with_user`, a group with `thread`."""
	me = _me()
	limit = min(logic.positive_int(limit, 50), 200)
	if thread and not with_user:
		row = _load_thread(thread)
		if row.conversation_type == logic.DIRECT:
			with_user = logic.other_of(row.direct_key, me)
			_require_member(thread, me)
	if with_user:
		other = _target(with_user, allow_disabled=True)
		key = logic.conversation_key(me, other.name)
		filters = {"conversation": key}
		info = {
			"type": logic.DIRECT,
			"thread": logic.direct_thread_name(key),
			"user": other.name,
			"full_name": other.full_name or other.name,
			"online": _online(other.name),
			"dnd": other.name in _dnd_users([other.name]),
			"can_send": _may_contact(me, other.name),
		}
	else:
		row, member = _require_group(thread, me)
		members = _member_rows(thread)
		names = _names([m.user for m in members])
		filters = {"thread": thread}
		info = {
			"type": logic.GROUP,
			"thread": thread,
			"user": None,
			"full_name": row.title,
			"title": row.title,
			"is_admin": cint(member.is_admin),
			"members": [{"user": m.user, "full_name": names.get(m.user, m.user), "is_admin": cint(m.is_admin)} for m in members],
			"read_upto": str(_read_upto(thread, me, members) or "") or None,
			"can_send": 1,
		}
	if before:
		filters["creation"] = ["<", get_datetime(before)]
	rows = frappe.get_all(
		MESSAGE, filters=filters, fields=MESSAGE_FIELDS, order_by="creation desc", limit_page_length=limit
	)
	rows.reverse()
	info.update(messages=[_message_payload(r) for r in rows], has_more=len(rows) == limit)
	if info["type"] == logic.GROUP:
		info["names"] = _names(logic.users_in_messages(rows))
	return info


@frappe.whitelist(methods=["POST"])
def send_message(
	to_user=None, content=None, message_type="Text", file_url=None, voice_duration=None, client_ref=None, thread=None
):
	"""Send a text, a file or a voice note to a person (`to_user`) or a group (`thread`).
	Files are uploaded first with upload_file (private), then linked to the message here so only
	the people in the conversation can open them."""
	_ensure_enabled()
	me = _me()
	group = None
	if thread and not to_user:
		row = _load_thread(thread)
		if row.conversation_type == logic.DIRECT:
			to_user = logic.other_of(row.direct_key, me)
		else:
			group, _member_row = _require_group(thread, me)
	receiver = None
	if not group:
		receiver = _target(to_user).name
		_ensure_may_contact(me, receiver)
		thread = _ensure_direct_thread(me, receiver)

	message_type = message_type if message_type in logic.MESSAGE_TYPES else "Text"
	text, error = logic.prepare_text(content)
	if message_type == "Text" and error == "empty":
		frappe.throw(_("Write a message first."))
	if error == "too_long":
		frappe.throw(
			_("The message is too long: {0} characters. The limit is {1}.").format(len(text), logic.MAX_MESSAGE_LENGTH)
		)
	file_row = _own_unattached_file(file_url, me) if message_type in ("File", "Voice") else None

	doc = frappe.get_doc(
		{
			"doctype": MESSAGE,
			"sender": me,
			"receiver": receiver,
			"thread": thread,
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
	_touch_thread(thread, doc, me)

	payload = _message_payload(doc.as_dict())
	payload.update(
		sender_name=_full_name(me),
		client_ref=client_ref,
		thread_type=logic.GROUP if group else logic.DIRECT,
		title=group.title if group else None,
	)
	_publish(EVENT_MESSAGE, payload, _thread_users(thread) if group else [receiver, me])
	return payload


@frappe.whitelist(methods=["POST"])
def mark_read(with_user=None, thread=None):
	"""Mark a conversation read and tell the others (the double tick)."""
	me = _me()
	now = now_datetime()
	m = frappe.qb.DocType(MEMBER)
	if with_user or (thread and _load_thread(thread).conversation_type == logic.DIRECT):
		if not with_user:
			_require_member(thread, me)
			with_user = logic.other_of(_load_thread(thread).direct_key, me)
		other = _target(with_user, allow_disabled=True)
		key = logic.conversation_key(me, other.name)
		thread = logic.direct_thread_name(key)
		unread = frappe.db.count(MESSAGE, {"conversation": key, "receiver": me, "read_at": ["is", "not set"]})
		if unread:
			msg = frappe.qb.DocType(MESSAGE)
			(
				frappe.qb.update(msg)
				.set(msg.read_at, now)
				.where((msg.conversation == key) & (msg.receiver == me) & msg.read_at.isnull())
			).run()
			_publish(EVENT_READ, {"by": me, "with": other.name, "thread": thread, "read_at": str(now)}, [other.name, me])
		frappe.qb.update(m).set(m.unread, 0).set(m.last_read_at, now).where(
			(m.thread == thread) & (m.user == me)
		).run()
		return _unread_summary(me)

	_require_group(thread, me)
	frappe.qb.update(m).set(m.unread, 0).set(m.last_read_at, now).where((m.thread == thread) & (m.user == me)).run()
	members = _member_rows(thread)
	for member in members:
		upto = _read_upto(thread, member.user, members)
		frappe.publish_realtime(
			EVENT_READ,
			{"by": me, "thread": thread, "read_upto": str(upto) if upto else None},
			user=member.user,
			after_commit=True,
		)
	return _unread_summary(me)


# ---------------------------------------------------------------- groups


def _member_list(users):
	if isinstance(users, str):
		text = users.strip()
		users = json.loads(text) if text.startswith("[") else [text]
	return list(dict.fromkeys(str(u).strip() for u in (users or []) if u and str(u).strip()))


def _throw_group_error(error, settings):
	if error == "too_many":
		frappe.throw(_("A group can have at most {0} people.").format(logic.positive_int(settings.max_group_members, 50)))
	if error == "no_title":
		frappe.throw(_("Give the group a name."))
	if error == "title_too_long":
		frappe.throw(_("The group name is too long."))
	if error == "too_few":
		frappe.throw(_("Add at least one person to the group."))


def _group_settings():
	settings = get_settings()
	if not cint(settings.allow_groups):
		frappe.throw(_("Group chats are turned off."))
	return settings


def _check_new_members(me, users):
	for user in users:
		_target(user)
		_ensure_may_contact(me, user)


@frappe.whitelist(methods=["POST"])
def create_group(title, members):
	"""Start a group with the session user as its admin."""
	_ensure_enabled()
	me = _me()
	settings = _group_settings()
	creators = _rows(settings, "group_creator_roles", "role")
	if not logic.can_use(me, frappe.get_roles(me), creators):
		frappe.throw(_("Your role cannot create groups."), frappe.PermissionError)
	users = [u for u in _member_list(members) if u != me]
	_throw_group_error(
		logic.group_error(title, len(users) + 1, logic.positive_int(settings.max_group_members, 50)), settings
	)
	_check_new_members(me, users)
	doc = frappe.get_doc(
		{"doctype": THREAD, "conversation_type": logic.GROUP, "title": logic.clean_title(title), "created_by": me}
	).insert(ignore_permissions=True)
	_ensure_member(doc.name, me, is_admin=1)
	for user in users:
		_ensure_member(doc.name, user)
	_system_message(doc.name, "created", me, users=users, title=doc.title)
	return {"thread": doc.name}


@frappe.whitelist(methods=["POST"])
def add_members(thread, users):
	me = _me()
	settings = _group_settings()
	_require_group(thread, me, admin=True)
	current = set(_thread_users(thread))
	new = [u for u in _member_list(users) if u not in current]
	if not new:
		return get_group(thread)
	limit = logic.positive_int(settings.max_group_members, 50)
	if len(current) + len(new) > limit:
		_throw_group_error("too_many", settings)
	_check_new_members(me, new)
	for user in new:
		_ensure_member(thread, user)
	_system_message(thread, "added", me, users=new)
	return get_group(thread)


@frappe.whitelist(methods=["POST"])
def remove_member(thread, user):
	me = _me()
	_require_group(thread, me, admin=True)
	if user == me:
		frappe.throw(_("Use Leave Group to leave."))
	if not _member(thread, user):
		return get_group(thread)
	frappe.db.delete(MEMBER, {"name": logic.member_name(thread, user)})
	_system_message(thread, "removed", me, users=[user], also_tell=[user])
	_publish(EVENT_THREAD, {"thread": thread, "removed": 1}, [user])
	return get_group(thread)


@frappe.whitelist(methods=["POST"])
def leave_group(thread):
	me = _me()
	_require_group(thread, me)
	frappe.db.delete(MEMBER, {"name": logic.member_name(thread, me)})
	remaining = _member_rows(thread)
	heir = logic.next_admin([{"user": m.user, "is_admin": m.is_admin, "joined": m.creation} for m in remaining])
	if heir:
		frappe.db.set_value(MEMBER, logic.member_name(thread, heir), "is_admin", 1)
	if remaining:
		_system_message(thread, "left", me, also_tell=[me])
	_publish(EVENT_THREAD, {"thread": thread, "removed": 1}, [me])
	return {"left": 1}


@frappe.whitelist(methods=["POST"])
def rename_group(thread, title):
	me = _me()
	settings = _group_settings()
	_require_group(thread, me, admin=True)
	error = logic.group_error(title, 2, 0)
	if error:
		_throw_group_error(error, settings)
	title = logic.clean_title(title)
	frappe.db.set_value(THREAD, thread, "title", title, update_modified=False)
	_system_message(thread, "renamed", me, title=title)
	return get_group(thread)


@frappe.whitelist()
def get_group(thread):
	"""Name, members and admins of a group the session user is in."""
	me = _me()
	row, member = _require_group(thread, me)
	members = _member_rows(thread)
	users = [m.user for m in members]
	names = _names(users)
	presence = _presence()
	now_ts = now_datetime().timestamp()
	return {
		"thread": thread,
		"title": row.title,
		"created_by": row.created_by,
		"is_admin": cint(member.is_admin),
		"members": [
			{
				"user": m.user,
				"full_name": names.get(m.user, m.user),
				"is_admin": cint(m.is_admin),
				"online": logic.is_online(presence.get(m.user), now_ts),
			}
			for m in members
		],
	}
