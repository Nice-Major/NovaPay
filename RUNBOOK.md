# Incident Response Runbook — Suspected Unauthorized Wallet Access / High Error Spike

> **Golden Rule (2am Safety):** Never paste secret values, raw BVN/NINs, or customer wallet records into Slack, tickets, terminal logs, or Git commits. Preserve forensic evidence **before** deleting or recreating any AWS resource.

---

## Trigger Conditions
- Prometheus alert `NovaPayHighErrorRate` (> 5% HTTP errors for 5m) or `NovaPayServiceDown` (`http://localhost:9093`)
- CloudWatch Alarm `novapay-<env>-high-error-rate` or `novapay-<env>-datastore-503-spike`
- GuardDuty / CloudTrail alert on anomalous `dynamodb:GetItem`, `Scan`, `Query`, `secretsmanager:GetSecretValue`, or `iam:UpdateAssumeRolePolicy`

---

## Phase 1 — Triage & Evidence Preservation (First 10 Minutes)

1. **Declare Incident Commander (IC)** and record UTC start time, deployed commit SHA (`GET /version`), and active alert payload.
2. **Query CloudTrail for suspicious DynamoDB, Secrets Manager, and IAM API calls:**
   ```bash
   # Set incident window (last 2 hours UTC)
   export AWS_REGION="eu-west-1"
   START_TIME=$(date -u -d '2 hours ago' +%Y-%m-%dT%H:%M:%SZ)

   # 1. Check Secrets Manager access
   aws cloudtrail lookup-events \
     --lookup-attributes AttributeKey=EventName,AttributeValue=GetSecretValue \
     --start-time "$START_TIME" \
     --query "Events[].{Time:EventTime,User:Username,Source:CloudTrailEvent}" \
     --output json > /tmp/novapay-ct-secrets.json

   # 2. Check IAM trust / policy tampering
   aws cloudtrail lookup-events \
     --lookup-attributes AttributeKey=EventSource,AttributeValue=iam.amazonaws.com \
     --start-time "$START_TIME" \
     --query "Events[].{Time:EventTime,Event:EventName,User:Username}" \
     --output table

   # 3. Check DynamoDB table reads/changes (requires CloudTrail DynamoDB data events in prod)
   aws cloudtrail lookup-events \
     --lookup-attributes AttributeKey=EventSource,AttributeValue=dynamodb.amazonaws.com \
     --start-time "$START_TIME" \
     --query "Events[].{Time:EventTime,Event:EventName,User:Username,Resource:Resources[0].ResourceName}" \
     --output table
   ```
3. **Query CloudWatch Logs Insights for anomalous `request_id`s, `403`/`409`/`503` spikes, or BOLA enumeration patterns:**
   ```text
   fields @timestamp, runtime, method, path, status, request_id, duration_ms
   | filter event = "http_request"
   | stats count() as hits, count(status >= 400) as errors by path, status
   | sort errors desc
   | limit 50
   ```

---

## Phase 2 — Immediate Containment (Stop the Bleeding)

### 2A. Quarantine a Compromised IAM Role (Explicit Deny-All Inline Policy)
Attaching an explicit `Deny *` inline policy immediately overrides all existing `Allow` statements without destroying audit metadata on the role:

```bash
cat <<'EOF' > /tmp/emergency-quarantine-deny.json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "EmergencyQuarantineDenyAll",
      "Effect": "Deny",
      "Action": "*",
      "Resource": "*"
    }
  ]
}
EOF

# Quarantine runtime role (or replace with novapay-github-oidc-deploy if CI is suspected)
aws iam put-role-policy \
  --role-name novapay-staging-wallet-runtime-role \
  --policy-name EmergencyQuarantineDenyAll \
  --policy-document file:///tmp/emergency-quarantine-deny.json
```

### 2B. Revoke Older STS / OIDC Sessions (Without Full Outage)
If only previously issued tokens are suspected, deny sessions issued before the current UTC cutoff:
```bash
CUTOFF=$(date -u +%Y-%m-%dT%H:%M:%SZ)
cat <<EOF > /tmp/revoke-old-sessions.json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "RevokePriorSTSSessions",
      "Effect": "Deny",
      "Action": "*",
      "Resource": "*",
      "Condition": {
        "DateLessThan": {
          "aws:TokenIssueTime": "${CUTOFF}"
        }
      }
    }
  ]
}
EOF

aws iam put-role-policy \
  --role-name novapay-github-oidc-deploy \
  --policy-name RevokeOldSessions \
  --policy-document file:///tmp/revoke-old-sessions.json
```

