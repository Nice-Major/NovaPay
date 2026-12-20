"""NovaPay wallet service.

This Flask application exposes the HTTP endpoints used by local testing and by the
SAM/AWS Lambda deployment path. The wallet records intentionally use synthetic NGN
values in kobo to demonstrate API behaviour without storing real customer data.
"""

import base64
import json
import logging
import os
import time
from threading import Lock
from urllib.parse import urlencode

from flask import Flask, Response, g, jsonify, request

from .cache_idempotency import (
    IdempotencyError,
    IdempotencyStore,
    WalletReadCache,
    build_idempotency_store_from_env,
    build_wallet_cache_from_env,
    compute_request_fingerprint,
    validate_idempotency_key,
)
from .domain import (
    DomainValidationError,
    evaluate_debit_eligibility,
    sanitize_wallet_view,
    validate_wallet_id,
)
from .repository import (
    InsufficientBalanceError,
    StoreUnavailableError,
    WalletStore,
    build_wallet_store_from_env,
)

app = Flask(__name__)

# Structured logging keeps local debugging and cloud log correlation predictable.
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(message)s")
logger = logging.getLogger("novapay")

# Process-level metrics are tracked in-memory so the service can expose Prometheus-style
# counters without introducing external dependencies or persistence for the POC.
metrics_lock = Lock()
request_count = 0
error_count = 0
started_at = time.time()

# Strict CORS defaults: allow known local dev servers in development, fail closed in prod/staging.
DEFAULT_DEV_CORS_ORIGINS = frozenset(
    {
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
    }
)
CORS_ALLOWED_METHODS = "GET, POST, OPTIONS"
CORS_ALLOWED_HEADERS = "Content-Type, Idempotency-Key, X-Request-Id, Authorization"
CORS_EXPOSED_HEADERS = "X-Request-Id, X-Cache, X-Idempotent-Replay, Idempotency-Key"


def get_allowed_cors_origins() -> frozenset[str]:
    """Return strict allowlisted browser origins (never wildcard '*' or 'null')."""
    env_name = os.getenv("APP_ENV", "development").strip().lower()
    configured = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
    if configured:
        origins = {
            origin.strip().rstrip("/")
            for origin in configured.split(",")
            if origin.strip() and origin.strip() not in {"*", "null"}
        }
        return frozenset(origins)
    if env_name in {"production", "prod", "staging"}:
        return frozenset()
    return DEFAULT_DEV_CORS_ORIGINS


def build_cors_headers(origin: str | None) -> dict[str, str]:
    """Build strict allowlist CORS headers; never reflects untrusted origins or wildcards."""
    if not origin:
        return {}
    normalized = origin.strip().rstrip("/")
    headers: dict[str, str] = {"Vary": "Origin"}
    if normalized in get_allowed_cors_origins():
        headers["Access-Control-Allow-Origin"] = normalized
        headers["Access-Control-Allow-Methods"] = CORS_ALLOWED_METHODS
        headers["Access-Control-Allow-Headers"] = CORS_ALLOWED_HEADERS
        headers["Access-Control-Expose-Headers"] = CORS_EXPOSED_HEADERS
        headers["Access-Control-Max-Age"] = "600"
    return headers


# Active datastore, short-TTL read cache, and atomic idempotency store singletons.
_wallet_store: WalletStore | None = None
_wallet_cache: WalletReadCache | None = None
_idempotency_store: IdempotencyStore | None = None


def get_wallet_store() -> WalletStore:
    """Return the configured WalletStore singleton, initializing lazily from env."""
    global _wallet_store
    if _wallet_store is None:
        _wallet_store = build_wallet_store_from_env()
    return _wallet_store


def set_wallet_store(store: WalletStore | None) -> None:
    """Override the active WalletStore (used by tests and custom runtime wiring)."""
    global _wallet_store
    _wallet_store = store


def get_wallet_cache() -> WalletReadCache:
    """Return the short-TTL read cache singleton for non-transactional balance reads."""
    global _wallet_cache
    if _wallet_cache is None:
        _wallet_cache = build_wallet_cache_from_env()
    return _wallet_cache


def set_wallet_cache(cache: WalletReadCache | None) -> None:
    """Override the active WalletReadCache (used by tests)."""
    global _wallet_cache
    _wallet_cache = cache


def get_idempotency_store() -> IdempotencyStore:
    """Return the configured IdempotencyStore singleton."""
    global _idempotency_store
    if _idempotency_store is None:
        _idempotency_store = build_idempotency_store_from_env()
    return _idempotency_store


def set_idempotency_store(store: IdempotencyStore | None) -> None:
    """Override the active IdempotencyStore (used by tests)."""
    global _idempotency_store
    _idempotency_store = store


