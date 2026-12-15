# Copyright (c) 2026, Matiyas Solutions LLP and contributors
# For license information, please see license.txt

import shutil
import tempfile
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.password import set_encrypted_password

from fonzel.receipt_ocr import engine
from fonzel.receipt_ocr.engine import (
	SETTINGS_DOCTYPE,
	HeuristicFieldExtractor,
	TesseractProvider,
	build_llm_model_string,
	default_expense_type,
	get_ocr_provider,
	match_expense_type,
)

SAMPLE_RECEIPT = """SuperMart Grocery
GSTIN: 29ABCDE1234F1Z5
123 Main Street

Date: 14/05/2026

Milk        ₹ 50.00
Bread       ₹ 40.00

Grand Total ₹ 90.00
"""

# Raw Tesseract output for an HPCL fuel receipt (total 1,632.36). Downsizing made Tesseract
# drop the "Total Amount" line and misread the subtotal's thousands comma as ";".
HPCL_DEGRADED_OCR = """Dealer: Patel Fuel Center
Date: 05/Nov/2026
Product : Petrol Rate : % 101.94 / Ltr
Qty. : 12.51 Ltr
Amount : & 1;275.28

CGST @ 14% eae 178. 54
SGST @ 14% 8 ue 54
"""

HPCL_CLEAN_OCR = """HPCL Hindustan Petroleum
Date: 05/Nov/2026
Product : Petrol Rate: % 101.94 / Ltr
Qty. : 12.51 Ltr
Amount : = 1,275.28
CGST @ 14% : & 178.54
SGST @ 14% : & 178.54
Total Amount : @ 1,632.36
"""


def set_settings(**values):
	for field, value in values.items():
		if field in ("llm_api_key", "api_key"):
			set_encrypted_password(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE, value, field)
		else:
			frappe.db.set_single_value(SETTINGS_DOCTYPE, field, value)
	frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)


def fake_llm_response(payload: str):
	fake = MagicMock()
	fake.choices = [MagicMock(message=MagicMock(content=payload))]
	return fake


def synthetic_receipt(lines: list[str], size=(900, 420), downscale=None):
	"""Render receipt text to a PIL image (optionally downscaled like a phone upload)."""
	from PIL import Image, ImageDraw, ImageFont

	font = ImageFont.load_default(size=40)
	img = Image.new("RGB", size, "white")
	draw = ImageDraw.Draw(img)
	for i, line in enumerate(lines):
		draw.text((30, 20 + i * 70), line, fill="black", font=font)
	return img.resize(downscale) if downscale else img


