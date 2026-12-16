"""Pure-logic tests: run with the fake frappe (no site needed), and on a bench with run-tests."""

import base64
import hashlib
import hmac
import unittest
from datetime import datetime, timedelta

from internal_call import logic

NOW = datetime(2026, 12, 16, 11, 44, 0)


class TestCallStateMachine(unittest.TestCase):
	def test_ringing_moves(self):
		self.assertEqual(logic.next_status("Ringing", "accept", is_caller=False), "Answered")
		self.assertEqual(logic.next_status("Ringing", "decline", is_caller=False), "Declined")
		self.assertEqual(logic.next_status("Ringing", "end", is_caller=True), "Cancelled")
		self.assertEqual(logic.next_status("Ringing", "end", is_caller=False), "Declined")
		self.assertEqual(logic.next_status("Ringing", "timeout", is_caller=True), "Missed")
		self.assertEqual(logic.next_status("Ringing", "fail", is_caller=False), "Failed")

	def test_caller_cannot_answer_or_decline_own_call(self):
		self.assertIsNone(logic.next_status("Ringing", "accept", is_caller=True))
		self.assertIsNone(logic.next_status("Ringing", "decline", is_caller=True))

	def test_answered_moves(self):
		self.assertEqual(logic.next_status("Answered", "end", is_caller=True), "Ended")
		self.assertEqual(logic.next_status("Answered", "end", is_caller=False), "Ended")
		self.assertEqual(logic.next_status("Answered", "fail", is_caller=False), "Failed")
		self.assertIsNone(logic.next_status("Answered", "accept", is_caller=False))
		self.assertIsNone(logic.next_status("Answered", "timeout", is_caller=False))

	def test_race_cancel_then_accept(self):
		# The caller hangs up first; the callee's accept that arrives a moment later must be refused.
		after_cancel = logic.next_status("Ringing", "end", is_caller=True)
		self.assertEqual(after_cancel, "Cancelled")
		self.assertIsNone(logic.next_status(after_cancel, "accept", is_caller=False))

	def test_final_statuses_never_move(self):
		for status in logic.FINAL_STATUSES:
			for action in logic.ACTIONS:
				for is_caller in (True, False):
					self.assertIsNone(logic.next_status(status, action, is_caller), (status, action))

	def test_unknown_action(self):
		self.assertIsNone(logic.next_status("Ringing", "explode", is_caller=True))


class TestDurationsAndCleanup(unittest.TestCase):
	def test_duration(self):
		self.assertEqual(logic.call_duration(NOW, NOW + timedelta(seconds=83, microseconds=900)), 83)
		self.assertEqual(logic.call_duration(None, NOW), 0)
		self.assertEqual(logic.call_duration(NOW, NOW - timedelta(seconds=5)), 0)

	def test_stale_ringing_becomes_timeout(self):
		started = NOW - timedelta(seconds=30 + logic.RING_GRACE_SECONDS + 1)
		self.assertEqual(logic.stale_action("Ringing", started, None, NOW, 30), "timeout")
		self.assertIsNone(logic.stale_action("Ringing", NOW - timedelta(seconds=40), None, NOW, 30))

	def test_stale_answered_becomes_end(self):
		answered = NOW - timedelta(seconds=logic.MAX_CALL_SECONDS + 1)
		self.assertEqual(logic.stale_action("Answered", answered, answered, NOW, 30), "end")
		self.assertIsNone(logic.stale_action("Answered", NOW, NOW - timedelta(hours=1), NOW, 30))

	def test_final_status_is_never_stale(self):
		self.assertIsNone(logic.stale_action("Ended", NOW - timedelta(days=3), None, NOW, 30))

	def test_busy_ignores_stale_rows(self):
		stale = {"status": "Ringing", "started_at": NOW - timedelta(minutes=5), "answered_at": None}
		live = {"status": "Answered", "started_at": NOW - timedelta(minutes=2), "answered_at": NOW - timedelta(minutes=1)}
		self.assertFalse(logic.is_busy([stale], NOW, 30))
		self.assertTrue(logic.is_busy([stale, live], NOW, 30))
		self.assertFalse(logic.is_busy([{"status": "Ended"}], NOW, 30))

	def test_call_view(self):
		row = {"caller": "a@x.com", "callee": "b@x.com", "status": "Missed"}
		self.assertEqual(logic.call_view(row, "a@x.com"), {"direction": "outgoing", "counterpart": "b@x.com", "missed": False})
		self.assertEqual(logic.call_view(row, "b@x.com"), {"direction": "incoming", "counterpart": "a@x.com", "missed": True})


