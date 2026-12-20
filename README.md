# NovaPay Wallet Platform

A portfolio-grade, security-hardened Nigerian fintech wallet platform demonstrating end-to-end **DevSecOps**, **Cloud Platform Architecture**, and **CBN / NDPA 2023 compliance engineering** — runnable locally at **\$0/month** (Docker Desktop + LocalStack + Terraform `tflocal` + Prometheus + Alertmanager) with a clean, least-privilege deployment path to **AWS Free Tier**.

---

## Deployment Status & Cost Transparency

| Environment | Status | Backing Services | Estimated Cost |
| --- | --- | --- | --- |
| **Local Dev & CI E2E (LocalStack + Docker Compose)** | **Active & Verified** | Gunicorn non-root container (`UID 10001`), LocalStack 4.x DynamoDB (`wallets` + `idempotency`), Prometheus, Alertmanager | **\$0/month** |
| **AWS Free Tier Staging (SAM + Terraform + GitHub OIDC)** | **Deployment-Ready** (requires setting `AWS_DEPLOY_ROLE_ARN` secret & `AWS_REGION` variable in GitHub; see [docs/AWS_DEPLOYMENT_SETUP.md](docs/AWS_DEPLOYMENT_SETUP.md)) | API Gateway, Lambda, Isolated VPC, DynamoDB (`PAY_PER_REQUEST`, CMK + PITR), KMS CMK, CloudWatch Logs/Alarms, Secrets Manager | Free-tier friendly (`enable_interface_endpoints=false` by default; note Secrets Manager & KMS CMK incur small monthly fees — destroy demo stacks after evaluation) |

---

## Architecture & Zero-Trust Boundaries

```mermaid
flowchart LR
    subgraph Clients["Untrusted Client Plane"]
        Web["Web / Mobile Client<br/>(Strict CORS Allowlist)"]
        USSD["Telco USSD (*894#) Gateway<br/>(mTLS / HMAC Webhook, <2s SLA)"]
    end

    subgraph Edge["API Edge Boundary"]
        APIGW["AWS API Gateway<br/>REST v1 / HTTP v2<br/>Throttling + X-Request-Id"]
    end

    subgraph VPC["Isolated AWS VPC (10.42.0.0/16 — Zero Public Subnets / Zero IGW)"]
        subgraph PrivSub["Multi-AZ Private Subnets (10.42.10.0/24, 10.42.20.0/24)"]
            API["NovaPay Wallet Runtime<br/>Lambda / Non-Root Gunicorn<br/>Domain Rules + 5s Read Cache"]
        end
        SG["Runtime Security Group<br/>Zero Ingress / HTTPS 443 to VPCE Only"]
        VPCE_DDB["Gateway VPC Endpoint<br/>DynamoDB ($0/hr)"]
        VPCE_SM["Interface VPC Endpoint<br/>Secrets Manager (PrivateLink)"]
    end

    subgraph Data["Encrypted Data & Secrets Plane (CMK KMS)"]
        DDB_W["DynamoDB: Wallets<br/>NGN Integer Kobo + PITR + CMK"]
        DDB_I["DynamoDB: Idempotency<br/>Conditional Lock + 24h TTL"]
        SM["Secrets Manager<br/>Dual-Secret Zero-Downtime Rotation<br/>(AWSCURRENT + AWSPREVIOUS)"]
        KMS["AWS KMS CMK<br/>Annual Rotation Enabled"]
    end

    subgraph Obs["Observability, Audit & CI/CD Plane"]
        CW["CloudWatch JSON Logs +<br/>VPC Flow Logs (90d Retention)"]
        PROM["Prometheus + Alertmanager<br/>/metrics Error-Rate Spike Rules"]
        CT["AWS CloudTrail<br/>Immutable API Audit Trail"]
        GH["GitHub Actions OIDC<br/>Scoped Deploy Role (Zero '*' Wildcards)"]
    end

    Web -->|HTTPS + Allowlisted Origin| APIGW
    USSD -->|mTLS + Idempotency-Key| APIGW
    APIGW --> API
    API --- SG
    SG -->|TCP 443| VPCE_DDB
    SG -->|TCP 443| VPCE_SM
    VPCE_DDB --> DDB_W
    VPCE_DDB --> DDB_I
    VPCE_SM --> SM
    DDB_W -.-> KMS
    DDB_I -.-> KMS
    SM -.-> KMS
    API --> CW
    API --> PROM
    GH -.->|Short-Lived OIDC Token| APIGW
    CT -.->|Audits Control Plane| Data
```

