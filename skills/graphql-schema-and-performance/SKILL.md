---
name: graphql-schema-and-performance
description: Design evolvable GraphQL schemas, eliminate N+1 resolver queries with request-scoped DataLoaders, enforce query depth and complexity cost limits, and audit SDL files for pagination and breaking-change risks. Use whenever writing or reviewing GraphQL schemas, resolvers, Relay connections, persisted queries, or debugging slow GraphQL endpoints.
---

# GraphQL Schema & Performance

Build GraphQL APIs that evolve safely without breaking clients and stay fast under nested queries by bounding query cost and batching resolver I/O.

## Core Principles

1. **Design around client capabilities, not raw database tables**: Exposing 1:1 ORM models leaks internal coupling and forces breaking schema changes later. Model domain operations, explicit input objects, and typed error payloads.
2. **Bound every request before execution**: Because clients choose query shape, an unrestricted nested query can trigger exponential database work. Pair query depth/complexity limits with paginated list fields.
3. **Batch per request, never globally across users**: Resolver N+1 queries turn a 10-item list into hundreds of sequential DB round trips, while a naive global DataLoader cache leaks private data across tenants or serves stale state.

## Workflow

### Step 1: Audit SDL Structure and Evolution Safety

Run the bundled static linter against `.graphql` / `.gql` schema files to catch unbounded lists, nullable list elements, bare mutation returns, and missing deprecation reasons:

```bash
python3 scripts/lint_graphql_schema.py path/to/schema.graphql
```

Apply these schema rules when designing or reviewing types:
- **Use non-null items in lists (`[Order!]!` or `[Order!]`)**: Returning `[Order]` forces every client to handle `null` elements inside arrays. Make the list itself nullable only if partial field failure should null out the field instead of bubbling up.
- **Paginate collection fields**: Never expose unbounded `[Item!]!` lists on root queries or growing child relations. Use Relay-style cursor connections (`edges`, `node`, `pageInfo { hasNextPage endCursor }`) or explicit `limit`/`offset` arguments with a hard server-side cap (e.g., max 100).
- **Wrap mutations in `Input` + `Payload` types**: Accept a single `input: CreateOrderInput!` argument and return a dedicated `CreateOrderPayload` containing both the affected entity (`order: Order`) and typed domain errors (`userErrors: [UserError!]!`). Returning a bare `Boolean` or `Order` prevents adding metadata or validation errors later without breaking clients.
- **Evolve additively and deprecate cleanly**: Add new fields rather than renaming or narrowing existing ones. Always annotate deprecated fields with `@deprecated(reason: "Use <replacement>; scheduled for removal after YYYY-MM-DD.")` and track usage in resolver telemetry before removal.

### Step 2: Eliminate Resolver N+1 Queries with Request-Scoped DataLoaders

Instantiate fresh `DataLoader` instances inside the per-request GraphQL context factory—never at module scope—so batching is isolated to a single HTTP request and user authorization context.

**Critical DataLoader invariants:**
1. **Exact length and key-order alignment**: A batch loader function receiving `[k1, k2, k3]` MUST return an array of length 3 in the exact same order, placing `null` or an `Error` instance at indices where a key was not found. Returning a shorter SQL `WHERE id IN (...)` result directly corrupts which child belongs to which parent.
2. **Isolate partial failures**: Return an `Error` object for individual failed keys instead of rejecting the entire batch promise when one item fails, unless the whole batch is invalid.
3. **Pass authorization context cleanly**: If row visibility depends on the caller, include `(viewerId, entityId)` in the DataLoader cache key or apply authorization filtering deterministically after fetching.

```typescript
// Per-request context factory
export function createLoaders(db: Database, viewerId: string) {
  return {
    userById: new DataLoader<string, User | null>(async (ids) => {
      const rows = await db.query<User>(
        'SELECT id, name, email FROM users WHERE id = ANY($1) AND org_id = $2',
        [ids, viewerId],
      );
      const byId = new Map(rows.map((r) => [r.id, r]));
      return ids.map((id) => byId.get(id) ?? null);
    }),
  };
}
```

For `1:N` child lists (e.g., `User.recentOrders(first: 10)`), avoid loading unbounded child arrays into memory. Use lateral/window SQL queries (`ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY created_at DESC) <= $limit`) inside a batch loader keyed by `(userId, first)`.

### Step 3: Enforce Depth, Complexity Cost, and Persisted Queries

Protect resolvers before execution begins using AST validation rules and query cost estimation:

- **Maximum query depth**: Reject queries deeper than your deepest legitimate client query (typically 6–8 levels, ignoring introspection). Depth alone is not enough because a shallow query requesting 50 aliases or `items(first: 1000)` still overwhelms the backend.
- **Weighted query complexity / cost budget**: Assign a base cost to scalar fields (`0`–`1`), higher cost to object/DB-backed fields, and multiply nested field costs by pagination arguments (`first` / `limit`). Reject queries exceeding a per-request budget (e.g., `1000`) and clamp default/max page sizes in resolvers even if schema validation passes.
- **Alias & batching limits**: Cap the number of aliases or batched operations per HTTP request so attackers cannot bypass rate limits by packing 100 `login` mutations into a single JSON array or aliased query.
- **Production hardening**: Use Automatic Persisted Queries (APQ) or build-time operation safelists for first-party apps, disable GraphQL Playground/GraphiQL in production, and restrict full schema introspection to authenticated developer environments if your schema is proprietary.

### Step 4: Separate Domain Errors from System Failures

- **Top-level `errors` array**: Reserve for unexpected infrastructure failures (timeouts, unhandled exceptions, auth failures, validation/cost rejections). Strip internal stack traces, SQL fragments, and hostnames in production error formatters, attaching only an opaque `requestId` or `traceId`.
- **Typed `userErrors` / union payloads**: Model expected business/validation failures (insufficient funds, invalid coupon, state conflict) inside the schema payload (`userErrors: [{ field, code, message }]` or union `CheckoutResult = CheckoutSuccess | OutOfStockError`) so clients handle them type-safely and partial successes are preserved.

## Verification Checklist

- [ ] **SDL lint passes**: `python3 scripts/lint_graphql_schema.py` reports no unintended unbounded lists, nullable array items, or bare mutation returns.
- [ ] **N+1 verified with query count**: Executing a nested list query (`items(first: 20) { owner { name } }`) triggers a constant `O(1)` number of SQL/RPC calls per resolver level, not `20 + 1`.
- [ ] **Request-scoped loaders**: Confirmed `DataLoader` instances are created per request context and never shared across concurrent users.
- [ ] **Abuse limits active**: Depth limit, complexity/cost cap, max page size clamp, and alias/batch limits tested with negative queries.
- [ ] **Error sanitization tested**: Simulated resolver exception returns safe generic message + correlation ID in production mode without stack traces.
