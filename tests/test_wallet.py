"""Tests for the Small Wallet API (core requirements and stretch goals)."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random

from fastapi.testclient import TestClient
import pytest

from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_wallet.db"
    app = create_app(db_path=str(db_file))
    with TestClient(app) as test_client:
        yield test_client


def _create_account(client: TestClient, owner_name: str, initial_balance_paise: int = 0) -> dict:
    resp = client.post(
        "/accounts",
        json={"owner_name": owner_name, "initial_balance_paise": initial_balance_paise},
    )
    assert resp.status_code == 201
    return resp.json()


def test_create_deposit_and_read_balance(client: TestClient) -> None:
    acc = _create_account(client, "Alice")
    assert acc["balance_paise"] == 0

    dep = client.post(f"/accounts/{acc['id']}/deposit", json={"amount_paise": 15000})
    assert dep.status_code == 200
    assert dep.json()["balance_paise"] == 15000

    bal = client.get(f"/accounts/{acc['id']}/balance")
    assert bal.status_code == 200
    assert bal.json()["balance_paise"] == 15000


def test_transfer_succeeds(client: TestClient) -> None:
    alice = _create_account(client, "Alice")
    bob = _create_account(client, "Bob")

    client.post(f"/accounts/{alice['id']}/deposit", json={"amount_paise": 10000})

    resp = client.post(
        "/transfers",
        json={
            "from_account_id": alice["id"],
            "to_account_id": bob["id"],
            "amount_paise": 3500,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["amount_paise"] == 3500
    assert data["from_balance_paise"] == 6500
    assert data["to_balance_paise"] == 3500

    assert client.get(f"/accounts/{alice['id']}").json()["balance_paise"] == 6500
    assert client.get(f"/accounts/{bob['id']}").json()["balance_paise"] == 3500


def test_transfer_refused_when_insufficient_balance(client: TestClient) -> None:
    alice = _create_account(client, "Alice", initial_balance_paise=1000)
    bob = _create_account(client, "Bob", initial_balance_paise=500)

    resp = client.post(
        "/transfers",
        json={
            "from_account_id": alice["id"],
            "to_account_id": bob["id"],
            "amount_paise": 1001,
        },
    )
    assert resp.status_code == 409
    assert "Insufficient balance" in resp.json()["detail"]

    # Balances must remain unchanged
    assert client.get(f"/accounts/{alice['id']}").json()["balance_paise"] == 1000
    assert client.get(f"/accounts/{bob['id']}").json()["balance_paise"] == 500


def test_validation_and_edge_cases(client: TestClient) -> None:
    alice = _create_account(client, "Alice", initial_balance_paise=5000)

    # Self-transfer is rejected
    same = client.post(
        "/transfers",
        json={
            "from_account_id": alice["id"],
            "to_account_id": alice["id"],
            "amount_paise": 100,
        },
    )
    assert same.status_code == 400

    # Float amounts are rejected (paise must be strict integer)
    float_dep = client.post(f"/accounts/{alice['id']}/deposit", json={"amount_paise": 12.5})
    assert float_dep.status_code == 422

    # Non-positive amounts are rejected
    zero_dep = client.post(f"/accounts/{alice['id']}/deposit", json={"amount_paise": 0})
    assert zero_dep.status_code == 422

    # Unknown account returns 404
    missing = client.get("/accounts/does-not-exist")
    assert missing.status_code == 404


def test_idempotency_key_prevents_duplicate_effects(client: TestClient) -> None:
    alice = _create_account(client, "Alice", initial_balance_paise=10000)
    bob = _create_account(client, "Bob", initial_balance_paise=0)

    # Duplicate deposit with same Idempotency-Key applies only once
    dep1 = client.post(
        f"/accounts/{alice['id']}/deposit",
        json={"amount_paise": 5000},
        headers={"Idempotency-Key": "dep-key-1"},
    )
    dep2 = client.post(
        f"/accounts/{alice['id']}/deposit",
        json={"amount_paise": 5000},
        headers={"Idempotency-Key": "dep-key-1"},
    )
    assert dep1.status_code == 200
    assert dep2.status_code == 200
    assert dep1.json() == dep2.json()
    assert client.get(f"/accounts/{alice['id']}").json()["balance_paise"] == 15000

    # Duplicate transfer with same Idempotency-Key applies only once
    tx1 = client.post(
        "/transfers",
        json={
            "from_account_id": alice["id"],
            "to_account_id": bob["id"],
            "amount_paise": 2500,
        },
        headers={"Idempotency-Key": "tx-key-1"},
    )
    tx2 = client.post(
        "/transfers",
        json={
            "from_account_id": alice["id"],
            "to_account_id": bob["id"],
            "amount_paise": 2500,
        },
        headers={"Idempotency-Key": "tx-key-1"},
    )
    assert tx1.status_code == 200
    assert tx2.status_code == 200
    assert tx1.json() == tx2.json()
    assert client.get(f"/accounts/{alice['id']}").json()["balance_paise"] == 12500
    assert client.get(f"/accounts/{bob['id']}").json()["balance_paise"] == 2500

    # Reusing the same Idempotency-Key with a different payload returns 409
    mismatch = client.post(
        "/transfers",
        json={
            "from_account_id": alice["id"],
            "to_account_id": bob["id"],
            "amount_paise": 3000,
        },
        headers={"Idempotency-Key": "tx-key-1"},
    )
    assert mismatch.status_code == 409


def test_concurrent_transfers_conserve_total_balance(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent_wallet.db"
    app = create_app(db_path=str(db_file))

    with TestClient(app) as setup_client:
        accounts = [
            _create_account(setup_client, f"User-{i}", initial_balance_paise=10000)
            for i in range(4)
        ]
        account_ids = [a["id"] for a in accounts]
        expected_total = 40000

    rng = random.Random(42)
    jobs = []
    for _ in range(60):
        src, dst = rng.sample(account_ids, 2)
        amt = rng.choice([500, 1500, 3000, 6000])
        jobs.append((src, dst, amt))

    def run_transfer(job: tuple[str, str, int]) -> int:
        src, dst, amt = job
        with TestClient(app) as worker_client:
            resp = worker_client.post(
                "/transfers",
                json={
                    "from_account_id": src,
                    "to_account_id": dst,
                    "amount_paise": amt,
                },
            )
            return resp.status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        statuses = list(pool.map(run_transfer, jobs))

    # Every request must either succeed (200) or be cleanly refused for insufficient funds (409)
    assert all(code in (200, 409) for code in statuses)
    assert 200 in statuses

    with TestClient(app) as verify_client:
        balances = [
            verify_client.get(f"/accounts/{acc_id}").json()["balance_paise"]
            for acc_id in account_ids
        ]
        assert all(b >= 0 for b in balances)
        assert sum(balances) == expected_total


def test_data_survives_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "persistent_wallet.db"

    # First app lifecycle
    app1 = create_app(db_path=str(db_file))
    with TestClient(app1) as client1:
        alice = _create_account(client1, "Alice", initial_balance_paise=5000)
        bob = _create_account(client1, "Bob")
        tx = client1.post(
            "/transfers",
            json={
                "from_account_id": alice["id"],
                "to_account_id": bob["id"],
                "amount_paise": 2000,
            },
            headers={"Idempotency-Key": "restart-tx-1"},
        )
        assert tx.status_code == 200

    # Brand new app instance simulating a server restart against the same DB
    app2 = create_app(db_path=str(db_file))
    with TestClient(app2) as client2:
        assert client2.get(f"/accounts/{alice['id']}").json()["balance_paise"] == 3000
        assert client2.get(f"/accounts/{bob['id']}").json()["balance_paise"] == 2000

        # Idempotency key also survives restart
        replay = client2.post(
            "/transfers",
            json={
                "from_account_id": alice["id"],
                "to_account_id": bob["id"],
                "amount_paise": 2000,
            },
            headers={"Idempotency-Key": "restart-tx-1"},
        )
        assert replay.status_code == 200
        assert client2.get(f"/accounts/{alice['id']}").json()["balance_paise"] == 3000
        assert client2.get(f"/accounts/{bob['id']}").json()["balance_paise"] == 2000
