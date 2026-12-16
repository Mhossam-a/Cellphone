frappe.ui.form.on("Internal Call Log", {
	refresh(frm) {
		const colors = { Answered: "blue", Ended: "green", Missed: "red", Busy: "orange", Failed: "red", Ringing: "yellow" };
		frm.page.set_indicator(__(frm.doc.status), colors[frm.doc.status] || "gray");
	},
});
