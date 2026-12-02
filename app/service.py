"""Core wallet service logic with atomic SQLite transactions and idempotency."""

from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from typing import Any
from uuid import uuid4

from app.db import read_connection, write_transaction
from app.models import AccountResponse, TransferResponse


class WalletError(Exception):
    """Base exception for wallet domain errors."""

    status_code: int = 400


class AccountNotFoundError(WalletError):
    status_code = 404


class InsufficientBalanceError(WalletError):
    status_code = 409


class WalletConflictError(WalletError):
    status_code = 409


class InvalidOperationError(WalletError):
    status_code = 400


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_payload(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _lookup_idempotency(
    conn: sqlite3.Connection,
    scope: str,
    idempotency_key: str | None,
    request_hash: str,
) -> dict[str, Any] | None:
    if not idempotency_key:
        return None
    row = conn.execute(
        """
        SELECT request_hash, response_body
        FROM idempotency_keys
        WHERE scope = ? AND key = ?
        """,
        (scope, idempotency_key),
    ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != request_hash:
        raise WalletConflictError("Idempotency-Key was already used with a different request payload.")
    return json.loads(row["response_body"])


def _store_idempotency(
    conn: sqlite3.Connection,
    scope: str,
    idempotency_key: str | None,
    request_hash: str,
    status_code: int,
    response_payload: dict[str, Any],
    created_at: str,
) -> None:
    if not idempotency_key:
        return
    conn.execute(
        """
        INSERT INTO idempotency_keys (scope, key, request_hash, status_code, response_body, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (scope, idempotency_key, request_hash, status_code, json.dumps(response_payload), created_at),
    )


def _row_to_account(row: sqlite3.Row) -> AccountResponse:
    return AccountResponse(
        id=row["id"],
        owner_name=row["owner_name"],
        balance_paise=row["balance_paise"],
        created_at=row["created_at"],
    )


def create_account(
    db_path: str,
    owner_name: str | None = None,
    initial_balance_paise: int = 0,
    idempotency_key: str | None = None,
) -> AccountResponse:
    """Create a new wallet account with an optional initial balance in paise."""
    scope = "create_account"
    req_hash = _hash_payload({"owner_name": owner_name, "initial_balance_paise": initial_balance_paise})

    with write_transaction(db_path) as conn:
        cached = _lookup_idempotency(conn, scope, idempotency_key, req_hash)
        if cached is not None:
            return AccountResponse(**cached)

        account_id = str(uuid4())
        created_at = _now_iso()
        conn.execute(
            """
            INSERT INTO accounts (id, owner_name, balance_paise, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (account_id, owner_name, initial_balance_paise, created_at),
        )
        account = AccountResponse(
            id=account_id,
            owner_name=owner_name,
            balance_paise=initial_balance_paise,
            created_at=created_at,
        )
        _store_idempotency(conn, scope, idempotency_key, req_hash, 201, account.model_dump(), created_at)
        return account


def get_account(db_path: str, account_id: str) -> AccountResponse:
    """Fetch an account and its current balance in paise."""
    with read_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, owner_name, balance_paise, created_at FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        if row is None:
            raise AccountNotFoundError(f"Account '{account_id}' not found.")
        return _row_to_account(row)


def deposit(
    db_path: str,
    account_id: str,
    amount_paise: int,
    idempotency_key: str | None = None,
) -> AccountResponse:
    """Deposit positive paise into an existing account."""
    scope = f"deposit:{account_id}"
    req_hash = _hash_payload({"account_id": account_id, "amount_paise": amount_paise})

    with write_transaction(db_path) as conn:
        cached = _lookup_idempotency(conn, scope, idempotency_key, req_hash)
        if cached is not None:
            return AccountResponse(**cached)

        cursor = conn.execute(
            "UPDATE accounts SET balance_paise = balance_paise + ? WHERE id = ?",
            (amount_paise, account_id),
        )
        if cursor.rowcount == 0:
            raise AccountNotFoundError(f"Account '{account_id}' not found.")

        row = conn.execute(
            "SELECT id, owner_name, balance_paise, created_at FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        account = _row_to_account(row)
        _store_idempotency(conn, scope, idempotency_key, req_hash, 200, account.model_dump(), _now_iso())
        return account


def transfer(
    db_path: str,
    from_account_id: str,
    to_account_id: str,
    amount_paise: int,
    idempotency_key: str | None = None,
) -> TransferResponse:
    """Atomically transfer paise between two accounts, preventing negative balances."""
    if from_account_id == to_account_id:
        raise InvalidOperationError("Cannot transfer to the same account.")

    scope = "transfer"
    req_hash = _hash_payload(
        {
            "from_account_id": from_account_id,
            "to_account_id": to_account_id,
            "amount_paise": amount_paise,
        }
    )

    with write_transaction(db_path) as conn:
        cached = _lookup_idempotency(conn, scope, idempotency_key, req_hash)
        if cached is not None:
            return TransferResponse(**cached)

        from_row = conn.execute(
            "SELECT id, balance_paise FROM accounts WHERE id = ?",
            (from_account_id,),
        ).fetchone()
        if from_row is None:
            raise AccountNotFoundError(f"Source account '{from_account_id}' not found.")

        to_row = conn.execute(
            "SELECT id, balance_paise FROM accounts WHERE id = ?",
            (to_account_id,),
        ).fetchone()
        if to_row is None:
            raise AccountNotFoundError(f"Destination account '{to_account_id}' not found.")

        if from_row["balance_paise"] < amount_paise:
            raise InsufficientBalanceError(
                f"Insufficient balance: available {from_row['balance_paise']} paise, requested {amount_paise} paise."
            )

        debit = conn.execute(
            """
            UPDATE accounts
            SET balance_paise = balance_paise - ?
            WHERE id = ? AND balance_paise >= ?
            """,
            (amount_paise, from_account_id, amount_paise),
        )
        if debit.rowcount == 0:
            raise InsufficientBalanceError("Insufficient balance for transfer.")

        conn.execute(
            "UPDATE accounts SET balance_paise = balance_paise + ? WHERE id = ?",
            (amount_paise, to_account_id),
        )

        transfer_id = str(uuid4())
        created_at = _now_iso()
        conn.execute(
            """
            INSERT INTO transfers (id, from_account_id, to_account_id, amount_paise, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (transfer_id, from_account_id, to_account_id, amount_paise, created_at),
        )

        updated_from = conn.execute(
            "SELECT balance_paise FROM accounts WHERE id = ?",
            (from_account_id,),
        ).fetchone()["balance_paise"]
        updated_to = conn.execute(
            "SELECT balance_paise FROM accounts WHERE id = ?",
            (to_account_id,),
        ).fetchone()["balance_paise"]

        result = TransferResponse(
            transfer_id=transfer_id,
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            amount_paise=amount_paise,
            from_balance_paise=updated_from,
            to_balance_paise=updated_to,
            created_at=created_at,
        )
        _store_idempotency(conn, scope, idempotency_key, req_hash, 200, result.model_dump(), created_at)
        return result
