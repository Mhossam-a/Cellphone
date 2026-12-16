"""Pure rules of Internal Call: no `frappe` import, so they can be tested anywhere.

The whitelisted functions in api.py read data, call a function from here, and write the result.
"""

import base64
import hashlib
import hmac
import re
from datetime import datetime, timedelta

# ---------------------------------------------------------------- calls

RINGING = "Ringing"
ANSWERED = "Answered"
ENDED = "Ended"
MISSED = "Missed"
DECLINED = "Declined"
CANCELLED = "Cancelled"
BUSY = "Busy"
FAILED = "Failed"

ACTIVE_STATUSES = (RINGING, ANSWERED)
FINAL_STATUSES = (ENDED, MISSED, DECLINED, CANCELLED, BUSY, FAILED)
# Statuses that count as "you have a call you did not take" for the callee's badge.
UNSEEN_FOR_CALLEE = (MISSED, BUSY)

ACTIONS = ("accept", "decline", "end", "timeout", "fail")

# A call still Ringing this long after its ring timeout is closed by the scheduler.
RING_GRACE_SECONDS = 20
# An Answered call older than this is assumed dead (both browsers closed without hanging up).
MAX_CALL_SECONDS = 6 * 60 * 60


def next_status(current, action, is_caller):
	"""The status a call moves to when a party does `action`, or None when the move is not allowed.

	accept  : the callee picks up a ringing call.
	decline : the callee refuses a ringing call.
	end     : either party hangs up. Before the answer this is Cancelled (caller) or Declined (callee).
	timeout : nobody answered in time.
	fail    : the connection could not be made or was lost.
	"""
	if action not in ACTIONS:
		return None
	if current == RINGING:
		if action == "accept":
			return None if is_caller else ANSWERED
		if action == "decline":
			return None if is_caller else DECLINED
		if action == "end":
			return CANCELLED if is_caller else DECLINED
		if action == "timeout":
			return MISSED
		if action == "fail":
			return FAILED
	if current == ANSWERED:
		if action == "end":
			return ENDED
		if action == "fail":
			return FAILED
	return None


def call_duration(answered_at, ended_at):
	"""Whole seconds between answer and end; 0 when the call was never answered."""
	if not answered_at or not ended_at:
		return 0
	return max(0, int((ended_at - answered_at).total_seconds()))


def stale_action(status, started_at, answered_at, now, ring_timeout):
	"""What the cleanup job does with an active call: "timeout", "end", or None to leave it."""
	ring_timeout = positive_int(ring_timeout, 30)
	if status == RINGING and started_at:
		if now - started_at > timedelta(seconds=ring_timeout + RING_GRACE_SECONDS):
			return "timeout"
	if status == ANSWERED:
		since = answered_at or started_at
		if since and now - since > timedelta(seconds=MAX_CALL_SECONDS):
			return "end"
	return None


def is_busy(rows, now, ring_timeout):
	"""True when one of the user's calls is still really active (stale rows do not count)."""
	for row in rows:
		status = row.get("status")
		if status not in ACTIVE_STATUSES:
			continue
		if stale_action(status, row.get("started_at"), row.get("answered_at"), now, ring_timeout):
			continue
		return True
	return False


def call_view(row, me):
	"""How one call log row looks for user `me` in Recents."""
	outgoing = row.get("caller") == me
	status = row.get("status")
	return {
		"direction": "outgoing" if outgoing else "incoming",
		"counterpart": row.get("callee") if outgoing else row.get("caller"),
		"missed": (not outgoing) and status in (MISSED, BUSY),
	}


# ---------------------------------------------------------------- presence

ONLINE_TTL_SECONDS = 150  # hidden tabs may send their heartbeat only once a minute


def is_online(last_seen, now_ts, ttl=ONLINE_TTL_SECONDS):
	try:
		return float(now_ts) - float(last_seen) <= ttl
	except (TypeError, ValueError):
		return False


def presence_map(raw):
	"""The presence hash as {user: last_seen}. frappe.cache.hgetall returns the field names as bytes
	(b"user@x.com"), so a lookup by the user's name would never find them."""
	out = {}
	for key, value in (raw or {}).items():
		if isinstance(key, bytes):
			key = key.decode("utf-8", "replace")
		if key:
			out[str(key)] = value
	return out


def stale_presence(presence, now_ts, keep_seconds=3600):
	"""Users whose last heartbeat is older than `keep_seconds` (to delete from the cache)."""
	out = []
	for user, last_seen in (presence or {}).items():
		try:
			if float(now_ts) - float(last_seen) > keep_seconds:
				out.append(user)
		except (TypeError, ValueError):
			out.append(user)
	return out


# ---------------------------------------------------------------- contacts and the keypad

