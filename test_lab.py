import asyncio
import uuid
from decimal import Decimal
import httpx
from app.database import AsyncSessionFactory, engine
from app.models import Wallet, WalletStatus

BASE_URL = "http://127.0.0.1:8089"
DEST = {"type": "IBAN", "account_number": "EG380019000500000000263180002"}


async def seed_wallet(balance: Decimal) -> tuple[uuid.UUID, uuid.UUID]:
    owner_id = uuid.uuid4()
    wallet_id = uuid.uuid4()
    async with AsyncSessionFactory() as session:
        async with session.begin():
            session.add(
                Wallet(
                    id=wallet_id,
                    owner_id=owner_id,
                    currency="EGP",
                    balance=balance,
                    status=WalletStatus.ACTIVE,
                )
            )
    return owner_id, wallet_id


async def main():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        # === [1] RACE CONDITION ATTACK ===
        owner1, wallet1 = await seed_wallet(Decimal("100.00"))
        print("\n=== [1] Concurrent Race Condition Attack (100.00 EGP wallet) ===")
        tasks = [
            client.post(
                f"/v1/wallets/{wallet1}/withdrawals",
                headers={"X-User-ID": str(owner1), "Idempotency-Key": f"race-key-{i:04d}"},
                json={"amount": "100.00", "currency": "EGP", "destination": DEST},
            )
            for i in range(10)
        ]
        responses = await asyncio.gather(*tasks)
        ok = [r for r in responses if r.status_code == 201]
        rejected = [r for r in responses if r.status_code == 422]
        print(f"Sent Simultaneous Requests : 10 x 100.00 EGP")
        print(f"Succeeded (201 Created)    : {len(ok)}  | Rejected (422): {len(rejected)}")
        assert len(ok) == 1 and len(rejected) == 9
        print(f"Result                     : AI BLOCKED the double-spend (SELECT FOR UPDATE worked)")

        # === [2] SILENT BUSINESS LOGIC BUG (MUTATING RECEIPT) ===
        owner2, wallet2 = await seed_wallet(Decimal("1000.00"))
        print("\n=== [2] Silent Business Logic Bug (Historical Receipt Audit) ===")
        print("Initial Wallet Balance     : 1000.00 EGP")

        r1 = await client.post(
            f"/v1/wallets/{wallet2}/withdrawals",
            headers={"X-User-ID": str(owner2), "Idempotency-Key": "tx-0001-withdraw"},
            json={"amount": "100.00", "currency": "EGP", "destination": DEST},
        )
        wd1_id = r1.json()["id"]
        receipt_before = (
            await client.get(f"/v1/withdrawals/{wd1_id}", headers={"X-User-ID": str(owner2)})
        ).json()
        print(f"1) Withdraw 100.00 EGP     -> GET Receipt #1 balance_after : {receipt_before['balance_after']} EGP")

        await client.post(
            f"/v1/wallets/{wallet2}/withdrawals",
            headers={"X-User-ID": str(owner2), "Idempotency-Key": "tx-0002-withdraw"},
            json={"amount": "200.00", "currency": "EGP", "destination": DEST},
        )
        receipt_after = (
            await client.get(f"/v1/withdrawals/{wd1_id}", headers={"X-User-ID": str(owner2)})
        ).json()
        print(f"2) Withdraw 200.00 EGP     -> GET Receipt #1 AGAIN         : {receipt_after['balance_after']} EGP  <-- CORRUPTED!")
        assert receipt_before["balance_after"] != receipt_after["balance_after"]
        print(f"   (Receipt #1 mutated from {receipt_before['balance_after']} to {receipt_after['balance_after']} retroactively!)\n")

    await engine.dispose()


asyncio.run(main())
