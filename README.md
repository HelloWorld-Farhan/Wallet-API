# Small Wallet API

A minimal, concurrency-safe wallet service built with **FastAPI** and **SQLite**.  
All monetary amounts are stored and processed in **integer paise** (no floating-point arithmetic).

## Run with one command

Using [`uv`](https://docs.astral.sh/uv/):

```bash
uv run uvicorn app.main:app --reload
```

Or with standard `pip`:

```bash
pip install -r requirements.txt && uvicorn app.main:app --reload
```

Once running, interactive API docs are available at `http://127.0.0.1:8000/docs`.

## Run tests

```bash
uv run pytest -v
```

## Features

### Core
- `POST /accounts` — Create an account (optional `owner_name` and `initial_balance_paise`)
- `POST /accounts/{account_id}/deposit` — Deposit positive integer paise into an account
- `POST /transfers` — Atomically transfer paise between two accounts (refuses transfers that would take a balance below zero)
- `GET /accounts/{account_id}` (and `GET /accounts/{account_id}/balance`) — Read current balance

### Stretches included
- **Idempotency keys**: Pass an `Idempotency-Key` header on `POST /accounts`, `POST /accounts/{account_id}/deposit`, or `POST /transfers`. Retrying with the same key and payload replays the original response without duplicating the effect; reusing a key with a different payload returns `409 Conflict`.
- **Concurrency safety**: Write operations use SQLite WAL mode with `BEGIN IMMEDIATE` transactions, `busy_timeout`, and a `CHECK (balance_paise >= 0)` constraint so concurrent transfers cannot double-spend or lose funds.
- **Persistence across restarts**: Data is stored in SQLite (`WALLET_DB_PATH`, defaulting to `wallet.db`).

## Quick API examples

```bash
# 1. Create two accounts
curl -s -X POST http://127.0.0.1:8000/accounts \
  -H "Content-Type: application/json" \
  -d '{"owner_name": "Alice"}'

curl -s -X POST http://127.0.0.1:8000/accounts \
  -H "Content-Type: application/json" \
  -d '{"owner_name": "Bob"}'

# 2. Deposit 10000 paise (Rs. 100) into Alice's account
curl -s -X POST http://127.0.0.1:8000/accounts/<ALICE_ID>/deposit \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: dep-1" \
  -d '{"amount_paise": 10000}'

# 3. Transfer 3500 paise from Alice to Bob
curl -s -X POST http://127.0.0.1:8000/transfers \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: tx-1" \
  -d '{"from_account_id": "<ALICE_ID>", "to_account_id": "<BOB_ID>", "amount_paise": 3500}'

# 4. Read balance
curl -s http://127.0.0.1:8000/accounts/<ALICE_ID>
```