### 2C. Halt Lambda Execution Immediately (Kill Switch)
```bash
# Throttle Lambda to 0 concurrent executions while preserving function config & logs
aws lambda put-function-concurrency \
  --function-name novapay-staging-WalletFunction \
  --reserved-concurrent-executions 0
```

---

## Phase 3 — Data Protection & DynamoDB Point-in-Time Recovery (PITR)

Never overwrite the live compromised table directly — restore to a **new forensic/recovery table** from the last known-good UTC timestamp:

```bash
RESTORE_TIME="2026-09-24T01:45:00Z"  # Replace with last known-good UTC timestamp

aws dynamodb restore-table-to-point-in-time \
  --source-table-name novapay-staging-wallets \
  --target-table-name novapay-staging-wallets-pitr-recovery \
  --restore-date-time "$RESTORE_TIME"

# Monitor restore until TableStatus == ACTIVE
aws dynamodb describe-table \
  --table-name novapay-staging-wallets-pitr-recovery \
  --query "Table.{Name:TableName,Status:TableStatus,Items:ItemCount}" \
  --output table
```

---

## Phase 4 — Zero-Downtime Dual-Secret Rotation & Recovery

1. **Trigger immediate Secrets Manager rotation** (uses the dual-slot `AWSCURRENT` / `AWSPREVIOUS` pattern so in-flight requests don't fail during normal rotation; during a confirmed compromise, immediately expire `AWSPREVIOUS` once rotated):
   ```bash
   aws secretsmanager rotate-secret \
     --secret-id novapay-staging-runtime-config

   # Verify active version labels
   aws secretsmanager list-secret-version-ids \
     --secret-id novapay-staging-runtime-config \
     --query "Versions[].{VersionId:VersionId,Stages:VersionStages,Created:CreatedDate}" \
     --output table
   ```
2. **Verify Git history has zero leaked credentials:**
   ```bash
   gitleaks detect --source . --config .gitleaks.toml --redact --exit-code 1
   ```
3. **Redeploy known-good signed commit** via protected `main` (never manual console hotfixes), remove `EmergencyQuarantineDenyAll` and Lambda concurrency throttle only after IC sign-off, and confirm:
   - `GET /health` → `200 healthy`
   - `GET /ready` → `200 ready` (`table_status: "ACTIVE"`)
   - `GET /metrics` error rate drops back below `5%`

---

## Phase 5 — Regulatory Notification (NDPA 2023 & CBN)

If forensic scoping confirms or reasonably indicates unauthorized access to Nigerian customer personal data (e.g., BVN, NIN, phone numbers, transaction history):

| Regulator / Body | Statutory SLA | Mandatory Action & Reference |
| --- | --- | --- |
| **NDPC (Nigeria Data Protection Commission)** | **Within 72 hours** of becoming aware of a breach likely to result in risk to rights/freedoms | **NDPA 2023 Section 40**: Submit breach nature, categories & approximate count of affected data subjects/records, DPO contact details, likely consequences, and containment/remediation measures taken. |
| **Affected Data Subjects** | **Without undue delay** (if high risk to rights and freedoms) | **NDPA 2023 Section 40(3)**: Plain-language notification with protective steps (e.g., PIN/password reset, account monitoring). |
| **CBN (Central Bank of Nigeria) CSIRT** | **Within 24 hours** (for CBN-licensed banks/PSPs/MMOs) | Submit cybersecurity incident report per CBN Risk-Based Cybersecurity Framework & Guidelines for Deposit Money Banks / Payment Service Providers. |

---

## Phase 6 — Post-Incident Closure (Within 5 Business Days)
- Publish blameless postmortem covering root cause, exact UTC timeline, blast radius, and failed/missing controls.
- Convert every gap into a permanent regression check (unit test, Semgrep rule, Trivy policy, or Terraform guardrail) before closing the incident ticket.
