"""Unit tests for the NovaPay wallet API, domain rules, and Lambda adapter."""

import base64
import json
import os
import unittest
from unittest.mock import patch

import app as root_app_module
import services.wallet_api as wallet_api_pkg
from app import app, lambda_handler
from scripts.seed_dynamodb import ensure_idempotency_table, ensure_wallet_table, seed_wallets
from services.wallet_api.app import set_idempotency_store, set_wallet_cache, set_wallet_store
from services.wallet_api.cache_idempotency import (
    DynamoDBIdempotencyStore,
    IdempotencyConflictError,
    IdempotencyInProgressError,
    InMemoryIdempotencyStore,
    WalletReadCache,
)
from services.wallet_api.domain import (
    DomainValidationError,
    USSD_SINGLE_TX_CAP_KOBO,
    calculate_nibss_nip_fee_kobo,
    evaluate_debit_eligibility,
    format_ngn,
    get_kyc_policy,
    sanitize_wallet_view,
    validate_kobo_amount,
    validate_wallet_id,
)
from services.wallet_api.repository import (
    DynamoDBWalletStore,
    InMemoryWalletStore,
    InsufficientBalanceError,
    StoreUnavailableError,
    build_wallet_store_from_env,
)


class FakeDynamoDBClient:
    """In-memory stub mirroring boto3's low-level DynamoDB client API for unit tests."""

    def __init__(self, *, fail_get: bool = False, table_status: str = "ACTIVE", table_exists: bool = True):
        self.fail_get = fail_get
        self.table_status = table_status
        self.table_exists = table_exists
        self.items: dict[str, dict[str, dict[str, str]]] = {}
        self.last_get_kwargs: dict | None = None
        self.last_put_kwargs: dict | None = None
        self.last_update_kwargs: dict | None = None
        self.created_tables: list[dict] = []
        self.ttl_updates: list[dict] = []

    def create_table(self, **kwargs):
        self.created_tables.append(kwargs)
        self.table_exists = True
        self.table_status = "ACTIVE"
        return {"TableDescription": {"TableName": kwargs["TableName"], "TableStatus": "ACTIVE"}}

    def update_time_to_live(self, **kwargs):
        self.ttl_updates.append(kwargs)
        return {"TimeToLiveSpecification": kwargs["TimeToLiveSpecification"]}

    def describe_table(self, **kwargs):
        if not self.table_exists:
            raise RuntimeError("ResourceNotFoundException")
        return {"Table": {"TableName": kwargs["TableName"], "TableStatus": self.table_status}}

    def put_item(self, **kwargs):
        self.last_put_kwargs = kwargs
        item = kwargs["Item"]
        key_attr = "wallet_id" if "wallet_id" in item else "idempotency_key"
        key = item[key_attr]["S"]
        condition = kwargs.get("ConditionExpression", "")
        if "attribute_not_exists(idempotency_key)" in condition and key in self.items:
            now_val = int(kwargs["ExpressionAttributeValues"][":now"]["N"])
            existing_exp = int(self.items[key]["expires_at"]["N"])
            if existing_exp >= now_val:
                raise RuntimeError("ConditionalCheckFailedException")
        self.items[key] = item
        return {}

    def get_item(self, **kwargs):
        self.last_get_kwargs = kwargs
        if self.fail_get:
            raise RuntimeError("ProvisionedThroughputExceededException")
        key_map = kwargs["Key"]
        key = key_map["wallet_id"]["S"] if "wallet_id" in key_map else key_map["idempotency_key"]["S"]
        item = self.items.get(key)
        return {"Item": item} if item is not None else {}

    def update_item(self, **kwargs):
        self.last_update_kwargs = kwargs
        key_map = kwargs["Key"]
        if "wallet_id" in key_map:
            key = key_map["wallet_id"]["S"]
            item = self.items.get(key)
            amt = int(kwargs["ExpressionAttributeValues"][":amt"]["N"])
            if item is None or item.get("status", {}).get("S") != "active" or int(item["balance_kobo"]["N"]) < amt:
                raise RuntimeError("ConditionalCheckFailedException")
            item["balance_kobo"] = {"N": str(int(item["balance_kobo"]["N"]) - amt)}
            item["updated_at"] = kwargs["ExpressionAttributeValues"][":now"]
            return {"Attributes": item}

        key = key_map["idempotency_key"]["S"]
        item = self.items[key]
        vals = kwargs["ExpressionAttributeValues"]
        if item["request_hash"]["S"] != vals[":hash"]["S"]:
            raise RuntimeError("ConditionalCheckFailedException")
        item["state"] = vals[":completed"]
        item["status_code"] = vals[":code"]
        item["response_body"] = vals[":body"]
        return {"Attributes": item}

    def delete_item(self, **kwargs):
        key = kwargs["Key"]["idempotency_key"]["S"]
        self.items.pop(key, None)
        return {}


