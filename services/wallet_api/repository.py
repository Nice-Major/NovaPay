"""Datastore abstraction and DynamoDB repository for the NovaPay wallet service.

Supports two backends through one uniform interface:
1. DynamoDBWalletStore (default whenever WALLET_TABLE_NAME is set):
   Uses boto3 against real AWS DynamoDB (via IAM role / default credential chain)
   or LocalStack / DynamoDB Local (via DYNAMODB_ENDPOINT_URL) with zero code changes.
2. InMemoryWalletStore (default for unit tests and zero-dependency local dev when
   WALLET_TABLE_NAME is unset or WALLET_STORE_BACKEND=memory).

Security & reliability invariants:
- Strongly consistent reads (ConsistentRead=True) by default for financial balances.
- Short connect/read timeouts (2s) to protect USSD (*894#) latency budgets.
- Fail-closed behavior: DynamoDB errors raise StoreUnavailableError (HTTP 503)
  rather than silently returning 404 or falling back to stale/fake data.
- Zero hardcoded credentials anywhere in source code.
"""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Protocol

DEFAULT_SYNTHETIC_WALLETS: dict[str, dict[str, Any]] = {
    "demo-001": {
        "id": "demo-001",
        "currency": "NGN",
        "balance_kobo": 1_250_000,
        "kyc_tier": 2,
        "status": "active",
    },
    "demo-002": {
        "id": "demo-002",
        "currency": "NGN",
        "balance_kobo": 87_500,
        "kyc_tier": 1,
        "status": "active",
    },
    "demo-003": {
        "id": "demo-003",
        "currency": "NGN",
        "balance_kobo": 500_000,
        "kyc_tier": 1,
        "status": "pnd",
    },
}


class StoreUnavailableError(RuntimeError):
    """Raised when the backing datastore cannot be reached or returns a service error."""


class InsufficientBalanceError(RuntimeError):
    """Raised when an atomic conditional debit fails due to insufficient balance or non-active status."""


class WalletStore(Protocol):
    """Repository interface decoupled from Flask/Lambda and AWS SDK details."""

    backend_name: str

    def get_wallet(self, wallet_id: str, *, consistent_read: bool = True) -> dict[str, Any] | None: ...

    def put_wallet(self, record: dict[str, Any]) -> dict[str, Any]: ...

    def debit_wallet(self, wallet_id: str, total_debit_kobo: int) -> dict[str, Any]: ...

    def health_check(self) -> tuple[bool, dict[str, Any]]: ...


class InMemoryWalletStore:
    """Thread-safe in-memory repository seeded with synthetic Nigerian demo wallets."""

    backend_name = "memory"

    def __init__(self, initial_wallets: dict[str, dict[str, Any]] | None = None) -> None:
        self._lock = Lock()
        seed = DEFAULT_SYNTHETIC_WALLETS if initial_wallets is None else initial_wallets
        self._records: dict[str, dict[str, Any]] = {
            wallet_id: copy.deepcopy(record) for wallet_id, record in seed.items()
        }

    def get_wallet(self, wallet_id: str, *, consistent_read: bool = True) -> dict[str, Any] | None:
        del consistent_read  # In-memory store is always linearizable under _lock.
        with self._lock:
            record = self._records.get(wallet_id)
            return copy.deepcopy(record) if record is not None else None

    def put_wallet(self, record: dict[str, Any]) -> dict[str, Any]:
        stored = copy.deepcopy(record)
        with self._lock:
            self._records[stored["id"]] = stored
        return copy.deepcopy(stored)

    def debit_wallet(self, wallet_id: str, total_debit_kobo: int) -> dict[str, Any]:
        with self._lock:
            record = self._records.get(wallet_id)
            if record is None or record.get("status", "active") != "active":
                raise InsufficientBalanceError("Wallet is unavailable or not active for debit.")
            if int(record["balance_kobo"]) < total_debit_kobo:
                raise InsufficientBalanceError("Insufficient wallet balance for atomic debit.")
            record["balance_kobo"] = int(record["balance_kobo"]) - int(total_debit_kobo)
            return copy.deepcopy(record)

    def health_check(self) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            count = len(self._records)
        return True, {"backend": self.backend_name, "status": "ok", "wallet_count": count}