class TestPresence(unittest.TestCase):
	def test_online_window(self):
		now = NOW.timestamp()
		self.assertTrue(logic.is_online(now - 60, now))
		self.assertTrue(logic.is_online(now - logic.ONLINE_TTL_SECONDS, now))
		self.assertFalse(logic.is_online(now - logic.ONLINE_TTL_SECONDS - 1, now))
		self.assertFalse(logic.is_online(None, now))
		self.assertFalse(logic.is_online("garbage", now))

	def test_presence_map_decodes_cache_keys(self):
		# What frappe.cache.hgetall really returns: field names as bytes, values unpickled.
		raw = {b"sara@x.com": 1700000000.5, "omar@x.com": 1700000001, "\u0645@x.com".encode(): 3, b"": 4}
		presence = logic.presence_map(raw)
		self.assertEqual(presence["sara@x.com"], 1700000000.5)
		self.assertEqual(presence["omar@x.com"], 1700000001)
		self.assertEqual(presence["\u0645@x.com"], 3)
		self.assertNotIn("", presence)
		self.assertTrue(logic.is_online(presence.get("sara@x.com"), 1700000060))
		self.assertEqual(logic.presence_map(None), {})

	def test_stale_presence(self):
		now = NOW.timestamp()
		presence = {"old@x.com": now - 7200, "new@x.com": now - 10, "bad@x.com": "?"}
		self.assertEqual(sorted(logic.stale_presence(presence, now)), ["bad@x.com", "old@x.com"])


class TestMatching(unittest.TestCase):
	def test_keypad_digit_prefers_exact_employee_number(self):
		exact = logic.match_score("1", "HR-EMP-00001", "Sara", "s@x.com")
		suffix = logic.match_score("1", "HR-EMP-00011", "Omar", "o@x.com")
		inside = logic.match_score("1", "HR-EMP-00010", "Lina", "l@x.com")
		self.assertEqual(exact, 100)
		self.assertGreater(exact, suffix)
		self.assertGreater(suffix, inside)
		self.assertGreater(inside, 0)

	def test_arabic_digits(self):
		self.assertEqual(logic.match_score("٣", "HR-EMP-00003", "Lina", "l@x.com"), 100)
		self.assertEqual(logic.normalize(" ٠١٢۳ "), "0123")

	def test_names_and_email(self):
		self.assertEqual(logic.match_score("ماجد", None, "ماجد الشهري", "m@x.com"), 90)
		self.assertEqual(logic.match_score("الشهري", None, "ماجد الشهري", "m@x.com"), 70)
		self.assertEqual(logic.match_score("yous", None, "Yousef", "yousef@x.com"), 90)
		self.assertEqual(logic.match_score("trx", None, "Yousef", "yousef@trx.sa"), 40)
		self.assertEqual(logic.match_score("emp-0000", "HR-EMP-00004", "Faisal", "f@x.com"), 75)
		self.assertEqual(logic.match_score("zzz", "HR-EMP-00004", "Faisal", "f@x.com"), 0)

	def test_empty_query_matches_everyone(self):
		self.assertEqual(logic.match_score("", None, "Anyone", None), 1)
		self.assertEqual(logic.match_score(None, None, None, None), 1)

	def test_sort_contacts(self):
		people = [
			{"user": "c", "full_name": "C", "online": False, "score": 1},
			{"user": "b", "full_name": "B", "online": True, "score": 1},
			{"user": "a", "full_name": "A", "online": False, "score": 90},
		]
		self.assertEqual([p["user"] for p in logic.sort_contacts(people)], ["a", "b", "c"])


