// The phone panel in the Desk: button, Keypad / Contacts / Recents / Messages, chat and calls.
// Server: internal_call/api.py. Realtime events: internal_call_* (see api.py).

import { icons as I } from "./icons.js";
import * as L from "./logic.js";
import { Ringtone } from "./ringtone.js";
import { CallSession } from "./rtc.js";

const API = "internal_call.api.";
const HEARTBEAT_MS = 25000;
const MAX_VOICE_SECONDS = 180;
const EMOJIS = "😀 😂 😊 😍 🤩 😎 🙂 😉 🤔 😅 😢 😭 😡 👍 👎 👏 🙏 💪 👌 ✌️ 🤝 ❤️ 💔 🔥 🎉 ✅ ❌ ⭐ 📌 📎 ☕ 🌹 🌙 ☀️ 💯 👀".split(" ");

const esc = L.escapeHtml;

function api(method, args) {
	return frappe.xcall(API + method, args || {});
}

export class InternalPhone {
	constructor(boot) {
		this.boot = boot;
		this.me = boot.me.user;
		this.allowVideo = !!boot.allow_video;
		this.clientId = L.newClientId();
		this.unread = boot.unread || { messages: 0, missed_calls: 0 };
		this.people = {};
		this.state = {
			open: false,
			tab: "contacts",
			dial: "",
			search: "",
			onlineOnly: false,
			contacts: [],
			matches: [],
			selected: null,
			expanded: null,
			recents: [],
			conversations: [],
		};
		this.chat = null;
		this.call = null;
		this.rec = null;
		this.ring = new Ringtone();

		this.buildPanel();
		this.mountButton();
		this.bindRealtime();
		this.bindPage();
		this.startHeartbeat();
		this.renderBadge();
	}

	// ------------------------------------------------------------ mounting

	// Where the button goes, in order: next to the bell in the v15 navbar, as a row under
	// "Notification" in the v16 sidebar, or a floating button when neither is on the page.
	mountButton(attempt = 0) {
		if (this.button && document.body.contains(this.button)) return;
		const bell =
			document.querySelector(".navbar .dropdown-notifications") ||
			document.querySelector(".navbar .notifications-icon")?.closest("li");
		if (bell && bell.parentElement) return this.mountInNavbar(bell);
		const band = document.querySelector(".standard-items-band");
		if (band && band.children.length) return this.mountInSidebar(band);
		if (attempt < 20) {
			clearTimeout(this.mountTimer);
			this.mountTimer = setTimeout(() => this.mountButton(attempt + 1), 300);
			return;
		}
		this.mountFloating();
	}

	newButton() {
		const button = document.createElement("button");
		button.type = "button";
		button.className = "ic-nav-btn";
		button.title = __("Internal Call");
		button.setAttribute("aria-label", __("Internal Call"));
		button.innerHTML = `${I.phone}<span class="ic-badge" hidden></span>`;
		button.addEventListener("click", () => this.toggle());
		return button;
	}

	mountInNavbar(bell) {
		const button = this.newButton();
		const item = document.createElement("li");
		item.className = "nav-item ic-nav-item";
		item.appendChild(button);
		bell.parentElement.insertBefore(item, bell);
		this.setButton(button);
	}

	mountInSidebar(band) {
		const sidebar = window.frappe && frappe.app && frappe.app.sidebar;
		const onClick = () => {
			if (frappe.is_mobile && frappe.is_mobile() && sidebar && sidebar.close) sidebar.close();
			this.toggle();
		};
		let row = null;
		try {
			// Frappe's own row renderer, so it looks and collapses like "Notification".
			if (sidebar && typeof sidebar.add_item === "function") {
				sidebar.add_item($(band), {
					label: __("Internal Call"),
					icon: "phone",
					standard: true,
					type: "Button",
					class: "ic-sidebar-call",
					suffix: '<span class="ic-badge" hidden></span>',
					onClick,
				});
				row = band.querySelector(".ic-sidebar-call");
			}
		} catch (e) {
			console.warn("Internal Call: could not add the sidebar row", e);
		}
		if (!row) {
			row = document.createElement("div");
			row.className = "sidebar-item-container ic-sidebar-call";
			row.innerHTML = `<div class="standard-sidebar-item"><a class="item-anchor" role="button" tabindex="0">
				<span class="sidebar-item-icon">${I.phone}</span>
				<span class="sidebar-item-label">${esc(__("Internal Call"))}</span>
				<span class="sidebar-item-suffix"><span class="ic-badge" hidden></span></span>
			</a></div>`;
			row.addEventListener("click", onClick);
			band.appendChild(row);
		}
		row.classList.add("ic-sidebar-call");
		row.title = __("Internal Call");
		const notification = band.querySelector(".sidebar-notification");
		if (notification && notification.parentElement === band) notification.after(row);
		this.setButton(row);
	}

	mountFloating() {
		const button = this.newButton();
		button.classList.add("ic-fab");
		document.body.appendChild(button);
		this.setButton(button);
	}

	setButton(el) {
		this.button = el;
		if (this.state.open) el.classList.add("is-active");
		this.renderBadge();
	}

	buildPanel() {
		const root = document.createElement("div");
		root.className = "ic-phone";
		root.hidden = true;
		root.innerHTML = `
			<div class="ic-bezel"><div class="ic-screen">
				<div class="ic-statusbar"><span class="ic-clock"></span><span class="ic-notch"></span>${I.status}</div>
				<div class="ic-header">
					<span class="ic-title">${I.phone}<span>${esc(__("Internal Call"))}</span></span>
					<button type="button" class="ic-icon-btn ic-close" data-action="close" title="${esc(__("Close"))}">${I.close}</button>
				</div>
				<div class="ic-body"></div>
				<section class="ic-chat" hidden></section>
				<nav class="ic-tabs">
					${this.tabButton("keypad", I.keypad, __("Keypad"))}
					${this.tabButton("contacts", I.user, __("Contacts"))}
					${this.tabButton("recents", I.clock, __("Recents"))}
					${this.tabButton("messages", I.chat, __("Messages"))}
				</nav>
				<section class="ic-overlay ic-call" hidden>
					<div class="ic-call-media">
						<video class="ic-remote-video" autoplay playsinline></video>
						<video class="ic-local-video" autoplay playsinline muted></video>
						<audio class="ic-remote-audio" autoplay></audio>
					</div>
					<div class="ic-call-top">
						<span class="ic-title">${I.phone}<span>${esc(__("Internal Call"))}</span></span>
						<button type="button" class="ic-icon-btn" data-action="minimize" title="${esc(__("Minimize"))}">${I.down}</button>
					</div>
					<div class="ic-call-info"></div>
					<div class="ic-call-controls"></div>
				</section>
				<div class="ic-home-bar"></div>
			</div></div>`;
		document.body.appendChild(root);
		this.root = root;
		root.addEventListener("click", (e) => this.onClick(e));
		root.addEventListener("input", (e) => this.onInput(e));
		root.addEventListener("change", (e) => this.onChange(e));
		root.addEventListener("keydown", (e) => this.onKeydown(e));
		this.updateClock();
		setInterval(() => this.updateClock(), 30000);
	}