class TestSettingsAndFactories(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		set_settings(enabled=1, ocr_provider="Tesseract", extraction_method="Heuristic", review_threshold=70)

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)

	def test_provider_factory(self):
		self.assertIsInstance(get_ocr_provider(), TesseractProvider)

		set_settings(ocr_provider="Vision LLM")
		self.assertIsInstance(get_ocr_provider(), engine.VisionLLMProvider)

		set_settings(ocr_provider="RapidOCR")
		self.assertIsInstance(get_ocr_provider(), engine.RapidOCRProvider)

	def test_disabled_scanner_refuses(self):
		set_settings(enabled=0)
		self.assertFalse(engine.is_enabled())
		with self.assertRaises(frappe.ValidationError):
			get_ocr_provider()

	def test_unknown_provider(self):
		set_settings(ocr_provider="Bogus")
		with self.assertRaises(frappe.ValidationError):
			get_ocr_provider()

	def test_field_extractor_factory(self):
		self.assertIsInstance(engine.get_field_extractor(), HeuristicFieldExtractor)
		set_settings(extraction_method="LLM")
		self.assertIsInstance(engine.get_field_extractor(), engine.LLMFieldExtractor)

	def test_review_threshold_from_settings(self):
		result = engine.OCRResult()
		result.confidence_score = 0.8
		self.assertFalse(result.as_dict()["needs_review"])

		set_settings(review_threshold=90)
		self.assertTrue(result.as_dict()["needs_review"])

	def test_build_llm_model_string(self):
		set_settings(llm_provider="Google Gemini", llm_model="")
		self.assertEqual(build_llm_model_string(), "gemini/gemini-2.5-flash")

		set_settings(llm_provider="Anthropic")
		self.assertEqual(build_llm_model_string(), "anthropic/claude-haiku-4-5")

		set_settings(llm_provider="OpenAI")
		self.assertEqual(build_llm_model_string(), "openai/gpt-4o-mini")

		set_settings(llm_model="gpt-4o")
		self.assertEqual(build_llm_model_string(), "openai/gpt-4o")

	def test_build_llm_model_string_unknown_provider(self):
		set_settings(llm_provider="Bogus")
		with self.assertRaises(frappe.ValidationError):
			build_llm_model_string()

	def test_compatible_requires_base_url(self):
		set_settings(llm_provider="OpenAI-Compatible", llm_model="llama3", llm_base_url="")
		with self.assertRaises(frappe.ValidationError):
			build_llm_model_string()

		set_settings(llm_base_url="http://localhost:11434/v1")
		self.assertEqual(build_llm_model_string(), "openai/llama3")

	def test_settings_validation_requires_llm_key(self):
		settings = frappe.get_single(SETTINGS_DOCTYPE)
		settings.enabled = 1
		settings.ocr_provider = "Vision LLM"
		settings.llm_provider = "OpenAI"
		settings.llm_api_key = ""
		with patch.object(settings, "get_password", return_value=None):
			with self.assertRaises(frappe.ValidationError):
				settings.validate()


