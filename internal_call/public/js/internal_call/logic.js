// Pure helpers of the phone panel: no DOM, no frappe. Tested in tests/js/harness.html.

export const KEYPAD = [
	["1", ""],
	["2", "ABC"],
	["3", "DEF"],
	["4", "GHI"],
	["5", "JKL"],
	["6", "MNO"],
	["7", "PQRS"],
	["8", "TUV"],
	["9", "WXYZ"],
	["*", ""],
	["0", "+"],
	["#", ""],
];

export const FINAL_STATUSES = ["Ended", "Missed", "Declined", "Cancelled", "Busy", "Failed"];

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

export function escapeHtml(value) {
	return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ESC[ch]);
}

export function format(text, args) {
	// Same placeholders as frappe's __(): "{0} m".
	return String(text).replace(/\{(\d+)\}/g, (m, i) => (args && args[i] != null ? args[i] : m));
}

export function initials(name) {
	let text = String(name || "").trim();
	if (!text.includes(" ") && text.includes("@")) text = text.split("@")[0];
	const words = text.split(/\s+/).filter(Boolean);
	if (!words.length) return "?";
	const first = Array.from(words[0])[0] || "?";
	// Arabic names: one letter reads better than two joined letters.
	if (/[\u0600-\u06FF]/.test(first) || words.length === 1) return first.toUpperCase();
	return (first + (Array.from(words[words.length - 1])[0] || "")).toUpperCase();
}

export function hueFor(text) {
	let hash = 0;
	for (const ch of String(text || "")) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
	return hash % 360;
}

export function formatDuration(seconds) {
	const total = Math.max(0, Math.floor(Number(seconds) || 0));
	const h = Math.floor(total / 3600);
	const m = Math.floor((total % 3600) / 60);
	const s = total % 60;
	const pad = (n) => String(n).padStart(2, "0");
	return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

export function normalizeDigits(text) {
	return String(text || "")
		.replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660))
		.replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x06f0));
}

// "2026-12-16 11:40:05.123456" -> Date with those wall-clock fields (no time zone shift).
export function parseDateTime(value) {
	if (value instanceof Date) return value;
	const m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?/.exec(String(value || ""));
	if (!m) return null;
	return new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
}

export function dayKey(date) {
	if (!date) return "";
	return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`;
}

// Short "time ago" like the Desk lists: now, 4 m, 2 h, 3 d; null when older than a week.
export function shortAgo(date, now) {
	if (!date) return "";
	const seconds = Math.max(0, Math.round((now - date) / 1000));
	if (seconds < 60) return { key: "now" };
	if (seconds < 3600) return { key: "{0} m", value: Math.floor(seconds / 60) };
	if (seconds < 86400) return { key: "{0} h", value: Math.floor(seconds / 3600) };
	if (seconds < 7 * 86400) return { key: "{0} d", value: Math.floor(seconds / 86400) };
	return null;
}

export function isImage(url) {
	return /\.(png|jpe?g|gif|webp|bmp|svg)(\?.*)?$/i.test(String(url || ""));
}

export function pickRecorderMime(isSupported) {
	const options = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm", "audio/aac"];
	for (const mime of options) {
		try {
			if (isSupported(mime)) return mime;
		} catch (e) {
			// keep trying
		}
	}
	return "";
}

export function extForMime(mime) {
	const m = String(mime || "");
	if (m.includes("ogg")) return "ogg";
	if (m.includes("mp4") || m.includes("aac")) return "m4a";
	return "webm";
}

export function newClientId(random = Math.random) {
	if (typeof crypto !== "undefined" && crypto.randomUUID && random === Math.random) return crypto.randomUUID();
	let out = "";
	for (let i = 0; i < 32; i++) out += Math.floor(random() * 16).toString(16);
	return `${out.slice(0, 8)}-${out.slice(8, 12)}-${out.slice(12, 16)}-${out.slice(16, 20)}-${out.slice(20)}`;
}

// The words shown when a call ends, for the caller or the callee.
export function endLabel(status, role) {
	const caller = role === "caller";
	switch (status) {
		case "Ended":
			return "Call ended";
		case "Cancelled":
			return caller ? "Call cancelled" : "Missed call";
		case "Declined":
			return "Call declined";
		case "Missed":
			return caller ? "No answer" : "Missed call";
		case "Busy":
			return "Busy in another call";
		case "Offline":
			return "Not available right now";
		case "ElsewhereAnswered":
			return "Answered in another tab";
		case "MediaBlocked":
			return "Microphone or camera access was blocked";
		case "NoMedia":
			return "No microphone was found";
		case "DND":
			return "Do Not Disturb is on";
		default:
			return "Call failed";
	}
}

// Insert or update one message in a list sorted by time. A server copy replaces the local
// placeholder that has the same client_ref. Returns {list, index, replaced}.
export function upsertMessage(list, message) {
	const items = list.slice();
	const index = items.findIndex(
		(m) => m.name === message.name || (message.client_ref && m.client_ref === message.client_ref)
	);
	if (index >= 0) {
		items[index] = Object.assign({}, items[index], message);
		return { list: items, index, replaced: true };
	}
	items.push(message);
	return { list: items, index: items.length - 1, replaced: false };
}

export function serverMessage(response) {
	try {
		const list = JSON.parse(response._server_messages || "[]");
		const first = list.length ? JSON.parse(list[0]) : null;
		return first ? String(first.message || first).replace(/<[^>]+>/g, "") : "";
	} catch (e) {
		return "";
	}
}

// The tab to show when the panel is opened by its button: Recents while there are missed calls.
export function defaultTab(current, unread) {
	return unread && unread.missed_calls ? "recents" : current;
}

// Server times ("YYYY-MM-DD HH:MM:SS" with or without microseconds) compare as text once the
// fraction has the same length. True when `a` is at or before `b`.
export function notAfter(a, b) {
	if (!a || !b) return false;
	const norm = (value) => {
		const text = String(value).replace("T", " ");
		const [whole, fraction = ""] = text.split(".");
		return `${whole}.${(fraction + "000000").slice(0, 6)}`;
	};
	return norm(a) <= norm(b);
}

export function parseSystem(content) {
	try {
		const data = JSON.parse(content || "{}");
		return data && typeof data === "object" ? data : {};
	} catch (e) {
		return {};
	}
}

// A group event line as a translation key and its values. nameOf(user) gives a display name
// (the panel passes "you" for the reader), join(list) joins several names.
export function systemLine(data, me, nameOf, join) {
	const d = data || {};
	const mine = d.by === me;
	const by = d.by ? nameOf(d.by) : "";
	const users = Array.isArray(d.users) ? d.users : [];
	const onlyMe = users.length === 1 && users[0] === me;
	const list = join(users.map(nameOf));
	switch (d.event) {
		case "created":
			return mine ? { key: "You created the group", args: [] } : { key: "{0} created the group", args: [by] };
		case "added":
			if (mine) return { key: "You added {0}", args: [list] };
			if (onlyMe) return { key: "{0} added you", args: [by] };
			return { key: "{0} added {1}", args: [by, list] };
		case "removed":
			if (mine) return { key: "You removed {0}", args: [list] };
			if (onlyMe) return { key: "{0} removed you", args: [by] };
			return { key: "{0} removed {1}", args: [by, list] };
		case "left":
			return mine ? { key: "You left", args: [] } : { key: "{0} left", args: [by] };
		case "renamed":
			return mine
				? { key: "You renamed the group to {0}", args: [d.title || ""] }
				: { key: "{0} renamed the group to {1}", args: [by, d.title || ""] };
		default:
			return { key: "The group was updated", args: [] };
	}
}