	tabButton(tab, icon, label) {
		return `<button type="button" class="ic-tab" data-action="tab" data-tab="${tab}">${icon}<span>${esc(label)}</span><i class="ic-tab-badge" hidden></i></button>`;
	}

	$(selector) {
		return this.root.querySelector(selector);
	}

	updateClock() {
		const clock = this.$(".ic-clock");
		if (clock) clock.textContent = new Date().toLocaleTimeString(this.locale(), { hour: "numeric", minute: "2-digit", hour12: false });
	}

	locale() {
		return (frappe.boot && frappe.boot.lang) || document.documentElement.lang || "en";
	}

	// ------------------------------------------------------------ page-wide wiring

	bindRealtime(attempt = 0) {
		if (!frappe.realtime || typeof frappe.realtime.on !== "function") {
			if (attempt < 20) setTimeout(() => this.bindRealtime(attempt + 1), 500);
			return;
		}
		frappe.realtime.on("internal_call_incoming", (p) => this.onIncoming(p));
		frappe.realtime.on("internal_call_update", (p) => this.onUpdate(p));
		frappe.realtime.on("internal_call_signal", (p) => this.onSignal(p));
		frappe.realtime.on("internal_call_message", (p) => this.onMessage(p));
		frappe.realtime.on("internal_call_read", (p) => this.onRead(p));
		const socket = frappe.realtime.socket;
		if (socket && typeof socket.on === "function") socket.on("connect", () => this.resync());
	}

	bindPage() {
		const unlock = () => this.ring.unlock();
		document.addEventListener("pointerdown", unlock, { once: true, capture: true });
		document.addEventListener("keydown", unlock, { once: true, capture: true });
		document.addEventListener("visibilitychange", () => {
			if (document.hidden) return;
			this.beat();
			if (this.chat && this.state.open) this.markRead();
		});
		window.addEventListener("pagehide", () => {
			const c = this.call;
			if (!c || !c.id || c.phase === "ended") return;
			if (c.role === "callee" && c.phase === "incoming") return; // other tabs may still answer
			this.beacon("end_call", { call: c.id, reason: "end", client_id: this.clientId });
		});
		document.addEventListener("keydown", (e) => {
			if (e.key === "Escape" && this.state.open && !(this.call && this.call.phase !== "ended")) this.close();
		});
		// The Desk can redraw the navbar or sidebar on a route change: put the button back.
		if (window.frappe && frappe.router && typeof frappe.router.on === "function") {
			frappe.router.on("change", () => setTimeout(() => this.mountButton(), 200));
		}
	}

	beacon(method, args) {
		try {
			fetch(`/api/method/${API}${method}`, {
				method: "POST",
				keepalive: true,
				credentials: "same-origin",
				headers: {
					"Content-Type": "application/json",
					Accept: "application/json",
					"X-Frappe-CSRF-Token": frappe.csrf_token,
				},
				body: JSON.stringify(args),
			});
		} catch (e) {
			// the page is closing; nothing else to do
		}
	}

	startHeartbeat() {
		this.beat();
		setInterval(() => {
			this.beat();
			if (this.state.open && this.state.tab === "contacts" && !this.chat) this.loadContacts(true);
		}, HEARTBEAT_MS);
	}

	beat() {
		return api("heartbeat")
			.then((unread) => {
				if (unread) {
					this.unread = unread;
					this.renderBadge();
				}
			})
			.catch(() => {});
	}

	resync() {
		this.beat();
		const c = this.call;
		if (c && c.id && c.phase !== "ended") {
			api("get_call", { call: c.id })
				.then((p) => this.onUpdate(p))
				.catch(() => {});
		}
		if (this.chat) this.openChat(this.chat.user, true);
	}

	// ------------------------------------------------------------ open / close / tabs

	toggle() {
		if (this.state.open) this.close();
		else this.open();
	}

	open(tab) {
		this.ring.unlock();
		if ("Notification" in window && Notification.permission === "default") {
			Notification.requestPermission().catch(() => {});
		}
		this.state.open = true;
		this.root.hidden = false;
		this.root.classList.add("is-open");
		if (this.button) this.button.classList.add("is-active");
		if (tab) this.state.tab = tab;
		this.renderTab();
		if (this.chat) this.markRead();
	}

	close() {
		this.state.open = false;
		this.root.classList.remove("is-open");
		this.root.hidden = true;
		if (this.button) this.button.classList.remove("is-active");
		if (this.rec) this.stopRecording(true);
	}

	setTab(tab) {
		this.state.tab = tab;
		this.state.expanded = null;
		if (this.chat) this.closeChat();
		this.renderTab();
	}

	renderTab() {
		const tab = this.state.tab;
		for (const el of this.root.querySelectorAll(".ic-tab")) el.classList.toggle("is-active", el.dataset.tab === tab);
		const body = this.$(".ic-body");
		if (tab === "keypad") {
			body.innerHTML = this.keypadHtml();
		} else if (tab === "contacts") {
			body.innerHTML = this.contactsHtml();
			this.loadContacts();
		} else if (tab === "recents") {
			body.innerHTML = `<div class="ic-list ic-recents">${this.loadingHtml()}</div>`;
			this.loadRecents();
		} else {
			body.innerHTML = `<div class="ic-list ic-conversations">${this.loadingHtml()}</div>`;
			this.loadConversations();
		}
	}

	loadingHtml() {
		return `<div class="ic-empty">${esc(__("Loading..."))}</div>`;
	}

	renderBadge() {
		const missed = this.unread.missed_calls || 0;
		const messages = this.unread.messages || 0;
		const total = missed + messages;
		if (this.button) {
			const badge = this.button.querySelector(".ic-badge");
			badge.hidden = !total;
			badge.textContent = total > 99 ? "99+" : String(total);
			this.button.classList.toggle("is-in-call", !!(this.call && this.call.phase !== "ended"));
		}
		const set = (tab, count) => {
			const el = this.root.querySelector(`.ic-tab[data-tab="${tab}"] .ic-tab-badge`);
			if (!el) return;
			el.hidden = !count;
			el.textContent = count > 99 ? "99+" : String(count);
		};
		set("recents", missed);
		set("messages", messages);
	}

	// ------------------------------------------------------------ small templates

	avatar(name, user, online) {
		const dot = online === undefined ? "" : `<i class="ic-avatar-dot ${online ? "is-online" : ""}"></i>`;
		return `<span class="ic-avatar" style="--ic-hue:${L.hueFor(user || name)}">${esc(L.initials(name || user))}${dot}</span>`;
	}

	onlineToggleHtml() {
		return `<label class="ic-online-only"><input type="checkbox" data-input="online-only" ${this.state.onlineOnly ? "checked" : ""}><i class="ic-dot is-online"></i><span>${esc(__("Online only"))}</span></label>`;
	}

	ago(value) {
		const date = this.toDate(value);
		const rel = L.shortAgo(date, new Date());
		if (rel) return rel.key === "now" ? __("now") : __(rel.key, [rel.value]);
		return date ? date.toLocaleDateString(this.locale(), { month: "short", day: "numeric" }) : "";
	}