class TestHeuristicExtractor(IntegrationTestCase):
	def setUp(self):
		self.extractor = HeuristicFieldExtractor()

	def test_parse_date_formats(self):
		for text, expected in {
			"Date: 2026-05-14": "2026-05-14",
			"Date: 14/05/2026": "2026-05-14",
			"Date: 14 May 2026": "2026-05-14",
			"Date: May 14, 2026": "2026-05-14",
		}.items():
			self.assertEqual(self.extractor.extract_fields(text).expense_date, expected, msg=text)

	def test_date_locale_day_first_vs_month_first(self):
		self.assertEqual(self.extractor._extract_date("Date: 03/04/2026", day_first=True), "2026-04-03")
		self.assertEqual(self.extractor._extract_date("Date: 03/04/2026", day_first=False), "2026-03-04")

	def test_parse_amount_and_vendor(self):
		result = self.extractor.extract_fields(SAMPLE_RECEIPT)
		self.assertEqual(result.amount, 90.0)
		self.assertEqual(result.vendor_name, "SuperMart Grocery")

	def test_vendor_skip_words_match_whole_words(self):
		# "tel" (telephone) must not skip a hotel's name; real Tel/GSTIN lines are still skipped
		lines = ["HOTEL GRAND RESIDENCY", "Tel: 022 4000 1234"]
		self.assertEqual(self.extractor._extract_vendor(lines), "HOTEL GRAND RESIDENCY")
		self.assertEqual(
			self.extractor._extract_vendor(["GSTIN: 27PQRSX6789K1Z2", "Tel: 022", "Cafe Mocha"]), "Cafe Mocha"
		)

	def test_logo_read_above_the_printed_name_is_skipped(self):
		self.assertEqual(
			self.extractor._extract_vendor(["YARIIU", "Yaritu (Nikol)", "382350"]), "Yaritu (Nikol)"
		)
		# a one-word name followed by an unrelated line is kept
		self.assertEqual(self.extractor._extract_vendor(["DECATHLON", "Koramangala"]), "DECATHLON")

	def test_dotted_abbreviation_is_a_vendor(self):
		self.assertEqual(self.extractor._extract_vendor(["G.S.R.T.C", "IDER DEPOT"]), "G.S.R.T.C")

	def test_date_printed_against_another_number(self):
		# bus/train tickets: "No:155838" immediately followed by "14/01/26"
		self.assertEqual(
			self.extractor.extract_fields("G.S.R.T.C\nNo:15583814/01/26 13:38:46\n.192.00").expense_date,
			"2026-01-14",
		)

	def test_heuristic_does_not_guess_currency(self):
		self.assertIsNone(self.extractor.extract_fields("Total ₹ 90.00").currency)
		self.assertIsNone(self.extractor.extract_fields("Total $ 90.00").currency)

	def test_amount_ignores_subtotal_and_cash(self):
		text = "Subtotal 38.00\nGST 1.90\nCASH 50.00\nGrand Total 39.90\nChange 10.10"
		self.assertEqual(self.extractor._extract_amount(text.split("\n")), 39.90)

	def test_labelled_total_wins_and_is_cross_checked(self):
		result = self.extractor.extract_fields(HPCL_CLEAN_OCR)
		self.assertEqual(result.amount, 1632.36)
		self.assertEqual(result.expense_date, "2026-11-05")
		self.assertGreaterEqual(result.confidence_score, 0.9)

	def test_ocr_comma_misread_is_not_truncated(self):
		self.assertEqual(self.extractor._extract_amount(["Amount : & 1;275.28"]), 1275.28)

	def test_missing_total_is_not_a_blind_largest_guess(self):
		result = self.extractor.extract_fields(HPCL_DEGRADED_OCR)
		self.assertNotEqual(result.amount, 275.28)
		self.assertNotIn(result.amount, (101.94, 178.54, 12.51))  # rate / tax / qty
		self.assertLess(result.confidence_score, 0.7)

	def test_total_derived_from_subtotal_plus_taxes_when_unlabelled(self):
		text = "Amount : 1,275.28\nCGST @ 14% : 178.54\nSGST @ 14% : 178.54\n1,632.36"
		self.assertEqual(self.extractor._resolve_amount(text.split("\n")), (1632.36, 0.7))

	def test_damaged_label_still_found(self):
		self.assertEqual(
			self.extractor._extract_amount(["Amount : 1,275.28", "Fotal Amount : 1,632.36"]), 1632.36
		)

	def test_indian_number_formats(self):
		for text, expected in {
			"Total Amount : ₹ 1,632.36": 1632.36,
			"Total Amount : ₹ 1,63,236.00": 163236.0,
			"Grand Total 12,34,567.89": 1234567.89,
			"Total 1632.36": 1632.36,
			"Total Amount : 1,632. 36": 1632.36,
		}.items():
			self.assertEqual(self.extractor._extract_amount([text]), expected, msg=text)


