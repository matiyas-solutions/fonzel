# Copyright (c) 2026, Matiyas Solutions LLP and contributors
# For license information, please see license.txt

"""Receipt OCR engine: turns a receipt image/PDF into Expense Claim row values.

Stage 1 (text extraction) is done by an OCR provider. Providers that only return raw
text (RapidOCR, Tesseract) hand it to Stage 2, a field extractor (heuristic or LLM). Cloud
providers and the Vision LLM return structured fields directly.

Configuration lives in the "Receipt Scanner Settings" single DocType.
"""

import math
import re
import statistics
import threading
from typing import ClassVar

import frappe
from frappe import _

SETTINGS_DOCTYPE = "Receipt Scanner Settings"
DEFAULT_REVIEW_THRESHOLD = 0.7
LLM_TIMEOUT_SECONDS = 60


def get_settings():
	return frappe.get_cached_doc(SETTINGS_DOCTYPE)


def get_secret(fieldname: str) -> str | None:
	"""Decrypted value of a Password field of the settings (None when not set)."""
	from frappe.utils.password import get_decrypted_password

	return get_decrypted_password(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE, fieldname, raise_exception=False)


def get_review_threshold() -> float:
	percent = get_settings().review_threshold
	return (percent / 100) if percent else DEFAULT_REVIEW_THRESHOLD


class OCRResult:
	"""Structured result from OCR processing."""

	def __init__(self):
		self.expense_date = None
		self.amount = None
		self.currency = None
		self.vendor_name = None
		self.description = None
		self.expense_type_suggestion = None
		self.raw_text = ""
		self.confidence_score = 0.0

	def as_dict(self):
		confidence = _to_float(self.confidence_score) or 0.0
		return {
			"expense_date": self.expense_date,
			"amount": self.amount,
			"currency": self.currency,
			"vendor_name": self.vendor_name,
			"description": self.description,
			"expense_type_suggestion": self.expense_type_suggestion,
			"raw_text": self.raw_text,
			"confidence_score": confidence,
			# Below this the employee must double-check the extracted values.
			"needs_review": confidence < get_review_threshold(),
		}


# ──────────────────────────────────────────────────────
# STAGE 1: Text extraction (OCR providers)
# ──────────────────────────────────────────────────────


class BaseOCRProvider:
	"""Abstract base. Subclasses handle text extraction only."""

	def extract(self, file_path: str) -> OCRResult:
		"""Default: extract raw text, then delegate to the field extractor.
		Cloud providers override this to return structured data directly."""
		raw_text = self.extract_text(file_path)
		result = get_field_extractor().extract_fields(raw_text)
		result.raw_text = raw_text
		return result

	def extract_text(self, file_path: str) -> str:
		raise NotImplementedError


class TesseractProvider(BaseOCRProvider):
	"""Free, self-hosted. Returns raw text, so it needs Stage 2."""

	def _tesseract(self):
		try:
			import pytesseract
		except ImportError:
			frappe.throw(
				_(
					"Receipt scanning is not set up correctly on this server. Please ask your administrator to check Receipt Scanner Settings."
				)
			)
		return pytesseract

	def extract_text(self, file_path: str) -> str:
		image = _prepare_image_for_ocr(_load_image(file_path))
		# --psm 6: treat the receipt as one uniform block of text, which keeps
		# "label : amount" rows together far better than automatic layout analysis.
		return self._tesseract().image_to_string(image, config="--psm 6", timeout=OCR_TIMEOUT)

	def _extract_text_original(self, file_path: str) -> str:
		return self._tesseract().image_to_string(_cap_image_size(_load_image(file_path)), timeout=OCR_TIMEOUT)

	def extract(self, file_path: str) -> OCRResult:
		"""Heuristic parsing is free, so OCR the preprocessed image *and* the untouched
		original and keep whichever parses with higher confidence: no single preprocessing
		suits every photo. LLM extraction costs money per call, so it only gets the
		preprocessed text."""
		extractor = get_field_extractor()
		texts = [self.extract_text(file_path)]
		if isinstance(extractor, HeuristicFieldExtractor):
			texts.append(self._extract_text_original(file_path))

		best = None
		for text in texts:
			result = extractor.extract_fields(text)
			result.raw_text = text
			if best is None or result.confidence_score > best.confidence_score:
				best = result
		return best


