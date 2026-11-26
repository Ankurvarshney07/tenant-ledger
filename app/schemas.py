"""
schemas.py — Pydantic request/response models.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models import ApiKeyRole, TransactionType

# Active ISO 4217 currency codes (reject unknown/fake codes like "XYZ" or "FOO")
ISO_4217_CURRENCIES = frozenset({
    "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
    "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BRL",
    "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CLP", "CNY",
    "COP", "CRC", "CUP", "CVE", "CZK", "DJF", "DKK", "DOP", "DZD", "EGP",
    "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP", "GMD",
    "GNF", "GTQ", "GYD", "HKD", "HNL", "HTG", "HUF", "IDR", "ILS", "INR",
    "IQD", "IRR", "ISK", "JMD", "JOD", "JPY", "KES", "KGS", "KHR", "KMF",
    "KPW", "KRW", "KWD", "KYD", "KZT", "LAK", "LBP", "LKR", "LRD", "LSL",
    "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP", "MRU", "MUR",
    "MVR", "MWK", "MXN", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR",
    "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG", "QAR",
    "RON", "RSD", "RUB", "RWF", "SAR", "SBD", "SCR", "SDG", "SEK", "SGD",
    "SHP", "SLE", "SOS", "SRD", "SSP", "STN", "SYP", "SZL", "THB", "TJS",
    "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH", "UGX", "USD",
    "UYU", "UZS", "VES", "VND", "VUV", "WST", "XAF", "XCD", "XOF", "XPF",
    "YER", "ZAR", "ZMW", "ZWL",
})

MAX_AMOUNT = Decimal("1_000_000_000")


# ---------------------------------------------------------------------------
# Firms & API Keys
# ---------------------------------------------------------------------------

class FirmCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class FirmRead(BaseModel):
    id: str
    name: str
    is_active: bool
    created_at: str


class FirmCreated(FirmRead):
    """Returned on firm creation with bootstrap ADMIN API key (shown once)."""
    admin_api_key: str


class ApiKeyCreate(BaseModel):
    role: ApiKeyRole
    label: str = Field("", max_length=255)


class ApiKeyCreated(BaseModel):
    id: str
    raw_key: str
    role: ApiKeyRole
    label: str
    created_at: str


# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------

class ClientCreate(BaseModel):
    external_ref: str = Field(..., min_length=1, max_length=255)


class ClientRead(BaseModel):
    id: str
    firm_id: str
    external_ref: str
    created_at: str


class ClientBalance(BaseModel):
    client_id: str
    external_ref: str
    currency: str
    balance: Decimal
    as_of: Optional[str] = None


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------

class TransactionIn(BaseModel):
    client_ref: str = Field(..., min_length=1, max_length=255)
    type: TransactionType
    amount: Decimal = Field(..., gt=Decimal("0"))
    currency: str = Field(..., min_length=3, max_length=3)
    txn_date: date
    external_ref: Optional[str] = Field(None, max_length=255)
    note: Optional[str] = Field(None, max_length=2000)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if v not in ISO_4217_CURRENCIES:
            raise ValueError(f"Unknown or invalid ISO 4217 currency: {v!r}")
        return v

    @field_validator("txn_date")
    @classmethod
    def no_future_dates(cls, v: date) -> date:
        if v > date.today():
            raise ValueError(f"txn_date {v} is in the future")
        return v

    @field_validator("amount")
    @classmethod
    def amount_in_range(cls, v: Decimal) -> Decimal:
        if v > MAX_AMOUNT:
            raise ValueError(f"amount {v} exceeds maximum {MAX_AMOUNT}")
        return v

    @model_validator(mode="after")
    def no_direct_reversal(self) -> "TransactionIn":
        if self.type == TransactionType.REVERSAL:
            raise ValueError(
                "REVERSAL type cannot be submitted directly; use POST /transactions/{id}/reverse"
            )
        return self


class TransactionRead(BaseModel):
    id: str
    client_id: str
    type: str
    amount: Decimal
    currency: str
    txn_date: str
    external_ref: Optional[str]
    reversal_of: Optional[str]
    note: Optional[str]
    is_flagged: bool = False
    flag_reason: Optional[str] = None
    created_at: str


# ---------------------------------------------------------------------------
# Bulk Ingest (accepts raw dicts so bad rows are rejected per-row, not whole batch)
# ---------------------------------------------------------------------------

class BulkIngestRequest(BaseModel):
    transactions: List[Dict[str, Any]] = Field(..., min_length=1, max_length=5000)


class BulkRowResult(BaseModel):
    index: int
    status: Literal["accepted", "rejected", "duplicate"]
    transaction_id: Optional[str] = None
    flagged: bool = False
    reason: Optional[str] = None


class BulkIngestResponse(BaseModel):
    total: int
    accepted: int
    rejected: int
    duplicates: int
    rows: List[BulkRowResult]


# ---------------------------------------------------------------------------
# Reversal
# ---------------------------------------------------------------------------

class ReversalRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=2000)


# ---------------------------------------------------------------------------
# Balance & Ledger
# ---------------------------------------------------------------------------

class LedgerPage(BaseModel):
    client_id: str
    page: int
    page_size: int
    total: int
    transactions: List[TransactionRead]


class MonthlySummary(BaseModel):
    client_id: str
    year: int
    month: int
    currency: str
    inflows: Decimal
    outflows: Decimal
    fees: Decimal
    net_change: Decimal
    tx_count: int


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------

class AuditLogRead(BaseModel):
    id: int
    firm_id: str
    actor_key_id: Optional[str]
    action: str
    entity_type: str
    entity_id: str
    meta: Optional[str]
    created_at: str