---

## Core Capabilities Across All 8 Layers

1. **Nigerian Fintech Domain Rules ([services/wallet_api/domain.py](services/wallet_api/domain.py))**: Strict integer **NGN kobo** arithmetic (rejects floats & booleans), CBN Tier 1/2/3 KYC single & daily limits, CBN Post-No-Debit (`pnd`) & `frozen` holds, NIBSS NIP tiered transfer fees + Finance Act EMTL (`>= ₦10,000`), USSD (`*894#`) `₦100,000` per-tx safety cap, and NDPA 2023 allowlist PII minimization (`sanitize_wallet_view`).
2. **DynamoDB Datastore ([services/wallet_api/repository.py](services/wallet_api/repository.py))**: Real `boto3` DynamoDB persistence supporting `DYNAMODB_ENDPOINT_URL` (LocalStack & real AWS with zero code changes), strongly consistent reads (`ConsistentRead=True`), fail-closed `503 datastore_unavailable`, live `/ready` `DescribeTable` health check, and idempotent [scripts/seed_dynamodb.py](scripts/seed_dynamodb.py).
3. **Cache & Atomic Idempotency ([services/wallet_api/cache_idempotency.py](services/wallet_api/cache_idempotency.py))**: Bounded 5s LRU `WalletReadCache` for display reads (with instant write-invalidation & `?consistent=true` bypass) paired with DynamoDB conditional-write idempotency (`attribute_not_exists(idempotency_key) OR expires_at < :now`), SHA-256 request fingerprinting (`409` on payload mismatch), 24h DynamoDB TTL, and atomic conditional debits (`balance_kobo >= :amt`).
4. **Client & USSD Flow ([apps/web/frontend-ui/](apps/web/frontend-ui/README.md))**: Strict allowlisted CORS (fail-closed in staging/production, rejects `*` and `null`, emits `Vary: Origin` & `Access-Control-Expose-Headers`), interactive CORS/idempotency demo UI, and documented `*894#` USSD Mermaid sequence flow.
5. **Unified API Contracts ([services/wallet_api/app.py](services/wallet_api/app.py))**: Dual-version AWS API Gateway **REST v1 + HTTP v2** parser dispatching through Flask WSGI for 100% route, `/metrics`, CORS, `Cache-Control: no-store`, and structured JSON log (`request_id`, `runtime`, `duration_ms`) parity.
6. **Zero-Trust VPC & IaC ([infra/terraform/](infra/terraform/), [infra/aws/github-oidc-deploy-role.yaml](infra/aws/github-oidc-deploy-role.yaml))**: Multi-AZ private-only VPC, locked default SG, zero `0.0.0.0/0` SG rules, DynamoDB Gateway VPCE, optional Secrets Manager PrivateLink Interface VPCE, CMK KMS key with rotation, and zero IAM `*` resource wildcards.
7. **Hardened Container ([Dockerfile](Dockerfile), [.dockerignore](.dockerignore))**: Multi-stage `/opt/venv` build, numeric non-root `10001:10001` (`app`, `/usr/sbin/nologin`), production `gunicorn` (`--worker-tmp-dir /tmp` for `read_only: true` filesystems), and stdlib `HEALTHCHECK`.
8. **8-Gate DevSecOps CI/CD & Observability ([.github/workflows/pipeline.yml](.github/workflows/pipeline.yml), [monitoring/](monitoring/prometheus/alerts.yml))**: `ruff`, `unittest`, Semgrep SAST, Trivy (`fs` / `image` / `config`), Terraform + SAM validate, Gitleaks full-history secret scan, LocalStack E2E verification, daily Terraform drift detection ([drift-detection.yml](.github/workflows/drift-detection.yml)), Prometheus + Alertmanager, and matching CloudWatch error-rate alarms ([observability.tf](infra/terraform/observability.tf)).