_DIGIT_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize(text):
	"""Lower case, Arabic-Indic and Persian digits made ASCII, spaces trimmed."""
	return str(text or "").translate(_DIGIT_MAP).strip().lower()


def digits_of(text):
	return re.sub(r"\D", "", normalize(text))


def match_score(query, employee_id=None, full_name=None, email=None):
	"""How well a contact matches what was typed or dialed. 0 means no match; higher is better.

	The keypad sends digits only, and employee IDs look like HR-EMP-00001, so a number is compared
	with the digits of the ID: "1" matches 00001 exactly before it matches 00010 or 00100.
	"""
	q = normalize(query)
	if not q:
		return 1
	name = normalize(full_name)
	mail = normalize(email)
	emp = normalize(employee_id)
	score = 0

	if q.isdigit():
		emp_digits = digits_of(employee_id)
		if emp_digits:
			if int(emp_digits) == int(q):
				score = max(score, 100)
			elif emp_digits.endswith(q):
				score = max(score, 80)
			elif q in emp_digits:
				score = max(score, 60)

	if name:
		if name.startswith(q):
			score = max(score, 90)
		elif any(word.startswith(q) for word in name.split()):
			score = max(score, 70)
		elif q in name:
			score = max(score, 50)
	if emp and q in emp:
		score = max(score, 75)
	if mail:
		if mail.startswith(q):
			score = max(score, 65)
		elif q in mail:
			score = max(score, 40)
	return score


def sort_contacts(contacts):
	"""Best match first, then online people, then by name."""
	return sorted(
		contacts,
		key=lambda c: (-c.get("score", 0), not c.get("online"), normalize(c.get("full_name") or c.get("user"))),
	)


# ---------------------------------------------------------------- messages

MAX_MESSAGE_LENGTH = 4000
MESSAGE_TYPES = ("Text", "File", "Voice")


def conversation_key(user_a, user_b):
	"""The same key for both directions of a 1:1 conversation."""
	return "::".join(sorted([str(user_a), str(user_b)]))


def prepare_text(content, max_length=MAX_MESSAGE_LENGTH):
	"""Clean a text message. Returns (text, error) where error is None, "empty" or "too_long"."""
	text = str(content or "").replace("\r\n", "\n").strip()
	if not text:
		return "", "empty"
	if len(text) > max_length:
		return text, "too_long"
	return text, None


def preview(message_type, content, limit=60):
	"""One-line preview of a message for the conversation list."""
	if message_type == "Voice":
		return "🎤"
	text = " ".join(str(content or "").split())
	if message_type == "File" and not text:
		return "📎"
	return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------- signalling

SIGNAL_TYPES = ("offer", "answer", "candidates")
MAX_SIGNAL_BYTES = 64 * 1024


def signal_error(signal_type, raw_size):
	"""None when a WebRTC signal may be relayed, otherwise the reason."""
	if signal_type not in SIGNAL_TYPES:
		return "type"
	if raw_size > MAX_SIGNAL_BYTES:
		return "size"
	return None


def clean_client_id(value):
	"""Tab id sent by the browser: letters, digits and dashes only, 64 characters at most."""
	return re.sub(r"[^A-Za-z0-9-]", "", str(value or ""))[:64]


# ---------------------------------------------------------------- STUN / TURN

def split_urls(text):
	"""URLs from a Small Text field: one per line (commas and spaces also work)."""
	return [part for part in re.split(r"[\s,]+", str(text or "")) if part]


def turn_credentials(secret, user, ttl, now_ts):
	"""Temporary TURN user and password for coturn's use-auth-secret (TURN REST API).

	username = "<expiry unix time>:<user>", password = base64(HMAC-SHA1(secret, username)).
	The secret never leaves the server; the password stops working after `ttl` seconds.
	"""
	expiry = int(now_ts) + positive_int(ttl, 3600)
	username = f"{expiry}:{user}"
	digest = hmac.new(str(secret).encode(), username.encode(), hashlib.sha1).digest()
	return username, base64.b64encode(digest).decode()


def ice_servers(stun_text, turn_text, auth, username=None, password=None):
	"""The iceServers list for RTCPeerConnection."""
	servers = []
	stun = split_urls(stun_text)
	if stun:
		servers.append({"urls": stun})
	turn = split_urls(turn_text)
	if turn:
		entry = {"urls": turn}
		if auth in ("Static", "Shared Secret") and username and password:
			entry.update(username=username, credential=password)
		servers.append(entry)
	return servers


# ---------------------------------------------------------------- small helpers

def positive_int(value, default):
	try:
		number = int(value)
	except (TypeError, ValueError):
		return default
	return number if number > 0 else default


def to_timestamp(value):
	if isinstance(value, datetime):
		return value.timestamp()
	return float(value)
