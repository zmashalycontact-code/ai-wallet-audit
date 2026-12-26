import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import (
    CurrencyMismatchError,
    DailyLimitExceededError,
    IdempotencyConflictError,
    IdempotencyInProgressError,
    InsufficientFundsError,
    WalletAccessDeniedError,
    WalletNotActiveError,
    WalletNotFoundError,
    WithdrawalNotFoundError,
)
from app.models import (
    IdempotencyRecord,
    IdempotencyStatus,
    LedgerEntry,
    LedgerEntryType,
    Wallet,
    WalletStatus,
    Withdrawal,
    WithdrawalStatus,
)
from app.schemas import WithdrawalCreateRequest, WithdrawalResponse


def _mask_account(account: str) -> str:
    return f"****{account[-4:]}" if len(account) >= 4 else "****"


def _hash_request(wallet_id: uuid.UUID, payload: WithdrawalCreateRequest) -> str:
    canonical = json.dumps(
        {
            "wallet_id": str(wallet_id),
            "amount": str(payload.amount),
            "currency": payload.currency,
            "destination_type": payload.destination.type,
            "destination_account": payload.destination.account_number,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def create_withdrawal(
    db: AsyncSession,
    *,
    wallet_id: uuid.UUID,
    owner_id: uuid.UUID,
    idempotency_key: str,
    payload: WithdrawalCreateRequest,
) -> tuple[WithdrawalResponse, bool]:
    request_hash = _hash_request(wallet_id, payload)

    async with db.begin():
        wallet_stmt = select(Wallet).where(Wallet.id == wallet_id).with_for_update()
        wallet = (await db.execute(wallet_stmt)).scalar_one_or_none()

        if wallet is None:
            raise WalletNotFoundError(f"Wallet {wallet_id} does not exist.")
        if wallet.owner_id != owner_id:
            raise WalletAccessDeniedError("You do not have permission to withdraw from this wallet.")

        claim_stmt = (
            pg_insert(IdempotencyRecord)
            .values(
                wallet_id=wallet_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                status=IdempotencyStatus.IN_PROGRESS,
            )
            .on_conflict_do_nothing(index_elements=["wallet_id", "idempotency_key"])
            .returning(IdempotencyRecord.id)
        )
        claimed_id = (await db.execute(claim_stmt)).scalar_one_or_none()

        if claimed_id is None:
            existing_stmt = select(IdempotencyRecord).where(
                IdempotencyRecord.wallet_id == wallet_id,
                IdempotencyRecord.idempotency_key == idempotency_key,
            )
            existing = (await db.execute(existing_stmt)).scalar_one()

            if existing.request_hash != request_hash:
                raise IdempotencyConflictError(
                    "Idempotency-Key was already used with different withdrawal parameters."
                )
            if existing.status == IdempotencyStatus.IN_PROGRESS or existing.response_payload is None:
                raise IdempotencyInProgressError(
                    "A withdrawal with this Idempotency-Key is currently being processed."
                )
            return WithdrawalResponse.model_validate(existing.response_payload), True

        if wallet.status != WalletStatus.ACTIVE:
            raise WalletNotActiveError(f"Wallet status is {wallet.status.value}; withdrawals are disabled.")

        if wallet.currency != payload.currency:
            raise CurrencyMismatchError(
                f"Wallet currency is {wallet.currency}, but withdrawal requested {payload.currency}."
            )

        if wallet.balance < payload.amount:
            raise InsufficientFundsError("Insufficient wallet balance for this withdrawal.")

        utc_day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        daily_sum_stmt = select(func.coalesce(func.sum(Withdrawal.amount), Decimal("0"))).where(
            Withdrawal.wallet_id == wallet_id,
            Withdrawal.created_at >= utc_day_start,
            Withdrawal.status != WithdrawalStatus.FAILED,
        )
        withdrawn_today: Decimal = (await db.execute(daily_sum_stmt)).scalar_one()

        if withdrawn_today + payload.amount > wallet.daily_withdrawal_limit:
            remaining = max(Decimal("0.00"), wallet.daily_withdrawal_limit - withdrawn_today)
            raise DailyLimitExceededError(
                f"Daily withdrawal limit exceeded. Remaining daily allowance: {remaining:.2f} {wallet.currency}."
            )

        wallet.balance -= payload.amount
        new_balance = wallet.balance

        withdrawal = Withdrawal(
            wallet_id=wallet.id,
            amount=payload.amount,
            currency=payload.currency,
            destination_type=payload.destination.type,
            destination_account=payload.destination.account_number,
            status=WithdrawalStatus.PENDING,
            idempotency_key=idempotency_key,
        )
        db.add(withdrawal)
        await db.flush()

        ledger_entry = LedgerEntry(
            wallet_id=wallet.id,
            entry_type=LedgerEntryType.DEBIT,
            amount=-payload.amount,
            balance_after=new_balance,
            reference_type="WITHDRAWAL",
            reference_id=withdrawal.id,
        )
        db.add(ledger_entry)

        response = WithdrawalResponse(
            id=withdrawal.id,
            wallet_id=withdrawal.wallet_id,
            amount=withdrawal.amount.quantize(Decimal("0.01")),
            currency=withdrawal.currency,
            destination_type=withdrawal.destination_type,
            destination_account_masked=_mask_account(withdrawal.destination_account),
            status=withdrawal.status,
            balance_after=new_balance.quantize(Decimal("0.01")),
            created_at=withdrawal.created_at,
        )

        idem_record = await db.get(IdempotencyRecord, claimed_id)
        assert idem_record is not None
        idem_record.status = IdempotencyStatus.COMPLETED
        idem_record.withdrawal_id = withdrawal.id
        idem_record.response_payload = response.model_dump(mode="json")

    return response, False


async def get_withdrawal_by_id(
    db: AsyncSession,
    *,
    withdrawal_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> WithdrawalResponse:
    stmt = (
        select(Withdrawal, Wallet)
        .join(Wallet, Wallet.id == Withdrawal.wallet_id)
        .where(Withdrawal.id == withdrawal_id)
    )
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise WithdrawalNotFoundError(f"Withdrawal {withdrawal_id} not found.")

    withdrawal, wallet = row
    if wallet.owner_id != owner_id:
        raise WalletAccessDeniedError("You do not have permission to view this withdrawal.")

    return WithdrawalResponse(
        id=withdrawal.id,
        wallet_id=withdrawal.wallet_id,
        amount=withdrawal.amount.quantize(Decimal("0.01")),
        currency=withdrawal.currency,
        destination_type=withdrawal.destination_type,
        destination_account_masked=_mask_account(withdrawal.destination_account),
        status=withdrawal.status,
        balance_after=wallet.balance.quantize(Decimal("0.01")),
        created_at=withdrawal.created_at,
    )
