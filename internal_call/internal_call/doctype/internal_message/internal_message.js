frappe.ui.form.on("Internal Message", {
	refresh(frm) {
		frm.page.set_indicator(frm.doc.read_at ? __("Read") : __("Sent"), frm.doc.read_at ? "blue" : "gray");
	},
});
