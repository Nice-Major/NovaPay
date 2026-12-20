# AI Usage & Engineering Judgment Record

AI tools were used as an implementation accelerator — **never as an unreviewed authority**. Every security-sensitive artifact (IAM policies, Dockerfile, API Gateway adapters, CORS configuration, and fintech domain rules) was audited line-by-line against production DevSecOps standards and validated with automated gates.

## Tools Used
- **GitHub Copilot / AI Coding Assistants**: Initial repository scaffolding, test expansion, Terraform/SAM drafting, and documentation structuring.
- **Independent Verification Tools**: `unittest`, `ruff` / `pyflakes`, Semgrep SAST, Trivy (`fs` / `image` / `config`), Gitleaks, AWS SAM CLI, and Terraform `validate`.

---

## Documented Insecure-AI Drafts Caught & Remediated (Before / After Diffs)

### 1. Broken & Unhardened Dockerfile (Missing `services/`, Flask Dev Server, No `HEALTHCHECK`)
**What the early AI draft produced** (crashed at runtime with `ModuleNotFoundError: No module named 'services'` and ran Flask's dev server):
```diff
- COPY --from=builder /install /usr/local/lib/python3.14/site-packages
- COPY app.py .
- USER app
- CMD ["python", "app.py"]
+ COPY --from=builder --chown=10001:10001 /opt/venv /opt/venv
+ COPY --chown=10001:10001 app.py ./app.py
+ COPY --chown=10001:10001 services/ ./services/
+ USER 10001:10001
+ HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
+   CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"]
+ CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "2", "--threads", "4", "--worker-tmp-dir", "/tmp", "app:app"]
```
**Judgment rationale:** Multi-stage `/opt/venv` exposes `gunicorn` cleanly on `PATH`; numeric `10001:10001` satisfies Kubernetes `runAsNonRoot: true` and Trivy `DS002`; `--worker-tmp-dir /tmp` keeps Gunicorn compatible with `read_only: true` root filesystems.

### 2. IAM Wildcard Privilege Escalation in OIDC Deploy Role (Trivy `AVD-AWS-0057` HIGH)
**What the early AI draft produced** (`iam:PassRole` on `*` plus CI access to live customer data and secrets):
```diff
- - Sid: LambdaSAMAccess
-   Action: [lambda:CreateFunction, ..., iam:PassRole]
-   Resource: '*'
- - Sid: ManagedPolicyAccess
-   Action: [s3:PutObject, dynamodb:GetItem, secretsmanager:GetSecretValue, ...]
-   Resource: '*'
+ - Sid: ScopedPassRoleToLambdaOnly
+   Action: [iam:PassRole]
+   Resource: !Sub arn:${AWS::Partition}:iam::${AWS::AccountId}:role/${StackName}-*
+   Condition:
+     StringEquals:
+       iam:PassedToService: lambda.amazonaws.com
+ - Sid: DynamoDBTableSchemaOnly
+   Action: [dynamodb:CreateTable, dynamodb:UpdateTable, dynamodb:UpdateTimeToLive, ...]
+   Resource: !Sub arn:${AWS::Partition}:dynamodb:${AWS::Region}:${AWS::AccountId}:table/${StackName}-*
```
**Judgment rationale:** Eliminated every `Resource: '*'` wildcard and removed `dynamodb:GetItem` and `secretsmanager:GetSecretValue` from the CI deployer role to enforce separation of duties between deployment and runtime data access.

### 3. API Gateway REST v1 vs. HTTP v2 Silent Method Coercion Bug
**What the early AI draft produced** (`template.yaml` used REST API v1 `Type: Api`, while `lambda_handler` read HTTP v2 `requestContext.http.method` and defaulted silently to `"GET"`):
```diff
- path = event.get("rawPath") or event.get("path") or "/"
- method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
+ method = http_ctx.get("method") or event.get("httpMethod")
+ if not isinstance(method, str) or not method.strip():
+     raise ValueError("Missing HTTP method in API Gateway event.")
```
**Judgment rationale:** Failing closed with `400 invalid_api_gateway_event` on malformed events and dispatching parsed REST v1 / HTTP v2 requests through Flask WSGI eliminates silent `POST -> GET` coercion and guarantees 100% route, logging, CORS, and `/metrics` parity.

### 4. Missing CORS vs. Insecure Wildcard `*`
**What was rejected:** Adding `Access-Control-Allow-Origin: *` to quickly fix the failing browser `fetch()` in `apps/web/frontend-ui/index.html`.
**What was implemented instead:** Strict origin allowlist (`get_allowed_cors_origins()`) that explicitly strips `*` and `null`, emits `Vary: Origin`, and **fails closed** (empty allowlist) whenever `APP_ENV` is `staging` or `production` until `CORS_ALLOWED_ORIGINS` is configured.

### 5. Dishonest `/ready` Health Check & Missing Re-Export Annotations (`ruff F401`)
**What was caught:** `lambda_handler` returned hardcoded `200 {"wallet_store": "dynamodb"}` without contacting DynamoDB, and root `app.py` triggered `ruff F401` on `lambda_handler`.
**What was implemented instead:** Live `dynamodb:DescribeTable` check returning `503 not_ready` on outage, plus PEP 484 explicit re-exports (`as app`, `as lambda_handler`, `__all__`).

---

## Verification Standard
No AI-generated change is merged without passing unit tests, static analysis, IaC security validation, and explicit human review of trust boundaries and regulatory trade-offs.
