from collections.abc import Callable
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from app.config import Settings
from app.models import VoucherDraft


DispatchStatus = Literal[
    "processing",
    "dry_run",
    "succeeded",
    "failed",
    "reconciliation_required",
]


class IntegrationDisabledError(RuntimeError):
    """Raised when outbound posting is disabled by configuration."""


class PostingValidationError(ValueError):
    """Raised before dispatch when an immutable voucher is not balanced."""


class PostingEnvelope(BaseModel):
    revision_id: int
    content_hash: str = Field(min_length=64, max_length=64)
    voucher: VoucherDraft


class ValidationReport(BaseModel):
    valid: bool
    messages: list[str] = Field(default_factory=list)


class SubmitResult(BaseModel):
    status: DispatchStatus
    external_reference: str | None = None
    result_code: str


class ErpPostingAdapter(Protocol):
    name: str

    def validate(self, envelope: PostingEnvelope) -> ValidationReport: ...

    def submit(self, envelope: PostingEnvelope, idempotency_key: str) -> SubmitResult: ...

    def get_status(self, idempotency_key: str) -> SubmitResult: ...


class DisabledPostingAdapter:
    name = "disabled"

    def validate(self, envelope: PostingEnvelope) -> ValidationReport:
        return ValidationReport(valid=False, messages=["외부 전송이 비활성화되어 있습니다"])

    def submit(self, envelope: PostingEnvelope, idempotency_key: str) -> SubmitResult:
        raise IntegrationDisabledError("outbound integration is disabled")

    def get_status(self, idempotency_key: str) -> SubmitResult:
        raise IntegrationDisabledError("outbound integration is disabled")


class DryRunPostingAdapter:
    """Network-free adapter used to validate approval and idempotency flows."""

    name = "dry_run"

    def validate(self, envelope: PostingEnvelope) -> ValidationReport:
        debit = sum(
            line.amount for line in envelope.voucher.lines if line.line_type == "debit"
        )
        credit = sum(
            line.amount for line in envelope.voucher.lines if line.line_type == "credit"
        )
        messages = [] if debit == credit and debit > 0 else ["차변과 대변 합계가 일치해야 합니다"]
        return ValidationReport(valid=not messages, messages=messages)

    def submit(self, envelope: PostingEnvelope, idempotency_key: str) -> SubmitResult:
        report = self.validate(envelope)
        if not report.valid:
            raise PostingValidationError("; ".join(report.messages))
        return SubmitResult(
            status="dry_run",
            external_reference=f"DRY-{idempotency_key[:12].upper()}",
            result_code="DRY_RUN_ACCEPTED",
        )

    def get_status(self, idempotency_key: str) -> SubmitResult:
        return SubmitResult(
            status="dry_run",
            external_reference=f"DRY-{idempotency_key[:12].upper()}",
            result_code="DRY_RUN_ACCEPTED",
        )


IntegrationFactory = Callable[[Settings], ErpPostingAdapter]
INTEGRATION_FACTORIES: dict[str, IntegrationFactory] = {
    "disabled": lambda settings: DisabledPostingAdapter(),
    "dry_run": lambda settings: DryRunPostingAdapter(),
}


def register_integration_provider(name: str, factory: IntegrationFactory) -> None:
    INTEGRATION_FACTORIES[name] = factory


def get_integration_adapter(settings: Settings) -> ErpPostingAdapter:
    try:
        return INTEGRATION_FACTORIES[settings.integration_provider](settings)
    except KeyError as exc:
        raise ValueError(f"unsupported integration provider: {exc.args[0]}") from exc
