from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# The scanned receipt of each expense row. On save, fonzel.receipt_ocr.api.attach_scanned_receipts
# attaches the file to the Expense Claim so approvers can see it.
CUSTOM_FIELDS = {
	"Expense Claim Detail": [
		{
			"fieldname": "fonzel_receipt",
			"label": "Receipt",
			"fieldtype": "Attach",
			"insert_after": "description",
			"no_copy": 1,
			"print_hide": 1,
			# owned by the app's module, so `uninstall-app fonzel` removes it too
			"module": "Fonzel",
		},
	],
}


def execute():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True, update=True)
