// Copyright (c) 2026, Matiyas Solutions LLP and contributors
// Receipt scanning (OCR) for Expense Claim in Desk. See fonzel/receipt_ocr.

frappe.ui.form.on("Expense Claim", {
	refresh(frm) {
		if (frm.doc.docstatus !== 0) return;

		window.fonzel_receipt_scanner.is_enabled().then((enabled) => {
			if (enabled && frm.doc.docstatus === 0) {
				frm.add_custom_button(__("Scan Receipt"), () => window.fonzel_receipt_scanner.scan(frm));
			}
		});
	},
});

window.fonzel_receipt_scanner = {
	_enabled: null,

	is_enabled() {
		if (this._enabled === null) {
			this._enabled = frappe
				.call({ method: "fonzel.receipt_ocr.api.get_scanner_status" })
				.then((r) => !!r.message?.enabled)
				.catch(() => false);
		}
		return this._enabled;
	},

	scan(frm) {
		// A saved claim owns the upload right away. A new claim has no name yet, so the file
		// is stored unattached and the save hook attaches it via the row's Receipt field.
		const target = frm.is_new()
			? { folder: "Home" }
			: { doctype: frm.doctype, docname: frm.doc.name };

		new frappe.ui.FileUploader({
			...target,
			allow_multiple: false,
			restrictions: {
				allowed_file_types: [".jpg", ".jpeg", ".png", ".webp", ".pdf", ".heic", ".heif"],
			},
			on_success: (file_doc) => this.process(frm, file_doc),
		});
	},

	process(frm, file_doc) {
		// The uploader (or a retry) can fire on_success more than once for the same file;
		// never scan, or add a row for, the same receipt twice.
		frm._fonzel_scanned = frm._fonzel_scanned || new Set();
		if (frm._fonzel_scanned.has(file_doc.file_url)) return;
		frm._fonzel_scanned.add(file_doc.file_url);

		frappe.call({
			method: "fonzel.receipt_ocr.api.scan_receipt",
			args: {
				file_url: file_doc.file_url,
				expense_claim: frm.is_new() ? null : frm.doc.name,
			},
			freeze: true,
			freeze_message: __("Reading receipt..."),
			error: () => frm._fonzel_scanned.delete(file_doc.file_url), // allow a retry
			callback: (r) => r.message && this.fill_row(frm, r.message),
		});
	},

	async fill_row(frm, data) {
		// Fill the first blank row (a new claim starts with one) before appending;
		// rows with any user-entered data are never touched.
		const row = this.get_empty_row(frm) || frm.add_child("expenses");
		const set = (field, value) => frappe.model.set_value(row.doctype, row.name, field, value);

		// Order matters: the description goes in before the expense type, whose handler only
		// fills an *empty* description. The amount goes last: its handler sets the sanctioned
		// amount and recalculates totals, taxes and company-currency values.
		if (data.expense_date) await set("expense_date", data.expense_date);
		if (data.description) await set("description", data.description);
		await set("fonzel_receipt", data.file_url);
		if (data.expense_type_suggestion) await set("expense_type", data.expense_type_suggestion);
		if (data.amount) await set("amount", data.amount);

		frm.refresh_field("expenses");
		this.show_feedback(frm, data);
	},

	get_empty_row(frm) {
		// expense_date is pre-filled with today on new rows, so it does not count as data
		return (frm.doc.expenses || []).find(
			(d) =>
				!d.expense_type &&
				!d.description &&
				!flt(d.amount) &&
				!flt(d.sanctioned_amount) &&
				!d.fonzel_receipt
		);
	},

	show_feedback(frm, data) {
		const confidence = Math.round((data.confidence_score || 0) * 100);
		const warnings = [];

		if (data.needs_review) {
			warnings.push(
				__(
					"The receipt could not be read reliably ({0}% confidence). Check the amount, date and description against the receipt before submitting.",
					[confidence]
				)
			);
		}
		if (!data.amount) warnings.push(__("No total amount was found. Please enter it manually."));
		if (data.currency && frm.doc.currency && data.currency !== frm.doc.currency) {
			warnings.push(
				__("The receipt is in {0}, but this claim is in {1}. Check the amount.", [
					data.currency,
					frm.doc.currency,
				])
			);
		}
		if (data.duplicates?.length) {
			const items = data.duplicates.map((d) => {
				const claim = d.expense_claim
					? frappe.utils.get_form_link("Expense Claim", d.expense_claim, true)
					: __("another employee's claim");
				return `<li>${claim}: ${frappe.utils.escape_html(d.reason)}</li>`;
			});
			warnings.push(
				__("This receipt may already have been claimed:") + `<ul>${items.join("")}</ul>`
			);
		}

		if (warnings.length) {
			frappe.msgprint({
				title: __("Please verify the scanned receipt"),
				indicator: "orange",
				message: warnings.map((w) => `<p>${w}</p>`).join(""),
			});
		} else {
			frappe.show_alert({
				message: __("Receipt scanned ({0}% confidence). Please verify the details.", [
					confidence,
				]),
				indicator: "green",
			});
		}
	},
};