class NovaPayApiTests(unittest.TestCase):
    def setUp(self):
        set_wallet_store(InMemoryWalletStore())
        set_wallet_cache(WalletReadCache(ttl_seconds=5.0))
        set_idempotency_store(InMemoryIdempotencyStore())
        self.client = app.test_client()

    def tearDown(self):
        set_wallet_store(None)
        set_wallet_cache(None)
        set_idempotency_store(None)

    def test_explicit_package_reexports(self):
        self.assertIs(root_app_module.app, wallet_api_pkg.app)
        self.assertIs(root_app_module.lambda_handler, wallet_api_pkg.lambda_handler)
        self.assertIn("lambda_handler", root_app_module.__all__)
        self.assertIn("lambda_handler", wallet_api_pkg.__all__)

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "healthy")

    def test_ready(self):
        response = self.client.get("/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "ready")

    def test_version(self):
        response = self.client.get("/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["service"], "novapay-wallet")

    def test_wallet_uses_kobo_and_exposes_kyc_limits(self):
        response = self.client.get("/wallets/demo-001")
        self.assertEqual(response.status_code, 200)
        payload = response.json
        self.assertEqual(payload["currency"], "NGN")
        self.assertIsInstance(payload["balance_kobo"], int)
        self.assertEqual(payload["balance_kobo"], 1250000)
        self.assertEqual(payload["balance_display"], "NGN 12,500.00")
        self.assertEqual(payload["kyc_tier"], 2)
        self.assertEqual(payload["status"], "active")
        self.assertEqual(payload["limits"]["single_transfer_limit_kobo"], 20_000_000)

    def test_missing_wallet_is_not_found(self):
        response = self.client.get("/wallets/missing")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json["error"], "wallet_not_found")

    def test_malformed_wallet_id_returns_bad_request(self):
        for bad_id in ("ab", "DEMO-001", "demo$bad", "a" * 40):
            response = self.client.get(f"/wallets/{bad_id}")
            self.assertEqual(response.status_code, 400, f"Expected 400 for {bad_id!r}")
            self.assertEqual(response.json["error"], "invalid_wallet_id")

    def test_metrics_are_prometheus_compatible(self):
        response = self.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.assertIn("novapay_http_requests_total", response.text)

    def test_lambda_handler_returns_api_gateway_response(self):
        response = lambda_handler(
            {"rawPath": "/wallets/demo-001", "requestContext": {"http": {"method": "GET"}}},
            None,
        )
        self.assertEqual(response["statusCode"], 200)
        body = json.loads(response["body"])
        self.assertEqual(body["balance_kobo"], 1250000)
        self.assertEqual(body["balance_display"], "NGN 12,500.00")

    def test_lambda_handler_rejects_path_traversal_wallet_id(self):
        response = lambda_handler(
            {"rawPath": "/wallets/demo-001/extra", "requestContext": {"http": {"method": "GET"}}},
            None,
        )
        self.assertEqual(response["statusCode"], 404)
        self.assertEqual(json.loads(response["body"])["error"], "not_found")


class NigerianFintechDomainTests(unittest.TestCase):
    def test_kobo_validation_rejects_floats_booleans_and_non_positive(self):
        self.assertEqual(validate_kobo_amount(100), 100)
        self.assertEqual(validate_kobo_amount(0, allow_zero=True), 0)

        for invalid in (12.50, True, False, "100", None, 0, -500):
            with self.assertRaises(DomainValidationError) as ctx:
                validate_kobo_amount(invalid)
            self.assertEqual(ctx.exception.code, "invalid_amount_kobo")

    def test_format_ngn_uses_exact_integer_math(self):
        self.assertEqual(format_ngn(0), "NGN 0.00")
        self.assertEqual(format_ngn(87500), "NGN 875.00")
        self.assertEqual(format_ngn(1250000), "NGN 12,500.00")
        self.assertEqual(format_ngn(105), "NGN 1.05")
        self.assertEqual(format_ngn(-50050), "-NGN 500.50")

    def test_wallet_id_validation(self):
        self.assertEqual(validate_wallet_id("demo-001"), "demo-001")
        self.assertEqual(validate_wallet_id("acct_ngn_09"), "acct_ngn_09")
        for bad in ("", "a", "-leading-dash", "UpperCase", "demo/001", "../etc/passwd"):
            with self.assertRaises(DomainValidationError) as ctx:
                validate_wallet_id(bad)
            self.assertEqual(ctx.exception.code, "invalid_wallet_id")

    def test_kyc_tier_policies_match_cbn_ceilings(self):
        t1 = get_kyc_policy(1)
        t2 = get_kyc_policy(2)
        t3 = get_kyc_policy(3)
        self.assertLess(t1.single_transfer_limit_kobo, t2.single_transfer_limit_kobo)
        self.assertLess(t2.single_transfer_limit_kobo, t3.single_transfer_limit_kobo)
        self.assertIsNone(t3.max_balance_kobo)

        for bad_tier in (0, 4, "1", True):
            with self.assertRaises(DomainValidationError) as ctx:
                get_kyc_policy(bad_tier)
            self.assertEqual(ctx.exception.code, "invalid_kyc_tier")

    def test_nibss_nip_tiered_fees_and_emtl(self):
        # <= NGN 5,000 -> NGN 10
        self.assertEqual(calculate_nibss_nip_fee_kobo(500_000), 1_000)
        # NGN 5,000.01 - 50,000 -> NGN 25
        self.assertEqual(calculate_nibss_nip_fee_kobo(500_001), 2_500)
        self.assertEqual(calculate_nibss_nip_fee_kobo(5_000_000), 2_500)
        # > NGN 50,000 -> NGN 50
        self.assertEqual(calculate_nibss_nip_fee_kobo(5_000_001), 5_000)
        # EMTL (NGN 50) applies only at >= NGN 10,000
        self.assertEqual(calculate_nibss_nip_fee_kobo(999_999, include_emtl=True), 2_500)
        self.assertEqual(calculate_nibss_nip_fee_kobo(1_000_000, include_emtl=True), 7_500)

    def test_debit_eligibility_enforces_nip_fee_plus_principal(self):
        wallet = {"id": "demo-001", "currency": "NGN", "balance_kobo": 500_500, "kyc_tier": 2, "status": "active"}
        # Principal 500,000 kobo + NIP fee 1,000 kobo = 501,000 kobo > 500,500 kobo balance
        with self.assertRaises(DomainValidationError) as ctx:
            evaluate_debit_eligibility(wallet, 500_000, channel="nibss_nip")
        self.assertEqual(ctx.exception.code, "insufficient_funds")

        # Internal transfer has 0 NIP fee so 500,000 kobo succeeds
        result = evaluate_debit_eligibility(wallet, 500_000, channel="internal")
        self.assertTrue(result["eligible"])
        self.assertEqual(result["fee_kobo"], 0)
        self.assertEqual(result["remaining_balance_kobo"], 500)

    def test_debit_eligibility_enforces_kyc_single_and_daily_limits(self):
        tier1_wallet = {
            "id": "demo-002",
            "currency": "NGN",
            "balance_kobo": 50_000_000,
            "kyc_tier": 1,
            "status": "active",
        }
        # Exceeds Tier 1 single transfer limit (NGN 50,000)
        with self.assertRaises(DomainValidationError) as ctx:
            evaluate_debit_eligibility(tier1_wallet, 5_000_001)
        self.assertEqual(ctx.exception.code, "kyc_single_limit_exceeded")

        # Within single limit, but pushes daily cumulative spend over NGN 300,000
        with self.assertRaises(DomainValidationError) as ctx:
            evaluate_debit_eligibility(tier1_wallet, 2_000_000, daily_spent_kobo=29_000_000)
        self.assertEqual(ctx.exception.code, "kyc_daily_limit_exceeded")

    def test_ussd_channel_enforces_per_transaction_cap(self):
        tier3_wallet = {
            "id": "demo-009",
            "currency": "NGN",
            "balance_kobo": 100_000_000,
            "kyc_tier": 3,
            "status": "active",
        }
        with self.assertRaises(DomainValidationError) as ctx:
            evaluate_debit_eligibility(tier3_wallet, USSD_SINGLE_TX_CAP_KOBO + 1, channel="ussd")
        self.assertEqual(ctx.exception.code, "ussd_channel_limit_exceeded")

        ok = evaluate_debit_eligibility(tier3_wallet, USSD_SINGLE_TX_CAP_KOBO, channel="ussd")
        self.assertTrue(ok["eligible"])

    def test_cbn_post_no_debit_and_frozen_wallets_block_debits(self):
        pnd_wallet = {
            "id": "demo-003",
            "currency": "NGN",
            "balance_kobo": 500_000,
            "kyc_tier": 1,
            "status": "pnd",
        }
        with self.assertRaises(DomainValidationError) as ctx:
            evaluate_debit_eligibility(pnd_wallet, 10_000)
        self.assertEqual(ctx.exception.code, "wallet_post_no_debit")

        frozen_wallet = {**pnd_wallet, "status": "frozen"}
        with self.assertRaises(DomainValidationError) as ctx:
            evaluate_debit_eligibility(frozen_wallet, 10_000)
        self.assertEqual(ctx.exception.code, "wallet_frozen")

    def test_ndpa_pii_minimization_strips_sensitive_fields(self):
        raw_record = {
            "id": "demo-001",
            "currency": "NGN",
            "balance_kobo": 1250000,
            "kyc_tier": 2,
            "status": "active",
            "bvn": "22200000000",
            "nin": "11100000000",
            "phone_number": "+2348000000000",
        }
        view = sanitize_wallet_view(raw_record)
        self.assertNotIn("bvn", view)
        self.assertNotIn("nin", view)
        self.assertNotIn("phone_number", view)
        self.assertEqual(view["id"], "demo-001")
        self.assertEqual(view["balance_display"], "NGN 12,500.00")


class DynamoDBRepositoryTests(unittest.TestCase):
    def setUp(self):
        set_wallet_cache(WalletReadCache(ttl_seconds=0.0))
        set_idempotency_store(InMemoryIdempotencyStore())

    def tearDown(self):
        set_wallet_store(None)
        set_wallet_cache(None)
        set_idempotency_store(None)

    def test_dynamodb_store_uses_strongly_consistent_reads_and_exact_kobo(self):
        fake_client = FakeDynamoDBClient()
        store = DynamoDBWalletStore("novapay-wallets", client=fake_client)
        store.put_wallet(
            {
                "id": "demo-001",
                "currency": "NGN",
                "balance_kobo": 1_250_000,
                "kyc_tier": 2,
                "status": "active",
            }
        )

        record = store.get_wallet("demo-001")
        self.assertIsNotNone(record)
        self.assertEqual(record["balance_kobo"], 1_250_000)
        self.assertIsInstance(record["balance_kobo"], int)
        self.assertTrue(fake_client.last_get_kwargs["ConsistentRead"])
        self.assertEqual(fake_client.last_get_kwargs["TableName"], "novapay-wallets")

    def test_ready_endpoint_reflects_live_dynamodb_table_health_in_flask_and_lambda(self):
        fake_client = FakeDynamoDBClient(table_status="ACTIVE")
        set_wallet_store(DynamoDBWalletStore("novapay-wallets", client=fake_client))
        client = app.test_client()

        resp = client.get("/ready")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json["status"], "ready")
        self.assertEqual(resp.json["dependencies"]["wallet_store"]["backend"], "dynamodb")
        self.assertEqual(resp.json["dependencies"]["wallet_store"]["table_status"], "ACTIVE")

        # Simulate DynamoDB table outage / unreachable endpoint -> must fail closed with 503
        fake_client.table_exists = False
        unhealthy_flask = client.get("/ready")
        self.assertEqual(unhealthy_flask.status_code, 503)
        self.assertEqual(unhealthy_flask.json["status"], "not_ready")

        unhealthy_lambda = lambda_handler(
            {"rawPath": "/ready", "requestContext": {"http": {"method": "GET"}}},
            None,
        )
        self.assertEqual(unhealthy_lambda["statusCode"], 503)
        self.assertEqual(json.loads(unhealthy_lambda["body"])["status"], "not_ready")

    def test_dynamodb_outage_returns_503_instead_of_404(self):
        fake_client = FakeDynamoDBClient(fail_get=True)
        set_wallet_store(DynamoDBWalletStore("novapay-wallets", client=fake_client))
        client = app.test_client()

        resp = client.get("/wallets/demo-001")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json["error"], "datastore_unavailable")

        with self.assertRaises(StoreUnavailableError):
            DynamoDBWalletStore("novapay-wallets", client=fake_client).get_wallet("demo-001")

    def test_env_store_factory_selects_dynamodb_when_table_name_configured(self):
        with patch.dict(
            os.environ,
            {"WALLET_TABLE_NAME": "novapay-staging-wallets", "DYNAMODB_ENDPOINT_URL": "http://localhost:4566"},
            clear=False,
        ):
            os.environ.pop("WALLET_STORE_BACKEND", None)
            store = build_wallet_store_from_env()
            self.assertIsInstance(store, DynamoDBWalletStore)
            self.assertEqual(store.table_name, "novapay-staging-wallets")
            self.assertEqual(store.endpoint_url, "http://localhost:4566")

        with patch.dict(os.environ, {"WALLET_STORE_BACKEND": "memory"}, clear=False):
            store = build_wallet_store_from_env()
            self.assertIsInstance(store, InMemoryWalletStore)

    def test_seed_script_bootstraps_missing_table_and_seeds_synthetic_wallets(self):
        fake_client = FakeDynamoDBClient(table_exists=False)
        status = ensure_wallet_table(fake_client, "novapay-wallets")
        self.assertEqual(status, "ACTIVE")
        self.assertEqual(len(fake_client.created_tables), 1)
        self.assertTrue(fake_client.created_tables[0]["SSESpecification"]["Enabled"])

        store = DynamoDBWalletStore("novapay-wallets", client=fake_client)
        seeded = seed_wallets(store)
        self.assertEqual(len(seeded), 3)
        fetched = store.get_wallet("demo-001")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["balance_kobo"], 1_250_000)


