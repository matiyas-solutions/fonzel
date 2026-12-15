# Copyright (c) 2026, Matiyas Solutions LLP and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

# Changing where requests go can send the stored API keys to another server
ENDPOINT_FIELDS = ("llm_base_url", "api_endpoint")


class ReceiptScannerSettings(Document):
	def validate(self):
		self.validate_endpoints()
		if not self.enabled:
			return

		if self.ocr_provider == "RapidOCR":
			self.validate_rapidocr()
		elif self.ocr_provider == "Tesseract":
			self.validate_tesseract()

		uses_llm = self.ocr_provider == "Vision LLM" or (
			self.ocr_provider in ("RapidOCR", "Tesseract") and self.extraction_method == "LLM"
		)
		if uses_llm:
			self.validate_llm()

		if (
			self.ocr_provider in ("Google Document AI", "Azure Document Intelligence")
			and not self.api_endpoint
		):
			frappe.throw(_("Endpoint / Processor is required for {0}").format(self.ocr_provider))

	def validate_endpoints(self):
		for fieldname in ENDPOINT_FIELDS:
			if not self.has_value_changed(fieldname):
				continue
			if "System Manager" not in frappe.get_roles():
				frappe.throw(
					_("Only a System Manager can change {0}").format(_(self.meta.get_label(fieldname)))
				)
			value = (self.get(fieldname) or "").strip()
			# api_endpoint may also be a Google processor name, which has no scheme
			if "://" in value and not value.lower().startswith(("https://", "http://")):
				frappe.throw(_("{0} must start with https://").format(_(self.meta.get_label(fieldname))))

	def validate_rapidocr(self):
		try:
			import rapidocr
		except ImportError:
			frappe.throw(_("RapidOCR is not installed on the server. Choose another OCR Provider."))

	def validate_tesseract(self):
		import shutil

		try:
			import pytesseract
		except ImportError:
			frappe.throw(_("pytesseract is not installed on the server. Run: bench pip install pytesseract"))

		if not shutil.which("tesseract"):
			frappe.throw(
				_("The tesseract program is not installed on the server (apt install tesseract-ocr)")
			)

	def validate_llm(self):
		try:
			import litellm
		except ImportError:
			frappe.throw(_("litellm is not installed on the server. Run: bench pip install litellm"))

		if not (self.llm_api_key or self.get_password("llm_api_key", raise_exception=False)):
			frappe.throw(_("LLM API Key is required"))

		if self.llm_provider == "OpenAI-Compatible" and not (self.llm_model and self.llm_base_url):
			frappe.throw(_("OpenAI-Compatible provider needs both an LLM Model and an LLM Base URL"))
