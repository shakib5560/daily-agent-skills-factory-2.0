---
name: terraform-and-iac-safety
description: Author, refactor, review, and safely apply Terraform and OpenTofu infrastructure changes without accidental resource destruction, state corruption, or secret exposure. Use whenever writing or reviewing .tf files, interpreting terraform plan output, refactoring modules or renaming resources with moved or import blocks, fixing count-index recreation bugs, splitting large Terraform state files, configuring remote state locking, or preventing drift and accidental database/VPC deletion.
---

# Terraform and IaC Safety

Apply infrastructure changes predictably while protecting stateful resources (databases, KMS keys, VPCs, DNS zones) from accidental destruction or state drift.

## Core Principles

1. **Treat `terraform plan` as a production diff, not a formality**: A single `# forces replacement` (`-/+`) on a managed database, subnet, or load balancer can cause minutes of downtime or permanent data loss. Read every destroy and replace line before approving an apply.
2. **Isolate blast radius by lifecycle, not one giant state**: Never mix stateful foundation resources (VPCs, RDS clusters, KMS keys, IAM roots) with frequently deployed application resources (ECS services, Lambda versions, feature-flag configs) in the same state file.
3. **Refactor declaratively with `moved` and `import` blocks**: Legacy `terraform state mv` commands are one-off, unreviewed manual mutations. Declarative `moved {}` and `import {}` blocks live in Git, show up in PR diffs, and run safely across every environment (dev -> staging -> prod).

## Workflow

### Step 1: Enforce Remote State Locking, Version Pinning, and Layer Isolation

Every root module must declare explicit backend locking and constrained provider versions so two engineers or CI jobs never corrupt state concurrently:

```hcl
terraform {
  required_version = ">= 1.6, < 2.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }

  backend "s3" {
    bucket       = "acme-tf-state-prod"
    key          = "network/prod/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true # or dynamodb_table for older Terraform versions
  }
}
```

Split root modules by **rate of change and blast radius**:
- `00-foundation/` (VPC, DNS, KMS, IAM roles) — rarely touched, strict review
- `10-data/` (RDS, Redis, S3 buckets) — stateful, `prevent_destroy = true`
- `20-apps/` (compute, services, autoscaling) — frequent deploys, reads foundation/data via `terraform_remote_state` or SSM/data sources

### Step 2: Prefer `for_each` Over `count` for Named Collections

Using `count` on a list indexes resources by position (`[0]`, `[1]`, `[2]`). Removing or inserting an element in the middle shifts every subsequent index and forces Terraform to destroy and recreate healthy resources:

```hcl
# Dangerous: removing "ops" shifts "dev" from [2] -> [1] and recreates it
variable "buckets" { default = ["logs", "ops", "dev"] }
resource "aws_s3_bucket" "this" {
  count  = length(var.buckets)
  bucket = "acme-${var.buckets[count.index]}"
}

# Safe: keyed by stable string identifier
variable "buckets" { default = toset(["logs", "ops", "dev"]) }
resource "aws_s3_bucket" "this" {
  for_each = var.buckets
  bucket   = "acme-${each.key}"
}
```

Reserve `count` strictly for binary feature toggles (`count = var.enable_waf ? 1 : 0`).

### Step 3: Guard Stateful Resources with `lifecycle` Rules

Protect critical resources from accidental replacement or deletion, and avoid zero-capacity gaps during unavoidable replacements:

```hcl
resource "aws_db_instance" "primary" {
  # ...
  deletion_protection = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_acm_certificate" "api" {
  # ...
  lifecycle {
    create_before_destroy = true
  }
}
```

Note: `prevent_destroy = true` only protects resources *still present in `.tf` code*; removing the entire `resource` block from `.tf` bypasses `prevent_destroy`, which is why provider-level `deletion_protection = true` and `plan` review remain essential.

### Step 4: Refactor Safely Without Destroying Resources

When renaming a resource, moving resources into a module, or migrating `count` -> `for_each`, use `moved` blocks so Terraform updates state pointers instead of destroying and recreating live infrastructure:

```hcl
moved {
  from = aws_s3_bucket.logs
  to   = module.storage.aws_s3_bucket.this["logs"]
}
```

For existing cloud resources created manually (ClickOps) or imported from another account, use declarative `import {}` blocks (Terraform 1.5+) and verify the subsequent plan shows **0 to destroy**:

```hcl
import {
  to = aws_sqs_queue.orders_dlq
  id = "https://sqs.us-east-1.amazonaws.com/123456789012/orders-dlq"
}
```

See [terraform-refactoring-and-plan-checklist.md](references/terraform-refactoring-and-plan-checklist.md) for `count` -> `for_each` migration examples, CI `plan`-then-`apply` artifact commands, and plan-triage rules.

### Step 5: Protect Secrets in Variables and State

Terraform state files store attribute values in **plaintext JSON** inside the backend bucket. Reduce exposure:

- Mark sensitive inputs and outputs with `sensitive = true` so CI logs and `terraform output` do not print them.
- **Avoid passing long-lived secrets through Terraform variables when possible**: Prefer provisioning an empty secret container (`aws_secretsmanager_secret`) or IAM role via Terraform and populating secret values out-of-band (or via `ephemeral` / write-only attributes in Terraform 1.10+ / provider-managed rotation like `manage_master_user_password = true` on RDS).
- Lock down state bucket IAM access to CI/admin roles only, with versioning and KMS encryption enabled.

## Verification Checklist

- [ ] **Format and static validation pass**: `terraform fmt -check -recursive` and `terraform validate` succeed cleanly.
- [ ] **Saved plan audited**: `terraform plan -out=tfplan` shows zero unexpected `-/+` replacements or `-` destroys on stateful resources, and CI applies the exact saved `tfplan` artifact.
- [ ] **No `count` on dynamic lists**: Collections of queues, buckets, IAM policies, or subnets use `for_each` with stable map/set keys.
- [ ] **Stateful guards enabled**: Databases, state buckets, and KMS keys have `prevent_destroy = true` and provider deletion protection enabled.
- [ ] **Secrets kept out of logs/plain outputs**: Sensitive variables and outputs set `sensitive = true` and avoid plaintext secret literals in `.tfvars` committed to Git.
