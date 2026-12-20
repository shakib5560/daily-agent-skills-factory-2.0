---
name: database-migration-safety
description: Plan, review, and execute zero-downtime relational database schema migrations in PostgreSQL and MySQL. Use when adding/renaming/dropping columns or tables, creating indexes, backfilling large tables, resolving migration lock timeouts, or designing expand-and-contract rollouts.
---

# Database Migration Safety

Execute relational schema changes without table locks, downtime, or incompatible code-schema skew during rolling deployments.

## Core Rules for Zero-Downtime Rollouts

During a rolling deploy, **old and new application versions run simultaneously** against the same database. Every migration must be compatible with both versions:

1. **Never lock hot tables for long durations**: Set explicit `lock_timeout` and `statement_timeout` so a blocked DDL statement fails fast instead of queuing all application reads/writes behind it.
2. **Separate DDL from large data backfills**: Never backfill millions of rows in the same transaction as schema changes; batch updates with pauses.
3. **Use Expand-and-Contract for destructive changes**: Never rename or drop a column/table while live application code still reads or writes it.

## Unsafe Operations & Safe Alternatives

| Operation | Risk (PostgreSQL / MySQL) | Safe Zero-Downtime Pattern |
| :--- | :--- | :--- |
| `CREATE INDEX idx ON tbl(col)` | Blocks writes (`SHARE` lock in PG) | `CREATE INDEX CONCURRENTLY` (PG, outside transaction) / `ALGORITHM=INPLACE, LOCK=NONE` (MySQL) |
| `ALTER TABLE ADD COLUMN ... NOT NULL` (no default / volatile default) | Rewrites table or fails old inserts lacking the column | Add nullable first, deploy dual-write, backfill, then add `NOT NULL` constraint |
| `ALTER TABLE ADD CONSTRAINT ... FOREIGN KEY` | Acquires `SHARE ROW EXCLUSIVE` on both tables and scans table | `ADD CONSTRAINT ... NOT VALID` then `VALIDATE CONSTRAINT` in a separate step (PG) |
| `ALTER TABLE ADD CONSTRAINT ... CHECK` | Scans full table under `ACCESS EXCLUSIVE` lock | `ADD CONSTRAINT ... CHECK (...) NOT VALID` then `VALIDATE CONSTRAINT` (PG) |
| `ALTER TABLE RENAME COLUMN` | Immediately breaks old app instances | Expand-and-Contract across 3+ deploys (see below) |
| `DROP COLUMN` / `DROP TABLE` | Breaks old app instances & cached query plans | Stop reading/writing in code first, deploy, wait for drain, then drop |
| Changing column type (e.g., `INT` -> `BIGINT`) | Full table rewrite under exclusive lock | Add new shadow column, dual-write, backfill, swap via view or expand-contract |

## Workflow

### Step 1: Guard Every Migration Session with Timeouts

In PostgreSQL, a single waiting `ALTER TABLE` (requiring `ACCESS EXCLUSIVE`) blocks **all subsequent `SELECT`, `INSERT`, and `UPDATE` queries** behind it in the lock queue. Always bound wait time:

```sql
-- PostgreSQL safe migration header
SET lock_timeout = '3s';
SET statement_timeout = '30s';
```

If a migration fails due to `lock_timeout`, retry automatically with exponential backoff rather than letting it stall production traffic.

### Step 2: Execute Expand-and-Contract for Breaking Schema Changes

Example: Renaming `users.full_name` to `users.display_name` safely.

1. **Deploy 1 (Expand)**: Add the new column as nullable.
   ```sql
   SET lock_timeout = '3s';
   ALTER TABLE users ADD COLUMN display_name TEXT;
   ```
2. **Deploy 2 (Dual-Write & Fallback Read)**: Update application code to write both `full_name` and `display_name`, and read `COALESCE(display_name, full_name)`.
3. **Backfill (Out-of-Band Batching)**: Populate historical rows in small chunks to avoid replication lag and autovacuum starvation.
   ```sql
   -- Example PostgreSQL batched backfill loop (run in worker/script)
   UPDATE users
   SET display_name = full_name
   WHERE id IN (
     SELECT id FROM users
     WHERE display_name IS NULL AND full_name IS NOT NULL
     ORDER BY id
     LIMIT 1000
   );
   -- Sleep 50-200ms between batches and monitor replica lag
   ```
4. **Deploy 3 (Enforce & Switch Reads)**: Add `NOT VALID` check constraint if `NOT NULL` is needed, validate it, and switch app reads/writes strictly to `display_name`.
   ```sql
   ALTER TABLE users
     ADD CONSTRAINT users_display_name_not_null
     CHECK (display_name IS NOT NULL) NOT VALID;

   ALTER TABLE users VALIDATE CONSTRAINT users_display_name_not_null;
   ```
   *(In PostgreSQL 12+, once a validated `CHECK (col IS NOT NULL)` exists, `ALTER COLUMN col SET NOT NULL` is instant on PG 12+? Note: verify version—keep the validated check constraint or test `SET NOT NULL` lock behavior on staging.)*
5. **Deploy 4 (Contract)**: Drop the old `full_name` column after confirming zero references in queries, views, analytics jobs, or ORM models.

### Step 3: Safe Index Creation in PostgreSQL

`CREATE INDEX CONCURRENTLY` cannot run inside a `BEGIN ... COMMIT` transaction block. Most migration tools wrap files in a transaction by default—disable transaction wrapping for index migrations (e.g., `-- migrate:no-transaction` or `disable_ddl_transaction!`).

```sql
-- Run outside a transaction block
SET lock_timeout = '0'; -- CONCURRENTLY waits for running snapshots without blocking new writes
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_user_status
  ON orders (user_id, status);
```

Always check `pg_index.indisvalid` afterward; if `CREATE INDEX CONCURRENTLY` fails mid-run, it leaves an `INVALID` index that slows writes without serving queries. Drop and recreate it:

```sql
SELECT indexrelid::regclass, indisvalid
FROM pg_index
WHERE NOT indisvalid;
-- If found: DROP INDEX CONCURRENTLY <index_name>;
```

### Step 4: Pre-Deployment Checklist

- [ ] **Lock impact audited**: Does every statement avoid long `ACCESS EXCLUSIVE` or table-rewriting locks?
- [ ] **Rollback path verified**: Can the application roll back to the previous commit *without* running a destructive down-migration?
- [ ] **ORM / framework side-effects checked**: Did your ORM auto-generate a `DROP` + `ADD` instead of an additive migration, or lock-heavy `DEFAULT`?
- [ ] **Replication & vacuum impact assessed**: Are backfills chunked (`1,000–5,000` rows) with replica-lag checks?
- [ ] **Downstream consumers checked**: Have read replicas, CDC pipelines (Debezium), and ETL/BI views been accounted for before dropping or renaming?