class CacheAndIdempotencyTests(unittest.TestCase):
    def setUp(self):
        set_wallet_store(InMemoryWalletStore())
        set_wallet_cache(WalletReadCache(ttl_seconds=5.0))
        set_idempotency_store(InMemoryIdempotencyStore())
        self.client = app.test_client()

    def tearDown(self):
        set_wallet_store(None)
        set_wallet_cache(None)
        set_idempotency_store(None)

    def test_short_ttl_cache_hits_on_repeat_reads_and_bypasses_when_consistent_requested(self):
        r1 = self.client.get("/wallets/demo-001")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.headers["X-Cache"], "MISS")

        r2 = self.client.get("/wallets/demo-001")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.headers["X-Cache"], "HIT")

        r3 = self.client.get("/wallets/demo-001?consistent=true")
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.headers["X-Cache"], "BYPASS")

    def test_cache_expires_after_ttl(self):
        cache = WalletReadCache(ttl_seconds=5.0)
        cache.set("demo-001", {"id": "demo-001", "balance_kobo": 100}, now=10.0)
        self.assertIsNotNone(cache.get("demo-001", now=14.9))
        self.assertIsNone(cache.get("demo-001", now=15.0))

    def test_idempotent_debit_prevents_double_charge_and_invalidates_balance_cache(self):
        # Warm read cache first
        warm = self.client.get("/wallets/demo-001")
        self.assertEqual(warm.json["balance_kobo"], 1_250_000)
        self.assertEqual(warm.headers["X-Cache"], "MISS")

        headers = {"Idempotency-Key": "nip-transfer-2026-0001"}
        body = {"amount_kobo": 100_000, "channel": "nibss_nip", "reference": "NIP-REF-01"}

        # First call debits 100,000 kobo + 1,000 kobo NIP fee = 101,000 kobo -> 1,149,000 remaining
        first = self.client.post("/wallets/demo-001/debits", json=body, headers=headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["X-Idempotent-Replay"], "false")
        self.assertEqual(first.json["debit"]["fee_kobo"], 1_000)
        self.assertEqual(first.json["wallet"]["balance_kobo"], 1_149_000)

        # Balance cache was invalidated immediately -> next GET must NOT serve stale 1,250,000!
        fresh = self.client.get("/wallets/demo-001")
        self.assertEqual(fresh.headers["X-Cache"], "MISS")
        self.assertEqual(fresh.json["balance_kobo"], 1_149_000)

        # Network retry with identical Idempotency-Key & body replays response WITHOUT debiting again
        retry = self.client.post("/wallets/demo-001/debits", json=body, headers=headers)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.headers["X-Idempotent-Replay"], "true")
        self.assertEqual(retry.json["wallet"]["balance_kobo"], 1_149_000)

        # Confirm ledger balance stayed at 1,149,000 (not 1,048,000!)
        after_retry = self.client.get("/wallets/demo-001?consistent=true")
        self.assertEqual(after_retry.json["balance_kobo"], 1_149_000)

    def test_idempotency_key_reuse_with_different_amount_returns_409_conflict(self):
        headers = {"Idempotency-Key": "ussd-894-retry-0002"}
        r1 = self.client.post("/wallets/demo-001/debits", json={"amount_kobo": 50_000, "channel": "ussd"}, headers=headers)
        self.assertEqual(r1.status_code, 200)

        r2 = self.client.post("/wallets/demo-001/debits", json={"amount_kobo": 90_000, "channel": "ussd"}, headers=headers)
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(r2.json["error"], "idempotency_key_conflict")

    def test_missing_idempotency_key_and_pnd_wallet_rejection(self):
        missing_key = self.client.post("/wallets/demo-001/debits", json={"amount_kobo": 10_000})
        self.assertEqual(missing_key.status_code, 400)
        self.assertEqual(missing_key.json["error"], "invalid_idempotency_key")

        pnd = self.client.post(
            "/wallets/demo-003/debits",
            json={"amount_kobo": 10_000},
            headers={"Idempotency-Key": "pnd-attempt-0001"},
        )
        self.assertEqual(pnd.status_code, 422)
        self.assertEqual(pnd.json["error"], "wallet_post_no_debit")

    def test_dynamodb_idempotency_conditional_write_ttl_and_atomic_debit(self):
        fake_idem_client = FakeDynamoDBClient(table_exists=False)
        ensure_idempotency_table(fake_idem_client, "novapay-idempotency")
        self.assertEqual(fake_idem_client.ttl_updates[0]["TimeToLiveSpecification"]["AttributeName"], "expires_at")

        idem_store = DynamoDBIdempotencyStore("novapay-idempotency", client=fake_idem_client)
        res = idem_store.acquire("nip-key-12345678", "hash-abc")
        self.assertFalse(res.is_replay)
        self.assertIn("attribute_not_exists(idempotency_key)", fake_idem_client.last_put_kwargs["ConditionExpression"])

        # Concurrent duplicate while IN_PROGRESS -> 409 IdempotencyInProgressError
        with self.assertRaises(IdempotencyInProgressError):
            idem_store.acquire("nip-key-12345678", "hash-abc")

        # Complete and replay
        idem_store.complete("nip-key-12345678", "hash-abc", 200, {"status": "debited"})
        replay = idem_store.acquire("nip-key-12345678", "hash-abc")
        self.assertTrue(replay.is_replay)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.response_body["status"], "debited")

        # Different payload hash -> IdempotencyConflictError
        with self.assertRaises(IdempotencyConflictError):
            idem_store.acquire("nip-key-12345678", "hash-DIFFERENT")

        # Verify atomic DynamoDB conditional debit rejects overdraft races
        fake_wallet_client = FakeDynamoDBClient()
        wallet_store = DynamoDBWalletStore("novapay-wallets", client=fake_wallet_client)
        wallet_store.put_wallet(
            {"id": "demo-001", "currency": "NGN", "balance_kobo": 50_000, "kyc_tier": 2, "status": "active"}
        )
        updated = wallet_store.debit_wallet("demo-001", 30_000)
        self.assertEqual(updated["balance_kobo"], 20_000)
        self.assertIn("balance_kobo >= :amt", fake_wallet_client.last_update_kwargs["ConditionExpression"])

        with self.assertRaises(InsufficientBalanceError):
            wallet_store.debit_wallet("demo-001", 25_000)