class TestMessages(unittest.TestCase):
	def test_conversation_key_same_both_ways(self):
		self.assertEqual(logic.conversation_key("b@x.com", "a@x.com"), logic.conversation_key("a@x.com", "b@x.com"))
		self.assertEqual(logic.conversation_key("b@x.com", "a@x.com"), "a@x.com::b@x.com")

	def test_prepare_text(self):
		self.assertEqual(logic.prepare_text("  hi \r\n there "), ("hi \n there", None))
		self.assertEqual(logic.prepare_text("   "), ("", "empty"))
		self.assertEqual(logic.prepare_text(None), ("", "empty"))
		self.assertEqual(logic.prepare_text("x" * 11, max_length=10)[1], "too_long")
		self.assertEqual(logic.prepare_text("مسا 😀"), ("مسا 😀", None))

	def test_preview(self):
		self.assertEqual(logic.preview("Voice", None), "🎤")
		self.assertEqual(logic.preview("File", ""), "📎")
		self.assertEqual(logic.preview("Text", "a\n  b"), "a b")
		self.assertEqual(len(logic.preview("Text", "x" * 100, limit=10)), 10)


class TestSignalsAndIce(unittest.TestCase):
	def test_signal_error(self):
		self.assertIsNone(logic.signal_error("offer", 3000))
		self.assertEqual(logic.signal_error("hack", 10), "type")
		self.assertEqual(logic.signal_error("answer", logic.MAX_SIGNAL_BYTES + 1), "size")

	def test_clean_client_id(self):
		self.assertEqual(logic.clean_client_id("ab-12<script>"), "ab-12script")
		self.assertEqual(len(logic.clean_client_id("a" * 100)), 64)
		self.assertEqual(logic.clean_client_id(None), "")

	def test_split_urls(self):
		self.assertEqual(
			logic.split_urls("stun:a:3478\n stun:b:3478, stun:c\n\n"), ["stun:a:3478", "stun:b:3478", "stun:c"]
		)

	def test_turn_credentials_match_coturn_formula(self):
		username, password = logic.turn_credentials("s3cret", "a@x.com", 600, 1_700_000_000)
		self.assertEqual(username, "1700000600:a@x.com")
		expected = base64.b64encode(hmac.new(b"s3cret", username.encode(), hashlib.sha1).digest()).decode()
		self.assertEqual(password, expected)

	def test_ice_servers(self):
		self.assertEqual(logic.ice_servers("stun:a", "", "None"), [{"urls": ["stun:a"]}])
		self.assertEqual(
			logic.ice_servers("", "turn:t:3478", "Static", "u", "p"),
			[{"urls": ["turn:t:3478"], "username": "u", "credential": "p"}],
		)
		self.assertEqual(logic.ice_servers("", "turn:t", "Static", None, None), [{"urls": ["turn:t"]}])
		self.assertEqual(logic.ice_servers(None, None, None), [])


if __name__ == "__main__":
	unittest.main()


def person(user, roles=(), **employee):
	return dict(user=user, roles=set(roles), **employee)