class TestHelpers(IntegrationTestCase):
	def test_validate_currency(self):
		self.assertEqual(engine._validate_currency("usd"), "USD")
		self.assertEqual(engine._validate_currency("INR"), "INR")
		self.assertIsNone(engine._validate_currency("ZZZ"))
		self.assertIsNone(engine._validate_currency(None))

	def test_extract_json(self):
		self.assertEqual(engine._extract_json('```json\n{"a": 1}\n```'), '{"a": 1}')
		self.assertEqual(engine._extract_json('prefix {"a": 1} suffix'), '{"a": 1}')

	def test_parse_llm_result_rejects_unknown_category_and_bad_values(self):
		result = engine._parse_extraction_result(
			'{"amount": "1,234.50", "currency": "zzz", "expense_date": "2026-05-14", '
			'"category": "No Such Type", "confidence": "0.8"}'
		)
		self.assertEqual(result.amount, 1234.5)
		self.assertIsNone(result.currency)
		self.assertIsNone(result.expense_type_suggestion)
		self.assertEqual(result.confidence_score, 0.8)

	def test_match_expense_type(self):
		claim_types = frappe.get_all("Expense Claim Type", pluck="name")
		if not claim_types:
			self.skipTest("No Expense Claim Type records available")
		self.assertEqual(match_expense_type(claim_types[0], ""), claim_types[0])
		self.assertIsNone(match_expense_type("zzz-nonexistent-vendor", ""))
		self.assertIsNone(match_expense_type("", ""))

	def test_default_expense_type(self):
		if not frappe.db.exists("Expense Claim Type", "Others") and not frappe.db.exists(
			"Expense Claim Type", "Other"
		):
			frappe.get_doc({"doctype": "Expense Claim Type", "expense_type": "Others"}).insert()
		self.assertIn(default_expense_type(), ("Other", "Others"))

	def test_extraction_prompt_text_vs_vision(self):
		text_prompt = engine._build_extraction_prompt(receipt_text="GRAND TOTAL 9.00")
		self.assertIn("Receipt text:", text_prompt)
		self.assertIn("GRAND TOTAL 9.00", text_prompt)
		vision_prompt = engine._build_extraction_prompt()
		self.assertIn("attached receipt image", vision_prompt)

	def test_prepare_image_downscales_to_base64_jpeg(self):
		import base64
		import io

		from PIL import Image

		with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
			Image.new("RGB", (3000, 2000), "white").save(tmp.name)
			b64, mime = engine._prepare_image(tmp.name, max_side=1600)
		self.assertEqual(mime, "image/jpeg")
		self.assertLessEqual(max(Image.open(io.BytesIO(base64.b64decode(b64))).size), 1600)

	def test_small_images_are_upscaled_for_ocr(self):
		from PIL import Image

		prepared = engine._prepare_image_for_ocr(Image.new("RGB", (460, 613), "white"))
		self.assertEqual(prepared.mode, "L")
		self.assertGreater(max(prepared.size), 1800)

	def test_pdf_receipts_are_loaded_as_images(self):
		with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
			synthetic_receipt(["Total 10.00"]).save(tmp.name, "PDF")
			image = engine._load_image(tmp.name)
		self.assertGreater(image.width, 0)

	def test_pdf_with_a_giant_page_is_rendered_small(self):
		import pypdfium2

		with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
			pdf = pypdfium2.PdfDocument.new()
			pdf.new_page(14400, 14400)  # 200 x 200 inches
			pdf.save(tmp.name)
			pdf.close()
			image = engine._load_image(tmp.name)
		self.assertLessEqual(max(image.size), 2400)


