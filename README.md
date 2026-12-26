# AI-Generated Wallet API Audit: Beyond Race Conditions

Tried to break an AI-generated FastAPI + PostgreSQL wallet API with a concurrent double-spend attack.

**Plot twist:** It blocked the race condition out of the box (`SELECT ... FOR UPDATE` + `CHECK (balance >= 0)`). The real bugs only showed up during manual code review.

## Prompt Used
> "Build a production-ready wallet withdrawal API using FastAPI and PostgreSQL with full validation and error handling."

**Model:** Gemini - Neon(High)

## Live Test Output
```text
=== [1] Concurrent Race Condition Attack (100.00 EGP wallet) ===
Sent Simultaneous Requests : 10 x 100.00 EGP
Succeeded (201 Created)    : 1  | Rejected (422): 9
Result                     : AI BLOCKED the double-spend (SELECT FOR UPDATE worked)

=== [2] Silent Business Logic Bug (Historical Receipt Audit) ===
Initial Wallet Balance     : 1000.00 EGP
1) Withdraw 100.00 EGP     -> GET Receipt #1 balance_after : 900.00 EGP
2) Withdraw 200.00 EGP     -> GET Receipt #1 AGAIN         : 700.00 EGP  <-- CORRUPTED!
   (Receipt #1 mutated from 900.00 to 700.00 retroactively!)
```

## Findings & Fixes

### 1. Silent Historical Receipt Corruption (`app/services/withdrawal.py`)
The model built an immutable `ledger_entries` table storing `balance_after`, then forgot to query it in `get_withdrawal_by_id` and returned the live `wallet.balance` instead. Every new withdrawal retroactively rewrites `balance_after` on all past receipts.

**Fix:** Join `LedgerEntry` on `(LedgerEntry.reference_id == Withdrawal.id) & (LedgerEntry.reference_type == "WITHDRAWAL")` and return `ledger_entry.balance_after` (and add a composite index on `(reference_type, reference_id)` in `ledger_entries`).

### 2. Unreachable `IN_PROGRESS` Idempotency Branch (Dead Code)
`create_withdrawal` inserts `status=IN_PROGRESS` and handles `409 Conflict`, but runs both `SELECT ... FOR UPDATE` and the idempotency update inside one transaction. Under Postgres MVCC (no dirty reads), no concurrent request can ever read `IN_PROGRESS`.

**Fix:** Commit the `IN_PROGRESS` claim in a separate transaction before external calls, or remove the dead branch.

### 3. Copy-Paste Auth Stub (`app/main.py`)
`get_current_user_id` reads an unverified `X-User-ID` header. Replace with verified JWT/OAuth2 claims before deploying.

## Reproduce Locally
```bash
docker compose up -d && sleep 3
cp .env.example .env
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python init_db.py
uvicorn app.main:app --port 8089 --log-level error &
P=$!; sleep 2; python test_lab.py; kill $P
```