class RapidOCRProvider(BaseOCRProvider):
	"""Free and offline, like Tesseract, but reads phone photos far better (PaddleOCR deep
	learning models). RapidOCR and its models are installed with Frappe itself, so this also
	works where system packages can't be added (e.g. Frappe Cloud). Returns raw text, so it
	needs Stage 2."""

	# Longest side the photo is scanned at: receipts stay readable, and it is about twice
	# as fast as 2000px on a CPU.
	MAX_SIDE = 1600

	def extract_text(self, file_path: str) -> str:
		image = _cap_image_size(_load_image(file_path), max_side=self.MAX_SIDE).convert("RGB")
		result = _run_rapidocr(image)
		if result.txts and _mostly_vertical(result.boxes):
			# Photo taken sideways. Read both quarter turns without per-line flipping:
			# the upright one reads with clearly higher confidence.
			result = max(
				(_run_rapidocr(image.rotate(angle, expand=True), use_cls=False) for angle in (90, 270)),
				key=lambda r: statistics.fmean(r.scores) if r.txts else 0.0,
			)
		if not result.txts:
			return ""
		return "\n".join(_rows_from_boxes(result.boxes, result.txts))


_rapidocr_engine = None
_rapidocr_lock = threading.Lock()


def _run_rapidocr(image, use_cls: bool = True):
	"""RapidOCR is loaded once per worker (loading the models takes seconds). Calls are
	serialised: the engine keeps per-call settings on itself, so it isn't thread-safe."""
	global _rapidocr_engine
	with _rapidocr_lock:
		if _rapidocr_engine is None:
			from rapidocr import RapidOCR

			_rapidocr_engine = RapidOCR(params={"Global.log_level": "error"})
		return _rapidocr_engine(image, use_cls=use_cls)


def _box_geometry(box) -> tuple[float, float, float, float, float]:
	"""(center x, center y, width, height, angle of the top edge) of a 4-point text box."""
	(x0, y0), (x1, y1), (x2, y2), (x3, y3) = (tuple(p) for p in box[:4])
	width = math.hypot(x1 - x0, y1 - y0)
	height = (math.hypot(x3 - x0, y3 - y0) + math.hypot(x2 - x1, y2 - y1)) / 2
	angle = math.atan2(y1 - y0, x1 - x0)
	return (x0 + x1 + x2 + x3) / 4, (y0 + y1 + y2 + y3) / 4, width, height, angle


def _mostly_vertical(boxes) -> bool:
	"""True when most text boxes are taller than wide: the photo was taken sideways."""
	tall = sum(1 for box in boxes if (g := _box_geometry(box))[3] > 1.5 * g[2])
	return tall > 0.6 * len(boxes)


def _rows_from_boxes(boxes, texts) -> list[str]:
	"""Rebuild receipt lines from separate text boxes, so a label and its amount on the
	far side ("Original Amount ... 2,500.00") end up on one line, even in a tilted photo."""
	geometry = [_box_geometry(box) for box in boxes]
	# undo the photo's tilt, estimated from the wider (word-like) boxes
	angles = [g[4] for g in geometry if g[2] > 2 * g[3]]
	skew = statistics.median(angles) if angles else 0.0
	cos, sin = math.cos(-skew), math.sin(-skew)
	items = sorted(
		(
			(cx * cos - cy * sin, cx * sin + cy * cos, height, text)
			for (cx, cy, _w, height, _a), text in zip(geometry, texts, strict=True)
		),
		key=lambda item: item[1],
	)
	typical_height = statistics.median(item[2] for item in items) if items else 0

	rows: list[dict] = []
	for item in items:
		row = rows[-1] if rows else None
		if row and abs(item[1] - row["y"]) < 0.5 * max(typical_height, min(item[2], row["height"])):
			row["items"].append(item)
			row["y"] = statistics.fmean(i[1] for i in row["items"])
		else:
			rows.append({"y": item[1], "height": item[2], "items": [item]})
	return [" ".join(i[3] for i in sorted(row["items"], key=lambda i: i[0])) for row in rows]


