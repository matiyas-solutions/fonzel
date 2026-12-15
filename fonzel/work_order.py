import frappe
from frappe import _


def validate_disabled_bom_items(doc, method=None):
	"""Block saving a Work Order when its BOM contains disabled items."""
	if not doc.bom_no or doc.docstatus == 2:
		return

	table = "exploded_items" if doc.use_multi_level_bom else "items"
	bom_items = frappe.get_all(
		"BOM Explosion Item" if table == "exploded_items" else "BOM Item",
		filters={"parent": doc.bom_no, "parenttype": "BOM"},
		pluck="item_code",
	)
	if not bom_items:
		return

	disabled = frappe.get_all(
		"Item",
		filters={"name": ["in", list(set(bom_items))], "disabled": 1},
		fields=["name", "item_name"],
		order_by="name",
	)
	if not disabled:
		return

	names = "".join(
		f"<li>{frappe.bold(d.name)}: {frappe.utils.escape_html(d.item_name or '')}</li>" for d in disabled
	)
	frappe.throw(
		_("Cannot save Work Order. BOM {0} contains disabled item(s):").format(frappe.bold(doc.bom_no))
		+ f"<ul>{names}</ul>",
		title=_("Disabled Items in BOM"),
	)
