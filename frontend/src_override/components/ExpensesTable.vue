<template>
	<!-- Header -->
	<div class="flex flex-row justify-between items-center mt-2">
		<h2 class="text-base font-semibold text-gray-800">{{ __("Expenses") }} </h2>
		<div class="flex flex-row gap-3 items-center">
			<span class="text-base font-semibold text-gray-800">
				{{ formatCurrency(expenseClaim.total_claimed_amount, expenseClaim.currency) }}
			</span>
			<!-- fonzel: receipt scanning (OCR) -->
			<Button
				v-if="!isReadOnly && scannerEnabled"
				id="scan-receipt-btn"
				class="text-sm"
				variant="subtle"
				:disabled="isScanning"
				@click="openScanner()"
			>
				<template #icon>
					<FeatherIcon name="camera" class="h-4 w-4" />
				</template>
			</Button>
			<Button
				v-if="!isReadOnly"
				id="add-expense-modal"
				class="text-sm"
				icon="plus"
				variant="subtle"
				@click="openModal()"
			/>
		</div>
	</div>

	<!-- fonzel: scanning indicator -->
	<div v-if="isScanning" class="flex flex-row gap-2 items-center justify-center p-5 mt-2">
		<LoadingIndicator class="w-3 h-3 text-gray-800" />
		<span class="text-gray-900 text-sm">{{ __("Reading receipt...") }}</span>
	</div>

	<!-- Table -->
	<div
		v-if="expenseClaim.expenses"
		class="flex flex-col bg-white mt-5 rounded border overflow-auto"
	>
		<div
			class="flex flex-row p-3.5 items-center justify-between border-b cursor-pointer"
			v-for="(item, idx) in expenseClaim.expenses"
			:key="idx"
			@click="openModal(item, idx)"
		>
			<div class="flex flex-col w-full justify-center gap-2.5">
				<div class="flex flex-row items-center justify-between">
					<div class="flex flex-row items-start gap-3 grow">
						<div class="flex flex-col items-start gap-1.5">
							<div class="text-base font-normal text-gray-800">
								{{ __(item.expense_type) }}
							</div>
							<div class="text-xs font-normal text-gray-500">
								<span>
									{{
										__("{0}: {1}", [
											__("Sanctioned"),
											formatCurrency(item.sanctioned_amount || 0, expenseClaim.currency),
										])
									}}
								</span>
								<span class="whitespace-pre"> &middot; </span>
								<span class="whitespace-nowrap" v-if="item.expense_date">
									{{ dayjs(item.expense_date).format("D MMM") }}
								</span>
							</div>
						</div>
					</div>
					<div class="flex flex-row justify-end items-center gap-2">
						<FeatherIcon
							v-if="item.fonzel_receipt"
							name="paperclip"
							class="h-4 w-4 text-gray-500"
							:title="__('Receipt attached')"
						/>
						<span class="text-gray-700 font-normal rounded text-base">
							{{ formatCurrency(item.amount, expenseClaim.currency) }}
						</span>
						<FeatherIcon name="chevron-right" class="h-5 w-5 text-gray-500" />
					</div>
				</div>
			</div>
		</div>
	</div>
	<EmptyState v-else :message="__('No expenses added')" :isTableField="true" />

	<CustomIonModal :isOpen="isModalOpen" @didDismiss="resetSelectedItem()">
		<template #actionSheet>
			<!-- Add Expense Action Sheet -->
			<div
				class="bg-white w-full flex flex-col items-center justify-center pb-5"
			>
				<div class="w-full pt-8 pb-5 border-b text-center">
					<span class="text-gray-900 font-bold text-lg">
						{{ modalTitle }}
					</span>
				</div>
				<div class="w-full flex flex-col items-center justify-center gap-5 p-4 max-h-[80vh]">
					<div class="flex flex-col w-full space-y-4 overflow-y-auto px-0.5">
						<FormField
							v-for="field in expensesTableFields.data"
							:key="field.fieldname"
							class="w-full"
							:label="__(field.label, null, 'Expense Claim Detail')"
							:fieldtype="field.fieldtype"
							:fieldname="field.fieldname"
							:options="field.options"
							:hidden="field.hidden"
							:reqd="field.reqd"
							:default="field.default"
							:readOnly="field.read_only || isReadOnly"
							v-model="expenseItem[field.fieldname]"
						/>

						<!-- fonzel: the scanned receipt of this row -->
						<div
							v-if="isFileUrl(expenseItem.fonzel_receipt)"
							class="flex flex-row items-center justify-between rounded border px-3 py-2"
						>
							<a
								:href="expenseItem.fonzel_receipt"
								target="_blank"
								class="flex flex-row items-center gap-2 text-sm text-gray-800"
							>
								<FeatherIcon name="paperclip" class="h-4 w-4 text-gray-500" />
								{{ __("View receipt") }}
							</a>
							<Button
								v-if="!isReadOnly"
								variant="ghost"
								class="text-sm"
								@click="expenseItem.fonzel_receipt = null"
							>
								{{ __("Remove") }}
							</Button>
						</div>
					</div>

					<div
						v-if="!isReadOnly"
						class="flex w-full flex-row items-center justify-between gap-3"
					>
						<Button
							v-if="editingIdx !== null"
							class="border-red-600 text-red-600 py-5 text-sm"
							variant="outline"
							theme="red"
							@click="deleteExpenseItem()"
						>
							<template #prefix>
								<FeatherIcon name="trash" class="w-4" />
							</template>
							{{ __("Delete") }}
						</Button>
						<Button
							variant="solid"
							class="w-full py-5 text-sm disabled:bg-gray-700 disabled:text-white"
							@click="updateExpenseItem()"
							:disabled="addButtonDisabled"
						>
							<template #prefix>
								<FeatherIcon
									:name="editingIdx === null ? 'plus' : 'check'"
									class="w-4"
								/>
							</template>
							{{ editingIdx === null ? __("Add Expense") : __("Update Expense") }}
						</Button>
					</div>
				</div>
			</div>
		</template>
	</CustomIonModal>

	<!-- fonzel: phones choose between the camera and a saved image/PDF -->
	<div
		v-if="isSourcePickerOpen"
		class="fixed inset-0 z-[10000] flex flex-col justify-end bg-black/50"
		@click.self="isSourcePickerOpen = false"
	>
		<div class="flex flex-col gap-2 rounded-t-lg bg-white p-4 pb-6">
			<Button size="md" variant="solid" @click="chooseSource(true)">
				<template #prefix><FeatherIcon name="camera" class="h-4 w-4" /></template>
				{{ __("Take photo") }}
			</Button>
			<Button size="md" variant="subtle" @click="chooseSource(false)">
				<template #prefix><FeatherIcon name="file" class="h-4 w-4" /></template>
				{{ __("Choose file") }}
			</Button>
			<Button size="md" variant="ghost" @click="isSourcePickerOpen = false">
				{{ __("Cancel") }}
			</Button>
		</div>
	</div>

	<!-- fonzel: desktop webcam capture (phones use the native camera via <input capture>) -->
	<div
		v-if="isCameraOpen"
		class="fixed inset-0 z-[10000] flex flex-col items-center justify-center bg-black/80 p-4"
	>
		<video
			ref="cameraVideo"
			class="max-h-[70vh] w-full max-w-md rounded bg-black"
			autoplay
			playsinline
			muted
		></video>
		<div class="mt-4 flex w-full max-w-md gap-2">
			<Button class="flex-1" variant="outline" @click="closeCamera(); pickFile()">
				{{ __("Choose file") }}
			</Button>
			<Button class="flex-1" variant="outline" @click="closeCamera()">{{ __("Cancel") }}</Button>
			<Button class="flex-1" variant="solid" @click="capturePhoto()">{{ __("Take photo") }}</Button>
		</div>
	</div>