def check_readiness():
    """Run a live dependency health check against the configured wallet datastore."""
    try:
        healthy, details = get_wallet_store().health_check()
    except Exception as exc:
        return (
            {
                "status": "not_ready",
                "dependencies": {"wallet_store": {"status": "error", "error": type(exc).__name__}},
            },
            503,
        )
    status_code = 200 if healthy else 503
    return {
        "status": "ready" if healthy else "not_ready",
        "dependencies": {
            "wallet_store": details,
            "idempotency_store": {"backend": get_idempotency_store().backend_name},
            "balance_cache": {"enabled": get_wallet_cache().enabled},
        },
    }, status_code


def lookup_wallet(wallet_id, *, bypass_cache: bool = False):
    """Validate identifier, fetch via short-TTL read cache or strongly consistent store.

    Returns (payload, status_code, cache_status).
    """
    try:
        validated_id = validate_wallet_id(wallet_id)
    except DomainValidationError as exc:
        return {"error": exc.code, "message": exc.message}, 400, "BYPASS"

    cache = get_wallet_cache()
    if not bypass_cache and cache.enabled:
        cached = cache.get(validated_id)
        if cached is not None:
            return cached, 200, "HIT"

    try:
        record = get_wallet_store().get_wallet(validated_id, consistent_read=True)
    except StoreUnavailableError:
        return (
            {
                "error": "datastore_unavailable",
                "message": "Wallet datastore is temporarily unavailable.",
            },
            503,
            "BYPASS",
        )

    if record is None:
        return {"error": "wallet_not_found"}, 404, "MISS"

    view = sanitize_wallet_view(record)
    cache.set(validated_id, view)
    return view, 200, ("BYPASS" if bypass_cache or not cache.enabled else "MISS")


def execute_idempotent_debit(wallet_id, payload, idempotency_key):
    """Execute an idempotent, strongly consistent wallet debit.

    Never reads from WalletReadCache; invalidates the cache immediately after debit.
    Returns (response_body, status_code, extra_headers).
    """
    try:
        validated_id = validate_wallet_id(wallet_id)
    except DomainValidationError as exc:
        return {"error": exc.code, "message": exc.message}, 400, {}

    try:
        validated_key = validate_idempotency_key(idempotency_key)
    except IdempotencyError as exc:
        return {"error": exc.code, "message": exc.message}, exc.status_code, {}

    if not isinstance(payload, dict):
        return {"error": "invalid_payload", "message": "Request body must be a JSON object."}, 400, {}

    amount_kobo = payload.get("amount_kobo")
    channel = payload.get("channel", "internal")
    reference = str(payload.get("reference", "")).strip()
    include_emtl = bool(payload.get("include_emtl", False))
    daily_spent_kobo = payload.get("daily_spent_kobo", 0)

    fingerprint_payload = {
        "wallet_id": validated_id,
        "amount_kobo": amount_kobo,
        "channel": channel,
        "reference": reference,
        "include_emtl": include_emtl,
    }
    request_hash = compute_request_fingerprint("wallet_debit", fingerprint_payload)
    idem_store = get_idempotency_store()

    try:
        reservation = idem_store.acquire(validated_key, request_hash)
    except IdempotencyError as exc:
        return {"error": exc.code, "message": exc.message}, exc.status_code, {}

    if reservation.is_replay and reservation.response_body is not None and reservation.status_code is not None:
        return (
            reservation.response_body,
            reservation.status_code,
            {"X-Idempotent-Replay": "true", "Idempotency-Key": validated_key},
        )

    store = get_wallet_store()
    try:
        # Strongly consistent ledger read — NEVER use WalletReadCache for debit authorization.
        record = store.get_wallet(validated_id, consistent_read=True)
        if record is None:
            idem_store.release(validated_key, request_hash)
            return {"error": "wallet_not_found"}, 404, {}

        eligibility = evaluate_debit_eligibility(
            record,
            amount_kobo,
            channel=channel,
            daily_spent_kobo=daily_spent_kobo,
            include_emtl=include_emtl,
        )
        updated_record = store.debit_wallet(validated_id, eligibility["total_debit_kobo"])
        # Immediately invalidate cached display balance so subsequent reads see the new balance.
        get_wallet_cache().invalidate(validated_id)

        response_body = {
            "status": "debited",
            "idempotency_key": validated_key,
            "reference": reference or validated_key,
            "debit": eligibility,
            "wallet": sanitize_wallet_view(updated_record),
        }
        idem_store.complete(validated_key, request_hash, 200, response_body)
        return response_body, 200, {"X-Idempotent-Replay": "false", "Idempotency-Key": validated_key}
    except DomainValidationError as exc:
        idem_store.release(validated_key, request_hash)
        status = 400 if exc.code in {"invalid_amount_kobo", "unsupported_channel", "unsupported_currency"} else 422
        return {"error": exc.code, "message": exc.message}, status, {}
    except InsufficientBalanceError as exc:
        idem_store.release(validated_key, request_hash)
        return {"error": "insufficient_funds", "message": str(exc)}, 422, {}
    except StoreUnavailableError:
        idem_store.release(validated_key, request_hash)
        return {
            "error": "datastore_unavailable",
            "message": "Wallet datastore is temporarily unavailable.",
        }, 503, {}
    except IdempotencyError as exc:
        return {"error": exc.code, "message": exc.message}, exc.status_code, {}


