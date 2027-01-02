# 0009. AWS with Terraform: Fargate, RDS, no NAT, write-only secrets

Status: accepted, 2026-12-30

## Context

DocuMind runs on Docker Compose. The goal here is the same service on AWS,
defined as code, cheap enough to deploy for a demo and destroy the same
day, and safe by construction: no public database, no long-lived AWS keys,
no secrets in the Terraform state.

## Decision

`infra/aws/` (Terraform 1.17, AWS provider 6.x):

| Piece | Choice | Instead of |
|---|---|---|
| Compute | **ECS Fargate**, one task (0.5 vCPU, 1 GB: the embedding model is in memory) | EC2 (patching a host), Lambda (model load on every cold start, 10 GB image limit), App Runner (less control over networking) |
| Entry | **ALB**, HTTP, ingress only from `allowed_cidrs` (your IP) | HTTPS needs a domain for the certificate: a listener on 443 plus ACM is the next step with one |
| Database | **RDS PostgreSQL 17** with pgvector, private subnets, not publicly accessible, encrypted, reachable only from the task's security group | Aurora (dearer at this size), Postgres in a container (no backups, state on ephemeral disk) |
| Cache | **None**: DocuMind fails open without Redis (ADR 0006) | ElastiCache (a node per hour for a cache the demo doesn't need) |
| Egress | Tasks in **public subnets with a public IP**, inbound only from the ALB | A NAT gateway costs more per month than everything else here combined; VPC endpoints for ECR, SSM and logs cost per endpoint-hour too |
| Secrets | **SSM Parameter Store SecureString**, written with **write-only** arguments (`value_wo`, `password_wo`) from **ephemeral** random passwords | Plain `password`/`value`: Terraform would store them in the state file |
| Images | **ECR**, immutable tags, scan on push, keep the last 10 | Docker Hub (rate limits, another credential) |
| IAM | Execution role: pull from this repo, write this log group, read exactly these parameters. **No task role**: the app calls no AWS API | One broad role, or `ssm:*` |
| State | S3 with native lock files (`use_lockfile`), versioned and encrypted bucket | DynamoDB locking (deprecated in favour of S3 lock files) |
| CI auth | GitHub **OIDC** to an IAM role (step 2) | Access keys stored as GitHub secrets |
| Cost | An AWS Budgets alarm by email, created first | Finding out from the bill |

The Gemini API key is not created by Terraform: the operator writes it to
SSM once (`aws ssm put-parameter --type SecureString`), so it never passes
through Terraform at all. Terraform only grants the task permission to read
that one parameter name.

## Tested without an AWS account

`terraform test` runs the configuration against **mocked providers**: no
credentials, no API calls, no cost, so it runs in CI on every PR. The tests
assert what must stay true (database private and encrypted, only the app
can reach it, the execution role reads only its own parameters, no
`0.0.0.0/0` on the load balancer unless asked for, log retention set, no
password in the state) and each was shown to fail when broken. TFLint and
Trivy check the rest.

## Deploying from CI (step 2)

- **OIDC, not access keys.** The workflow asks GitHub for a signed token;
  AWS exchanges it for 1-hour credentials. Nothing long-lived to leak or
  rotate. The role's trust policy matches the token's `sub` exactly:
  `repo:<owner>/DocuMind:environment:aws-demo`. A fork, another repository,
  or a job without that environment (which can require a reviewer) gets
  nothing. `StringLike` with `repo:<owner>/*` is the common mistake; a test
  refuses it.
- **The deploy role is broad by service, narrow by scope.** Terraform must
  create networks, databases and roles, so least privilege by action list
  would be a long, brittle policy. Instead: service-wide actions only in the
  deploy region; IAM only on `documind-*` roles, passable only to ECS tasks;
  no users, access keys or managed-policy attachment. The role is named
  `github-deploy-documind`, outside `documind-*`, so it can't widen itself.
  A permissions boundary would be the next step for a shared account.
- **Bootstrap is separate and local.** The state bucket and the deploy role
  can't be created by the workflow that needs them. A small configuration,
  applied once by a human, creates them; its own state is local, holds no
  secret, and every resource in it can be re-imported.
- **Plan, then apply that plan.** `apply` applies the saved plan file, so what
  runs is what was planned in the same job. `concurrency` stops two deploys
  racing on the state (the S3 lock file backs that up).
- **Migrations run after the new version starts**, as a one-off task whose
  exit code fails the job. That's only safe if migrations stay backward
  compatible: add in one release, remove in a later one (expand/contract).
- **Scanners miss things.** Trivy didn't flag the deploy role's `ec2:*` on
  `Resource: "*"`; it doesn't evaluate the policy built in `locals`. The
  test that holds it to one region does. Scan and test; neither replaces
  the other.

## Consequences

- HTTP only, restricted to your IP, until there is a domain.
- Public task IPs are inbound-closed (the security group admits only the
  ALB), but outbound goes straight to the internet; with a NAT gateway it
  wouldn't need a public address at all. The trade is cost.
- One task, one database instance in one AZ: a demo, not high availability.
  Production would run two tasks across AZs and a Multi-AZ database.