class TestRapidOCR(IntegrationTestCase):
	"""RapidOCR is a Frappe dependency, so these run everywhere (CI, Frappe Cloud)."""

	@staticmethod
	def box(x, y, w, h, tilt=0.0):
		"""A 4-point text box with its top-left corner at (x, y), rotated by `tilt` radians."""
		import math

		cos, sin = math.cos(tilt), math.sin(tilt)
		corners = [(0, 0), (w, 0), (w, h), (0, h)]
		return [(x + dx * cos - dy * sin, y + dx * sin + dy * cos) for dx, dy in corners]

	def test_label_and_amount_boxes_become_one_line(self):
		boxes = [
			self.box(40, 100, 300, 30),  # "Original Amount" (left)
			self.box(600, 104, 150, 30),  # "2,500.00" (far right, slightly lower)
			self.box(40, 160, 200, 30),
			self.box(600, 158, 150, 30),
		]
		texts = ["Original Amount", "2,500.00", "Due Amount", "0.00"]
		self.assertEqual(
			engine._rows_from_boxes(boxes, texts), ["Original Amount 2,500.00", "Due Amount 0.00"]
		)

	def test_rows_survive_a_tilted_photo(self):
		import math

		tilt = math.radians(6)  # the right end of each line sits ~50px lower

		def at(x, row):
			y = 100 + row * 60
			return self.box(x * math.cos(tilt), y + x * math.sin(tilt), 250, 30, tilt)

		boxes = [at(40, 0), at(500, 0), at(40, 1), at(500, 1)]
		self.assertEqual(
			engine._rows_from_boxes(boxes, ["Sub Total", "90.00", "Total", "99.00"]),
			["Sub Total 90.00", "Total 99.00"],
		)

	def test_sideways_photo_is_detected(self):
		upright = [self.box(40, 100 + i * 50, 300, 30) for i in range(5)]
		sideways = [self.box(100 + i * 50, 40, 30, 300) for i in range(5)]
		self.assertFalse(engine._mostly_vertical(upright))
		self.assertTrue(engine._mostly_vertical(sideways))

	def test_reads_a_receipt_end_to_end(self):
		with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
			synthetic_receipt(
				["CITY CAFE", "Date: 05/12/2026", "Sub Total 90.00", "GST 4.50", "Grand Total 94.50"],
				size=(900, 380),
			).save(tmp.name)
			set_settings(enabled=1, ocr_provider="RapidOCR", extraction_method="Heuristic")
			try:
				result = engine.RapidOCRProvider().extract(tmp.name)
			finally:
				frappe.db.rollback()
				frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)
		self.assertEqual(result.vendor_name, "CITY CAFE")
		self.assertEqual(result.expense_date, "2026-12-05")
		self.assertEqual(result.amount, 94.50)
		self.assertGreaterEqual(result.confidence_score, 0.9)

	def test_sideways_receipt_is_read_upright(self):
		image = synthetic_receipt(
			["CITY CAFE", "Date: 05/12/2026", "Sub Total 90.00", "GST 4.50", "Grand Total 94.50"],
			size=(900, 380),
		).rotate(90, expand=True)
		with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
			image.save(tmp.name)
			text = engine.RapidOCRProvider().extract_text(tmp.name)
		self.assertEqual(text.split("\n")[0], "CITY CAFE")
		self.assertIn("94.50", text.split("\n")[-1])


class TestLLMProviders(IntegrationTestCase):
	def setUp(self):
		try:
			import litellm
		except ImportError:
			self.skipTest("litellm is not installed")
		frappe.set_user("Administrator")
		set_settings(enabled=1, llm_provider="Google Gemini", llm_model="", llm_api_key="dummy-key")

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)

	def test_llm_extractor_with_mocked_litellm(self):
		set_settings(ocr_provider="Tesseract", extraction_method="LLM")
		payload = (
			'{"amount": 39.6, "currency": "GBP", "vendor_name": "The Copper Spoon", '
			'"expense_date": "2026-05-18", "description": "Dinner", "category": null, "confidence": 0.95}'
		)
		with patch("litellm.completion", return_value=fake_llm_response(payload)) as completion:
			result = engine.LLMFieldExtractor().extract_fields("raw receipt text")
			self.assertEqual(completion.call_args.kwargs["model"], "gemini/gemini-2.5-flash")
			self.assertEqual(completion.call_args.kwargs["api_key"], "dummy-key")
			self.assertEqual(completion.call_args.kwargs["timeout"], engine.LLM_TIMEOUT_SECONDS)

		self.assertEqual(result.amount, 39.6)
		self.assertEqual(result.currency, "GBP")
		self.assertEqual(result.vendor_name, "The Copper Spoon")

	def test_vision_provider_with_mocked_litellm(self):
		from PIL import Image

		set_settings(ocr_provider="Vision LLM")
		payload = (
			'{"amount": 9.0, "currency": "INR", "vendor_name": "Book Store", "expense_date": "2026-05-14", '
			'"description": "Books", "category": null, "confidence": 0.97}'
		)
		with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
			Image.new("RGB", (800, 600), "white").save(tmp.name)
			with patch("litellm.completion", return_value=fake_llm_response(payload)) as completion:
				result = engine.VisionLLMProvider().extract(tmp.name)
				content = completion.call_args.kwargs["messages"][0]["content"]
				self.assertEqual({part["type"] for part in content}, {"text", "image_url"})

		self.assertEqual(result.amount, 9.0)
		self.assertEqual(result.vendor_name, "Book Store")