	toDate(value) {
		if (!value) return null;
		if (value instanceof Date) return value;
		let text = String(value);
		try {
			if (frappe.datetime && frappe.datetime.convert_to_user_tz) text = frappe.datetime.convert_to_user_tz(text) || text;
		} catch (e) {
			// keep the server time
		}
		return L.parseDateTime(text);
	}

	timeOf(message) {
		const date = message._local || this.toDate(message.creation);
		return date ? date.toLocaleTimeString(this.locale(), { hour: "numeric", minute: "2-digit" }) : "";
	}

	remember(list) {
		for (const p of list || []) {
			if (!p || !p.user) continue;
			this.people[p.user] = Object.assign(this.people[p.user] || {}, p);
		}
	}

	nameOf(user) {
		return (this.people[user] && this.people[user].full_name) || user;
	}

	// ------------------------------------------------------------ keypad

	keypadHtml() {
		const dial = this.state.dial;
		return `<div class="ic-keypad">
			<input class="ic-dial" data-input="dial" value="${esc(dial)}" placeholder="${esc(__("Employee no., name or email"))}" autocomplete="off" dir="auto">
			${this.onlineToggleHtml()}
			<div class="ic-matches">${this.matchesHtml()}</div>
			<div class="ic-keys">${L.KEYPAD.map(
				([digit, letters]) =>
					`<button type="button" class="ic-key" data-action="key" data-key="${digit}"><span>${digit}</span><small>${letters}</small></button>`
			).join("")}</div>
			<div class="ic-dial-actions">${this.dialActionsHtml()}</div>
		</div>`;
	}

	dialActionsHtml() {
		const disabled = this.state.selected ? "" : "disabled";
		const video = this.allowVideo
			? `<button type="button" class="ic-round ic-ghost" data-action="dial-call" data-video="1" title="${esc(__("Video call"))}" ${disabled}>${I.video}</button>`
			: "<span></span>";
		const back = this.state.dial
			? `<button type="button" class="ic-round ic-ghost" data-action="backspace" title="${esc(__("Delete"))}">${I.backspace}</button>`
			: "<span></span>";
		return `${video}<button type="button" class="ic-round ic-green ic-big" data-action="dial-call" data-video="0" title="${esc(__("Call"))}" ${disabled}>${I.phone}</button>${back}`;
	}

