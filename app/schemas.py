import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import settings
from app.models import WithdrawalStatus

SUPPORTED_CURRENCIES = {"USD", "EUR", "GBP", "EGP"}
IBAN_OR_ACCOUNT_RE = re.compile(r"^[A-Z0-9\-]{8,34}$")


class WithdrawalDestination(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: Literal["BANK_ACCOUNT", "IBAN"] = Field(description="Payout rail type")
    account_number: str = Field(min_length=8, max_length=34)

    @field_validator("account_number")
    @classmethod
    def validate_account_number(cls, value: str) -> str:
        normalized = value.upper().replace(" ", "")
        if not IBAN_OR_ACCOUNT_RE.match(normalized):
            raise ValueError("Account number must be 8-34 uppercase alphanumeric characters")
        return normalized


class WithdrawalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=3, max_length=3)
    destination: WithdrawalDestination

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("Amount must be a finite number")
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError("Amount cannot have more than 2 decimal places")
        if value < settings.min_withdrawal_amount:
            raise ValueError(f"Minimum withdrawal amount is {settings.min_withdrawal_amount}")
        if value > settings.max_single_withdrawal_amount:
            raise ValueError(
                f"Maximum single withdrawal amount is {settings.max_single_withdrawal_amount}"
            )
        return value.quantize(Decimal("0.01"))

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        upper = value.upper()
        if upper not in SUPPORTED_CURRENCIES:
            raise ValueError(f"Unsupported currency. Allowed: {sorted(SUPPORTED_CURRENCIES)}")
        return upper


class WithdrawalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    wallet_id: uuid.UUID
    amount: Decimal
    currency: str
    destination_type: str
    destination_account_masked: str
    status: WithdrawalStatus
    balance_after: Decimal
    created_at: datetime


class ErrorDetail(BaseModel):
    field: str | None = None
    message: str


class ErrorResponse(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    request_id: str | None = None
    errors: list[ErrorDetail] | None = None