class CorsSecurityTests(unittest.TestCase):
    def setUp(self):
        set_wallet_store(InMemoryWalletStore())
        set_wallet_cache(WalletReadCache(ttl_seconds=5.0))
        set_idempotency_store(InMemoryIdempotencyStore())
        self.client = app.test_client()

    def tearDown(self):
        set_wallet_store(None)
        set_wallet_cache(None)
        set_idempotency_store(None)

    def test_allowlisted_local_origin_receives_cors_headers_and_preflight_204(self):
        with patch.dict(os.environ, {"APP_ENV": "development"}, clear=False):
            os.environ.pop("CORS_ALLOWED_ORIGINS", None)
            preflight = self.client.options(
                "/wallets/demo-001/debits",
                headers={"Origin": "http://localhost:3000"},
            )
            self.assertEqual(preflight.status_code, 204)
            self.assertEqual(preflight.headers["Access-Control-Allow-Origin"], "http://localhost:3000")
            self.assertIn("Idempotency-Key", preflight.headers["Access-Control-Allow-Headers"])
            self.assertEqual(preflight.headers["Vary"], "Origin")

            get_resp = self.client.get("/wallets/demo-001", headers={"Origin": "http://localhost:3000"})
            self.assertEqual(get_resp.status_code, 200)
            self.assertEqual(get_resp.headers["Access-Control-Allow-Origin"], "http://localhost:3000")
            self.assertIn("X-Cache", get_resp.headers["Access-Control-Expose-Headers"])

    def test_untrusted_and_null_origins_are_blocked(self):
        with patch.dict(os.environ, {"APP_ENV": "development"}, clear=False):
            os.environ.pop("CORS_ALLOWED_ORIGINS", None)
            for bad_origin in ("https://evil.example", "null"):
                preflight = self.client.options("/wallets/demo-001", headers={"Origin": bad_origin})
                self.assertEqual(preflight.status_code, 403)
                self.assertNotIn("Access-Control-Allow-Origin", preflight.headers)

                get_resp = self.client.get("/wallets/demo-001", headers={"Origin": bad_origin})
                self.assertEqual(get_resp.status_code, 200)
                self.assertNotIn("Access-Control-Allow-Origin", get_resp.headers)
                self.assertEqual(get_resp.headers["Vary"], "Origin")

    def test_production_cors_fails_closed_and_rejects_wildcard(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "CORS_ALLOWED_ORIGINS": "*"}, clear=False):
            resp = self.client.get("/wallets/demo-001", headers={"Origin": "http://localhost:3000"})
            self.assertNotIn("Access-Control-Allow-Origin", resp.headers)

        with patch.dict(
            os.environ,
            {"APP_ENV": "production", "CORS_ALLOWED_ORIGINS": "https://app.novapay.ng,*"},
            clear=False,
        ):
            allowed = self.client.get("/wallets/demo-001", headers={"Origin": "https://app.novapay.ng"})
            self.assertEqual(allowed.headers["Access-Control-Allow-Origin"], "https://app.novapay.ng")

            denied = self.client.get("/wallets/demo-001", headers={"Origin": "http://localhost:3000"})
            self.assertNotIn("Access-Control-Allow-Origin", denied.headers)


