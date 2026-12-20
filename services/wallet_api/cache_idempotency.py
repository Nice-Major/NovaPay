"""Hot balance read cache and atomic idempotency layer for NovaPay.

Architectural pattern:
1. WalletReadCache (short-TTL, bounded, write-invalidated):
   Accelerates high-frequency balance display reads (e.g., USSD *894# balance check
   or mobile app home refreshes) while keeping TTL tiny (default 5s) and invalidating
   immediately on every wallet mutation.
   RULE: Debits and compliance checks NEVER trust the cache — they always bypass the
   cache and perform strongly consistent reads + atomic conditional ledger updates.

2. IdempotencyStore (DynamoDB conditional writes + TTL, or in-memory for tests):
   Prevents duplicate debits when flaky mobile networks, USSD telco gateways, or
   NIBSS NIP connectors retry a timed-out request with the same Idempotency-Key.
   - Atomic lock via DynamoDB ConditionExpression:
       attribute_not_exists(idempotency_key) OR expires_at < :now
   - SHA-256 request fingerprinting detects key reuse with a mutated payload (HTTP 409).
   - Automatic expiry via DynamoDB TTL (`expires_at`, default 24h) at $0 cleanup cost.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import Any, Protocol

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
DEFAULT_CACHE_TTL_SECONDS = 5.0
DEFAULT_IDEMPOTENCY_TTL_SECONDS = 86_400  # 24 hours


class IdempotencyError(RuntimeError):
    """Base error for idempotency violations."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class IdempotencyConflictError(IdempotencyError):
    """Raised when an Idempotency-Key is reused with a different request payload."""

    def __init__(self, message: str = "Idempotency-Key was already used with a different request payload.") -> None:
        super().__init__("idempotency_key_conflict", message, status_code=409)


class IdempotencyInProgressError(IdempotencyError):
    """Raised when a duplicate request arrives while the original is still executing."""

    def __init__(self, message: str = "A request with this Idempotency-Key is currently in progress.") -> None:
        super().__init__("idempotency_in_progress", message, status_code=409)


class IdempotencyStoreUnavailableError(IdempotencyError):
    """Raised when the backing idempotency table is unreachable (fail closed!)."""

    def __init__(self, message: str = "Idempotency store is temporarily unavailable.") -> None:
        super().__init__("idempotency_unavailable", message, status_code=503)


def validate_idempotency_key(key: Any) -> str:
    """Validate client-supplied Idempotency-Key header syntax."""
    if not isinstance(key, str) or not IDEMPOTENCY_KEY_PATTERN.match(key.strip()):
        raise IdempotencyError(
            "invalid_idempotency_key",
            "Idempotency-Key header is required (8-128 chars: alphanumeric, '.', '_', ':', '-').",
            status_code=400,
        )
    return key.strip()