---

## NDPA 2023 & CBN Nigerian Data-Residency Note

- **Region Selection (`af-south-1` vs. `eu-west-1`)**:
  - **`af-south-1` (Cape Town)** is the primary African AWS region offering lowest latency from Nigeria while keeping workloads on the continent.
  - **`eu-west-1` (Ireland)** is the documented secondary fallback when specific AWS managed services or Free Tier capacity require an EU region; under **NDPA 2023 Part VIII (§41–43)**, cross-border transfers require documented adequacy / Standard Contractual Clauses (SCCs) and NDPC compliance review.
- **Data Minimization & Zero PII**: Only synthetic NGN kobo balances are stored; `sanitize_wallet_view()` enforces an allowlist so BVN/NIN/phone fields can never leak.
- **Encryption & Audit Retention**: Customer-Managed KMS Key (`enable_key_rotation = true`) across DynamoDB, Secrets Manager, and CloudWatch/VPC Flow Logs (90-day operational retention; extend to 5–7 yr immutable S3 Object Lock for production CBN banking audits).

---

## Repository Structure

```text
NovaPay/
├── app.py                                   # WSGI & Lambda compatibility entry point
├── services/wallet_api/
│   ├── __init__.py                          # Explicit PEP 484 re-exports
│   ├── domain.py                            # Pure Nigerian fintech rules (kobo, KYC, NIP, USSD, NDPA)
│   ├── repository.py                        # DynamoDB + in-memory repository (Strongly Consistent + Atomic Debit)
│   ├── cache_idempotency.py                 # 5s LRU WalletReadCache + DynamoDB Conditional/TTL Idempotency
│   └── app.py                               # Flask API, strict CORS, REST v1/HTTP v2 Lambda WSGI adapter
├── apps/web/frontend-ui/                    # Browser CORS & idempotency demo + USSD (*894#) flow docs
├── infra/
│   ├── aws/github-oidc-deploy-role.yaml     # Least-privilege GitHub OIDC role (zero '*' wildcards)
│   └── terraform/                           # LocalStack (tflocal) + AWS Free Tier VPC, KMS, DDB, SM, IAM, Alarms
├── monitoring/
│   ├── prometheus/                          # Scrape config + 5% error-rate / service-down alert rules
│   └── alertmanager/                        # Local Alertmanager routing config
├── scripts/
│   ├── seed_dynamodb.py                     # Idempotent LocalStack / DynamoDB table bootstrap & seeder
│   └── local_ci.ps1                         # Local validation wrapper
├── .github/workflows/
│   ├── pipeline.yml                         # 8-gate blocking DevSecOps CI + LocalStack E2E + OIDC deploy
│   └── drift-detection.yml                  # Daily scheduled Terraform drift check (-detailed-exitcode)
├── tests/test_app.py                        # 37 unit tests (domain, repository, cache/idempotency, CORS, APIGW v1/v2)
├── Dockerfile & .dockerignore               # Hardened multi-stage non-root Gunicorn image (UID 10001)
├── docker-compose.yml                       # Local $0/mo stack: LocalStack + Seed + API + Prometheus + Alertmanager
├── template.yaml                            # AWS SAM serverless template (REST API + Lambda + DDB + SM)
├── THREAT_MODEL.md                          # Full STRIDE + BOLA + VPC + CI supply-chain threat model
├── RUNBOOK.md                               # 2am-usable AWS CLI containment, PITR restore & 72h NDPC checklist
├── AI_USAGE.md                              # Engineering judgment & before/after insecure-AI diffs
└── LICENSE                                  # MIT License
```