def _normalize_apigw_path(raw_path: str, stage: str | None) -> str:
    """Normalize API Gateway path and strip an optional REST v1 stage prefix (e.g. /Prod)."""
    path = raw_path if raw_path.startswith("/") else f"/{raw_path}"
    if stage:
        prefix = f"/{stage}"
        if path == prefix:
            return "/"
        if path.startswith(f"{prefix}/"):
            return path[len(prefix) :]
    return path


def parse_apigw_event(event: dict, context=None) -> dict:
    """Parse both AWS API Gateway REST API v1 and HTTP API v2 proxy events.

    Fixes the v1/v2 mismatch: REST v1 provides `httpMethod` and `path`, whereas HTTP v2
    provides `requestContext.http.method` and `rawPath`. Missing HTTP methods fail closed
    instead of silently defaulting to GET.
    """
    if not isinstance(event, dict):
        raise ValueError("API Gateway event must be a JSON object.")

    request_context = event.get("requestContext") or {}
    http_ctx = request_context.get("http") or {}

    # Detect HTTP method strictly across HTTP API v2 and REST API v1 (no silent GET fallback).
    method = http_ctx.get("method") or event.get("httpMethod")
    if not isinstance(method, str) or not method.strip():
        raise ValueError("Missing HTTP method in API Gateway event (neither httpMethod nor requestContext.http.method).")
    method = method.strip().upper()

    raw_path = event.get("rawPath") or event.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("Missing path in API Gateway event (neither rawPath nor path).")
    stage = request_context.get("stage")
    path = _normalize_apigw_path(raw_path.strip(), stage if isinstance(stage, str) else None)

    raw_query = event.get("rawQueryString")
    if isinstance(raw_query, str) and raw_query:
        query_string = raw_query
    else:
        qsp = event.get("queryStringParameters") or {}
        query_string = urlencode([(k, v) for k, v in qsp.items() if v is not None]) if isinstance(qsp, dict) else ""

    headers: dict[str, str] = {}
    for key, value in (event.get("headers") or {}).items():
        if value is not None:
            headers[str(key)] = str(value)

    # Propagate API Gateway or Lambda request ID if client did not supply X-Request-Id.
    if not any(k.lower() == "x-request-id" for k in headers):
        aws_req_id = request_context.get("requestId") or getattr(context, "aws_request_id", None)
        if aws_req_id:
            headers["X-Request-Id"] = str(aws_req_id)

    raw_body = event.get("body")
    if raw_body is None:
        body_bytes = b""
    elif event.get("isBase64Encoded"):
        body_bytes = base64.b64decode(raw_body)
    elif isinstance(raw_body, bytes):
        body_bytes = raw_body
    else:
        body_bytes = str(raw_body).encode("utf-8")

    return {
        "method": method,
        "path": path,
        "query_string": query_string,
        "headers": headers,
        "body": body_bytes,
    }


def lambda_handler(event, context):
    """Unified AWS Lambda adapter supporting API Gateway REST v1 and HTTP v2 events.

    Dispatches parsed requests directly through the Flask WSGI application so routes,
    CORS allowlists, idempotency, structured JSON logs, and Prometheus /metrics share
    one single source of truth across local containers and AWS Lambda.
    """
    try:
        parsed = parse_apigw_event(event, context)
    except ValueError as exc:
        request_id = getattr(context, "aws_request_id", None) or os.urandom(8).hex()
        log_event(
            "http_request",
            runtime="lambda",
            method="UNKNOWN",
            path="/",
            status=400,
            request_id=request_id,
            duration_ms=0.0,
            error="invalid_api_gateway_event",
        )
        return {
            "statusCode": 400,
            "headers": {"Content-Type": "application/json", "X-Request-Id": request_id},
            "body": json.dumps({"error": "invalid_api_gateway_event", "message": str(exc)}),
        }

    with app.test_client() as client:
        wsgi_response = client.open(
            path=parsed["path"],
            method=parsed["method"],
            query_string=parsed["query_string"],
            headers=parsed["headers"],
            data=parsed["body"],
            environ_base={"novapay.runtime": "lambda"},
        )

    response_headers = {k: v for k, v in wsgi_response.headers.items() if k.lower() != "content-length"}
    return {
        "statusCode": wsgi_response.status_code,
        "headers": response_headers,
        "body": wsgi_response.get_data(as_text=True),
    }


