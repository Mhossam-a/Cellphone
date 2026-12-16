app_name = "internal_call"
app_title = "Internal Call"
app_publisher = "Mhossam-a"
app_description = "Internal voice and video calls, messages and online status between users inside the ERPNext Desk."
app_email = "mohammedhossam168@gmail.com"
app_license = "mit"

# Keep hooks.py short. Every entry here runs on every site that installs the app.
# Add one only when the feature needs it, and add its test in internal_call/tests/.

# The phone button and panel, loaded on every Desk page (built from public/js and public/css).
app_include_js = "internal_call.bundle.js"
app_include_css = "internal_call.bundle.css"

# Messages and call logs are visible only to the two people in them.
permission_query_conditions = {
	"Internal Message": "internal_call.permissions.message_query",
	"Internal Call Log": "internal_call.permissions.call_query",
	"Internal Conversation": "internal_call.permissions.thread_query",
	"Internal Conversation Member": "internal_call.permissions.member_query",
}
has_permission = {
	"Internal Message": "internal_call.permissions.message_has_permission",
	"Internal Call Log": "internal_call.permissions.call_has_permission",
	"Internal Conversation": "internal_call.permissions.thread_has_permission",
	"Internal Conversation Member": "internal_call.permissions.member_has_permission",
}

# Close calls left ringing or open when a browser was closed (see logic.stale_action).
scheduler_events = {
	"cron": {"* * * * *": ["internal_call.tasks.cleanup"]},
	"daily": ["internal_call.tasks.apply_retention"],
}

export_python_type_annotations = True