---

## Quick Start (\$0/month Local Development)

### 1. Run Unit Tests Locally (Offline)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

### 2. Run Full \$0/month Stack (Docker Desktop + LocalStack + Prometheus + Alertmanager)
```powershell
docker compose up --build
```
Endpoints once healthy:
- **Wallet API**: `http://localhost:8080/health`, `/ready` (live LocalStack DynamoDB check), `/wallets/demo-001`, `/metrics`
- **LocalStack Edge**: `http://localhost:4566/_localstack/health`
- **Prometheus UI & Alerts**: `http://localhost:9090/alerts`
- **Alertmanager UI**: `http://localhost:9093`
- **Browser Client Demo** (new terminal): `python -m http.server 3000 --directory apps/web/frontend-ui` → open `http://localhost:3000`

*(Alternative lightweight fallback: if you prefer not to run LocalStack, run `amazon/dynamodb-local` on port `8000` and point `DYNAMODB_ENDPOINT_URL=http://localhost:8000` before running `python scripts/seed_dynamodb.py`.)*

### 3. Verify Non-Root Container Identity (Verified Output)
```powershell
docker build -t novapay-wallet:local .
docker run --rm novapay-wallet:local id
```
Verified output on Docker Desktop (`29.9.2`, `linux/x86_64`):
```text
uid=10001(app) gid=10001(app) groups=10001(app)
```

### 4. Provision Zero-Trust VPC & Data Plane Locally via Terraform (`tflocal`)
```powershell
cd infra/terraform
tflocal init
tflocal validate
tflocal apply -var-file=localstack.tfvars
```

---

## Credential & Secret Rotation Procedure

1. **Zero Static AWS Credentials**: CI/CD authenticates exclusively via **GitHub OIDC** (`sts:AssumeRoleWithWebIdentity`) with short-lived tokens scoped strictly to `repo:Nice-Major/NovaPay:ref:refs/heads/main`. Never add `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` to GitHub secrets.
2. **Zero-Downtime Dual-Secret Rotation (Runtime Secrets)**:
   - Secrets Manager rotates `novapay-<env>-runtime-config` using a 4-step alternating window (`createSecret` → `setSecret` → `testSecret` → `finishSecret`), keeping both `AWSCURRENT` and `AWSPREVIOUS` valid during the 24-hour overlap window so in-flight USSD (`*894#`) and NIBSS NIP calls never fail mid-rotation.
   - Emergency manual rotation: `aws secretsmanager rotate-secret --secret-id novapay-staging-runtime-config` (see [RUNBOOK.md](RUNBOOK.md) for containment & quarantine procedures).
3. **KMS Key Rotation**: Customer-Managed KMS Key (`alias/novapay-<env>-cmk`) has automatic annual cryptographic key rotation enabled (`enable_key_rotation = true`).

---

## Security & Governance Documentation
- [THREAT_MODEL.md](THREAT_MODEL.md) — Full STRIDE analysis including BOLA on `/wallets/{id}`, VPC boundaries, and CI supply chain.
- [RUNBOOK.md](RUNBOOK.md) — 2am-usable AWS CLI containment, IAM quarantine policy JSON, CloudTrail queries, DynamoDB PITR commands, and NDPA 2023 72-hour NDPC breach notification.
- [AI_USAGE.md](AI_USAGE.md) — Exact before/after diffs of insecure AI drafts caught during engineering review.
- [docs/AWS_DEPLOYMENT_SETUP.md](docs/AWS_DEPLOYMENT_SETUP.md) — Step-by-step AWS OIDC staging deployment & teardown guide.
- [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) — Project delivery roadmap and validation checklist.
