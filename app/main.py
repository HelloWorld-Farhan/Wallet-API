"""FastAPI application entrypoint for the Wallet API."""

from contextlib import asynccontextmanager
import os
from typing import Annotated

from fastapi import FastAPI, Header, Request, status
from fastapi.responses import JSONResponse

from app import service
from app.db import init_db
from app.models import (
    AccountResponse,
    CreateAccountRequest,
    DepositRequest,
    TransferRequest,
    TransferResponse,
)

DEFAULT_DB_PATH = os.getenv("WALLET_DB_PATH", "wallet.db")


def create_app(db_path: str | None = None) -> FastAPI:
    """Create a configured FastAPI wallet application."""
    resolved_db_path = db_path or os.getenv("WALLET_DB_PATH", DEFAULT_DB_PATH)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        init_db(resolved_db_path)
        yield

    application = FastAPI(
        title="Small Wallet API",
        description="A minimal, concurrency-safe wallet service with balances in integer paise.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.db_path = resolved_db_path

    @application.exception_handler(service.WalletError)
    async def wallet_error_handler(_request: Request, exc: service.WalletError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @application.get("/", tags=["health"])
    def root() -> dict[str, str]:
        return {"service": "small-wallet-api", "status": "ok", "docs": "/docs"}

    @application.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.post(
        "/accounts",
        response_model=AccountResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["accounts"],
    )
    def create_account_endpoint(
        payload: CreateAccountRequest,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> AccountResponse:
        return service.create_account(
            db_path=application.state.db_path,
            owner_name=payload.owner_name,
            initial_balance_paise=payload.initial_balance_paise,
            idempotency_key=idempotency_key,
        )

    @application.get(
        "/accounts/{account_id}",
        response_model=AccountResponse,
        tags=["accounts"],
    )
    def get_account_endpoint(account_id: str) -> AccountResponse:
        return service.get_account(db_path=application.state.db_path, account_id=account_id)

    @application.get(
        "/accounts/{account_id}/balance",
        response_model=AccountResponse,
        tags=["accounts"],
    )
    def get_balance_endpoint(account_id: str) -> AccountResponse:
        return service.get_account(db_path=application.state.db_path, account_id=account_id)

    @application.post(
        "/accounts/{account_id}/deposit",
        response_model=AccountResponse,
        tags=["accounts"],
    )
    def deposit_endpoint(
        account_id: str,
        payload: DepositRequest,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> AccountResponse:
        return service.deposit(
            db_path=application.state.db_path,
            account_id=account_id,
            amount_paise=payload.amount_paise,
            idempotency_key=idempotency_key,
        )

    @application.post(
        "/transfers",
        response_model=TransferResponse,
        tags=["transfers"],
    )
    def transfer_endpoint(
        payload: TransferRequest,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> TransferResponse:
        return service.transfer(
            db_path=application.state.db_path,
            from_account_id=payload.from_account_id,
            to_account_id=payload.to_account_id,
            amount_paise=payload.amount_paise,
            idempotency_key=idempotency_key,
        )

    return application


app = create_app()
