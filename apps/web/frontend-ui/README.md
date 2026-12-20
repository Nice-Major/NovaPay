# NovaPay Client Layer — Web Frontend & USSD (`*894#`) Flow

This folder contains the lightweight browser client (`index.html`) and documents how both **Web/Mobile clients** and **Nigerian USSD (`*894#`) gateways** interact safely with the NovaPay Wallet API.

## 1. Web Frontend & Strict Allowlisted CORS

Run the static frontend from an allowlisted local origin (never open `index.html` over `file://`, which sends `Origin: null` and is intentionally blocked):

```powershell
# Terminal 1: start the NovaPay API on port 8080
python app.py

# Terminal 2: serve the frontend on http://localhost:3000
python -m http.server 3000 --directory apps/web/frontend-ui
```

Open `http://localhost:3000` to exercise:
- `GET /wallets/{id}` (short-TTL cached read — inspect `X-Cache: MISS` → `HIT`)
- `GET /wallets/{id}?consistent=true` (strongly consistent DynamoDB bypass — `X-Cache: BYPASS`)
- `POST /wallets/{id}/debits` with `Idempotency-Key` (and **Retry Same Idempotency-Key** to observe `X-Idempotent-Replay: true` with zero duplicate debit)

### CORS Security Policy
- **Development (`APP_ENV=development`)**: defaults to explicit local dev origins (`http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`, `http://127.0.0.1:5173`, `http://localhost:8080`, `http://127.0.0.1:8080`).
- **Staging / Production (`APP_ENV=staging|production`)**: **fail-closed** (`CORS_ALLOWED_ORIGINS` must explicitly list trusted HTTPS origins such as `https://app.novapay.ng`). Wildcard `*` and `null` origins are always rejected.
- **`Vary: Origin`** is always emitted when `Origin` is present so CDNs/proxies never cache one origin's CORS header and serve it to another.
- **`Access-Control-Expose-Headers`** exposes `X-Request-Id`, `X-Cache`, `X-Idempotent-Replay`, and `Idempotency-Key` to browser telemetry without exposing internal headers.

## 2. Nigerian USSD (`*894#`) Gateway Flow

Unlike browser clients, **USSD is a server-to-server telecom webhook** — CORS does not apply. Instead, traffic is authenticated via mTLS / HMAC webhook signatures and IP allowlisting between the telecom aggregator and the NovaPay USSD adapter.

```mermaid
sequenceDiagram
    autonumber
    participant User as Subscriber (*894#)
    participant MNO as Telco MNO / USSD Aggregator
    participant Adapter as NovaPay USSD Adapter
    participant API as NovaPay Wallet API
    participant DDB as DynamoDB (Wallets + Idempotency)

    User->>MNO: Dials *894# (Session opens, 180s telco cap)
    MNO->>Adapter: Webhook (sessionId, msisdn, text="")
    Adapter-->>MNO: CON 1. Check Balance / 2. Transfer (<= 182 chars)
    User->>MNO: Replies "1" (Balance Inquiry)
    MNO->>Adapter: Webhook (sessionId, text="1")
    Adapter->>API: GET /wallets/{wallet_id} (short-TTL cache OK)
    API->>DDB: GetItem (on cache miss)
    API-->>Adapter: 200 {balance_display: "NGN 12,500.00"} (< 2s SLA)
    Adapter-->>MNO: END Balance: NGN 12,500.00

    Note over User,DDB: Transfer Flow (with Telco Retry Protection)
    User->>MNO: Confirms Transfer + PIN
    MNO->>Adapter: Webhook (sessionId, text="2*1000*0123456789*PIN")
    Adapter->>API: POST /wallets/{id}/debits<br/>Idempotency-Key: ussd-{sessionId}-transfer<br/>channel: "ussd", amount_kobo: 100000
    API->>DDB: Atomic PutItem lock + Consistent GetItem + Conditional Debit
    Note right of MNO: If telco drops response & retries webhook,<br/>same Idempotency-Key replays 200 without double-debit!
    API-->>Adapter: 200 {status: "debited", wallet: {...}}
    Adapter-->>MNO: END Transfer successful. Ref: ussd-...
```

### Operational Constraints Enforced for USSD
| Constraint | Value | Where Enforced |
| --- | --- | --- |
| Telco USSD session lifetime | ~180 seconds max | Adapter keeps menu depth shallow (<= 4 hops) |
| Backend API latency budget | < 2,000 ms | `DynamoDBWalletStore` 2s connect/read timeouts (`repository.py`) |
| Single-transaction USSD safety cap | ₦100,000 (`10,000,000` kobo) | `USSD_SINGLE_TX_CAP_KOBO` in `services/wallet_api/domain.py` |
| Duplicate-debit prevention on radio retry | Deterministic `Idempotency-Key` | `DynamoDBIdempotencyStore` conditional lock + 24h TTL |
| Screen payload limit | <= 182 GSM-7 chars | `balance_display` formatted concisely (`NGN 12,500.00`) |