def log_event(event, **fields):
    logger.info(json.dumps({"event": event, "service": "novapay-wallet", **fields}, separators=(",", ":")))


@app.before_request
def observe_request():
    global request_count
    with metrics_lock:
        request_count += 1
    request_start = time.perf_counter()
    g.request_start = request_start
    g.request_id = request.headers.get("X-Request-Id", os.urandom(8).hex())
    g.runtime = request.environ.get("novapay.runtime", "wsgi")

    # Handle browser CORS preflight cleanly against the strict origin allowlist.
    if request.method == "OPTIONS":
        origin = request.headers.get("Origin")
        if origin and origin.strip().rstrip("/") in get_allowed_cors_origins():
            return Response("", status=204)
        return jsonify({"error": "cors_origin_not_allowed"}), 403


@app.after_request
def finish_request(response):
    global error_count
    if response.status_code >= 400:
        with metrics_lock:
            error_count += 1

    log_event(
        "http_request",
        runtime=getattr(g, "runtime", "wsgi"),
        method=request.method,
        path=request.path,
        status=response.status_code,
        request_id=g.request_id,
        duration_ms=round((time.perf_counter() - g.request_start) * 1000, 2),
    )
    response.headers["X-Request-Id"] = g.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.path.startswith("/wallets/"):
        response.headers["Cache-Control"] = "no-store"
    for header_name, header_value in build_cors_headers(request.headers.get("Origin")).items():
        response.headers[header_name] = header_value
    return response


@app.get("/health")
def health():
    return jsonify({"status": "healthy", "service": "novapay-wallet"})


@app.get("/ready")
def ready():
    payload, status = check_readiness()
    return jsonify(payload), status


@app.get("/version")
def version():
    return jsonify({"service": "novapay-wallet", "version": os.getenv("APP_VERSION", "0.1.0")})


@app.get("/metrics")
def metrics():
    with metrics_lock:
        requests = request_count
        errors = error_count
    cache_stats = get_wallet_cache().stats()

    body = "\n".join(
        [
            "# HELP novapay_http_requests_total Total HTTP requests handled.",
            "# TYPE novapay_http_requests_total counter",
            f"novapay_http_requests_total {requests}",
            "# HELP novapay_http_errors_total Total HTTP responses with status >= 400.",
            "# TYPE novapay_http_errors_total counter",
            f"novapay_http_errors_total {errors}",
            "# HELP novapay_wallet_cache_hits_total Total wallet read cache hits.",
            "# TYPE novapay_wallet_cache_hits_total counter",
            f"novapay_wallet_cache_hits_total {cache_stats['hits']}",
            "# HELP novapay_wallet_cache_misses_total Total wallet read cache misses.",
            "# TYPE novapay_wallet_cache_misses_total counter",
            f"novapay_wallet_cache_misses_total {cache_stats['misses']}",
            "# HELP novapay_uptime_seconds Process uptime in seconds.",
            "# TYPE novapay_uptime_seconds gauge",
            f"novapay_uptime_seconds {round(time.time() - started_at, 2)}",
            "",
        ]
    )
    return Response(body, mimetype="text/plain; version=0.0.4")


@app.get("/wallets/<wallet_id>")
def wallet(wallet_id):
    bypass_cache = request.args.get("consistent", "").strip().lower() in {"1", "true", "yes"}
    payload, status, cache_status = lookup_wallet(wallet_id, bypass_cache=bypass_cache)
    response = jsonify(payload)
    response.headers["X-Cache"] = cache_status
    return response, status


@app.post("/wallets/<wallet_id>/debits")
def debit_wallet_endpoint(wallet_id):
    payload = request.get_json(silent=True)
    idempotency_key = request.headers.get("Idempotency-Key")
    body, status, extra_headers = execute_idempotent_debit(wallet_id, payload, idempotency_key)
    response = jsonify(body)
    for header_name, header_value in extra_headers.items():
        response.headers[header_name] = header_value
    return response, status


@app.errorhandler(404)
def handle_not_found(_exc):
    return jsonify({"error": "not_found"}), 404


@app.errorhandler(405)
def handle_method_not_allowed(_exc):
    return jsonify({"error": "method_not_allowed"}), 405


if __name__ == "__main__":
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8080")))
