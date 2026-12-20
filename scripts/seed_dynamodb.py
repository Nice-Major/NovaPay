"""Idempotent DynamoDB table bootstrap and synthetic wallet seeder.

Designed for LocalStack / DynamoDB Local (via DYNAMODB_ENDPOINT_URL) and AWS staging
environments without changing application code or hardcoding credentials.

Example (LocalStack):
    $env:AWS_REGION = "eu-west-1"
    $env:AWS_ACCESS_KEY_ID = "test"
    $env:AWS_SECRET_ACCESS_KEY = "test"
    $env:DYNAMODB_ENDPOINT_URL = "http://localhost:4566"
    $env:WALLET_TABLE_NAME = "novapay-wallets"
    python scripts/seed_dynamodb.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

# Allow running directly via `python scripts/seed_dynamodb.py` from repo root.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.wallet_api.repository import (  # noqa: E402
    DEFAULT_SYNTHETIC_WALLETS,
    DynamoDBWalletStore,
)


def ensure_wallet_table(client: Any, table_name: str, *, wait_timeout_s: int = 30) -> str:
    """Create the NovaPay wallet table if absent and wait until it is ACTIVE."""
    try:
        response = client.describe_table(TableName=table_name)
        status = response.get("Table", {}).get("TableStatus", "UNKNOWN")
        if status == "ACTIVE":
            return status
    except Exception:
        client.create_table(
            TableName=table_name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "wallet_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "wallet_id", "KeyType": "HASH"}],
            SSESpecification={"Enabled": True},
        )

    deadline = time.monotonic() + wait_timeout_s
    while time.monotonic() < deadline:
        response = client.describe_table(TableName=table_name)
        status = response.get("Table", {}).get("TableStatus", "UNKNOWN")
        if status == "ACTIVE":
            return status
        time.sleep(0.5)

    raise TimeoutError(f"DynamoDB table {table_name!r} did not become ACTIVE within {wait_timeout_s}s.")


def ensure_idempotency_table(client: Any, table_name: str, *, wait_timeout_s: int = 30) -> str:
    """Create the NovaPay idempotency table with TTL on expires_at if absent."""
    try:
        response = client.describe_table(TableName=table_name)
        status = response.get("Table", {}).get("TableStatus", "UNKNOWN")
        if status == "ACTIVE":
            return status
    except Exception:
        client.create_table(
            TableName=table_name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "idempotency_key", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "idempotency_key", "KeyType": "HASH"}],
            SSESpecification={"Enabled": True},
        )

    deadline = time.monotonic() + wait_timeout_s
    while time.monotonic() < deadline:
        response = client.describe_table(TableName=table_name)
        status = response.get("Table", {}).get("TableStatus", "UNKNOWN")
        if status == "ACTIVE":
            try:
                client.update_time_to_live(
                    TableName=table_name,
                    TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"},
                )
            except Exception:
                # TTL may already be enabled on re-runs.
                pass
            return status
        time.sleep(0.5)

    raise TimeoutError(f"DynamoDB table {table_name!r} did not become ACTIVE within {wait_timeout_s}s.")


def seed_wallets(store: DynamoDBWalletStore) -> list[dict[str, Any]]:
    """Seed synthetic Nigerian demo wallets idempotently and return the stored records."""
    seeded: list[dict[str, Any]] = []
    for wallet in DEFAULT_SYNTHETIC_WALLETS.values():
        seeded.append(store.put_wallet(wallet))
    return seeded


def main() -> int:
    table_name = os.getenv("WALLET_TABLE_NAME", "novapay-wallets").strip()
    idempotency_table = os.getenv("IDEMPOTENCY_TABLE_NAME", "novapay-idempotency").strip()
    region_name = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "eu-west-1"
    endpoint_url = os.getenv("DYNAMODB_ENDPOINT_URL") or None

    store = DynamoDBWalletStore(
        table_name=table_name,
        region_name=region_name,
        endpoint_url=endpoint_url,
    )
    client = store._get_client()

    status = ensure_wallet_table(client, table_name)
    idem_status = ensure_idempotency_table(client, idempotency_table)
    seeded = seed_wallets(store)
    healthy, details = store.health_check()
    if not healthy:
        print(f"Health check failed after seeding: {details}", file=sys.stderr)
        return 1

    print(
        f"Seeded {len(seeded)} synthetic wallets into '{table_name}' (status={status}) "
        f"and verified idempotency table '{idempotency_table}' (status={idem_status}, "
        f"endpoint={endpoint_url or 'aws-default'})."
    )
    for item in seeded:
        print(f"  - {item['id']}: {item['currency']} {item['balance_kobo']} kobo (tier={item['kyc_tier']}, status={item['status']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
