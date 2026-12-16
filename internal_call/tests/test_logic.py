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