class GoogleDocumentAIProvider(BaseOCRProvider):
	"""Google Document AI receipt (expense) parser: returns structured fields directly.
	Authenticates with Application Default Credentials (GOOGLE_APPLICATION_CREDENTIALS)."""

	def extract(self, file_path: str) -> OCRResult:
		try:
			from google.cloud import documentai_v1 as documentai
		except ImportError:
			frappe.throw(_("google-cloud-documentai is not installed"))

		processor_name = get_settings().api_endpoint
		if not processor_name:
			frappe.throw(_("Set the Document AI processor resource name in Receipt Scanner Settings"))

		with open(file_path, "rb") as f:
			content = f.read()

		client = documentai.DocumentProcessorServiceClient()
		raw_document = documentai.RawDocument(content=content, mime_type=_guess_mime_type(file_path))
		request = documentai.ProcessRequest(name=processor_name, raw_document=raw_document)
		document = client.process_document(request=request, timeout=LLM_TIMEOUT_SECONDS).document

		result = OCRResult()
		result.raw_text = document.text or ""

		field_map = {
			"supplier_name": "vendor_name",
			"receipt_date": "expense_date",
			"total_amount": "amount",
			"currency": "currency",
		}
		confidences = []
		for entity in document.entities:
			target = field_map.get(entity.type_)
			if not target:
				continue
			confidences.append(entity.confidence)
			value = entity.mention_text
			if target == "amount":
				result.amount = _to_float(value)
			elif target == "expense_date":
				result.expense_date = _normalize_date(value)
			elif target == "currency":
				result.currency = _validate_currency(value)
			else:
				setattr(result, target, value)

		result.description = result.vendor_name
		result.confidence_score = sum(confidences) / len(confidences) if confidences else 0.0
		return result


class AzureDocIntelligenceProvider(BaseOCRProvider):
	"""Azure Document Intelligence prebuilt-receipt model: returns structured fields directly."""

	def extract(self, file_path: str) -> OCRResult:
		try:
			from azure.ai.formrecognizer import DocumentAnalysisClient
			from azure.core.credentials import AzureKeyCredential
		except ImportError:
			frappe.throw(_("azure-ai-formrecognizer is not installed"))

		settings = get_settings()
		api_key = get_secret("api_key")
		endpoint = settings.api_endpoint
		if not (api_key and endpoint):
			frappe.throw(_("Azure needs both an API Key and an Endpoint in Receipt Scanner Settings"))

		client = DocumentAnalysisClient(endpoint=endpoint, credential=AzureKeyCredential(api_key))
		with open(file_path, "rb") as f:
			poller = client.begin_analyze_document("prebuilt-receipt", document=f)
		receipts = poller.result(timeout=LLM_TIMEOUT_SECONDS)

		result = OCRResult()
		result.raw_text = receipts.content or ""
		if not receipts.documents:
			return result

		receipt = receipts.documents[0]
		fields = receipt.fields
		confidences = [receipt.confidence] if receipt.confidence else []

		merchant = fields.get("MerchantName")
		if merchant and merchant.value:
			result.vendor_name = merchant.value
			confidences.append(merchant.confidence)

		txn_date = fields.get("TransactionDate")
		if txn_date and txn_date.value:
			result.expense_date = str(txn_date.value)
			confidences.append(txn_date.confidence)

		total = fields.get("Total")
		if total and total.value is not None:
			result.amount = _to_float(getattr(total.value, "amount", total.value))
			result.currency = _validate_currency(getattr(total.value, "currency_code", None))
			confidences.append(total.confidence)

		result.description = result.vendor_name
		confidences = [c for c in confidences if c]
		result.confidence_score = sum(confidences) / len(confidences) if confidences else 0.0
		return result


