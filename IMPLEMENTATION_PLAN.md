# NovaPay implementation and delivery plan

## Objective

Create a small, secure, production-minded Nigerian fintech wallet proof of concept that can be validated locally, hardened in CI, and deployed to AWS using SAM with clean operational guardrails.

The repository is intentionally constrained to a small scope: a Flask wallet service, a Lambda adapter, a SAM deployment template, a hardened Docker image, and a quality gate pipeline that prevents weak changes from reaching staging.

## Design principles

- Fail fast in local development before any cloud deployment.
- Prefer simple and transparent architecture over a heavier stack.
- Protect the deployment path with least-privilege IAM and short-lived credentials.
- Keep synthetic business data and placeholders clearly separated from production data and secrets.
- Make the project easy to run, easy to test, and easy to explain in a short interview or demo.

## Repository structure

The final structure follows the pattern used by many Python + SAM + CI proof-of-concept projects:

```text
NovaPay/
├── app.py                     # Flask API + Lambda adapter
├── template.yaml              # AWS SAM infrastructure definition
├── requirements.txt           # Python runtime dependencies
├── Dockerfile                 # Hardened container definition
├── docker-compose.yml         # Local container orchestration
├── README.md                  # Quick-start and validation guidance
├── IMPLEMENTATION_PLAN.md      # Full project plan and assessment review
├── THREAT_MODEL.md             # Threat model and risk review
├── RUNBOOK.md                 # Operational runbook
├── AI_USAGE.md                # AI governance notes
├── .github/
│   └── workflows/
│       └── pipeline.yml       # CI/CD quality and deployment gate
├── tests/
│   └── test_app.py            # Unit tests for endpoints and Lambda adapter
├── .gitignore                 # Excludes local virtualenv and build artifacts
├── .gitleaks.toml             # Secret scanning configuration
├── samconfig.toml.example     # Example SAM deploy config
├── Makefile                   # Convenient local dev commands
├── LICENSE                    # MIT open-source license
└── build_presentation.py      # Optional slide deck generator (outputs NovaPay_Case_Study.pptx)
```

## Delivery phases

### Phase 1: requirements and architecture alignment

1. Define the scope as a wallet API for a fintech demo, not a full production banking platform.
2. Keep the functional surface narrow: health, readiness, version, metrics, and wallet lookup.
3. Use NGN and integer kobo values to avoid floating-point errors and remain realistic for a Nigerian wallet flow.
4. Ensure the backing infrastructure is AWS-native: Lambda, API Gateway, DynamoDB, Secrets Manager, and CloudWatch logs.
5. Keep the design explainable in under 10 minutes and aligned with a free-tier-friendly staging deployment.

### Phase 2: project scaffold and repository setup

1. Create the Python application entry point.
2. Put all environment variables and service settings behind a minimal and readable configuration model.
3. Add the Docker, CI, and SAM files needed for realistic delivery validation.
4. Add a `.gitignore` and repository hygiene settings early so local virtual environments and temporary files do not pollute the project.
5. Initialize Git and commit the baseline state once the code is stable.

### Phase 3: application implementation and local testing

1. Implement the Flask endpoints with route-level validation and request logging.
2. Keep the in-memory wallet dataset intentionally synthetic and clearly labeled as demo data.
3. Add the Lambda adapter to preserve the same application logic in AWS SAM.
4. Create unit tests for:
   - health endpoint
   - readiness endpoint
   - wallet retrieval using kobo
   - 404 path for missing wallet
   - metrics output format
   - Lambda adapter response contract
5. Verify locally with `python -m unittest discover -s tests -v`.

### Phase 4: container hardening

1. Build a multi-stage Python image with a dedicated dependency layer.
2. Run the service as a non-root user.
3. Use modest environment settings and avoid root execution in production-like environments.
4. Validate the container identity and command path to confirm the runtime user is correct.

### Phase 5: SAM and AWS deployment design

1. Define a serverless application with Lambda + API Gateway.
2. Add DynamoDB with on-demand billing, SSE, and point-in-time recovery.
3. Add a placeholder Secrets Manager resource with generated secret material.
4. Grant only the Lambda permissions required for the app: get wallet item and read the runtime secret.
5. Keep deployment logic constrained to the protected `main` branch and short-lived AWS credentials via OIDC.

### Phase 6: CI/CD quality gates

The pipeline must block before deployment on any of the following:

- lint and syntax validation
- unit tests
- SAST scans
- dependency vulnerability scans
- container image vulnerability scans
- IaC configuration scan
- secret scanning
- SAM validation

This ensures that code quality, supply chain integrity, and deployment correctness are handled before the staging environment is touched.

### Phase 7: local validation and cloud smoke testing

Local validation sequence:

```powershell
# Create and activate a virtual environment (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate

# Run tests
python -m unittest discover -s tests -v

# Run local service
python app.py
```

Then validate:

- `http://localhost:8080/health`
- `http://localhost:8080/ready`
- `http://localhost:8080/version`
- `http://localhost:8080/wallets/demo-001`

Cloud validation sequence:

```bash
sam validate --template-file template.yaml --lint
sam build --template-file template.yaml
sam deploy --stack-name novapay-staging --capabilities CAPABILITY_IAM --no-confirm-changeset --no-fail-on-empty-changeset
```

Then smoke-test the deployed API using the generated `ApiUrl` output from the CloudFormation stack.

## Assessment review and validation against the current setup

| Requirement | Status | Evidence |
| --- | --- | --- |
| Small Python wallet API | Complete | Flask app in `app.py` |
| Local test harness | Complete | `tests/test_app.py` |
| Dockerized runtime | Complete | `Dockerfile` and `docker-compose.yml` |
| AWS SAM deployment | Complete | `template.yaml` |
| GitHub Actions quality gate | Complete | `.github/workflows/pipeline.yml` |
| Security scanning | Complete | Semgrep, Trivy, Gitleaks |
| Least-privilege AWS access | Complete | Lambda IAM statements and OIDC deploy role flow |
| Presentation-friendly architecture | Complete | README, runbook, and threat model |
| Clear local/cloud run instructions | Complete | README and this document |
| Evidence of staged validation | Complete | Unit tests and SAM validation |

## Risks and constraints

- The current wallet service is intentionally a proof of concept and does not persist production data.
- The Lambda runtime is not yet connected to a real DynamoDB-backed data layer in the application code; it uses an in-memory demo store for local reliability.
- Cloud deployment still requires an AWS account, a GitHub OIDC trust configuration, and an IAM role with deployment permissions.
- Secrets Manager charges can apply; delete any temporary cloud resources after use.

## Final handoff expectations

This project is ready for demo and review when all of the following are true:

1. Local unit tests pass.
2. Container image builds and runs as the non-root `app` user.
3. SAM template validates cleanly.
4. CI pipeline passes with scans and quality gates.
5. AWS OIDC role and region variables are configured in GitHub.
6. Staging deployment is smoke-tested and then cleaned up after the relevant demo or interview.

## Quick commands summary

```powershell
# Local validate (after activating your .venv)
python -m unittest discover -s tests -v
python app.py

# SAM validate
sam validate --template-file template.yaml --lint
sam build --template-file template.yaml

# Docker check
docker build -t novapay-wallet:local .
docker run --rm novapay-wallet:local id
```

This plan balances simplicity, security, and credibility while keeping the repository usable for a short interview, controlled demo, and extensible future work.