class ApiGatewayContractParityTests(unittest.TestCase):
    def setUp(self):
        set_wallet_store(InMemoryWalletStore())
        set_wallet_cache(WalletReadCache(ttl_seconds=5.0))
        set_idempotency_store(InMemoryIdempotencyStore())

    def tearDown(self):
        set_wallet_store(None)
        set_wallet_cache(None)
        set_idempotency_store(None)

    def test_rest_api_v1_event_supports_get_post_stage_prefix_and_base64(self):
        # REST API v1 GET with stage prefix and queryStringParameters
        get_event = {
            "httpMethod": "GET",
            "path": "/Prod/wallets/demo-001",
            "queryStringParameters": {"consistent": "true"},
            "headers": {"Origin": "http://localhost:3000"},
            "requestContext": {"stage": "Prod", "requestId": "apigw-v1-req-001"},
        }
        get_resp = lambda_handler(get_event, None)
        self.assertEqual(get_resp["statusCode"], 200)
        self.assertEqual(get_resp["headers"]["X-Request-Id"], "apigw-v1-req-001")
        self.assertEqual(get_resp["headers"]["X-Cache"], "BYPASS")
        self.assertEqual(get_resp["headers"]["Cache-Control"], "no-store")
        self.assertEqual(get_resp["headers"]["X-Content-Type-Options"], "nosniff")
        self.assertEqual(get_resp["headers"]["Access-Control-Allow-Origin"], "http://localhost:3000")

        # REST API v1 POST debit (previously broken because lambda_handler defaulted to GET!)
        raw_json = json.dumps({"amount_kobo": 50_000, "channel": "nibss_nip"}).encode("utf-8")
        post_event = {
            "httpMethod": "POST",
            "path": "/Prod/wallets/demo-001/debits",
            "headers": {
                "Content-Type": "application/json",
                "Idempotency-Key": "apigw-v1-debit-0001",
            },
            "body": base64.b64encode(raw_json).decode("ascii"),
            "isBase64Encoded": True,
            "requestContext": {"stage": "Prod", "requestId": "apigw-v1-req-002"},
        }
        post_resp = lambda_handler(post_event, None)
        self.assertEqual(post_resp["statusCode"], 200)
        self.assertEqual(post_resp["headers"]["X-Idempotent-Replay"], "false")
        payload = json.loads(post_resp["body"])
        self.assertEqual(payload["status"], "debited")
        self.assertEqual(payload["wallet"]["balance_kobo"], 1_199_000)

    def test_http_api_v2_event_and_metrics_and_structured_log_parity(self):
        with self.assertLogs("novapay", level="INFO") as captured:
            resp = lambda_handler(
                {
                    "version": "2.0",
                    "rawPath": "/wallets/demo-002",
                    "rawQueryString": "consistent=true",
                    "headers": {"x-request-id": "http-v2-trace-99"},
                    "requestContext": {"http": {"method": "GET"}, "requestId": "ignored-when-header-present"},
                },
                None,
            )
        self.assertEqual(resp["statusCode"], 200)
        self.assertEqual(resp["headers"]["X-Request-Id"], "http-v2-trace-99")

        # Verify structured JSON log includes runtime="lambda", request_id, and duration_ms
        log_record = json.loads(captured.output[-1].split(":", 2)[-1])
        self.assertEqual(log_record["event"], "http_request")
        self.assertEqual(log_record["runtime"], "lambda")
        self.assertEqual(log_record["request_id"], "http-v2-trace-99")
        self.assertIn("duration_ms", log_record)

        # Verify /metrics works identically through lambda_handler
        metrics_resp = lambda_handler(
            {"httpMethod": "GET", "path": "/metrics", "requestContext": {"requestId": "metrics-req"}},
            None,
        )
        self.assertEqual(metrics_resp["statusCode"], 200)
        self.assertIn("text/plain", metrics_resp["headers"]["Content-Type"])
        self.assertIn("novapay_http_requests_total", metrics_resp["body"])
        self.assertIn("novapay_wallet_cache_hits_total", metrics_resp["body"])

    def test_missing_http_method_fails_closed_instead_of_defaulting_to_get(self):
        resp = lambda_handler({"path": "/wallets/demo-001"}, None)
        self.assertEqual(resp["statusCode"], 400)
        self.assertEqual(json.loads(resp["body"])["error"], "invalid_api_gateway_event")


if __name__ == "__main__":
    unittest.main()
