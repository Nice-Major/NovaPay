# AWS OIDC deployment setup for NovaPay

This document explains how to complete the AWS setup that the repository is already prepared for.

## 1. Create the GitHub OIDC trust role

Deploy the CloudFormation template in `infra/aws/github-oidc-deploy-role.yaml` using an AWS account that will host the staging stack.

```bash
aws cloudformation deploy \
  --stack-name novapay-github-oidc \
  --template-file infra/aws/github-oidc-deploy-role.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    GitHubOrg=YOUR_GITHUB_ORG \
    GitHubRepo=NovaPay \
    GitHubBranch=main \
    StackName=novapay-staging
```

## 2. Add the role ARN as a GitHub secret

GitHub repository settings:

- Secret name: `AWS_DEPLOY_ROLE_ARN`
- Value: the ARN returned by the CloudFormation stack or IAM role output

Also set:

- Variable: `AWS_REGION`
- Value: your target region, for example `us-east-1`

## 3. Confirm GitHub Actions trust

The role trusts the GitHub OIDC token for the exact repository and branch:

`repo:<ORG>/<REPO>:ref:refs/heads/main`

This ensures GitHub Actions uses short-lived credentials instead of long-lived AWS keys.

## 4. Deploy the app

Once the repository secret and variable are configured, the next push to `main` will trigger the deployment job in `.github/workflows/pipeline.yml`.

## 5. Smoke test the staging API

After deployment, verify these paths:

- `/health`
- `/ready`
- `/version`
- `/wallets/demo-001`

Use the `ApiUrl` CloudFormation output to test the live deployment.

## 6. Clean up after the demo

If the stack is only for interview or staging validation, remove it after testing to minimize unnecessary cost.

```bash
aws cloudformation delete-stack --stack-name novapay-staging
```