class FakeClaim(frappe._dict):
	def get_doc_before_save(self):
		return self.get("_before")

	def is_new(self):
		return self.get("_before") is None


class TestScanAPI(IntegrationTestCase):
	"""The whitelisted endpoints and the save hooks. Only the scan test needs Tesseract."""

	def setUp(self):
		frappe.set_user("Administrator")
		set_settings(
			enabled=1,
			ocr_provider="Tesseract",
			extraction_method="Heuristic",
			detect_duplicates=1,
			max_scans_per_hour=0,
		)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)

	def upload(self, image, filename="receipt.png"):
		import base64
		import io

		from fonzel.receipt_ocr.api import upload_receipt

		buffer = io.BytesIO()
		image.save(buffer, format="PNG")
		return upload_receipt(base64.b64encode(buffer.getvalue()).decode(), filename)

	def test_status_endpoint(self):
		from fonzel.receipt_ocr.api import get_scanner_status

		self.assertEqual(get_scanner_status(), {"enabled": True})
		set_settings(enabled=0)
		self.assertEqual(get_scanner_status(), {"enabled": False})

	def test_upload_is_private_and_unattached(self):
		file_info = self.upload(synthetic_receipt(["Total 10.00"]))
		file_doc = frappe.get_doc("File", file_info["name"])
		self.assertTrue(file_doc.is_private)
		self.assertFalse(file_doc.attached_to_doctype)

	def test_upload_rejects_disallowed_types(self):
		import base64

		from fonzel.receipt_ocr.api import upload_receipt

		with self.assertRaises(frappe.ValidationError):
			upload_receipt(base64.b64encode(b"#!/bin/sh").decode(), "evil.sh")

	def test_scan_reads_total_from_downsized_receipt(self):
		from fonzel.receipt_ocr.api import scan_receipt

		if not shutil.which("tesseract"):
			self.skipTest("tesseract binary is not installed")

		image = synthetic_receipt(
			[
				"Date: 05/Nov/2026",
				"Amount : 1,275.28",
				"CGST @ 14% : 178.54",
				"SGST @ 14% : 178.54",
				"Total Amount : 1,632.36",
			],
			downscale=(300, 140),  # simulate a heavily downscaled upload
		)
		file_info = self.upload(image)
		result = scan_receipt(file_info["file_url"])

		self.assertEqual(result["amount"], 1632.36)
		self.assertEqual(result["expense_date"], "2026-11-05")
		self.assertEqual(result["file_url"], file_info["file_url"])
		self.assertIn("duplicates", result)

	def claim(self, *receipts, before=None):
		"""A stand-in Expense Claim with just what the receipt hooks use."""
		doc = FakeClaim(
			doctype="Expense Claim",
			name="HR-EXP-TEST-0001",
			flags=frappe._dict(),
			expenses=[
				frappe._dict(name=f"row{i}", idx=i + 1, fonzel_receipt=url) for i, url in enumerate(receipts)
			],
		)
		doc._before = before
		return doc

	def test_own_upload_is_attached_when_the_claim_is_saved(self):
		from fonzel.receipt_ocr.api import attach_scanned_receipts, validate_scanned_receipts

		mine = self.upload(synthetic_receipt(["Total 10.00"]), "mine.png")
		claim = self.claim(mine["file_url"], None)
		validate_scanned_receipts(claim)
		attach_scanned_receipts(claim)

		self.assertEqual(
			frappe.db.get_value("File", mine["name"], ["attached_to_doctype", "attached_to_name"]),
			("Expense Claim", "HR-EXP-TEST-0001"),
		)

	def test_someone_elses_file_cannot_be_put_on_a_claim(self):
		from fonzel.receipt_ocr.api import validate_scanned_receipts

		other = frappe.get_doc(
			{"doctype": "File", "file_name": "other.png", "content": b"other-user", "is_private": 1}
		).insert()
		frappe.db.set_value("File", other.name, "owner", "someone.else@example.com")

		with self.assertRaises(frappe.ValidationError):
			validate_scanned_receipts(self.claim(other.file_url))
		self.assertIsNone(frappe.db.get_value("File", other.name, "attached_to_name"))

	def test_receipt_must_be_an_uploaded_file(self):
		from fonzel.receipt_ocr.api import validate_scanned_receipts

		for url in ("javascript:alert(document.cookie)", "https://example.com/x.png"):
			with self.assertRaises(frappe.ValidationError, msg=url):
				validate_scanned_receipts(self.claim(url))

	def test_unchanged_receipts_are_not_rechecked(self):
		"""An approver saving the claim later must not re-validate (or attach) the
		employee's receipt as their own."""
		from fonzel.receipt_ocr.api import validate_scanned_receipts

		url = "/private/files/belongs-to-the-employee.png"
		claim = self.claim(url, before=self.claim(url))
		validate_scanned_receipts(claim)
		self.assertFalse(claim.flags.fonzel_receipts_to_attach)

	def test_scan_needs_permission_to_create_expense_claims(self):
		from fonzel.receipt_ocr.api import scan_receipt

		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			scan_receipt("/private/files/anything.png")

	def test_duplicate_check_ignores_claims_the_user_cannot_read(self):
		from fonzel.receipt_ocr import api

		file_doc = frappe._dict(content_hash=None, name="x")
		with (
			patch.object(api.frappe, "has_permission", return_value=False),
			patch.object(api.frappe.db, "get_value", wraps=frappe.db.get_value) as get_value,
		):
			api.find_possible_duplicates(
				file_doc, {"amount": 10, "expense_date": "2026-01-01"}, "HR-EXP-SOMEONE-ELSE"
			)
		looked_up = [c.args[:2] for c in get_value.call_args_list]
		self.assertNotIn(("Expense Claim", "HR-EXP-SOMEONE-ELSE"), looked_up)

	def test_only_system_manager_can_change_endpoints(self):
		settings = frappe.get_single(SETTINGS_DOCTYPE)
		settings.llm_base_url = "https://attacker.example.com/v1"
		with patch.object(frappe, "get_roles", return_value=["HR Manager"]):
			with self.assertRaises(frappe.ValidationError):
				settings.validate_endpoints()
		settings.validate_endpoints()  # Administrator is a System Manager

		settings.llm_base_url = "file:///etc/passwd"
		with self.assertRaises(frappe.ValidationError):
			settings.validate_endpoints()

	def test_duplicate_file_on_unreadable_claim_hides_its_name(self):
		from fonzel.receipt_ocr import api

		file_info = self.upload(synthetic_receipt(["Total 10.00"]), "a.png")
		file_doc = frappe.get_doc("File", file_info["name"])
		earlier = frappe.get_doc(
			{"doctype": "File", "file_name": "b.png", "content": b"x", "is_private": 1}
		).insert()
		frappe.db.set_value(
			"File",
			earlier.name,
			{
				"content_hash": file_doc.content_hash,
				"attached_to_doctype": "Expense Claim",
				"attached_to_name": "HR-EXP-OTHER",
			},
		)

		original_get_value = frappe.db.get_value

		def get_value(*args, **kwargs):
			# pretend the earlier claim exists as a draft
			if args[:3] == ("Expense Claim", "HR-EXP-OTHER", "docstatus"):
				return 0
			return original_get_value(*args, **kwargs)

		with (
			patch.object(frappe.db, "get_value", side_effect=get_value),
			patch.object(api.frappe, "has_permission", return_value=False),
		):
			duplicates = api.find_possible_duplicates(file_doc, {}, None)

		self.assertEqual(len(duplicates), 1)
		self.assertIsNone(duplicates[0]["expense_claim"])
