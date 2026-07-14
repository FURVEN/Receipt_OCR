from typing import Literal

from pydantic import BaseModel, Field


DocumentType = Literal["receipt", "tax_invoice", "unknown"]
ValidationStatus = Literal["valid", "mismatch", "unverifiable"]
LineType = Literal["debit", "credit"]


class OcrInput(BaseModel):
    raw_text: str


class ExtractedDocument(BaseModel):
    document_type: DocumentType
    transaction_date: str | None
    vendor_name: str | None
    item_name: str | None
    supply_amount: int | None
    vat_amount: int | None
    total_amount: int | None
    payment_method: str | None
    confidence_score: float = Field(ge=0.0, le=1.0)
    missing_fields: list[str]
    raw_text: str


class AccountRecommendation(BaseModel):
    account_title: str
    reason: str
    confidence_score: float
    alternative_accounts: list[str]


class AmountValidationResult(BaseModel):
    is_valid: bool | None
    status: ValidationStatus
    expected_total: int | None
    actual_total: int | None
    difference: int | None
    message: str


class VoucherLine(BaseModel):
    line_type: LineType
    account_title: str
    amount: int
    description: str


class VoucherDraft(BaseModel):
    voucher_date: str | None
    vendor_name: str | None
    description: str
    debit_account: str
    credit_account: str
    supply_amount: int
    vat_amount: int
    total_amount: int
    evidence_type: str
    validation_status: ValidationStatus
    memo: str
    lines: list[VoucherLine]


class VoucherAnalysisResult(BaseModel):
    extracted: ExtractedDocument
    recommendation: AccountRecommendation
    validation: AmountValidationResult
    voucher: VoucherDraft


class ApprovalSnapshot(BaseModel):
    """Immutable, reviewable evidence bundle bound to an approval decision."""

    schema_version: Literal["1"] = "1"
    voucher: VoucherDraft
    validation: AmountValidationResult
    missing_fields: list[str]
    fallback_used: bool
    ocr_provider: str = Field(min_length=1, max_length=64)
    llm_provider: str = Field(min_length=1, max_length=64)
    source_digest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    source_digest_kind: Literal["original_binary", "submitted_text", "processed_text"]
    destination_provider: str = Field(min_length=1, max_length=64)
