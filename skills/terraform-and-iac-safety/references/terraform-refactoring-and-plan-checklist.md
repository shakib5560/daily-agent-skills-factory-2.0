# Terraform Refactoring and Plan Inspection Reference

## 1. Safe CI Plan-and-Apply Workflow

Never run `terraform apply -auto-approve` blindly in CI without persisting the reviewed plan file. A drift between PR review time and merge time can destroy resources silently.

```bash
# On Pull Request (read-only role if possible, or plan-only):
terraform init -input=false
terraform fmt -check -recursive
terraform validate
terraform plan -input=false -lock=true -out=tfplan
terraform show -no-color tfplan > plan.txt

# On Merge (apply the exact approved plan artifact, or re-plan with strict destroy check):
terraform apply -input=false tfplan
```

## 2. How to Read `terraform plan` Danger Signals

Always inspect the summary and every resource header before approving:

- `-/+ destroy and then create replacement` (`# forces replacement`): Inspect *which* attribute triggered replacement (marked `# forces replacement` inline). Common culprits: changing `availability_zone`, `vpc_id`, `subnet_id`, `engine_version` across major bounds, `kms_key_id`, or renaming a `for_each` key.
- `# (1 unchanged attribute hidden)` or `~ update in-place`: Verify in-place changes don't cause downtime (e.g., RDS instance class resize reboots the DB unless `apply_immediately = false` schedules it in the maintenance window).
- `<= read during apply` (data source deferred): Happens when a data source depends on a resource attribute not known until apply. Ensure downstream `for_each` keys don't depend on unknown apply-time values (Terraform will fail plan if `for_each` keys are unknown).

## 3. Migrating `count` to `for_each` Without Recreating Resources

Suppose you have an existing resource deployed with `count`:

```hcl
# Before
resource "aws_sqs_queue" "worker" {
  count = length(var.queue_names) # ["orders", "billing"]
  name  = var.queue_names[count.index]
}
```

Refactor to `for_each` and add one `moved` block per existing index:

```hcl
# After
resource "aws_sqs_queue" "worker" {
  for_each = toset(var.queue_names)
  name     = each.key
}

moved {
  from = aws_sqs_queue.worker[0]
  to   = aws_sqs_queue.worker["orders"]
}

moved {
  from = aws_sqs_queue.worker[1]
  to   = aws_sqs_queue.worker["billing"]
}
```

Run `terraform plan` and confirm it reports **0 to add, 0 to change, 0 to destroy** (only state moves). Keep `moved` blocks in the codebase until every environment (dev, staging, prod) has applied them at least once.

## 4. Handling Out-of-Band Drift

When `terraform plan` reports unexpected drift (someone edited a security group or tag in the cloud console):

1. **Inspect before reverting**: Check CloudTrail / audit logs to learn *why* the change was made (emergency incident fix vs accidental ClickOps).
2. **Choose one of three paths**:
   - **Code is right**: Apply Terraform to restore desired state.
   - **Live change is right**: Update `.tf` code to match reality, run `terraform plan`, and verify `No changes`.
   - **Managed externally (e.g., ASG desired capacity, ECS task image tag)**: Add that specific attribute to `lifecycle { ignore_changes = [...] }` with a comment explaining what external system owns it.