class TestAccess(unittest.TestCase):
	def setUp(self):
		self.sara = person("sara@x", ["Employee"], employee="E1", company="A", department="Sales", branch="Riyadh", reports_to="E9")
		self.omar = person("omar@x", ["Employee"], employee="E2", company="A", department="Sales", branch="Jeddah", reports_to="E9")
		self.lina = person("lina@x", ["Employee"], employee="E3", company="B", department="HR", branch="Riyadh", reports_to="E1")
		self.boss = person("boss@x", ["Employee", "CEO"], employee="E9", company="A", department="Board")
		self.guest_user = person("noemp@x", ["Accounts User"])

	def test_can_use(self):
		self.assertTrue(logic.can_use("a@x", ["Employee"], []))
		self.assertTrue(logic.can_use("Administrator", [], ["HR User"]))
		self.assertTrue(logic.can_use("a@x", ["HR User", "Employee"], ["HR User"]))
		self.assertFalse(logic.can_use("a@x", ["Employee"], ["HR User"]))

	def test_scopes(self):
		self.assertTrue(logic.same_scope("Everyone", self.sara, self.lina))
		self.assertTrue(logic.same_scope("Same Company", self.sara, self.omar))
		self.assertFalse(logic.same_scope("Same Company", self.sara, self.lina))
		self.assertTrue(logic.same_scope("Same Department", self.sara, self.omar))
		self.assertTrue(logic.same_scope("Same Branch", self.sara, self.lina))
		self.assertFalse(logic.same_scope("Same Branch", self.sara, self.omar))
		# my team: same manager, my manager, the people I manage
		self.assertTrue(logic.same_scope("My Team", self.sara, self.omar))
		self.assertTrue(logic.same_scope("My Team", self.sara, self.boss))
		self.assertTrue(logic.same_scope("My Team", self.sara, self.lina))
		self.assertFalse(logic.same_scope("My Team", self.omar, self.lina))

	def test_empty_values_never_match(self):
		a = person("a@x", department=None, employee=None)
		b = person("b@x", department=None, employee=None)
		self.assertFalse(logic.same_scope("Same Department", a, b))
		self.assertFalse(logic.same_scope("My Team", a, b))
		self.assertFalse(logic.same_scope("Same Company", self.guest_user, self.sara))

	def test_order_of_rules(self):
		policy = {"scope": "Same Department", "rules": [], "unrestricted_roles": [], "reachable_users": [], "reachable_roles": []}
		self.assertTrue(logic.can_contact(self.sara, self.omar, policy))
		self.assertFalse(logic.can_contact(self.sara, self.lina, policy))
		self.assertFalse(logic.can_contact(self.sara, self.sara, policy))
		self.assertTrue(logic.can_contact(person("Administrator"), self.lina, policy))
		# reachable people and roles
		self.assertTrue(logic.can_contact(self.sara, self.lina, dict(policy, reachable_users=["lina@x"])))
		self.assertTrue(logic.can_contact(self.sara, self.boss, dict(policy, reachable_roles=["CEO"])))
		# a role that sees everyone
		self.assertTrue(logic.can_contact(self.boss, self.lina, dict(policy, unrestricted_roles=["CEO"])))
		# an allow exception
		allow = [{"effect": "Allow", "from_type": "Department", "from_value": "Sales", "to_type": "Department", "to_value": "HR"}]
		self.assertTrue(logic.can_contact(self.sara, self.lina, dict(policy, rules=allow)))
		self.assertFalse(logic.can_contact(self.lina, self.sara, dict(policy, rules=allow)))  # one direction only

	def test_deny_wins_except_reply_and_administrator(self):
		deny = [{"effect": "Deny", "from_type": "Everyone", "from_value": None, "to_type": "User", "to_value": "boss@x"}]
		policy = {"scope": "Everyone", "rules": deny, "unrestricted_roles": ["Employee"], "reachable_users": ["boss@x"], "reachable_roles": []}
		self.assertFalse(logic.can_contact(self.sara, self.boss, policy))
		self.assertTrue(logic.can_contact(self.sara, self.boss, policy, replied=True))
		self.assertTrue(logic.can_contact(person("Administrator"), self.boss, policy))
		self.assertTrue(logic.can_contact(self.boss, self.sara, policy))

	def test_policy_roles(self):
		policy = {"unrestricted_roles": ["HR Manager"], "reachable_roles": ["Receptionist"],
		          "rules": [{"from_type": "Role", "from_value": "Sales User", "to_type": "User", "to_value": "x@x"}]}
		self.assertEqual(logic.policy_roles(policy), {"HR Manager", "Receptionist", "Sales User"})


