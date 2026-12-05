import frappe
from erpnext.setup.doctype.company.company import get_billing_shipping_address as _original


@frappe.whitelist()
def get_billing_shipping_address(name=None, billing_address=None, shipping_address=None):
	"""Same as ERPNext's method, but tolerates an empty company.

	The Purchase Order form calls this whenever the Company field changes, including
	when it is cleared (e.g. while a new form loads); ERPNext then fails with
	"missing 1 required positional argument: 'name'".
	"""
	if not name:
		return {"primary_address": None, "shipping_address": None}
	return _original(name, billing_address, shipping_address)
