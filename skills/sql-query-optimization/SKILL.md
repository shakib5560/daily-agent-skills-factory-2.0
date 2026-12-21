---
name: sql-query-optimization
description: Diagnose and fix slow SQL queries, suboptimal execution plans, N+1 ORM loops, missing or poorly ordered indexes, and slow pagination in PostgreSQL and MySQL. Use whenever reviewing EXPLAIN ANALYZE output, debugging high database CPU or latency spikes, optimizing JOINs/GROUP BY/ORDER BY queries, designing composite or covering indexes, or refactoring slow ORM queries and OFFSET pagination.
---

# SQL Query Optimization

Identify and eliminate database bottlenecks at the query and index layer using execution-plan evidence rather than guesswork.

## Core Principles

1. **Measure the real plan, not just syntax**: An identical query can use an Index Scan in staging (1,000 rows) and degrade to a Sequential Scan in production (10M rows). Always inspect `EXPLAIN (ANALYZE, BUFFERS)` in PostgreSQL or `EXPLAIN ANALYZE` in MySQL before rewriting.
2. **Optimize for rows touched, not query length**: Latency scales with pages read from disk or shared buffers. Shrinking the working set early (via selective predicates, sargable filters, and covering indexes) beats micro-optimizing SQL formatting.
3. **Avoid blind index proliferation**: Every additional B-tree index slows down `INSERT`/`UPDATE`/`DELETE` and consumes shared buffer cache. Prefer well-ordered composite, partial, or covering indexes over single-column indexes on every column.

## Workflow

### Step 1: Capture and Read the Execution Plan

Always collect buffer/I/O metrics alongside timing so you can distinguish CPU-bound work from disk-bound or cache-miss work:

```sql
-- PostgreSQL (run inside a rolled-back transaction for DML!)
BEGIN;
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
SELECT id, status, created_at
FROM orders
WHERE customer_id = 42 AND status = 'paid'
ORDER BY created_at DESC
LIMIT 20;
ROLLBACK;
```

If you have PostgreSQL `FORMAT JSON` output, run the bundled analyzer script to surface the worst nodes automatically:

```bash
python3 scripts/analyze_pg_explain.py plan.json
```

When reading a plan manually, focus on four signals:
- **Exclusive time**: `actual total time` minus child nodes' times shows where CPU/I/O was actually spent (note: multiply per-loop times by `loops`).
- **Row estimation skew**: When `actual rows` differs from `planned rows` by >10x, the planner may pick a Nested Loop instead of a Hash Join. Run `ANALYZE table_name;` or check correlated columns (`CREATE STATISTICS`).
- **Rows Removed by Filter**: A scan reading 500,000 rows only to discard 499,500 means the filter column is missing from the index.
- **Spills & Temp I/O**: `Sort Method: external merge Disk` or `Temp Read/Written` indicates `work_mem` is too small for the sort/hash, or an index can eliminate the sort entirely.

### Step 2: Apply the ESR Rule for Composite B-Tree Indexes

Order composite index columns using **Equality -> Sort -> Range (ESR)** because a B-tree stays sorted left-to-right only while leading columns are fixed to a single value:

1. **Equality (`=`, `IN`)**: Put equality predicates first (most selective or most common equality columns).
2. **Sort (`ORDER BY`)**: Put sort columns next so PostgreSQL/MySQL can return rows in order without a separate `Sort` node.
3. **Range (`>`, `<`, `BETWEEN`)**: Put range filters last, since a range breaks sort order for any column that follows it.

```sql
-- Query: WHERE tenant_id = $1 AND status = 'open' AND created_at >= $2 ORDER BY priority DESC
-- Best when filtering on tenant + status and sorting/limiting by priority:
CREATE INDEX CONCURRENTLY idx_tickets_tenant_status_priority
  ON tickets (tenant_id, status, priority DESC)
  INCLUDE (title, assignee_id);
```

