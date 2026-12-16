frappe.ui.form.on("Internal Call Settings", {
	refresh(frm) {
		frm.set_intro(
			__("Without TURN, calls between some networks (company networks, mobile data) can fail. Add a TURN server before going live."),
			frm.doc.turn_urls ? "" : "orange"
		);
	},
});