</template>

<script setup>
import { FeatherIcon, LoadingIndicator, createResource, toast } from "frappe-ui"
import { computed, ref, watch, inject, onMounted, onBeforeUnmount, nextTick } from "vue"

import FormField from "@/components/FormField.vue"
import EmptyState from "@/components/EmptyState.vue"
import CustomIonModal from "@/components/CustomIonModal.vue"

import { claimTypesByID } from "@/data/claims"
import { formatCurrency } from "@/utils/formatters"

import { useCurrencyConversion } from "@/composables/useCurrencyConversion"

const props = defineProps({
	expenseClaim: {
		type: Object,
		required: true,
	},
	isReadOnly: {
		type: Boolean,
		default: false,
	},
})
const emit = defineEmits([
	"add-expense-item",
	"update-expense-item",
	"delete-expense-item",
])
const dayjs = inject("$dayjs")
const __ = inject("$translate")
const expenseItem = ref({})
const editingIdx = ref(null)

const isModalOpen = ref(false)
const isFirstRender = ref(false)

// ── fonzel: receipt scanning (OCR) ──────────────────────────────────────
const scannerEnabled = ref(false)
const isScanning = ref(false)
const isCameraOpen = ref(false)
const isSourcePickerOpen = ref(false)
const cameraVideo = ref(null)
let cameraStream = null

const scannerStatus = createResource({
	url: "fonzel.receipt_ocr.api.get_scanner_status",
	onSuccess(data) {
		scannerEnabled.value = !!data?.enabled
	},
})

