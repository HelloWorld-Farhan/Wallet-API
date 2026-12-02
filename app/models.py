"""Pydantic schemas for the Wallet API."""

from pydantic import BaseModel, Field, StrictInt


class CreateAccountRequest(BaseModel):
    owner_name: str | None = Field(default=None, max_length=100)
    initial_balance_paise: StrictInt = Field(default=0, ge=0)


class AccountResponse(BaseModel):
    id: str
    owner_name: str | None
    balance_paise: int
    created_at: str


class DepositRequest(BaseModel):
    amount_paise: StrictInt = Field(gt=0)


class TransferRequest(BaseModel):
    from_account_id: str = Field(min_length=1)
    to_account_id: str = Field(min_length=1)
    amount_paise: StrictInt = Field(gt=0)


class TransferResponse(BaseModel):
    transfer_id: str
    from_account_id: str
    to_account_id: str
    amount_paise: int
    from_balance_paise: int
    to_balance_paise: int
    created_at: str
