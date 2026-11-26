"""
models.py — Pure Python dataclasses for domain objects.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional


class TransactionType(str, enum.Enum):
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    FEE = "FEE"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    REVERSAL = "REVERSAL"


class ApiKeyRole(str, enum.Enum):
    ADMIN = "ADMIN"
    ADVISOR = "ADVISOR"
    SUPPORT = "SUPPORT"


INFLOW_TYPES = {TransactionType.DEPOSIT, TransactionType.TRANSFER_IN}
OUTFLOW_TYPES = {TransactionType.WITHDRAWAL, TransactionType.FEE, TransactionType.TRANSFER_OUT}


@dataclass
class Firm:
    id: str
    name: str
    is_active: bool
    created_at: str

    @classmethod
    def from_row(cls, row) -> "Firm":
        return cls(
            id=row["id"],
            name=row["name"],
            is_active=bool(row["is_active"]),
            created_at=row["created_at"],
        )


@dataclass
class ApiKey:
    id: str
    firm_id: str
    key_hash: str
    role: ApiKeyRole
    label: str
    created_at: str
    revoked_at: Optional[str]

    @classmethod
    def from_row(cls, row) -> "ApiKey":
        return cls(
            id=row["id"],
            firm_id=row["firm_id"],
            key_hash=row["key_hash"],
            role=ApiKeyRole(row["role"]),
            label=row["label"],
            created_at=row["created_at"],
            revoked_at=row["revoked_at"],
        )


@dataclass
class Client:
    id: str
    firm_id: str
    external_ref: str
    created_at: str

    @classmethod
    def from_row(cls, row) -> "Client":
        return cls(
            id=row["id"],
            firm_id=row["firm_id"],
            external_ref=row["external_ref"],
            created_at=row["created_at"],
        )


@dataclass
class Transaction:
    id: str
    firm_id: str
    client_id: str
    type: TransactionType
    amount: Decimal
    currency: str
    txn_date: str
    external_ref: Optional[str]
    idempotency_key: str
    reversal_of: Optional[str]
    note: Optional[str]
    is_flagged: bool
    flag_reason: Optional[str]
    created_at: str
    created_by: Optional[str]

    @classmethod
    def from_row(cls, row) -> "Transaction":
        return cls(
            id=row["id"],
            firm_id=row["firm_id"],
            client_id=row["client_id"],
            type=TransactionType(row["type"]),
            amount=Decimal(row["amount"]),
            currency=row["currency"],
            txn_date=row["txn_date"],
            external_ref=row["external_ref"],
            idempotency_key=row["idempotency_key"],
            reversal_of=row["reversal_of"],
            note=row["note"],
            is_flagged=bool(row["is_flagged"]),
            flag_reason=row["flag_reason"],
            created_at=row["created_at"],
            created_by=row["created_by"],
        )


@dataclass
class AuditLog:
    id: int
    firm_id: str
    actor_key_id: Optional[str]
    action: str
    entity_type: str
    entity_id: str
    meta: Optional[str]
    created_at: str

    @classmethod
    def from_row(cls, row) -> "AuditLog":
        return cls(
            id=row["id"],
            firm_id=row["firm_id"],
            actor_key_id=row["actor_key_id"],
            action=row["action"],
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            meta=row["meta"],
            created_at=row["created_at"],
        )