onMounted(() => {
	if (!props.isReadOnly) scannerStatus.fetch()
})
onBeforeUnmount(() => closeCamera())

// A receipt link must point at an uploaded file, never e.g. a `javascript:` URL
function isFileUrl(url) {
	return typeof url === "string" && (url.startsWith("/private/files/") || url.startsWith("/files/"))
}

// frappe-ui toasts render `text` as HTML: show server messages as plain text
function plainText(html) {
	return new DOMParser().parseFromString(String(html), "text/html").body.textContent || ""
}

function notify(title, text, kind = "warning") {
	const styles = {
		warning: { icon: "alert-triangle", iconClasses: "text-orange-500" },
		error: { icon: "alert-circle", iconClasses: "text-red-500" },
		success: { icon: "check-circle", iconClasses: "text-green-500" },
	}
	toast({ title, text, position: "bottom-center", ...styles[kind] })
}

// Phones/tablets: `capture` opens the native camera. Desktop browsers ignore it and
// just show a file picker, so use a live webcam preview there instead.
function isMobileDevice() {
	return /Android|iPhone|iPad|iPod/i.test(navigator.userAgent) || navigator.maxTouchPoints > 1
}

function pickFile(useCamera = false) {
	const input = document.createElement("input")
	input.type = "file"
	input.accept = useCamera ? "image/*" : "image/*,application/pdf"
	if (useCamera) input.capture = "environment" // rear camera
	input.onchange = (e) => handleReceipt(e.target.files[0])
	input.click()
}

// Called straight from a tap, so the browser allows the file dialog to open
function chooseSource(useCamera) {
	isSourcePickerOpen.value = false
	pickFile(useCamera)
}

async function openScanner() {
	if (isMobileDevice()) {
		isSourcePickerOpen.value = true
		return
	}
	if (!navigator.mediaDevices?.getUserMedia) return pickFile()

	try {
		cameraStream = await navigator.mediaDevices.getUserMedia({
			video: { facingMode: "environment", width: { ideal: 1920 } },
		})
	} catch (e) {
		// no camera / permission denied / insecure origin: fall back to the file picker
		notify(__("Camera unavailable"), __("Please choose a receipt image or PDF instead."))
		return pickFile()
	}

	isCameraOpen.value = true
	await nextTick()
	cameraVideo.value.srcObject = cameraStream
}

function closeCamera() {
	cameraStream?.getTracks().forEach((track) => track.stop())
	cameraStream = null
	isCameraOpen.value = false
}

function capturePhoto() {
	const video = cameraVideo.value
	if (!video?.videoWidth) return
	const canvas = document.createElement("canvas")
	canvas.width = video.videoWidth
	canvas.height = video.videoHeight
	canvas.getContext("2d").drawImage(video, 0, 0)
	canvas.toBlob(
		(blob) => {
			closeCamera()
			if (blob) handleReceipt(new File([blob], `receipt-${Date.now()}.jpg`, { type: "image/jpeg" }))
		},
		"image/jpeg",
		0.92
	)
}

// Phone photos are 3-8 MB (12 MP), sometimes HEIC, and carry an EXIF rotation flag. Bake the
// rotation in, cap the size and send JPEG: much faster upload and OCR, and HEIC is not an
// allowed upload type. PDFs are sent as they are. Falls back to the original file if the
// browser cannot decode it.
async function prepareReceipt(file, maxSide = 3000) {
	if (file.type === "application/pdf") return file
	try {
		const isPlainSmall = ["image/jpeg", "image/png"].includes(file.type) && file.size < 1024 * 1024
		if (isPlainSmall) return file

		const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" })
		const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height))
		const canvas = document.createElement("canvas")
		canvas.width = Math.round(bitmap.width * scale)
		canvas.height = Math.round(bitmap.height * scale)
		canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height)
		bitmap.close?.()

		const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9))
		if (!blob) return file
		const baseName = (file.name || `receipt-${Date.now()}`).replace(/\.[^.]+$/, "")
		return new File([blob], `${baseName}.jpg`, { type: "image/jpeg" })
	} catch (e) {
		return file
	}
}

function readAsBase64(file) {
	return new Promise((resolve, reject) => {
		const reader = new FileReader()
		reader.onload = () => resolve(reader.result.toString().split(",")[1])
		reader.onerror = reject
		reader.readAsDataURL(file)
	})
}

function call(url, params) {
	return new Promise((resolve, reject) => {
		createResource({ url, onSuccess: resolve, onError: reject }).submit(params)
	})
}

