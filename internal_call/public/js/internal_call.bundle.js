// Entry of the Internal Call phone panel. Loaded on every Desk page (hooks.app_include_js).

import { InternalPhone } from "./internal_call/phone.js";

function startInternalCall() {
	if (window.internal_call_phone || !window.frappe || !frappe.session) return;
	if (!frappe.session.user || frappe.session.user === "Guest") return;
	frappe
		.xcall("internal_call.api.get_bootstrap")
		.then((boot) => {
			if (!boot || !boot.enabled || window.internal_call_phone) return;
			window.internal_call_phone = new InternalPhone(boot);
		})
		.catch(() => {
			// The app is installed but the call failed (for example during a migrate): no button.
		});
}

if (document.readyState === "loading") {
	document.addEventListener("DOMContentLoaded", () => setTimeout(startInternalCall, 400));
} else {
	setTimeout(startInternalCall, 400);
}