	matchesHtml() {
		if (!this.state.dial.trim()) {
			return `<div class="ic-hint">${esc(__("Dial an employee number or type a name. Matches appear here."))}</div>`;
		}
		if (!this.state.matches.length) return `<div class="ic-hint">${esc(__("No match"))}</div>`;
		return this.state.matches
			.map(
				(c) => `<div class="ic-row ic-match ${c.user === this.state.selected ? "is-selected" : ""}" data-action="select-match" data-user="${esc(c.user)}">
					${this.avatar(c.full_name, c.user, c.online)}
					<div class="ic-row-main"><div class="ic-row-title"><span class="ic-name" dir="auto">${esc(c.full_name)}</span>${c.employee ? `<span class="ic-chip">#${esc(c.employee)}</span>` : ""}</div>
					<div class="ic-row-sub">${esc(c.user)}</div></div>
				</div>`
			)
			.join("");
	}

	refreshMatches() {
		const box = this.$(".ic-matches");
		if (box) box.innerHTML = this.matchesHtml();
		const actions = this.$(".ic-dial-actions");
		if (actions) actions.innerHTML = this.dialActionsHtml();
	}

	searchDial() {
		clearTimeout(this.dialTimer);
		const query = this.state.dial.trim();
		if (!query) {
			this.state.matches = [];
			this.state.selected = null;
			this.refreshMatches();
			return;
		}
		this.dialTimer = setTimeout(() => {
			api("get_contacts", { search: query, online_only: this.state.onlineOnly ? 1 : 0, limit: 4 })
				.then((list) => {
					if (this.state.dial.trim() !== query) return;
					this.remember(list);
					this.state.matches = list || [];
					this.state.selected = this.state.matches[0] ? this.state.matches[0].user : null;
					this.refreshMatches();
				})
				.catch(() => {});
		}, 200);
	}

	// ------------------------------------------------------------ contacts

	contactsHtml() {
		return `<div class="ic-search-row">
				<label class="ic-search">${I.search}<input data-input="search" value="${esc(this.state.search)}" placeholder="${esc(__("Employee no., name or email"))}" autocomplete="off" dir="auto"></label>
				${this.onlineToggleHtml()}
			</div>
			<div class="ic-list ic-contacts">${this.contactsListHtml()}</div>`;
	}

	contactsListHtml() {
		const list = this.state.contacts;
		if (this.state.contactsLoading && !list.length) return this.loadingHtml();
		if (!list.length) return `<div class="ic-empty">${esc(__("No one found"))}</div>`;
		return list
			.map((c) => {
				const open = this.state.expanded === c.user;
				const actions = open
					? `<div class="ic-contact-actions">
						<button type="button" data-action="open-chat" data-user="${esc(c.user)}">${I.chat}<span>${esc(__("Message"))}</span></button>
						<button type="button" data-action="call" data-user="${esc(c.user)}" data-video="0">${I.phone}<span>${esc(__("Call"))}</span></button>
						${this.allowVideo ? `<button type="button" data-action="call" data-user="${esc(c.user)}" data-video="1">${I.video}<span>${esc(__("Video"))}</span></button>` : ""}
					</div>`
					: "";
				return `<div class="ic-row ic-contact ${open ? "is-open" : ""}" data-action="toggle-contact" data-user="${esc(c.user)}">
						${this.avatar(c.full_name, c.user)}
						<div class="ic-row-main"><div class="ic-row-title"><span class="ic-name" dir="auto">${esc(c.full_name)}</span>${c.employee ? `<span class="ic-chip">#${esc(c.employee)}</span>` : ""}</div>
						<div class="ic-row-sub">${esc(c.designation || c.user)}</div></div>
						<i class="ic-dot ${c.online ? "is-online" : ""}" title="${esc(c.online ? __("Online") : __("Offline"))}"></i>
					</div>${actions}`;
			})
			.join("");
	}

	refreshContacts() {
		const box = this.$(".ic-contacts");
		if (box) box.innerHTML = this.contactsListHtml();
	}

	loadContacts(quiet) {
		clearTimeout(this.searchTimer);
		const query = this.state.search.trim();
		if (!quiet) this.state.contactsLoading = true;
		this.searchTimer = setTimeout(
			() => {
				api("get_contacts", { search: query, online_only: this.state.onlineOnly ? 1 : 0 })
					.then((list) => {
						this.state.contactsLoading = false;
						if (this.state.search.trim() !== query) return;
						this.remember(list);
						this.state.contacts = list || [];
						if (this.state.tab === "contacts") this.refreshContacts();
					})
					.catch(() => {
						this.state.contactsLoading = false;
					});
			},
			quiet ? 0 : 200
		);
	}

	// ------------------------------------------------------------ recents

	loadRecents() {
		api("get_recent_calls")
			.then((rows) => {
				this.state.recents = rows || [];
				for (const r of this.state.recents) this.remember([{ user: r.counterpart, full_name: r.counterpart_name }]);
				const box = this.$(".ic-recents");
				if (box && this.state.tab === "recents") box.innerHTML = this.recentsHtml();
			})
			.catch(() => {});
		if (this.unread.missed_calls) {
			api("mark_calls_seen")
				.then((unread) => {
					this.unread = unread;
					this.renderBadge();
				})
				.catch(() => {});
		}
	}

	recentsHtml() {
		const rows = this.state.recents;
		if (!rows.length) return `<div class="ic-empty">${esc(__("No calls yet"))}</div>`;
		return rows
			.map((r) => {
				const arrow = r.direction === "outgoing" ? I.outgoing : I.incoming;
				const extra =
					r.status === "Ended" && r.duration
						? ` · ${L.formatDuration(r.duration)}`
						: "";
				const kind = r.call_type === "Video" ? ` · ${esc(__("Video"))}` : "";
				return `<div class="ic-row ic-recent" data-action="call" data-user="${esc(r.counterpart)}" data-video="${r.call_type === "Video" ? 1 : 0}" title="${esc(__("Call back"))}">
						${this.avatar(r.counterpart_name, r.counterpart)}
						<div class="ic-row-main"><div class="ic-row-title ${r.missed ? "is-missed" : ""}"><span class="ic-name" dir="auto">${esc(r.counterpart_name)}</span></div>
						<div class="ic-row-sub ${r.missed ? "is-missed" : ""}"><span class="ic-dir">${arrow}</span>${esc(__(r.status))}${extra}${kind}</div></div>
						<span class="ic-time">${esc(this.ago(r.creation))}</span>
						<button type="button" class="ic-icon-btn" data-action="open-chat" data-user="${esc(r.counterpart)}" title="${esc(__("Message"))}">${I.chat}</button>
						<button type="button" class="ic-icon-btn" data-action="call-info" data-call="${esc(r.name)}" title="${esc(__("Details"))}">${I.info}</button>
					</div>`;
			})
			.join("");
	}

	// ------------------------------------------------------------ conversations

	loadConversations() {
		api("get_conversations")
			.then((rows) => {
				this.state.conversations = rows || [];
				this.remember(rows);
				const box = this.$(".ic-conversations");
				if (box && this.state.tab === "messages" && !this.chat) box.innerHTML = this.conversationsHtml();
			})
			.catch(() => {});
	}

	conversationsHtml() {
		const rows = this.state.conversations;
		if (!rows.length) {
			return `<div class="ic-empty">${esc(__("No messages yet"))}<br><button type="button" class="ic-link" data-action="tab" data-tab="contacts">${esc(__("Start from Contacts"))}</button></div>`;
		}
		return rows
			.map((r) => {
				const mine = r.last && r.last.sender === this.me;
				const ticks = mine ? `<span class="ic-ticks ${r.last.read_at ? "is-read" : ""}">${r.last.read_at ? I.checks : I.check}</span>` : "";
				return `<div class="ic-row ic-conversation" data-action="open-chat" data-user="${esc(r.user)}">
						${this.avatar(r.full_name, r.user, r.online)}
						<div class="ic-row-main"><div class="ic-row-title"><span class="ic-name" dir="auto">${esc(r.full_name)}</span><span class="ic-time">${esc(this.ago(r.last && r.last.creation))}</span></div>
						<div class="ic-row-sub">${ticks}<span class="ic-preview" dir="auto">${esc(r.preview)}</span>${r.unread ? `<i class="ic-count">${r.unread}</i>` : ""}</div></div>
					</div>`;
			})
			.join("");
	}

	// ------------------------------------------------------------ chat

	async openChat(user, keepScroll) {
		if (!user || user === this.me) return;
		if (!this.state.open) this.open();
		const same = this.chat && this.chat.user === user;
		if (!same) {
			this.chat = { user, full_name: this.nameOf(user), online: !!(this.people[user] || {}).online, messages: [], has_more: false, loading: true };
			this.showChat();
		}
		try {
			const r = await api("get_messages", { with_user: user });
			if (!this.chat || this.chat.user !== user) return;
			Object.assign(this.chat, { full_name: r.full_name, online: r.online, messages: r.messages || [], has_more: r.has_more, loading: false });
			this.remember([{ user, full_name: r.full_name, online: r.online }]);
			this.renderChatHeader();
			this.renderChatBody();
			if (!keepScroll) this.scrollChat(true);
			this.markRead();
		} catch (e) {
			if (this.chat && this.chat.user === user) this.chat.loading = false;
		}
	}

	showChat() {
		const box = this.$(".ic-chat");
		box.innerHTML = `
			<div class="ic-chat-header"></div>
			<div class="ic-chat-body"></div>
			<div class="ic-emoji" hidden>${EMOJIS.map((e) => `<button type="button" data-action="emoji" data-emoji="${e}">${e}</button>`).join("")}</div>
			<div class="ic-composer"></div>
			<input type="file" class="ic-file" hidden>`;
		box.hidden = false;
		this.root.classList.add("has-chat");
		this.renderChatHeader();
		this.renderChatBody();
		this.renderComposer();
		setTimeout(() => this.$(".ic-composer-input")?.focus(), 50);
	}

	closeChat() {
		if (this.rec) this.stopRecording(true);
		this.chat = null;
		const box = this.$(".ic-chat");
		box.hidden = true;
		box.innerHTML = "";
		this.root.classList.remove("has-chat");
		if (this.state.tab === "messages") this.loadConversations();
	}

	renderChatHeader() {
		const c = this.chat;
		const header = this.$(".ic-chat-header");
		if (!c || !header) return;
		header.innerHTML = `
			<button type="button" class="ic-icon-btn" data-action="close-chat" title="${esc(__("Back"))}">${I.back}</button>
			${this.avatar(c.full_name, c.user)}
			<div class="ic-chat-who"><div class="ic-name" dir="auto">${esc(c.full_name)}</div>
			<div class="ic-presence-text ${c.online ? "is-online" : ""}">${esc(c.online ? __("Online") : __("Offline"))}</div></div>
			${this.allowVideo ? `<button type="button" class="ic-icon-btn ic-green-text" data-action="call" data-user="${esc(c.user)}" data-video="1" title="${esc(__("Video call"))}">${I.video}</button>` : ""}
			<button type="button" class="ic-icon-btn ic-green-text" data-action="call" data-user="${esc(c.user)}" data-video="0" title="${esc(__("Call"))}">${I.phone}</button>`;
	}

	renderChatBody() {
		const c = this.chat;
		const body = this.$(".ic-chat-body");
		if (!c || !body) return;
		if (c.loading && !c.messages.length) {
			body.innerHTML = this.loadingHtml();
			return;
		}
		let html = c.has_more ? `<button type="button" class="ic-link ic-older" data-action="older">${esc(__("Load older messages"))}</button>` : "";
		if (!c.messages.length) html += `<div class="ic-empty">${esc(__("Say hello 👋"))}</div>`;
		let lastDay = "";
		for (const m of c.messages) {
			const day = L.dayKey(m._local || this.toDate(m.creation));
			if (day !== lastDay) {
				html += this.dayHtml(m);
				lastDay = day;
			}
			html += this.messageHtml(m);
		}
		body.innerHTML = html;
	}

	dayHtml(m) {
		const date = m._local || this.toDate(m.creation);
		const label = date ? date.toLocaleDateString(this.locale(), { weekday: "short", month: "short", day: "numeric" }) : "";
		return `<div class="ic-day" data-day="${esc(L.dayKey(date))}"><span>${esc(label)}</span></div>`;
	}

	messageHtml(m) {
		const mine = m.sender === this.me;
		let content = "";
		if (m.message_type === "Voice" && m.attachment) {
			content = `<audio controls preload="metadata" src="${esc(m.attachment)}"></audio>`;
		} else if (m.message_type === "File" && m.attachment) {
			content = L.isImage(m.attachment)
				? `<a href="${esc(m.attachment)}" target="_blank" rel="noopener"><img class="ic-image" src="${esc(m.attachment)}" alt="${esc(m.file_name || "")}"></a>`
				: `<a class="ic-file-chip" href="${esc(m.attachment)}" target="_blank" rel="noopener">${I.file}<span dir="auto">${esc(m.file_name || __("File"))}</span></a>`;
		} else if (m.uploading) {
			content = `<span class="ic-muted">${esc(__("Uploading..."))}</span>`;
		}
		if (m.content) content += `<div class="ic-text" dir="auto">${esc(m.content).replace(/\n/g, "<br>")}</div>`;
		let status = "";
		if (mine) {
			if (m.failed) status = `<span class="ic-failed" title="${esc(__("Not sent"))}">!</span>`;
			else if (m.pending) status = `<span class="ic-ticks">${I.clock}</span>`;
			else status = `<span class="ic-ticks ${m.read_at ? "is-read" : ""}" title="${esc(m.read_at ? __("Read") : __("Sent"))}">${m.read_at ? I.checks : I.check}</span>`;
		}
		return `<div class="ic-msg ${mine ? "is-mine" : ""}" data-msg="${esc(m.name)}">
				<div class="ic-bubble">${content}<div class="ic-meta"><span>${esc(this.timeOf(m))}</span>${status}</div></div>
			</div>`;
	}

	upsertMessage(m) {
		const c = this.chat;
		if (!c) return;
		const body = this.$(".ic-chat-body");
		const nearBottom = body ? body.scrollHeight - body.scrollTop - body.clientHeight < 80 : true;
		const previous = c.messages[c.messages.length - 1];
		const result = L.upsertMessage(c.messages, m);
		const oldName = result.replaced ? c.messages[result.index].name : null;
		c.messages = result.list;
		const merged = c.messages[result.index];
		if (!body) return;
		if (result.replaced) {
			const el = body.querySelector(`[data-msg="${CSS.escape(oldName)}"]`);
			if (el) el.outerHTML = this.messageHtml(merged);
			else this.renderChatBody();
		} else {
			body.querySelector(".ic-empty")?.remove();
			const day = L.dayKey(merged._local || this.toDate(merged.creation));
			const lastDay = previous ? L.dayKey(previous._local || this.toDate(previous.creation)) : "";
			if (day !== lastDay) body.insertAdjacentHTML("beforeend", this.dayHtml(merged));
			body.insertAdjacentHTML("beforeend", this.messageHtml(merged));
		}
		if (nearBottom || merged.sender === this.me) this.scrollChat(true);
	}

	scrollChat(toBottom) {
		const body = this.$(".ic-chat-body");
		if (body && toBottom) requestAnimationFrame(() => (body.scrollTop = body.scrollHeight));
	}

	async loadOlder() {
		const c = this.chat;
		if (!c || !c.messages.length) return;
		const body = this.$(".ic-chat-body");
		const before = c.messages.find((m) => !m.pending && m.creation);
		if (!before) return;
		const r = await api("get_messages", { with_user: c.user, before: before.creation }).catch(() => null);
		if (!r || !this.chat || this.chat.user !== c.user) return;
		const height = body.scrollHeight;
		c.messages = (r.messages || []).concat(c.messages);
		c.has_more = r.has_more;
		this.renderChatBody();
		body.scrollTop = body.scrollHeight - height;
	}

	markRead() {
		const c = this.chat;
		if (!c || document.hidden || !this.state.open) return;
		const hasUnread = c.messages.some((m) => m.sender === c.user && !m.read_at);
		if (!hasUnread && !this.unread.messages) return;
		for (const m of c.messages) if (m.sender === c.user && !m.read_at) m.read_at = "now";
		api("mark_read", { with_user: c.user })
			.then((unread) => {
				this.unread = unread;
				this.renderBadge();
			})
			.catch(() => {});
	}

	renderComposer() {
		const box = this.$(".ic-composer");
		if (!box) return;
		if (this.rec) {
			box.innerHTML = `<button type="button" class="ic-icon-btn" data-action="cancel-recording" title="${esc(__("Cancel"))}">${I.trash}</button>
				<div class="ic-recording"><i class="ic-rec-dot"></i><span class="ic-rec-time">${L.formatDuration((Date.now() - this.rec.started) / 1000)}</span><span>${esc(__("Recording..."))}</span></div>
				<button type="button" class="ic-round ic-green ic-small" data-action="stop-recording" title="${esc(__("Send"))}">${I.send}</button>`;
			return;
		}
		box.innerHTML = `<button type="button" class="ic-icon-btn" data-action="toggle-emoji" title="${esc(__("Emoji"))}">${I.smile}</button>
			<button type="button" class="ic-icon-btn" data-action="attach" title="${esc(__("Attach"))}">${I.clip}</button>
			<textarea class="ic-composer-input" data-input="composer" rows="1" placeholder="${esc(__("Message"))}" dir="auto"></textarea>
			<button type="button" class="ic-round ic-green ic-small ic-send" data-action="send" title="${esc(__("Voice message"))}">${I.mic}</button>`;
	}

	updateSendButton() {
		const input = this.$(".ic-composer-input");
		const button = this.$(".ic-send");
		if (!input || !button) return;
		const hasText = !!input.value.trim();
		button.innerHTML = hasText ? I.send : I.mic;
		button.title = hasText ? __("Send") : __("Voice message");
		input.style.height = "auto";
		input.style.height = Math.min(input.scrollHeight, 96) + "px";
	}

	async sendText() {
		const c = this.chat;
		const input = this.$(".ic-composer-input");
		if (!c || !input) return;
		const text = input.value.trim();
		if (!text) return this.startRecording();
		input.value = "";
		this.updateSendButton();
		const ref = L.newClientId();
		this.upsertMessage({
			name: `tmp-${ref}`,
			client_ref: ref,
			sender: this.me,
			receiver: c.user,
			message_type: "Text",
			content: text,
			_local: new Date(),
			pending: true,
		});
		try {
			const saved = await api("send_message", { to_user: c.user, content: text, message_type: "Text", client_ref: ref });
			this.upsertMessage(Object.assign(saved, { pending: false, _local: null }));
		} catch (e) {
			this.upsertMessage({ name: `tmp-${ref}`, client_ref: ref, pending: false, failed: true });
		}
	}

	async upload(blob, fileName) {
		const form = new FormData();
		form.append("file", blob, fileName);
		form.append("is_private", "1");
		form.append("folder", "Home/Attachments");
		const response = await fetch("/api/method/upload_file", {
			method: "POST",
			body: form,
			credentials: "same-origin",
			headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token },
		});
		const data = await response.json().catch(() => ({}));
		if (!response.ok || !data.message) {
			const message = L.serverMessage(data) || __("The file could not be uploaded.");
			frappe.msgprint(message);
			throw new Error(message);
		}
		return data.message;
	}

	async sendFile(file, type, voiceSeconds) {
		const c = this.chat;
		if (!c || !file) return;
		const ref = L.newClientId();
		const placeholder = {
			name: `tmp-${ref}`,
			client_ref: ref,
			sender: this.me,
			receiver: c.user,
			message_type: type,
			_local: new Date(),
			pending: true,
			uploading: true,
		};
		this.upsertMessage(placeholder);
		try {
			const uploaded = await this.upload(file, file.name || `voice-${Date.now()}.webm`);
			const saved = await api("send_message", {
				to_user: c.user,
				message_type: type,
				file_url: uploaded.file_url,
				voice_duration: voiceSeconds || 0,
				client_ref: ref,
			});
			this.upsertMessage(Object.assign(saved, { pending: false, uploading: false, _local: null }));
		} catch (e) {
			this.upsertMessage({ name: `tmp-${ref}`, client_ref: ref, pending: false, uploading: false, failed: true });
		}
	}

	async startRecording() {
		if (this.rec || !this.chat) return;
		if (!window.MediaRecorder || !navigator.mediaDevices) {
			frappe.msgprint(__("Voice messages are not supported in this browser."));
			return;
		}
		let stream;
		try {
			stream = await navigator.mediaDevices.getUserMedia({ audio: true });
		} catch (e) {
			frappe.msgprint(__("Microphone access was blocked. Allow it in the browser to record."));
			return;
		}
		const mime = L.pickRecorderMime((type) => MediaRecorder.isTypeSupported(type));
		const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
		const rec = { recorder, stream, chunks: [], started: Date.now(), cancel: false, mime: recorder.mimeType || mime };
		recorder.ondataavailable = (e) => e.data && e.data.size && rec.chunks.push(e.data);
		recorder.onstop = () => this.finishRecording(rec);
		rec.tick = setInterval(() => {
			const el = this.$(".ic-rec-time");
			const seconds = (Date.now() - rec.started) / 1000;
			if (el) el.textContent = L.formatDuration(seconds);
			if (seconds >= MAX_VOICE_SECONDS) this.stopRecording(false);
		}, 500);
		this.rec = rec;
		recorder.start();
		this.renderComposer();
	}

	stopRecording(cancel) {
		const rec = this.rec;
		if (!rec) return;
		rec.cancel = cancel;
		rec.seconds = Math.round((Date.now() - rec.started) / 1000);
		clearInterval(rec.tick);
		this.rec = null;
		try {
			rec.recorder.stop();
		} catch (e) {
			// already stopped
		}
		for (const track of rec.stream.getTracks()) track.stop();
		this.renderComposer();
	}

	finishRecording(rec) {
		if (rec.cancel || rec.seconds < 1 || !rec.chunks.length) return;
		const blob = new Blob(rec.chunks, { type: rec.mime || "audio/webm" });
		const file = new File([blob], `voice-${Date.now()}.${L.extForMime(rec.mime)}`, { type: blob.type });
		this.sendFile(file, "Voice", rec.seconds);
	}

	// ------------------------------------------------------------ calls

	newSession(c) {
		return new CallSession({
			iceServers: c.iceServers,
			video: c.video,
			sendSignal: (signal) =>
				api("send_signal", { call: c.id, signal: JSON.stringify(signal), client_id: this.clientId }).catch(() => {}),
			onRemoteStream: (stream) => this.attachRemote(stream),
			onState: (state) => this.onConnectionState(c, state),
		});
	}

	async startCall(user, video) {
		if (!user || user === this.me) return;
		if (this.call && this.call.phase !== "ended") {
			frappe.show_alert({ message: __("You are already in a call."), indicator: "orange" });
			return;
		}
		if (this.call) this.closeCall();
		const c = {
			role: "caller",
			peer: user,
			peerName: this.nameOf(user),
			video: !!video && this.allowVideo,
			phase: "outgoing",
			label: __("Calling..."),
		};
		this.call = c;
		this.open();
		this.showCall();
		try {
			c.iceServers = await api("get_ice_servers");
			c.session = this.newSession(c);
			await c.session.openMedia();
			c.video = c.session.video;
			this.attachLocal(c);
		} catch (e) {
			this.mediaFailed(c, e);
			return;
		}
		if (this.call !== c || c.phase === "ended") return c.session && c.session.close();
		let r;
		try {
			r = await api("start_call", { callee: user, video: c.video ? 1 : 0, client_id: this.clientId });
		} catch (e) {
			this.finishCall(c, "Failed");
			return;
		}
		c.id = r.call;
		if (this.call !== c || c.phase === "ended") {
			// hung up while the server was creating the call
			api("end_call", { call: r.call, reason: "end", client_id: this.clientId }).catch(() => {});
			return;
		}
		if (r.result === "ringing") {
			c.label = __("Ringing...");
			this.ring.start("ringback");
			c.timer = setTimeout(() => this.timeoutCall(c), (r.ring_timeout || 30) * 1000);
			this.renderCall();
			for (const p of this.earlyUpdates || []) if (p.call === c.id) this.onUpdate(p);
		} else {
			this.finishCall(c, r.result === "busy" ? "Busy" : "Offline");
		}
		this.earlyUpdates = [];
	}

	timeoutCall(c) {
		if (this.call !== c || c.phase !== "outgoing") return;
		api("end_call", { call: c.id, reason: "timeout", client_id: this.clientId })
			.then((p) => this.onUpdate(p))
			.catch(() => this.finishCall(c, "Missed"));
	}

	onIncoming(p) {
		if (this.call && this.call.phase !== "ended") return; // this tab is busy; the server already checks
		if (this.call) this.closeCall();
		const video = p.call_type === "Video";
		const c = {
			id: p.call,
			role: "callee",
			peer: p.caller,
			peerName: p.caller_name || this.nameOf(p.caller),
			video,
			phase: "incoming",
			label: video ? __("Incoming video call") : __("Incoming voice call"),
		};
		this.remember([{ user: p.caller, full_name: c.peerName }]);
		this.call = c;
		this.open();
		this.showCall();
		this.ring.start("incoming");
		this.notify(c.label, c.peerName, `ic-call-${p.call}`);
		c.timer = setTimeout(() => {
			if (this.call === c && c.phase === "incoming") this.finishCall(c, "Missed");
		}, ((p.ring_timeout || 30) + 10) * 1000);
		this.renderBadge();
	}

	async acceptCall() {
		const c = this.call;
		if (!c || c.role !== "callee" || c.phase !== "incoming") return;
		this.ring.stop();
		clearTimeout(c.timer);
		c.phase = "connecting";
		c.label = __("Connecting...");
		this.renderCall();
		try {
			c.iceServers = await api("get_ice_servers");
			c.session = this.newSession(c);
			await c.session.openMedia();
			this.attachLocal(c);
			c.session.createPeer(); // ready before the offer arrives
		} catch (e) {
			api("end_call", { call: c.id, reason: "fail", client_id: this.clientId }).catch(() => {});
			this.mediaFailed(c, e);
			return;
		}
		try {
			const p = await api("accept_call", { call: c.id, client_id: this.clientId });
			this.onUpdate(p);
		} catch (e) {
			this.finishCall(c, "Failed");
		}
	}

	async hangup() {
		const c = this.call;
		if (!c) return;
		if (c.phase === "ended") return this.closeCall();
		if (!c.id) return this.finishCall(c, "Cancelled");
		const reason = c.role === "callee" && c.phase === "incoming" ? "decline" : "end";
		try {
			const p = await api("end_call", { call: c.id, reason, client_id: this.clientId });
			this.onUpdate(p);
		} catch (e) {
			this.finishCall(c, "Ended");
		}
	}

	onUpdate(p) {
		const c = this.call;
		if (!p) return;
		if (c && c.role === "caller" && !c.id && c.phase !== "ended") {
			// The answer can arrive before start_call returned the call id.
			(this.earlyUpdates = this.earlyUpdates || []).push(p);
			return;
		}
		if (!c || c.id !== p.call || c.phase === "ended") return;
		if (p.status === "Answered") {
			if (c.role === "caller") {
				if (p.caller_client !== this.clientId || c.phase !== "outgoing") return;
				this.ring.stop();
				clearTimeout(c.timer);
				c.phase = "connecting";
				c.label = __("Connecting...");
				this.renderCall();
				c.session.makeOffer().catch(() => this.failCall(c));
			} else if (p.callee_client !== this.clientId) {
				this.finishCall(c, "ElsewhereAnswered");
			}
			return;
		}
		if (L.FINAL_STATUSES.includes(p.status)) this.finishCall(c, p.status, p.duration);
	}

	onSignal(p) {
		const c = this.call;
		if (!c || !c.session || c.id !== p.call || p.to_client !== this.clientId) return;
		c.session.handle(p.data).catch(() => this.failCall(c));
	}

	onConnectionState(c, state) {
		if (this.call !== c || c.phase === "ended") return;
		if (state === "connected") {
			clearTimeout(c.reconnect);
			c.reconnect = null;
			if (c.phase !== "active") {
				c.phase = "active";
				c.startedAt = Date.now();
				c.tick = setInterval(() => this.renderCallInfo(), 1000);
			}
			c.label = "";
			this.renderCall();
		} else if (state === "disconnected") {
			c.label = __("Reconnecting...");
			this.renderCallInfo();
			if (!c.reconnect) c.reconnect = setTimeout(() => this.failCall(c), 12000);
		} else if (state === "failed") {
			this.failCall(c);
		}
	}

	failCall(c) {
		if (this.call !== c || c.phase === "ended") return;
		if (c.id) api("end_call", { call: c.id, reason: "fail", client_id: this.clientId }).catch(() => {});
		this.finishCall(c, "Failed");
	}

	mediaFailed(c, error) {
		const name = error && error.name;
		const status = name === "NotFoundError" ? "NoMedia" : name === "NotAllowedError" || name === "SecurityError" ? "MediaBlocked" : "Failed";
		if (name === "InsecureContext") frappe.msgprint(__("Calls need a secure (HTTPS) connection."));
		this.finishCall(c, status);
	}

	finishCall(c, status, duration) {
		if (!c || c.phase === "ended") return;
		this.ring.stop();
		clearTimeout(c.timer);
		clearTimeout(c.reconnect);
		clearInterval(c.tick);
		if (c.session) c.session.close();
		c.session = null;
		c.duration = duration || (c.startedAt ? Math.round((Date.now() - c.startedAt) / 1000) : 0);
		c.phase = "ended";
		c.endStatus = status;
		this.detachMedia();
		if (this.note) this.note.close();
		if (this.call === c) {
			this.renderCall();
			c.autoClose = setTimeout(() => this.call === c && this.closeCall(), status === "ElsewhereAnswered" ? 1500 : 5000);
		}
		if (this.state.tab === "recents" && this.state.open) this.loadRecents();
		this.renderBadge();
	}

	closeCall() {
		const c = this.call;
		if (c) clearTimeout(c.autoClose);
		this.call = null;
		const box = this.$(".ic-call");
		box.hidden = true;
		box.classList.remove("has-video");
		this.renderBadge();
	}

	showCall() {
		const box = this.$(".ic-call");
		box.hidden = false;
		this.renderCall();
	}

	attachLocal(c) {
		const video = this.$(".ic-local-video");
		if (c.session && c.session.hasLocalVideo()) {
			video.srcObject = c.session.local;
			video.hidden = false;
		} else {
			video.hidden = true;
		}
		this.renderCall();
	}

	attachRemote(stream) {
		const c = this.call;
		if (!c) return;
		const hasVideo = stream.getVideoTracks().length > 0;
		const audio = this.$(".ic-remote-audio");
		const video = this.$(".ic-remote-video");
		// One element plays the sound so it is not heard twice.
		if (hasVideo) {
			audio.srcObject = null;
			video.srcObject = stream;
			video.muted = false;
			video.play().catch(() => {});
		} else {
			video.srcObject = null;
			audio.srcObject = stream;
			audio.play().catch(() => {});
		}
		c.remoteVideo = hasVideo;
		stream.onaddtrack = () => this.attachRemote(stream);
		this.renderCall();
	}

	detachMedia() {
		for (const el of this.root.querySelectorAll(".ic-call-media video, .ic-call-media audio")) {
			el.srcObject = null;
		}
	}

	renderCall() {
		const c = this.call;
		const box = this.$(".ic-call");
		if (!c || !box) return;
		const showVideo = c.phase !== "ended" && !!c.remoteVideo && c.phase === "active";
		box.classList.toggle("has-video", showVideo);
		box.classList.toggle("has-local", c.phase !== "ended" && !!(c.session && c.session.hasLocalVideo()));
		box.classList.toggle("is-ringing", c.phase === "incoming" || c.phase === "outgoing");
		this.renderCallInfo();
		const controls = this.$(".ic-call-controls");
		if (c.phase === "incoming") {
			controls.innerHTML = `
				<div class="ic-call-action"><button type="button" class="ic-round ic-red ic-big" data-action="decline">${I.hangup}</button><span>${esc(__("Decline"))}</span></div>
				<div class="ic-call-action"><button type="button" class="ic-round ic-green ic-big ic-pulse" data-action="accept">${c.video ? I.video : I.phone}</button><span>${esc(__("Accept"))}</span></div>`;
		} else if (c.phase === "ended") {
			controls.innerHTML = `<div class="ic-call-action"><button type="button" class="ic-round ic-ghost ic-big" data-action="close-call">${I.close}</button><span>${esc(__("Close"))}</span></div>`;
		} else {
			const s = c.session;
			const mute = `<div class="ic-call-action"><button type="button" class="ic-round ic-ghost ${s && s.muted ? "is-on" : ""}" data-action="mute" ${s ? "" : "disabled"}>${s && s.muted ? I.micOff : I.mic}</button><span>${esc(s && s.muted ? __("Unmute") : __("Mute"))}</span></div>`;
			const cam =
				s && s.hasLocalVideo()
					? `<div class="ic-call-action"><button type="button" class="ic-round ic-ghost ${s.cameraOff ? "is-on" : ""}" data-action="camera">${s.cameraOff ? I.videoOff : I.video}</button><span>${esc(s.cameraOff ? __("Camera on") : __("Camera off"))}</span></div>`
					: "";
			controls.innerHTML = `${c.phase === "active" ? mute + cam : ""}
				<div class="ic-call-action"><button type="button" class="ic-round ic-red ic-big" data-action="hangup">${I.hangup}</button><span>${esc(__("End"))}</span></div>`;
		}
		this.renderBadge();
	}

	renderCallInfo() {
		const c = this.call;
		const info = this.$(".ic-call-info");
		if (!c || !info) return;
		let line;
		if (c.phase === "ended") {
			line = __(L.endLabel(c.endStatus, c.role));
			if (c.endStatus === "Ended" && c.duration) line += ` · ${L.formatDuration(c.duration)}`;
		} else if (c.phase === "active") {
			line = c.label || L.formatDuration((Date.now() - c.startedAt) / 1000);
		} else {
			line = c.label;
		}
		info.innerHTML = `${this.avatar(c.peerName, c.peer)}<div class="ic-call-name" dir="auto">${esc(c.peerName)}</div><div class="ic-call-status">${esc(line)}</div>`;
	}

	toggleMute() {
		const c = this.call;
		if (c && c.session) c.session.toggleMute();
		this.renderCall();
	}

	toggleCamera() {
		const c = this.call;
		if (c && c.session) c.session.toggleCamera();
		this.renderCall();
	}

	notify(title, body, tag) {
		if (!document.hidden || !("Notification" in window) || Notification.permission !== "granted") return;
		try {
			const note = new Notification(title, { body, tag });
			note.onclick = () => {
				window.focus();
				note.close();
				this.open();
			};
			this.note = note;
		} catch (e) {
			// some browsers only allow notifications from a service worker
		}
	}

	// ------------------------------------------------------------ realtime: messages

	onMessage(m) {
		const other = m.sender === this.me ? m.receiver : m.sender;
		const fromOther = m.sender !== this.me;
		const chatOpen = this.chat && this.chat.user === other;
		if (chatOpen) {
			this.upsertMessage(Object.assign({}, m, { pending: false, _local: null }));
		}
		const seenNow = chatOpen && this.state.open && !document.hidden;
		if (fromOther) {
			this.remember([{ user: m.sender, full_name: m.sender_name }]);
			if (seenNow) {
				this.markRead();
			} else {
				this.unread.messages = (this.unread.messages || 0) + 1;
				this.renderBadge();
				this.notify(m.sender_name || m.sender, m.content || (m.message_type === "Voice" ? "🎤" : "📎"), `ic-msg-${other}`);
			}
		}
		if (this.state.open && this.state.tab === "messages" && !this.chat) this.loadConversations();
	}

	onRead(p) {
		if (p.by === this.me) {
			this.beat(); // read in another tab: refresh the counts
			return;
		}
		const c = this.chat;
		if (!c || c.user !== p.by) return;
		for (const m of c.messages) {
			if (m.sender === this.me && !m.read_at) {
				m.read_at = p.read_at;
				const el = this.root.querySelector(`[data-msg="${CSS.escape(m.name)}"]`);
				if (el) el.outerHTML = this.messageHtml(m);
			}
		}
	}

	// ------------------------------------------------------------ DOM events

	onClick(e) {
		const el = e.target.closest("[data-action]");
		if (!el || !this.root.contains(el) || el.disabled) return;
		const action = el.dataset.action;
		const user = el.dataset.user;
		switch (action) {
			case "close":
				return this.close();
			case "minimize":
				return this.close();
			case "tab":
				return this.setTab(el.dataset.tab);
			case "key":
				this.state.dial += el.dataset.key;
				this.$(".ic-dial").value = this.state.dial;
				return this.searchDial();
			case "backspace":
				this.state.dial = this.state.dial.slice(0, -1);
				this.$(".ic-dial").value = this.state.dial;
				return this.searchDial();
			case "select-match":
				this.state.selected = user;
				return this.refreshMatches();
			case "dial-call":
				return this.startCall(this.state.selected, el.dataset.video === "1");
			case "toggle-contact":
				this.state.expanded = this.state.expanded === user ? null : user;
				return this.refreshContacts();
			case "call":
				e.stopPropagation();
				return this.startCall(user, el.dataset.video === "1");
			case "open-chat":
				e.stopPropagation();
				return this.openChat(user);
			case "call-info":
				e.stopPropagation();
				return frappe.set_route("Form", "Internal Call Log", el.dataset.call);
			case "close-chat":
				return this.closeChat();
			case "older":
				return this.loadOlder();
			case "send":
				return this.sendText();
			case "toggle-emoji": {
				const box = this.$(".ic-emoji");
				box.hidden = !box.hidden;
				return;
			}
			case "emoji":
				return this.insertEmoji(el.dataset.emoji);
			case "attach":
				return this.$(".ic-file").click();
			case "stop-recording":
				return this.stopRecording(false);
			case "cancel-recording":
				return this.stopRecording(true);
			case "accept":
				return this.acceptCall();
			case "decline":
			case "hangup":
				return this.hangup();
			case "close-call":
				return this.closeCall();
			case "mute":
				return this.toggleMute();
			case "camera":
				return this.toggleCamera();
		}
	}

	insertEmoji(emoji) {
		const input = this.$(".ic-composer-input");
		if (!input) return;
		const start = input.selectionStart ?? input.value.length;
		const end = input.selectionEnd ?? input.value.length;
		input.value = input.value.slice(0, start) + emoji + input.value.slice(end);
		input.selectionStart = input.selectionEnd = start + emoji.length;
		input.focus();
		this.updateSendButton();
	}

	onInput(e) {
		const kind = e.target.dataset.input;
		if (kind === "dial") {
			this.state.dial = L.normalizeDigits(e.target.value);
			this.searchDial();
		} else if (kind === "search") {
			this.state.search = L.normalizeDigits(e.target.value);
			this.loadContacts();
		} else if (kind === "composer") {
			this.updateSendButton();
		}
	}

	onChange(e) {
		if (e.target.dataset.input === "online-only") {
			this.state.onlineOnly = e.target.checked;
			if (this.state.tab === "keypad") this.searchDial();
			else this.loadContacts();
		} else if (e.target.classList.contains("ic-file")) {
			const file = e.target.files && e.target.files[0];
			e.target.value = "";
			if (file) this.sendFile(file, "File");
		}
	}

	onKeydown(e) {
		if (e.target.dataset.input === "composer" && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
			e.preventDefault();
			if (e.target.value.trim()) this.sendText();
		} else if (e.target.dataset.input === "dial" && e.key === "Enter" && this.state.selected) {
			e.preventDefault();
			this.startCall(this.state.selected, false);
		}
	}
}
