# Copyright (c) 2026, Matiyas Solutions LLP and contributors
# For license information, please see license.txt

"""Whitelisted endpoints for receipt scanning, used by Desk and the mobile (PWA) app."""

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import flt

from fonzel.receipt_ocr import engine

RECEIPT_FIELD = "fonzel_receipt"

# What a phone or the Desk uploader may send as a receipt
RECEIPT_MIMETYPES = {
	"image/jpeg",
	"image/png",
	"image/webp",
	"image/heic",
	"image/heif",
	"application/pdf",
}
# A receipt must point at a stored file (never e.g. a `javascript:` URL)
FILE_URL_PREFIXES = ("/private/files/", "/files/")


def _scan_limit() -> int:
	"""Scans allowed per user per hour (0 in settings = practically unlimited)."""
	return engine.get_settings().max_scans_per_hour or 1_000_000


@frappe.whitelist()
def get_scanner_status() -> dict:
	"""Lets any logged-in user (e.g. an employee in the PWA) know whether to show the
	scan button, without read access to the settings DocType."""
	return {"enabled": engine.is_enabled()}


@frappe.whitelist(methods=["POST"])
def upload_receipt(content: str, filename: str) -> dict:
	"""Store a receipt photo as a private File, *not* attached to any document yet.

	A new, unsaved Expense Claim has no name, and Frappe refuses a File that names a
	doctype but no document. The file is attached to the claim when the claim is saved
	(see `attach_scanned_receipts`).
	"""
	import base64
	import binascii
	from mimetypes import guess_type

	frappe.has_permission("Expense Claim", "create", throw=True)

	if guess_type(filename)[0] not in RECEIPT_MIMETYPES:
		frappe.throw(_("Please upload a photo (JPG, PNG, WEBP, HEIC) or a PDF of the receipt."))

	try:
		data = base64.b64decode(content, validate=True)
	except (binascii.Error, ValueError):
		frappe.throw(_("The uploaded receipt is not valid"))

	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"folder": "Home",
			"file_name": filename,
			"content": data,
			"is_private": 1,
		}
	).insert()
	return {"name": file_doc.name, "file_url": file_doc.file_url, "file_name": file_doc.file_name}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=_scan_limit, seconds=60 * 60, user_based=True)
def scan_receipt(file_url: str, expense_claim: str | None = None) -> dict:
	"""Run OCR on an uploaded receipt and return values for an Expense Claim row.

	Returns: expense_date, amount, currency, vendor_name, description,
	expense_type_suggestion, raw_text, confidence_score, needs_review, file_url,
	and `duplicates` (possible earlier claims for the same receipt).
	"""
	frappe.has_permission("Expense Claim", "create", throw=True)
	if not file_url:
		frappe.throw(_("Please upload a receipt file"))

	file_doc = _get_file(file_url)
	file_doc.check_permission("read")

	provider = engine.get_ocr_provider()
	try:
		result = provider.extract(file_doc.get_full_path())
	except frappe.ValidationError:
		raise
	except Exception as e:
		frappe.log_error(title="Receipt scanning failed", message=frappe.get_traceback())
		message = _("Could not process the receipt. Please try again or enter the expense manually.")
		if "System Manager" in frappe.get_roles():
			message += "<br><br>" + _("Details: {0}").format(frappe.utils.escape_html(str(e))[:300])
		frappe.throw(message)

	if not result.expense_type_suggestion:
		result.expense_type_suggestion = engine.match_expense_type(
			result.vendor_name or "", result.description or ""
		) or engine.default_expense_type()

	data = result.as_dict()
	data["file_url"] = file_doc.file_url
	data["duplicates"] = (
		find_possible_duplicates(file_doc, data, expense_claim)
		if engine.get_settings().detect_duplicates
		else []
	)
	return data


def _get_file(file_url: str):
	# several File records can share a URL (Frappe de-duplicates identical content);
	# prefer the caller's own upload
	name = frappe.db.get_value(
		"File", {"file_url": file_url, "owner": frappe.session.user}, "name"
	) or frappe.db.get_value("File", {"file_url": file_url}, "name")
	if not name:
		frappe.throw(_("Uploaded file could not be found"))
	return frappe.get_doc("File", name)