async function handleReceipt(rawFile) {
	if (!rawFile) return
	isScanning.value = true

	try {
		const file = await prepareReceipt(rawFile)
		// Unattached upload: a new claim has no name yet. The file is attached to the
		// claim on save, through the row's Receipt field.
		const fileDoc = await call("fonzel.receipt_ocr.api.upload_receipt", {
			content: await readAsBase64(file),
			filename: file.name,
		})
		const result = await call("fonzel.receipt_ocr.api.scan_receipt", {
			file_url: fileDoc.file_url,
			expense_claim: props.expenseClaim.name || null,
		})

		// Pre-fill a new expense item and let the employee review it in the modal
		expenseItem.value = {
			expense_date: result.expense_date || dayjs().format("YYYY-MM-DD"),
			expense_type: result.expense_type_suggestion || "",
			amount: result.amount || 0,
			sanctioned_amount: result.amount || 0,
			fonzel_receipt: result.file_url,
		}
		editingIdx.value = null
		isFirstRender.value = true
		isModalOpen.value = true

		showScanWarnings(result)
	} catch (error) {
		console.error("Receipt scan failed:", error)
		notify(
			__("Scan failed"),
			plainText(
				error?.messages?.[0] ||
					__("Could not process the receipt. Please add the expense manually.")
			),
			"error"
		)
	} finally {
		isScanning.value = false
	}
}

function showScanWarnings(result) {
	if (result.duplicates?.length) {
		const claims = result.duplicates.map((d) => d.expense_claim).filter(Boolean)
		notify(
			__("Possible duplicate"),
			claims.length
				? __("This receipt may already be claimed in {0}.", [claims.join(", ")])
				: __("This receipt may already have been claimed.")
		)
	} else if (result.currency && props.expenseClaim.currency && result.currency !== props.expenseClaim.currency) {
		notify(
			__("Different currency"),
			__("The receipt is in {0}, but this claim is in {1}. Check the amount.", [
				result.currency,
				props.expenseClaim.currency,
			])
		)
	} else if (result.needs_review || !result.amount) {
		notify(
			__("Please verify the scanned receipt"),
			__("The receipt could not be read reliably. Check the amount, date and expense type.")
		)
	} else {
		notify(__("Receipt scanned"), __("Please check the details before adding."), "success")
	}
}
// ── end fonzel ──────────────────────────────────────────────────────────

const openModal = async (item, idx) => {
	if (item) {
		expenseItem.value = { ...item }
		editingIdx.value = idx
	}
	isFirstRender.value = true
	isModalOpen.value = true
}

const deleteExpenseItem = () => {
	emit("delete-expense-item", editingIdx.value)
	resetSelectedItem()
}

const updateExpenseItem = () => {
	if (editingIdx.value === null) {
		emit("add-expense-item", expenseItem.value)
	} else {
		emit("update-expense-item", expenseItem.value, editingIdx.value)
	}
	resetSelectedItem()
}

function resetSelectedItem() {
	isFirstRender.value = false
	isModalOpen.value = false
	expenseItem.value = {}
	editingIdx.value = null
}

const expensesTableFields = createResource({
	url: "hrms.api.get_doctype_fields",
	params: { doctype: "Expense Claim Detail" },
	transform(data) {
		// fonzel_receipt is shown as a "View receipt" link instead (FormField has no Attach type)
		const excludeFields = [
			"description_sb",
			"amounts_sb",
			"base_amount",
			"base_sanctioned_amount",
			"fonzel_receipt",
		]
		return data.filter((field) => !excludeFields.includes(field.fieldname))
	},
})
expensesTableFields.reload()

const expenseClaimRef = computed(() => props.expenseClaim)
useCurrencyConversion(
	expensesTableFields,
	expenseClaimRef,
	["amount", "sanctioned_amount"]
)

const modalTitle = computed(() => {
	if (props.isReadOnly) return __("Expense Item")

	return editingIdx.value === null ? __("New Expense Item") : __("Edit Expense Item")
})

const addButtonDisabled = computed(() => {
	return expensesTableFields.data?.some((field) => {
		if (field.reqd && !expenseItem.value[field.fieldname]) {
			return true
		}
	})
})

// child table form scripts
watch(
	() => expenseItem.value.expense_type,
	(value) => {
		if (!expenseItem.value.description) {
			expenseItem.value.description = claimTypesByID[value]?.description
		}

		expenseItem.value.cost_center = props.expenseClaim.cost_center
	}
)

watch(
	() => expenseItem.value.amount,
	(value) => {
		if (!isFirstRender.value) {
			expenseItem.value.sanctioned_amount = parseFloat(value)
		} else {
			isFirstRender.value = false
		}
	}
)
</script>