class TestThreads(unittest.TestCase):
	def test_names_are_fixed_and_distinct(self):
		key = logic.conversation_key("b@x", "a@x")
		self.assertEqual(logic.direct_thread_name(key), logic.direct_thread_name(logic.conversation_key("a@x", "b@x")))
		self.assertTrue(logic.direct_thread_name(key).startswith("D-"))
		self.assertNotEqual(logic.member_name("T1", "a@x"), logic.member_name("T1", "b@x"))
		self.assertEqual(logic.member_name("T1", "a@x"), logic.member_name("T1", "a@x"))
		self.assertEqual(logic.other_of("a@x::b@x", "a@x"), "b@x")
		self.assertEqual(logic.other_of("a@x::b@x", "b@x"), "a@x")
		self.assertIsNone(logic.other_of("broken", "a@x"))

	def test_group_rules(self):
		self.assertEqual(logic.group_error("  ", 3, 50), "no_title")
		self.assertEqual(logic.group_error("x" * 141, 3, 50), "title_too_long")
		self.assertEqual(logic.group_error("Sales", 1, 50), "too_few")
		self.assertEqual(logic.group_error("Sales", 51, 50), "too_many")
		self.assertIsNone(logic.group_error("Sales  team", 2, 50))
		self.assertEqual(logic.clean_title("  Sales   team "), "Sales team")

	def test_read_by_everyone(self):
		t1, t2 = datetime(2026, 1, 1, 10), datetime(2026, 1, 1, 9)
		self.assertEqual(logic.group_read_upto([t1, t2]), t2)
		self.assertIsNone(logic.group_read_upto([t1, None]))
		self.assertIsNone(logic.group_read_upto([]))

	def test_next_admin(self):
		members = [
			{"user": "b@x", "is_admin": 0, "joined": datetime(2026, 1, 2)},
			{"user": "c@x", "is_admin": 0, "joined": datetime(2026, 1, 1)},
		]
		self.assertEqual(logic.next_admin(members), "c@x")
		self.assertIsNone(logic.next_admin(members + [{"user": "a@x", "is_admin": 1}]))
		self.assertIsNone(logic.next_admin([]))


class TestRecordingAndRetention(unittest.TestCase):
	def test_should_record(self):
		self.assertFalse(logic.should_record("Off", "Voice"))
		self.assertTrue(logic.should_record("Voice Calls", "Voice"))
		self.assertFalse(logic.should_record("Voice Calls", "Video"))
		self.assertTrue(logic.should_record("All Calls", "Video"))

	def test_cutoff(self):
		now = datetime(2026, 12, 16)
		self.assertIsNone(logic.retention_cutoff(now, 0))
		self.assertIsNone(logic.retention_cutoff(now, None))
		self.assertIsNone(logic.retention_cutoff(now, "x"))
		self.assertEqual(logic.retention_cutoff(now, 365), datetime(2025, 12, 16))

	def test_system_preview_is_empty(self):
		self.assertEqual(logic.preview("System", '{"event": "created"}'), "")


class TestGroupNames(unittest.TestCase):
	def test_users_in_messages(self):
		rows = [
			{"sender": "a@x", "message_type": "Text", "content": "hi"},
			{"sender": "b@x", "message_type": "System", "content": '{"event": "added", "by": "b@x", "users": ["c@x", 5]}'},
			{"sender": "d@x", "message_type": "System", "content": "not json"},
		]
		self.assertEqual(logic.users_in_messages(rows), ["a@x", "b@x", "c@x", "d@x"])