def find_possible_duplicates(file_doc, data: dict, expense_claim: str | None = None) -> list[dict]:
	"""Earlier, non-cancelled Expense Claims that look like the same receipt: either the
	identical file was attached to them, or the same employee already claimed the same
	amount on the same date."""
	duplicates = {}

	def add(claim: str, reason: str):
		if claim and claim != expense_claim and claim not in duplicates:
			duplicates[claim] = reason

	# 1. Identical file content attached to another claim
	if file_doc.content_hash:
		for claim in frappe.get_all(
			"File",
			filters={
				"content_hash": file_doc.content_hash,
				"attached_to_doctype": "Expense Claim",
				"name": ["!=", file_doc.name],
			},
			pluck="attached_to_name",
		):
			if frappe.db.get_value("Expense Claim", claim, "docstatus") in (0, 1):
				add(claim, _("The same receipt file is attached to it"))

	# 2. Same employee, same date and amount. The claim's employee is only used when the
	# caller may read that claim: otherwise any ID would reveal a colleague's expenses.
	employee = None
	if expense_claim and frappe.has_permission("Expense Claim", "read", expense_claim):
		employee = frappe.db.get_value("Expense Claim", expense_claim, "employee")
	if not employee:
		employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
	if employee and data.get("amount") and data.get("expense_date"):
		Claim = frappe.qb.DocType("Expense Claim")
		Detail = frappe.qb.DocType("Expense Claim Detail")
		rows = (
			frappe.qb.from_(Detail)
			.join(Claim)
			.on(Claim.name == Detail.parent)
			.select(Claim.name)
			.where(
				(Claim.employee == employee)
				& (Claim.docstatus < 2)
				& (Detail.expense_date == data["expense_date"])
				& (Detail.amount == flt(data["amount"]))
			)
			.run(pluck=True)
		)
		for claim in rows:
			add(claim, _("An expense with the same date and amount is already claimed"))

	# Don't reveal the IDs of claims the user cannot open (e.g. a colleague's)
	return [
		{
			"expense_claim": claim if frappe.has_permission("Expense Claim", "read", claim) else None,
			"reason": reason,
		}
		for claim, reason in duplicates.items()
	]


def validate_scanned_receipts(doc, method=None):
	"""doc_event (Expense Claim, validate): a row's Receipt must be a file the current user
	uploaded and has not attached anywhere yet, or one already attached to this claim.

	Without this check, a user could put someone else's private file URL in a row and have it
	attached to their claim (and so become readable to them) when the other person saves it.
	Accepted, unattached files are attached in `attach_scanned_receipts` once the claim is saved.
	"""
	before = doc.get_doc_before_save()
	old_urls = {row.name: row.get(RECEIPT_FIELD) for row in (before.get("expenses", []) if before else [])}

	to_attach = set()
	for row in doc.get("expenses", []):
		url = row.get(RECEIPT_FIELD)
		if not url or old_urls.get(row.name) == url:
			continue  # unchanged rows were checked when the receipt was set

		if not url.startswith(FILE_URL_PREFIXES):
			frappe.throw(_("Row {0}: the receipt must be an uploaded file").format(row.idx))

		if not doc.is_new() and frappe.db.exists(
			"File", {"file_url": url, "attached_to_doctype": doc.doctype, "attached_to_name": doc.name}
		):
			continue

		own_upload = frappe.db.get_value(
			"File",
			{"file_url": url, "owner": frappe.session.user, "attached_to_doctype": ["is", "not set"]},
			"name",
		)
		if not own_upload:
			frappe.throw(_("Row {0}: please upload the receipt again").format(row.idx))
		to_attach.add(own_upload)

	doc.flags.fonzel_receipts_to_attach = to_attach


def attach_scanned_receipts(doc, method=None):
	"""doc_event (Expense Claim, on_update): attach the receipts accepted by
	`validate_scanned_receipts` to the claim, so approvers see them under Attachments."""
	for name in doc.flags.pop("fonzel_receipts_to_attach", None) or ():
		file_doc = frappe.get_doc("File", name)
		file_doc.attached_to_doctype = doc.doctype
		file_doc.attached_to_name = doc.name
		file_doc.folder = "Home/Attachments"
		file_doc.save()
