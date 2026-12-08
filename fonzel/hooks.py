app_name = "fonzel"
app_title = "Fonzel"
app_publisher = "Matiyas Solutions LLP"
app_description = "Fonzel"
app_email = "business@matiyas.com"
app_license = "mit"

required_apps = ["erpnext", "hrms"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "fonzel",
# 		"logo": "/assets/fonzel/logo.png",
# 		"title": "Fonzel",
# 		"route": "/fonzel",
# 		"has_permission": "fonzel.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/fonzel/css/fonzel.css"
# app_include_js = "/assets/fonzel/js/fonzel.js"

# include js, css files in header of web template
# web_include_css = "/assets/fonzel/css/fonzel.css"
# web_include_js = "/assets/fonzel/js/fonzel.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "fonzel/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
doctype_js = {
	"Journal Entry": "public/js/journal_entry.js",
	"Expense Claim": "public/js/expense_claim.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "fonzel/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "fonzel.utils.jinja_methods",
# 	"filters": "fonzel.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "fonzel.install.before_install"
after_install = "fonzel.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "fonzel.uninstall.before_uninstall"
# after_uninstall = "fonzel.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "fonzel.utils.before_app_install"
# after_app_install = "fonzel.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "fonzel.utils.before_app_uninstall"
# after_app_uninstall = "fonzel.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "fonzel.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

doc_events = {
	"Work Order": {
		"validate": "fonzel.work_order.validate_disabled_bom_items",
	},
	"Expense Claim": {
		"validate": "fonzel.receipt_ocr.api.validate_scanned_receipts",
		"on_update": "fonzel.receipt_ocr.api.attach_scanned_receipts",
	},
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"fonzel.tasks.all"
# 	],
# 	"daily": [
# 		"fonzel.tasks.daily"
# 	],
# 	"hourly": [
# 		"fonzel.tasks.hourly"
# 	],
# 	"weekly": [
# 		"fonzel.tasks.weekly"
# 	],
# 	"monthly": [
# 		"fonzel.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "fonzel.install.before_tests"

# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
	"erpnext.setup.doctype.company.company.get_billing_shipping_address": "fonzel.company_address.get_billing_shipping_address"
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
override_doctype_dashboards = {
    "Project": "fonzel.override.journal_entry_dashboard.get_dashboard_for_project",
}   

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["fonzel.utils.before_request"]
# after_request = ["fonzel.utils.after_request"]

# Job Events
# ----------
# before_job = ["fonzel.utils.before_job"]
# after_job = ["fonzel.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"fonzel.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }


fixtures = [
    {
        "dt": "Workspace",
        "filters": {
            "name": ["in", ["Projects"]]
        }
    },
]

website_route_rules = [
	{"from_route": "/hrms/<path:app_path>", "to_route": "hrms"},
]