- **Use `INCLUDE` (PostgreSQL) for covering indexes**: Adding non-filtered `SELECT` columns via `INCLUDE` enables an **Index Only Scan** (avoiding heap table lookups) without bloating the B-tree search key.
- **Use partial indexes (`WHERE ...`) for skewed data**: If 98% of rows have `status = 'archived'` and queries only look for `status = 'pending'`, index `WHERE status = 'pending'` to keep the index tiny and hot in RAM.

### Step 3: Fix Non-Sargable Predicates and Common Anti-Patterns

A predicate is **non-sargable** when wrapping a column in a function or implicit cast prevents the engine from using a B-tree index:

| Anti-Pattern | Why It Breaks Indexes | Fast Sargable Rewrite |
| :--- | :--- | :--- |
| `WHERE DATE(created_at) = '2026-12-01'` | Function on column forces full scan | `WHERE created_at >= '2026-12-01' AND created_at < '2026-12-02'` |
| `WHERE LOWER(email) = 'a@b.com'` | Raw index on `email` is ignored | Create expression index on `(LOWER(email))` or use `citext` |
| `WHERE amount * 1.1 > 100` | Arithmetic on column prevents range scan | `WHERE amount > 100 / 1.1` |
| `WHERE status != 'deleted'` / `OR` across columns | Negations and cross-column `OR` prevent single B-tree range | Rewrite `OR` as `UNION ALL` (if disjoint) or use partial index `WHERE status != 'deleted'` |
| `WHERE name LIKE '%foo%'` | Leading wildcard cannot use B-tree prefix | Use PostgreSQL `pg_trgm` GIN index (`gin_trgm_ops`) or full-text `tsvector` |

### Step 4: Replace Slow `OFFSET` Pagination with Keyset Pagination

`OFFSET 50000 LIMIT 20` forces the database to fetch and discard 50,020 rows on every page request, degrading linearly with page depth. Use **keyset (cursor) pagination** on a deterministic unique tie-breaker:

```sql
-- Slow: degrades as page number grows
SELECT id, created_at, total_cents
FROM invoices
WHERE account_id = $1
ORDER BY created_at DESC, id DESC
LIMIT 20 OFFSET 50000;

-- Fast: constant O(log N) seek using (account_id, created_at DESC, id DESC) index
SELECT id, created_at, total_cents
FROM invoices
WHERE account_id = $1
  AND (created_at, id) < ($2, $3)
ORDER BY created_at DESC, id DESC
LIMIT 20;
```

### Step 5: Eliminate N+1 Queries in Application / ORM Code

N+1 queries happen when code executes 1 query for N parent rows and then N round-trip queries inside a loop for child records. Even when each child query takes 1 ms, N = 500 adds 500+ ms of network/serialization overhead and exhausts connection pools.

- **Eager load with batched `IN` / `ANY($1)`**: Fetch all related child rows in a single second query (`WHERE order_id = ANY($1)`) or `JOIN` when cardinality is 1:1 / small.
- **Avoid correlated scalar subqueries in `SELECT` lists**: Convert `SELECT o.id, (SELECT COUNT(*) FROM items i WHERE i.order_id = o.id)` into a `LEFT JOIN` against a pre-aggregated subquery or `LATERAL` join with `LIMIT`.
- **Keep `COUNT(*)` honest**: For infinite-scroll or huge tables, avoid exact `SELECT COUNT(*)` on every page load—use `LIMIT page_size + 1` to detect `has_next_page` and approximate counts (`reltuples`) when exact totals aren't required.

## Verification Checklist

- [ ] **Plan re-run after changes**: Compare `EXPLAIN (ANALYZE, BUFFERS)` before and after (`shared hit/read` pages and execution time).
- [ ] **Zero-downtime index rollout**: New production indexes created with `CREATE INDEX CONCURRENTLY` (PostgreSQL) or `ALGORITHM=INPLACE, LOCK=NONE` (MySQL).
- [ ] **Cardinality & parameter sensitivity tested**: Tested with both low-cardinality (heavy tenant) and high-cardinality bind values, not just an empty or single-user row.
- [ ] **No redundant indexes left behind**: Verify new composite index supersedes any strict prefix index (e.g., `(a, b)` usually makes `(a)` redundant unless `(a)` is `UNIQUE`).
