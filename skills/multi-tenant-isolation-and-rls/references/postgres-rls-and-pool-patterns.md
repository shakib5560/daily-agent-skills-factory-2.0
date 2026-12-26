# PostgreSQL RLS & Connection Pool Patterns

## 1. Roles, Table Setup, and Fail-Closed Policies

Create a dedicated unprivileged runtime role for your application server so RLS is always enforced:

```sql
-- Run as admin / migration role
CREATE ROLE app_runtime NOINHERIT LOGIN PASSWORD '...';
-- Ensure NOSUPERUSER and NOBYPASSRLS (defaults, explicit for clarity)
ALTER ROLE app_runtime NOSUPERUSER NOBYPASSRLS;

GRANT USAGE ON SCHEMA public TO app_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_runtime;
```

Define the tenant policy on each tenant-scoped table using `NULLIF(..., '')` so unset/reset session variables evaluate safely to `NULL` and match zero rows:

```sql
CREATE TABLE invoices (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL,
    amount_cents BIGINT NOT NULL,
    status      TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Lead composite indexes with tenant_id so RLS filters hit the index efficiently
CREATE INDEX idx_invoices_tenant_created
    ON invoices (tenant_id, created_at DESC);

ALTER TABLE invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE invoices FORCE ROW LEVEL SECURITY;

CREATE POLICY invoices_tenant_isolation ON invoices
    AS RESTRICTIVE
    FOR ALL
    TO app_runtime
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
```

- Why `WITH CHECK` matters: `USING` filters `SELECT`/`UPDATE`/`DELETE` visibility, whereas `WITH CHECK` prevents a tenant from inserting or updating a row with another tenant's `tenant_id`.
- Why `AS RESTRICTIVE`: If you later add secondary policies (for example, role-based visibility within a tenant), a `RESTRICTIVE` policy acts as an `AND` gate that permissive policies can never accidentally widen. (Note: PostgreSQL requires at least one `PERMISSIVE` policy on the table for rows to be accessible—either make the tenant isolation policy `PERMISSIVE` when it is the sole policy, or pair a `RESTRICTIVE` tenant gate with a `PERMISSIVE` role policy.)

## 2. Transaction-Local Context with Connection Pools (PgBouncer / RDS Proxy)

Never run `SET app.tenant_id = '...'` at session scope when using transaction-mode pooling:

- **Unsafe**: `SET app.tenant_id = 'ten-a'` persists on the underlying PostgreSQL backend connection until overwritten or reset. The next request on that pooled socket—even for another tenant or an unauthenticated route—inherits `'ten-a'`.
- **Safe**: Always open an explicit transaction and pass `is_local = true`:

```sql
BEGIN;
SELECT set_config('app.tenant_id', $1, true);
-- Execute queries / DML here; context clears automatically on COMMIT or ROLLBACK
COMMIT;
```

### TypeScript (`pg` / Drizzle) Helper

```typescript
export async function withTenantTx<T>(
  pool: Pool,
  tenantId: string,
  fn: (client: PoolClient) => Promise<T>,
): Promise<T> {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    await client.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
    const result = await fn(client);
    await client.query('COMMIT');
    return result;
  } catch (err) {
    await client.query('ROLLBACK');
    throw err;
  } finally {
    client.release();
  }
}
```

### Python (SQLAlchemy Async) Helper

```python
from sqlalchemy import text

async def run_in_tenant_tx(session, tenant_id: str, fn):
    async with session.begin():
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
        return await fn(session)
```

## 3. Bypass Paths for Admin / Cross-Tenant Operations

Avoid disabling RLS or sharing `BYPASSRLS` credentials in the main web app:
- Put billing reconcilers, GDPR deletion jobs, or support tools behind a separate service/credential with audited read scopes, or iterate tenant-by-tenant using `withTenantTx(pool, tenantId, ...)` so each step remains strictly bounded.
- When debugging slow RLS queries with `EXPLAIN (ANALYZE, BUFFERS)`, test as `app_runtime` inside a transaction with `set_config` so PostgreSQL evaluates the exact RLS filter plan rather than a superuser plan.