class VisionLLMProvider(BaseOCRProvider):
	"""Sends the receipt image directly to a multimodal LLM (Gemini / GPT / Claude) and gets
	structured fields in one call, with no OCR engine. Highest accuracy (the model sees the
	layout), but the image leaves the server."""

	def extract(self, file_path: str) -> OCRResult:
		b64, mime = _prepare_image(file_path)
		messages = [
			{
				"role": "user",
				"content": [
					{"type": "text", "text": _build_extraction_prompt()},
					{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
				],
			}
		]
		return _parse_extraction_result(_litellm_complete(messages))


# ──────────────────────────────────────────────────────
# STAGE 2: Field extraction from raw text (RapidOCR / Tesseract)
# ──────────────────────────────────────────────────────


class BaseFieldExtractor:
	def extract_fields(self, raw_text: str) -> OCRResult:
		raise NotImplementedError


class LLMFieldExtractor(BaseFieldExtractor):
	"""Sends the raw OCR text to an LLM with a structured prompt."""

	def extract_fields(self, raw_text: str) -> OCRResult:
		messages = [{"role": "user", "content": _build_extraction_prompt(receipt_text=raw_text)}]
		return _parse_extraction_result(_litellm_complete(messages))


class HeuristicFieldExtractor(BaseFieldExtractor):
	"""Free. Regex + keyword matching, with cross-checks so it never guesses blindly."""

	# Keywords that mark the final payable amount, strongest first.
	# "subtotal" deliberately excluded (it contains "total").
	TOTAL_KEYWORDS: ClassVar[list[str]] = [
		"grand total",
		"amount payable",
		"amount due",
		"total payable",
		"total amount",
		"net total",
		"net payable",
		"net amount",
		"balance due",
		"total inclusive",
		"total incl",
		"total inc",
		"rounded total",
		"bill total",
		"you pay",
		"total",
	]

	# Lines containing these are never the final total.
	EXCLUDE_AMOUNT_KEYWORDS: ClassVar[list[str]] = [
		"subtotal",
		"sub total",
		"sub-total",
		"change",
		"cash",
		"tender",
		"rounding",
		"round adj",
		"discount",
		"qty",
		"quantity",
		"unit price",
		"item count",
		"no. of",
	]

	# Tax / levy lines: never the payable total, but needed to cross-check it.
	TAX_KEYWORDS: ClassVar[list[str]] = ["cgst", "sgst", "igst", "utgst", "gst", "vat", "tax", "cess"]

	# Per-unit / per-item lines that must not win the "largest value" fallback.
	ITEM_KEYWORDS: ClassVar[list[str]] = ["rate", "price", "mrp", "/ ltr", "/ltr", "/ kg", "/kg", " per "]

	# Money value: exactly 2 decimals (rejects quantities like "3.0").
	# Handles Indian lakh/crore grouping (1,63,236.00) as well as 1,632.36 and 1632.36.
	MONEY_RE = r"(?<!\d)(?:\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:,\d{3})+|\d+)\.\d{2}(?!\d)"

	# Date substrings, ISO first so it isn't partially matched by the d/m/y rule.
	DATE_PATTERNS: ClassVar[list[str]] = [
		r"(?<!\d)\d{4}[/.\-]\d{1,2}[/.\-]\d{1,2}(?!\d)",  # 2018-12-25
		r"(?<!\d)\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}(?!\d)",  # 25/12/2018, 12-01-19, 23.03.18
		r"(?<!\d)\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{2,4}(?!\d)",  # 22 MAR 18, 14 May 2026
		r"(?<!\d)\d{1,2}[/.\-][A-Za-z]{3,9}[/.\-]\d{2,4}(?!\d)",  # 05/Nov/2026, 05-Nov-26
		r"[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{2,4}(?!\d)",  # May 14, 2026
	]

	def _extract_vendor(self, lines: list[str]) -> str | None:
		"""First meaningful line near the top: usually the store name."""
		from difflib import SequenceMatcher

		skip = ("receipt", "tax invoice", "invoice", "gst", "tel", "date", "bill")
		candidates = []
		for line in lines[:6]:
			cleaned = line.strip()
			low = cleaned.lower()
			# match at a word start, so "tel" skips "Tel: 080..." but not "HOTEL ..."
			if not cleaned or any(re.search(rf"\b{s}", low) for s in skip):
				continue
			# dots count as letters so abbreviations like "G.S.R.T.C" qualify
			alpha = sum(c.isalpha() or c == "." for c in cleaned)
			non_space = sum(not c.isspace() for c in cleaned)
			# mostly-symbol lines are OCR noise from logos/borders, not a merchant name
			if alpha >= 3 and alpha >= sum(c.isdigit() for c in cleaned) and alpha >= 0.7 * non_space:
				candidates.append(cleaned)
				if len(candidates) == 2:
					break

		if not candidates:
			return None
		# A stylised logo is often read slightly wrong ("YARIIU") right above the printed
		# name ("Yaritu (Nikol)"): then the printed line is the better name.
		if len(candidates) == 2 and " " not in candidates[0]:
			next_word = candidates[1].split()[0].lower()
			if SequenceMatcher(None, candidates[0].lower(), next_word).ratio() >= 0.7:
				return candidates[1]
		return candidates[0]

	@staticmethod
	def _normalize_ocr_amounts(line: str) -> str:
		"""Repair common OCR damage inside money values so the regex sees them whole.

		"1;275.28" / "1)275.28" -> "1,275.28" (comma misread), "632. 36" -> "632.36" (stray
		space after the decimal point), and letters O/l/I misread as digits between digits.
		"""
		line = re.sub(r"(?<=\d)[;:|)\]'`!](?=\d{3}(?:\.\d{2})?(?!\d))", ",", line)
		line = re.sub(r"(?<=\d\.)\s+(?=\d{2}(?!\d))", "", line)
		line = re.sub(r"(?<=[\d,.])[Oo](?=[\d,.])", "0", line)
		line = re.sub(r"(?<=[\d,.])[lI|](?=[\d,.])", "1", line)
		return line

	@staticmethod
	def _has_keyword(low: str, keyword: str) -> bool:
		"""Substring match, plus a fuzzy match for longer labels because OCR often
		damages letters ("Fotal Amount", "Grand Tota1")."""
		if keyword in low:
			return True
		if len(keyword) < 8:
			return False
		from difflib import SequenceMatcher

		n = len(keyword)
		for size in (n - 1, n, n + 1):
			for i in range(max(len(low) - size, 0) + 1):
				if SequenceMatcher(None, keyword, low[i : i + size]).ratio() >= 0.85:
					return True
		return False

	def _money(self, line: str) -> list[float]:
		return [float(v.replace(",", "")) for v in re.findall(self.MONEY_RE, line)]

	def _resolve_amount(self, lines: list[str]) -> tuple[float | None, float]:
		"""Return (amount, confidence 0-1). Labelled totals win, and are cross-checked
		against subtotal + taxes. Never picks a value just because it is the largest."""
		lines = [self._normalize_ocr_amounts(line) for line in lines]
		lows = [line.lower() for line in lines]

		def is_excluded(low: str) -> bool:
			return any(x in low for x in self.EXCLUDE_AMOUNT_KEYWORDS)

		def is_subtotal(low: str) -> bool:
			return any(x in low for x in ("subtotal", "sub total", "sub-total"))

		def is_tax(low: str) -> bool:
			return any(self._has_keyword(low, x) for x in self.TAX_KEYWORDS) and not any(
				k in low for k in ("total", "payable", "net")
			)

		# Money on tax lines and on ordinary item/amount lines (for the cross-check).
		tax_values, base_values = [], []
		for line, low in zip(lines, lows, strict=True):
			vals = self._money(line)
			if not vals:
				continue
			if is_tax(low):
				tax_values.append(vals[-1])
			elif is_subtotal(low) or not any(self._has_keyword(low, k) for k in self.TOTAL_KEYWORDS):
				base_values.append(vals[-1])

		def reconciles(total: float) -> bool:
			"""True if total == some other amount + all the tax lines found."""
			tax_sum = sum(tax_values)
			tolerance = 0.05 + total * 0.002  # allow rounding adjustments
			return any(abs(b + tax_sum - total) <= tolerance for b in base_values if b != total)

		# 1. Explicitly labelled totals, strongest label first.
		candidates = []
		for i, (line, low) in enumerate(zip(lines, lows, strict=True)):
			if is_excluded(low) or is_tax(low):
				continue
			rank = next((r for r, kw in enumerate(self.TOTAL_KEYWORDS) if self._has_keyword(low, kw)), None)
			if rank is None:
				continue
			vals = self._money(line)
			if not vals and i + 1 < len(lines):  # "Total Amount :" then the value on the next line
				vals = self._money(lines[i + 1])[:1]
			if vals:
				candidates.append((rank, vals[-1]))

		if candidates:
			candidates.sort(key=lambda c: (c[0], -c[1]))
			amount = candidates[0][1]
			if tax_values and base_values and reconciles(amount):
				return amount, 0.9  # subtotal + taxes == total: very likely right
			if any(b > amount for b in base_values):
				return amount, 0.45  # a labelled "total" smaller than another line: suspicious
			return amount, 0.65

		# 2. No label: find the value that equals another amount plus the taxes.
		if tax_values:
			for total in sorted(set(base_values + tax_values), reverse=True):
				if total not in tax_values and reconciles(total):
					return total, 0.7

		# 3. Last resort: largest plain amount (not tax / rate / subtotal / change lines).
		pool = [
			v
			for line, low in zip(lines, lows, strict=True)
			if not is_excluded(low) and not is_tax(low) and not any(x in low for x in self.ITEM_KEYWORDS)
			for v in self._money(line)
		]
		return (max(pool), 0.25) if pool else (None, 0.0)

	def _extract_amount(self, lines: list[str]) -> float | None:
		return self._resolve_amount(lines)[0]

	def _extract_date(self, text: str, day_first: bool = True) -> str | None:
		from dateutil import parser as dateparser

		def first_date(segment: str) -> str | None:
			for pattern in self.DATE_PATTERNS:
				for match in re.findall(pattern, segment):
					try:
						parsed = dateparser.parse(match, dayfirst=day_first)
					except (ValueError, OverflowError, TypeError):
						continue
					if 2000 <= parsed.year <= 2099:
						return parsed.strftime("%Y-%m-%d")
			return None

		# prefer a line that mentions "date"
		for line in text.split("\n"):
			if "date" in line.lower():
				found = first_date(line)
				if found:
					return found
		found = first_date(text)
		if found:
			return found

		# Last resort: a dd/mm/yy date printed against another number, as on bus and train
		# tickets ("No:15583814/01/26" -> 14/01/26)
		for match in re.findall(r"\d{1,2}/\d{1,2}/\d{2}(?:\d{2})?(?!\d)", text):
			found = first_date(f" {match} ")
			if found:
				return found
		return None

	def extract_fields(self, raw_text: str) -> OCRResult:
		result = OCRResult()
		lines = raw_text.strip().split("\n")

		result.vendor_name = self._extract_vendor(lines)
		result.expense_date = self._extract_date(raw_text, day_first=_prefers_day_first())
		result.amount, amount_confidence = self._resolve_amount(lines)

		# Currency is not inferred heuristically (symbol -> code is ambiguous, and the claim
		# currency defaults to the company currency). Cloud/LLM providers set it from a
		# validated ISO code instead.
		result.description = result.vendor_name
		result.expense_type_suggestion = match_expense_type(result.vendor_name or "", "")

		# Confidence is driven by how trustworthy the amount is; a missing date or merchant
		# lowers it further.
		result.confidence_score = max(
			amount_confidence
			- (0.1 if not result.expense_date else 0)
			- (0.1 if not result.vendor_name else 0),
			0.0,
		)
		return result


# ──────────────────────────────────────────────────────
# LLM provider config (resolved into a LiteLLM model string)
# ──────────────────────────────────────────────────────

LLM_PROVIDER_PREFIX = {
	"OpenAI": "openai",
	"Google Gemini": "gemini",
	"Anthropic": "anthropic",
	"OpenAI-Compatible": "openai",  # paired with an api_base (LLM Base URL)
}

# Default model used when "LLM Model" is left blank
LLM_DEFAULT_MODEL = {
	"OpenAI": "gpt-4o-mini",
	"Google Gemini": "gemini-2.5-flash",
	"Anthropic": "claude-haiku-4-5",
	"OpenAI-Compatible": "",  # must be supplied by the user
}


def build_llm_model_string() -> str:
	"""Resolve settings (provider + model) into a LiteLLM model string, e.g. 'gemini/gemini-2.5-flash'."""
	settings = get_settings()
	provider = settings.llm_provider or "OpenAI"
	prefix = LLM_PROVIDER_PREFIX.get(provider)
	if prefix is None:
		frappe.throw(_("Unknown LLM provider: {0}").format(provider))

	model = (settings.llm_model or "").strip() or LLM_DEFAULT_MODEL.get(provider, "")
	if not model:
		frappe.throw(_("LLM Model is required for provider {0}").format(provider))

	if provider == "OpenAI-Compatible" and not settings.llm_base_url:
		frappe.throw(_("OpenAI-Compatible provider requires an LLM Base URL"))

	return f"{prefix}/{model}"


# ──────────────────────────────────────────────────────
# Image helpers
# ──────────────────────────────────────────────────────


# Guards against hostile uploads: a tiny file can declare a huge image that takes
# gigabytes of RAM to decode. 60 MP is above any normal phone photo (50 MP sensors).
MAX_IMAGE_PIXELS = 60_000_000
OCR_TIMEOUT = 60  # seconds, per Tesseract call
IMAGE_FORMATS = ["JPEG", "PNG", "WEBP"]


def _load_image(file_path: str):
	"""Open a receipt as a PIL image: first page of a PDF, HEIC/HEIF via pillow-heif.
	Only real photo formats are decoded (not e.g. EPS/TIFF renamed to .png)."""
	from PIL import Image, UnidentifiedImageError

	if file_path.lower().endswith(".pdf"):
		return _render_pdf_first_page(file_path)

	try:
		image = Image.open(file_path, formats=IMAGE_FORMATS)
	except UnidentifiedImageError:
		try:
			import pillow_heif

			pillow_heif.register_heif_opener()
			image = Image.open(file_path, formats=["HEIF"])
		except Exception:
			frappe.throw(_("Unsupported image format for the receipt. Please upload a JPG or PNG photo."))

	# Image.open only reads the header, so this check runs before any pixels are decoded
	if image.width * image.height > MAX_IMAGE_PIXELS:
		frappe.throw(_("The receipt image is too large. Please upload a smaller photo."))
	return image


def _render_pdf_first_page(file_path: str, max_side: int = 2400):
	"""Render page 1 of a PDF receipt with pypdfium2, which ships with Frappe (via
	pdfplumber) and needs no system package. The scale is capped so a PDF declaring a
	giant page can't exhaust memory."""
	import pypdfium2

	try:
		pdf = pypdfium2.PdfDocument(file_path)
	except pypdfium2.PdfiumError:
		frappe.throw(_("Could not read the PDF receipt"))
	try:
		if not len(pdf):
			frappe.throw(_("Could not read the PDF receipt"))
		page = pdf[0]
		width, height = page.get_size()  # in points (1/72 inch)
		scale = min(300 / 72, max_side / max(width, height, 1))
		return page.render(scale=scale).to_pil()
	finally:
		pdf.close()


def _cap_image_size(image, max_side: int = 3000):
	"""Apply EXIF rotation and shrink huge phone photos (12 MP+): beyond ~3000px Tesseract
	gets much slower without reading any better."""
	from PIL import ImageOps

	image = ImageOps.exif_transpose(image)
	if max(image.size) > max_side:
		scale = max_side / max(image.size)
		image = image.resize((round(image.width * scale), round(image.height * scale)))
	return image


def _prepare_image_for_ocr(image):
	"""Normalise a phone photo / screenshot for Tesseract: it needs roughly 300 DPI text,
	so upscale small images, drop colour and stretch the contrast."""
	from PIL import ImageOps

	image = _cap_image_size(image).convert("L")
	longest = max(image.size)
	target = 2400
	if longest < target:
		scale = min(3.0, target / longest)
		image = image.resize((round(image.width * scale), round(image.height * scale)))
	return ImageOps.autocontrast(image)


def _prepare_image(file_path: str, max_side: int = 1600) -> tuple[str, str]:
	"""Load a receipt into a base64 JPEG for a vision model (downscaled to cap cost and
	latency). Returns (base64_data, mime_type)."""
	import base64
	import io

	from PIL import Image, ImageOps

	image = ImageOps.exif_transpose(_load_image(file_path)).convert("RGB")
	if max(image.size) > max_side:
		image.thumbnail((max_side, max_side), Image.LANCZOS)

	buffer = io.BytesIO()
	image.save(buffer, format="JPEG", quality=85)
	return base64.b64encode(buffer.getvalue()).decode(), "image/jpeg"


# ──────────────────────────────────────────────────────
# Value helpers
# ──────────────────────────────────────────────────────


def _extract_json(text: str) -> str:
	"""Pull the first JSON object out of an LLM response (handles ``` fences / prose)."""
	if not text:
		return text
	fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
	if fenced:
		return fenced.group(1)
	start, end = text.find("{"), text.rfind("}")
	if start != -1 and end != -1 and end > start:
		return text[start : end + 1]
	return text


def _to_float(value) -> float | None:
	if value is None:
		return None
	if isinstance(value, int | float):
		return float(value)
	cleaned = re.sub(r"[^\d.]", "", str(value).replace(",", ""))
	try:
		return float(cleaned) if cleaned else None
	except ValueError:
		return None


def _normalize_date(value) -> str | None:
	from frappe.utils import getdate

	if not value:
		return None  # getdate(None) would return today
	try:
		return str(getdate(value))
	except Exception:
		return None


def _validate_currency(code) -> str | None:
	"""Accept a currency only if it's a real ISO code in the Currency doctype."""
	if not code:
		return None
	code = str(code).strip().upper()
	return code if frappe.db.exists("Currency", code) else None


def _prefers_day_first() -> bool:
	"""Most of the world writes dates day-first; the US is month-first."""
	country = frappe.db.get_single_value("System Settings", "country")
	return (country or "").strip() != "United States"


def _guess_mime_type(file_path: str) -> str:
	import mimetypes

	mime_type, _unused = mimetypes.guess_type(file_path)
	return mime_type or "application/octet-stream"


# ──────────────────────────────────────────────────────
# Shared LLM extraction helpers (text + vision)
# ──────────────────────────────────────────────────────


def _build_extraction_prompt(receipt_text: str | None = None) -> str:
	"""Structured-JSON extraction prompt. Pass receipt_text for the OCR-text path;
	omit it for the vision path (the image carries the content)."""
	expense_types = frappe.get_all("Expense Claim Type", pluck="name")
	instructions = f"""Extract expense data from this receipt.
Return ONLY valid JSON with these exact keys:
- expense_date: date in YYYY-MM-DD format
- amount: the final total amount the customer paid (number, no currency symbol)
- currency: 3-letter ISO code (e.g. INR, USD, EUR)
- vendor_name: business or store name
- description: brief summary of what was purchased
- category: best match from this list: {expense_types}
- confidence: your confidence in the extraction from 0.0 to 1.0"""

	if receipt_text is not None:
		source = f'\n\nReceipt text:\n"""\n{receipt_text}\n"""'
	else:
		source = "\n\nRead the attached receipt image."

	return f"{instructions}{source}\n\nIf a field cannot be determined, set it to null.\nReturn ONLY the JSON object."


def _litellm_complete(messages: list) -> str:
	"""Call the configured provider via LiteLLM (text or multimodal messages)."""
	try:
		import litellm
	except ImportError:
		frappe.throw(
			_(
				"Receipt scanning is not set up correctly on this server. Please ask your administrator to check Receipt Scanner Settings."
			)
		)

	settings = get_settings()
	api_key = get_secret("llm_api_key")
	if not api_key:
		frappe.throw(_("LLM API Key is not configured in Receipt Scanner Settings"))

	# drop params a given model doesn't support (e.g. response_format on some providers)
	litellm.drop_params = True
	response = litellm.completion(
		model=build_llm_model_string(),
		messages=messages,
		temperature=0,
		response_format={"type": "json_object"},
		api_key=api_key,
		api_base=settings.llm_base_url or None,
		timeout=LLM_TIMEOUT_SECONDS,
	)
	return response.choices[0].message.content


def _parse_extraction_result(text: str) -> OCRResult:
	import json

	data = json.loads(_extract_json(text))
	result = OCRResult()
	result.expense_date = _normalize_date(data.get("expense_date"))
	result.amount = _to_float(data.get("amount"))
	result.currency = _validate_currency(data.get("currency"))
	result.vendor_name = data.get("vendor_name")
	result.description = data.get("description")
	category = data.get("category")
	result.expense_type_suggestion = (
		category if category and frappe.db.exists("Expense Claim Type", category) else None
	)
	result.confidence_score = _to_float(data.get("confidence")) or 0.0
	return result


# ──────────────────────────────────────────────────────
# Factories
# ──────────────────────────────────────────────────────

PROVIDERS = {
	"RapidOCR": RapidOCRProvider,
	"Tesseract": TesseractProvider,
	"Vision LLM": VisionLLMProvider,
	"Google Document AI": GoogleDocumentAIProvider,
	"Azure Document Intelligence": AzureDocIntelligenceProvider,
}


def is_enabled() -> bool:
	settings = get_settings()
	return bool(settings.enabled and settings.ocr_provider)


def get_ocr_provider() -> BaseOCRProvider:
	"""Return the provider configured in Receipt Scanner Settings."""
	if not is_enabled():
		frappe.throw(_("Receipt scanning is not enabled. Configure it in Receipt Scanner Settings."))

	provider_name = get_settings().ocr_provider
	if provider_name not in PROVIDERS:
		frappe.throw(_("Unknown OCR provider: {0}").format(provider_name))
	return PROVIDERS[provider_name]()


def get_field_extractor() -> BaseFieldExtractor:
	"""Stage 2 extractor. Only used for providers that return raw text (RapidOCR, Tesseract)."""
	if get_settings().extraction_method == "LLM":
		return LLMFieldExtractor()
	return HeuristicFieldExtractor()


def default_expense_type() -> str | None:
	"""The catch-all claim type used when nothing better matches ("Other" or HRMS's default
	"Others"). The employee can still change it before saving."""
	for name in ("Other", "Others"):
		if found := frappe.db.get_value("Expense Claim Type", name, "name"):
			return found
	return None


def match_expense_type(vendor_name: str, description: str) -> str | None:
	"""Suggest an Expense Claim Type whose name appears in the vendor/description.
	Returns None when there's no confident match (a blank is better than a wrong default)."""
	text = f"{vendor_name} {description}".lower()
	if not text.strip():
		return None
	for claim_type in frappe.get_all("Expense Claim Type", pluck="name"):
		if claim_type.lower() in text:
			return claim_type
	return None