def compute_request_fingerprint(scope: str, payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint of a mutating request."""
    canonical = json.dumps({"scope": scope, "payload": payload}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class IdempotencyReservation:
    """Outcome of attempting to reserve an Idempotency-Key."""

    is_replay: bool
    status_code: int | None = None
    response_body: dict[str, Any] | None = None


class WalletReadCache:
    """Thread-safe bounded LRU + short-TTL read cache for non-transactional balance reads."""

    def __init__(self, *, ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS, max_entries: int = 1024) -> None:
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._lock = Lock()
        self._entries: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.invalidations = 0

    @property
    def enabled(self) -> bool:
        return self.ttl_seconds > 0.0

    def get(self, wallet_id: str, *, now: float | None = None) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        current = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(wallet_id)
            if entry is None:
                self.misses += 1
                return None
            expires_at, value = entry
            if current >= expires_at:
                self._entries.pop(wallet_id, None)
                self.misses += 1
                return None
            self._entries.move_to_end(wallet_id)
            self.hits += 1
            return copy.deepcopy(value)

    def set(self, wallet_id: str, value: dict[str, Any], *, now: float | None = None) -> None:
        if not self.enabled:
            return
        current = time.monotonic() if now is None else now
        with self._lock:
            self._entries[wallet_id] = (current + self.ttl_seconds, copy.deepcopy(value))
            self._entries.move_to_end(wallet_id)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def invalidate(self, wallet_id: str) -> None:
        with self._lock:
            if wallet_id in self._entries:
                self._entries.pop(wallet_id, None)
                self.invalidations += 1

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "ttl_seconds": self.ttl_seconds,
                "entries": len(self._entries),
                "hits": self.hits,
                "misses": self.misses,
                "invalidations": self.invalidations,
            }


class IdempotencyStore(Protocol):
    """Atomic idempotency lock/replay store interface."""

    backend_name: str

    def acquire(
        self,
        key: str,
        request_hash: str,
        *,
        ttl_seconds: int = DEFAULT_IDEMPOTENCY_TTL_SECONDS,
    ) -> IdempotencyReservation: ...

    def complete(
        self,
        key: str,
        request_hash: str,
        status_code: int,
        response_body: dict[str, Any],
    ) -> None: ...

    def release(self, key: str, request_hash: str) -> None: ...


class InMemoryIdempotencyStore:
    """Thread-safe in-memory idempotency store mirroring DynamoDB conditional semantics."""

    backend_name = "memory"

    def __init__(self) -> None:
        self._lock = Lock()
        self._records: dict[str, dict[str, Any]] = {}

    def acquire(
        self,
        key: str,
        request_hash: str,
        *,
        ttl_seconds: int = DEFAULT_IDEMPOTENCY_TTL_SECONDS,
    ) -> IdempotencyReservation:
        now = int(time.time())
        with self._lock:
            existing = self._records.get(key)
            if existing is not None and existing["expires_at"] > now:
                if existing["request_hash"] != request_hash:
                    raise IdempotencyConflictError()
                if existing["state"] == "IN_PROGRESS":
                    raise IdempotencyInProgressError()
                return IdempotencyReservation(
                    is_replay=True,
                    status_code=int(existing["status_code"]),
                    response_body=copy.deepcopy(existing["response_body"]),
                )

            self._records[key] = {
                "idempotency_key": key,
                "request_hash": request_hash,
                "state": "IN_PROGRESS",
                "expires_at": now + int(ttl_seconds),
            }
            return IdempotencyReservation(is_replay=False)

    def complete(
        self,
        key: str,
        request_hash: str,
        status_code: int,
        response_body: dict[str, Any],
    ) -> None:
        with self._lock:
            existing = self._records.get(key)
            if existing is not None and existing["request_hash"] == request_hash:
                existing["state"] = "COMPLETED"
                existing["status_code"] = int(status_code)
                existing["response_body"] = copy.deepcopy(response_body)

    def release(self, key: str, request_hash: str) -> None:
        with self._lock:
            existing = self._records.get(key)
            if existing is not None and existing["request_hash"] == request_hash and existing["state"] == "IN_PROGRESS":
                self._records.pop(key, None)


class DynamoDBIdempotencyStore:
    """DynamoDB idempotency store using atomic conditional writes + TTL expiry."""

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
            raise ValueError("table_name is required for DynamoDBIdempotencyStore")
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
    def _is_conditional_check_failed(exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        if isinstance(response, dict):
            if response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return True
        return "ConditionalCheckFailedException" in type(exc).__name__ or "ConditionalCheckFailedException" in str(exc)

    def acquire(
        self,
        key: str,
        request_hash: str,
        *,
        ttl_seconds: int = DEFAULT_IDEMPOTENCY_TTL_SECONDS,
    ) -> IdempotencyReservation:
        client = self._get_client()
        now = int(time.time())
        expires_at = now + int(ttl_seconds)

        try:
            client.put_item(
                TableName=self.table_name,
                Item={
                    "idempotency_key": {"S": key},
                    "request_hash": {"S": request_hash},
                    "state": {"S": "IN_PROGRESS"},
                    "created_at": {"N": str(now)},
                    "expires_at": {"N": str(expires_at)},
                },
                ConditionExpression="attribute_not_exists(idempotency_key) OR expires_at < :now",
                ExpressionAttributeValues={":now": {"N": str(now)}},
            )
            return IdempotencyReservation(is_replay=False)
        except Exception as exc:
            if not self._is_conditional_check_failed(exc):
                raise IdempotencyStoreUnavailableError(f"DynamoDB idempotency PutItem failed: {exc}") from exc

        # Conditional write failed -> record already exists and is not expired; read strongly consistently.
        try:
            existing = client.get_item(
                TableName=self.table_name,
                Key={"idempotency_key": {"S": key}},
                ConsistentRead=True,
            ).get("Item")
        except Exception as exc:
            raise IdempotencyStoreUnavailableError(f"DynamoDB idempotency GetItem failed: {exc}") from exc

        if not existing:
            raise IdempotencyInProgressError()

        stored_hash = existing.get("request_hash", {}).get("S")
        if stored_hash != request_hash:
            raise IdempotencyConflictError()

        state = existing.get("state", {}).get("S")
        if state != "COMPLETED":
            raise IdempotencyInProgressError()

        status_code = int(existing["status_code"]["N"])
        response_body = json.loads(existing["response_body"]["S"])
        return IdempotencyReservation(
            is_replay=True,
            status_code=status_code,
            response_body=response_body,
        )

    def complete(
        self,
        key: str,
        request_hash: str,
        status_code: int,
        response_body: dict[str, Any],
    ) -> None:
        client = self._get_client()
        try:
            client.update_item(
                TableName=self.table_name,
                Key={"idempotency_key": {"S": key}},
                UpdateExpression="SET #st = :completed, status_code = :code, response_body = :body",
                ConditionExpression="request_hash = :hash",
                ExpressionAttributeNames={"#st": "state"},
                ExpressionAttributeValues={
                    ":completed": {"S": "COMPLETED"},
                    ":code": {"N": str(int(status_code))},
                    ":body": {"S": json.dumps(response_body, separators=(",", ":"))},
                    ":hash": {"S": request_hash},
                },
            )
        except Exception as exc:
            raise IdempotencyStoreUnavailableError(f"DynamoDB idempotency UpdateItem failed: {exc}") from exc

    def release(self, key: str, request_hash: str) -> None:
        client = self._get_client()
        try:
            client.delete_item(
                TableName=self.table_name,
                Key={"idempotency_key": {"S": key}},
                ConditionExpression="request_hash = :hash AND #st = :in_progress",
                ExpressionAttributeNames={"#st": "state"},
                ExpressionAttributeValues={
                    ":hash": {"S": request_hash},
                    ":in_progress": {"S": "IN_PROGRESS"},
                },
            )
        except Exception:
            # Best-effort cleanup of failed transient attempts; TTL acts as final safety net.
            pass


def build_wallet_cache_from_env() -> WalletReadCache:
    """Create the bounded short-TTL wallet read cache from environment configuration."""
    raw_ttl = os.getenv("WALLET_CACHE_TTL_SECONDS", str(DEFAULT_CACHE_TTL_SECONDS)).strip()
    try:
        ttl = float(raw_ttl)
    except ValueError:
        ttl = DEFAULT_CACHE_TTL_SECONDS
    return WalletReadCache(ttl_seconds=ttl)


def build_idempotency_store_from_env() -> IdempotencyStore:
    """Create the idempotency store (DynamoDB when IDEMPOTENCY_TABLE_NAME is set, else memory)."""
    backend = os.getenv("IDEMPOTENCY_STORE_BACKEND", "").strip().lower()
    table_name = os.getenv("IDEMPOTENCY_TABLE_NAME", "").strip()

    if backend == "memory":
        return InMemoryIdempotencyStore()
    if backend == "dynamodb" or table_name:
        if not table_name:
            raise ValueError("IDEMPOTENCY_TABLE_NAME must be set when IDEMPOTENCY_STORE_BACKEND=dynamodb")
        return DynamoDBIdempotencyStore(table_name=table_name)
    return InMemoryIdempotencyStore()
