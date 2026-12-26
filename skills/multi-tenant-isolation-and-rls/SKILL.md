---
name: multi-tenant-isolation-and-rls
description: Design and audit multi-tenant SaaS data isolation using PostgreSQL Row-Level Security (RLS), transaction-safe connection pooling, tenant-scoped caching and object storage, and cross-tenant IDOR prevention. Use whenever building multi-tenant schemas, writing RLS policies, configuring PgBouncer with SET LOCAL, auditing authorization boundaries, or debugging cross-tenant data leaks.
---

# Multi-Tenant Isolation & RLS

Prevent cross-tenant data exposure (IDOR and missing `WHERE tenant_id = ...` bugs) with defense in depth across authentication middleware, database Row-Level Security, caches, object storage, and async workers.

## Core Principles

1. **Never rely solely on developer memory for `WHERE tenant_id = ?`**: A single forgotten ORM scope or raw SQL join exposes every customer's data. Enforce tenant boundaries at the database layer via PostgreSQL Row-Level Security (RLS).
2. **Fail closed when tenant context is absent**: If `app.tenant_id` is unset or empty, RLS policies must return zero rows and block writes—never fall back to unrestricted access.
3. **Respect connection pool boundaries**: Poolers like PgBouncer (in transaction mode) and RDS Proxy reuse backend connections across requests from different tenants. Session-level `SET app.tenant_id` leaks tenant identity to the next request; always use transaction-scoped `SET LOCAL` inside an explicit transaction.

## Workflow

### Step 1: Establish Verified Tenant Context at the Edge

- **Derive `tenant_id` from verified credentials**: Read the tenant identifier from the verified JWT claim, session record, or API key mapping—and verify the authenticated user still holds active membership in that tenant before proceeding. Never trust an unverified `X-Tenant-Id` header or `tenant_id` body field without checking membership.
- **Normalize 403/404 responses on foreign IDs**: When a user requests `/invoices/inv_other_tenant`, return `404 Not Found` (matching RLS filtering) rather than revealing existence with a distinct error message.

### Step 2: Configure PostgreSQL RLS Safely for Connection Pools

1. **Separate migration role from runtime role**: Table owners bypass RLS by default unless `FORCE ROW LEVEL SECURITY` is set, and superusers / `BYPASSRLS` roles always bypass RLS. Run migrations as an owner role, and connect the application using a dedicated unprivileged role (`NOSUPERUSER NOBYPASSRLS`).
2. **Enable and force RLS on every tenant-owned table**: Apply `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
3. **Use fail-closed `NULLIF` policy predicates**: `current_setting('app.tenant_id', true)` returns `''` (empty string) when reset, which throws a cast error if cast straight to `uuid`. Wrap it with `NULLIF(..., '')::uuid` so missing context evaluates cleanly to `NULL` (matching zero rows).
4. **Bind `SET LOCAL` inside explicit transactions**: Execute `SELECT set_config('app.tenant_id', $1, true)` (where `true` means transaction-local, equivalent to `SET LOCAL`) at the start of every DB transaction before running queries.

Consult [postgres-rls-and-pool-patterns.md](references/postgres-rls-and-pool-patterns.md) for production SQL policies, Drizzle/Prisma/SQLAlchemy middleware patterns, and PgBouncer transaction-pooling safeguards.

### Step 3: Index for Tenant Locality and Prevent Noisy Neighbors

- **Lead composite indexes with `tenant_id`**: Place `tenant_id` as the leftmost column on B-tree indexes (`(tenant_id, status, created_at DESC)` and `(tenant_id, id)`) so RLS predicates narrow scans to a single tenant's slice instead of scanning global indexes.
- **Include `tenant_id` in unique constraints where scoped**: Avoid leaking cross-tenant uniqueness (e.g., `UNIQUE (tenant_id, slug)` rather than `UNIQUE (slug)` unless globally unique by design).
- **Guard against noisy neighbors**: Enforce per-tenant rate limits, pagination caps, and `statement_timeout` so one large tenant's heavy export cannot exhaust connection pools for smaller tenants.

### Step 4: Scope Caches, Object Storage, and Background Jobs

Database RLS does not protect secondary stores:

- **Redis / Caches**: Prefix every key with `t:{tenant_id}:...` (e.g., `t:ten_123:permissions:usr_456`) via a central key-builder helper so two tenants can never collide or read each other's cached lookups.
- **Object Storage (S3 / GCS)**: Store uploads under `tenants/{tenant_id}/...`, verify the database record's `tenant_id` before issuing short-lived presigned URLs, and never accept client-controlled storage keys directly.
- **Background Jobs / Queues**: Enqueue `tenant_id` explicitly in every job payload, re-verify the tenant is active when the worker starts, and wrap the worker handler in the same `SET LOCAL app.tenant_id` transaction wrapper as HTTP requests.

## Verification Checklist

- [ ] **Unprivileged DB role verified**: Application connects with `rolsuper = false` and `rolbypassrls = false` (`SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user`).
- [ ] **Fail-closed without context**: Querying a tenant table without calling `set_config('app.tenant_id', ..., true)` returns 0 rows and rejects `INSERT`/`UPDATE`.
- [ ] **Cross-tenant integration tests pass**: Automated suite creates Tenant A and Tenant B records, authenticates as Tenant A, and verifies `GET`, `PATCH`, `DELETE`, search, cache reads, and presigned download attempts targeting Tenant B's IDs fail.
- [ ] **Pooler leak test passed**: Sequential transactions on the same pooled connection switch cleanly between Tenant A, unset context, and Tenant B without residual `app.tenant_id` values.
