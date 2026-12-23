---
name: feature-flag-and-rollout-safety
description: Design and operate safe feature flags, progressive canary rollouts, kill switches, and stale-flag cleanups across backend and frontend services. Use whenever adding a new feature flag, implementing percentage or ring rollouts, fixing UI flicker or SSR hydration mismatches from flag evaluation, separating release flags from ops kill switches, preventing PII leaks in client flag payloads, or retiring old flags without breaking active traffic.
---

# Feature Flag and Rollout Safety

Ship code continuously behind deterministic, fail-safe flags so risky launches roll forward gradually and bad releases revert in seconds without a redeploy.

## Core Principles

1. **Decouple deploy from release**: Merging incomplete code behind an off-by-default release flag prevents long-lived feature branches and risky big-bang merges.
2. **Every flag needs an owner, a type, and an expiration**: Temporary release flags that outlive their launch turn into dead code paths and combinatorial test debt. Classify flags at creation so short-lived rollout flags get removed promptly while long-lived kill switches stay tested.
3. **Never leak targeting rules or PII to browsers**: Sending full targeting rules or internal customer lists to client bundles exposes business logic and private emails. Evaluate sensitive rules server-side and send only resolved boolean/variant values to the browser.

## Workflow

### Step 1: Classify the Flag Before Creating It

| Flag Type | Purpose | Lifetime | Default on SDK Failure |
| :--- | :--- | :--- | :--- |
| **Release** | Hide unfinished work or roll out a feature progressively | Days to weeks (delete after 100%) | Safe old behavior (`false` / control) |
| **Ops / Kill Switch** | Shed load, disable heavy third-party integration, degrade gracefully | Permanent | Safe degraded or conservative mode |
| **Experiment (A/B)** | Measure causal metric impact across randomized cohorts | Fixed experiment window | Control variant |
| **Permission / Entitlement** | Gate paid plan features or beta access | Long-lived (prefer billing/RBAC store) | Deny / minimum tier |

Name flags consistently with `<domain>.<feature-or-action>` (e.g., `checkout.new-tax-engine`), avoiding negative names (`disable_new_ui`) that create confusing double negatives (`!disable_new_ui`).

### Step 2: Guarantee Deterministic, Sticky Bucketing

Percentage rollouts must assign the same user or tenant consistently across requests, pods, and page reloads without storing per-user state:

- **Hash `flag_key + ":" + bucketing_key` (SHA-256 or MurmurHash3)**: Including `flag_key` in the hash prevents every 10% rollout from hitting the exact same 10% of users.
- **Pick one stable bucketing key**: Use `user_id` for logged-in UX, `org_id` for B2B features (so coworkers see consistent UI), or an anonymous device cookie for pre-auth funnels. Never mix `user_id` and `session_id` mid-rollout unless cross-boundary shifts are expected.

### Step 3: Prevent Inconsistent Evaluation, SSR Flicker, and Test Blind Spots

- **Evaluate once per request or session boundary**: Snapshot flag values at the start of an HTTP request, background job, or React SSR render and pass the resolved context downstream. Reading live flags multiple times mid-transaction can run step A on the new path and step B on the old path.
- **Bootstrap client SDKs from the server**: On SSR/hybrid apps, pass resolved flag values in initial page data so the client never renders control HTML and then flashes to treatment 200ms later (which hurts CLS and confuses users).
- **Test both states**: Every release flag adds two live paths. Run unit/integration tests for both `flag=false` and `flag=true` in CI, and keep business logic isolated behind a clean branch boundary rather than sprinkling `if flag` across 20 files.

### Step 4: Roll Out Progressively with Automated Stop Conditions

1. **Internal dogfooding** (`staff == true` or internal orgs) -> verify telemetry, logs, and latency.
2. **Canary slice** (`1% -> 5% -> 25% -> 50% -> 100%`) -> watch error rate, P95 latency, and saturation at each step before advancing.
3. **Kill-switch drill**: Verify flipping the flag back to `false` restores baseline behavior immediately without corrupting database records written while enabled (use backward-compatible schemas).

### Step 5: Retire Release Flags Cleanly

See [flag-lifecycle-and-testing.md](references/flag-lifecycle-and-testing.md) for deterministic bucketing code, stale-flag CI checks, and safe multi-step flag deletion. Always wait until 100% rollout has baked cleanly before deleting the old branch, and remove the flag definition from the flag service *only after* all running app versions have stopped reading it.

## Verification Checklist

- [ ] **Fail-safe defaults**: Disconnecting or timing out the flag provider falls back to the safe control/degraded path with zero unhandled exceptions.
- [ ] **Single-evaluation consistency**: Request/job handlers resolve flags once into an immutable context object rather than re-evaluating mid-flight.
- [ ] **No client rule leaks**: Browser payloads contain only evaluated flag results for the current user, not full targeting rules or other tenants' IDs.
- [ ] **Dual-path CI coverage**: Automated tests exercise both `on` and `off` variants for active release and kill-switch flags.
- [ ] **Cleanup ticket scheduled**: Every temporary release flag has an owner and removal target date tracked alongside the rollout.