class DynamoDBWalletStore:
    """Amazon DynamoDB / LocalStack repository using low-level AttributeValue types.

    Using the low-level boto3 client keeps kobo amounts strictly serialized as DynamoDB
    Number strings (`{"N": str(int)}`) and deserialized directly into Python `int`,
    completely eliminating float or Decimal drift.
    """

    backend_name = "dynamodb"

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str | None = None,
        endpoint_url: str | None = None,
        client: Any | None = None,
    ) -> None:
        if not table_name:
            raise ValueError("table_name is required for DynamoDBWalletStore")
        self.table_name = table_name
        self.region_name = region_name or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "eu-west-1"
        self.endpoint_url = endpoint_url if endpoint_url is not None else (os.getenv("DYNAMODB_ENDPOINT_URL") or None)
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            config = Config(
                connect_timeout=2,
                read_timeout=2,
                retries={"max_attempts": 2, "mode": "standard"},
            )
            kwargs: dict[str, Any] = {"region_name": self.region_name, "config": config}
            if self.endpoint_url:
                kwargs["endpoint_url"] = self.endpoint_url
            self._client = boto3.client("dynamodb", **kwargs)
        return self._client

    @staticmethod
    def _serialize_item(record: dict[str, Any]) -> dict[str, dict[str, str]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        return {
            "wallet_id": {"S": str(record["id"])},
            "currency": {"S": str(record.get("currency", "NGN"))},
            "balance_kobo": {"N": str(int(record["balance_kobo"]))},
            "kyc_tier": {"N": str(int(record["kyc_tier"]))},
            "status": {"S": str(record.get("status", "active"))},
            "updated_at": {"S": str(record.get("updated_at", now_iso))},
        }

    @staticmethod
    def _deserialize_item(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item["wallet_id"]["S"],
            "currency": item.get("currency", {}).get("S", "NGN"),
            "balance_kobo": int(item["balance_kobo"]["N"]),
            "kyc_tier": int(item["kyc_tier"]["N"]),
            "status": item.get("status", {}).get("S", "active"),
        }

    def get_wallet(self, wallet_id: str, *, consistent_read: bool = True) -> dict[str, Any] | None:
        client = self._get_client()
        try:
            response = client.get_item(
                TableName=self.table_name,
                Key={"wallet_id": {"S": wallet_id}},
                ConsistentRead=consistent_read,
            )
        except Exception as exc:
            raise StoreUnavailableError(f"DynamoDB GetItem failed: {exc}") from exc

        item = response.get("Item")
        if not item:
            return None
        return self._deserialize_item(item)

    def put_wallet(self, record: dict[str, Any]) -> dict[str, Any]:
        client = self._get_client()
        item = self._serialize_item(record)
        try:
            client.put_item(TableName=self.table_name, Item=item)
        except Exception as exc:
            raise StoreUnavailableError(f"DynamoDB PutItem failed: {exc}") from exc
        return self._deserialize_item(item)

    def debit_wallet(self, wallet_id: str, total_debit_kobo: int) -> dict[str, Any]:
        """Atomically debit a wallet using a DynamoDB ConditionExpression to prevent overdraft races."""
        client = self._get_client()
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            response = client.update_item(
                TableName=self.table_name,
                Key={"wallet_id": {"S": wallet_id}},
                UpdateExpression="SET balance_kobo = balance_kobo - :amt, updated_at = :now",
                ConditionExpression="attribute_exists(wallet_id) AND balance_kobo >= :amt AND #st = :active",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={
                    ":amt": {"N": str(int(total_debit_kobo))},
                    ":now": {"S": now_iso},
                    ":active": {"S": "active"},
                },
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            response_err = getattr(exc, "response", None)
            err_code = response_err.get("Error", {}).get("Code") if isinstance(response_err, dict) else ""
            if err_code == "ConditionalCheckFailedException" or "ConditionalCheckFailedException" in str(exc):
                raise InsufficientBalanceError("Atomic conditional debit failed (balance or status changed).") from exc
            raise StoreUnavailableError(f"DynamoDB UpdateItem failed: {exc}") from exc

        return self._deserialize_item(response["Attributes"])

    def health_check(self) -> tuple[bool, dict[str, Any]]:
        client = self._get_client()
        try:
            response = client.describe_table(TableName=self.table_name)
            table_status = response.get("Table", {}).get("TableStatus", "UNKNOWN")
            healthy = table_status == "ACTIVE"
            details: dict[str, Any] = {
                "backend": self.backend_name,
                "table": self.table_name,
                "table_status": table_status,
            }
            if self.endpoint_url:
                details["mode"] = "local-endpoint"
            return healthy, details
        except Exception as exc:
            return False, {
                "backend": self.backend_name,
                "table": self.table_name,
                "error": type(exc).__name__,
            }


def build_wallet_store_from_env() -> WalletStore:
    """Construct the active wallet store from environment configuration.

    Rules:
    - If WALLET_STORE_BACKEND=memory -> InMemoryWalletStore.
    - If WALLET_STORE_BACKEND=dynamodb or WALLET_TABLE_NAME is set -> DynamoDBWalletStore.
    - Otherwise -> InMemoryWalletStore (safe default for offline unit tests).
    """
    backend = os.getenv("WALLET_STORE_BACKEND", "").strip().lower()
    table_name = os.getenv("WALLET_TABLE_NAME", "").strip()

    if backend == "memory":
        return InMemoryWalletStore()
    if backend == "dynamodb" or table_name:
        if not table_name:
            raise ValueError("WALLET_TABLE_NAME must be set when WALLET_STORE_BACKEND=dynamodb")
        return DynamoDBWalletStore(table_name=table_name)
    return InMemoryWalletStore()
