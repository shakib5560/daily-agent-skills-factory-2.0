---
name: api-contract-testing
description: Design, validate, and enforce API contracts across service boundaries using OpenAPI, JSON Schema, and consumer-driven contract tests. Use when introducing or modifying REST/HTTP endpoints, debugging payload mismatches between frontend and backend services, preventing breaking schema changes in CI, or setting up Pact/Schemathesis contract verification.
---

# API Contract Testing

Prevent integration drift and breaking changes between API providers and consumers without relying on brittle, slow end-to-end test environments.

## Core Principles

1. **Contracts are the source of truth**: Every external or cross-team HTTP boundary should have a machine-readable schema (OpenAPI 3.1, JSON Schema, or Protobuf) or consumer-driven contract (Pact).
2. **Test the boundary, not just the happy path**: Verify status codes, headers, content types, required fields, enum values, nullability, and error payload shapes (e.g., RFC 9457 Problem Details).
3. **Compatibility is asymmetric**:
   - **Providers** must remain backward-compatible with existing consumers (avoid removing fields, tightening constraints, or changing types).
   - **Consumers** must practice **Postel's Law** (ignore unknown fields rather than failing on additive changes).

## Workflow

### Step 1: Identify the Contract Model

Choose the pattern that matches team ownership:

| Scenario | Recommended Model | Primary Tooling |
| :--- | :--- | :--- |
| Public or multi-client REST API | Schema-first / OpenAPI diff + fuzzing | `oasdiff`, `spectral`, `schemathesis` |
| Tightly coupled internal microservices | Consumer-Driven Contracts (CDC) | Pact (`pact-js`, `pact-python`, Pact Broker) |
| Internal RPC / high-throughput services | Strongly-typed IDL compatibility | `buf breaking`, Protobuf / gRPC |
| Frontend BFF / TypeScript monorepo | Shared schema codegen + runtime validation | Zod / TypeBox + OpenAPI TS generators |

### Step 2: Classify Breaking vs. Non-Breaking Changes

Before merging any API change, evaluate it against this compatibility matrix:

| Change Type | Breaking? | Safe Alternative |
| :--- | :--- | :--- |
| Add optional request field | No | Document default behavior when omitted |
| Add required request field | **Yes** | Make it optional with a default, or version the endpoint |
| Add field to response object | No | Ensure consumers ignore unknown properties |
| Remove or rename response field | **Yes** | Deprecate with dual-write/alias, remove in next major version |
| Narrow enum / add strict validation | **Yes** (request) | Enforce softly or version; adding an enum value in a **response** can also break strict client switch statements |
| Change field type (e.g., `int` -> `string`) | **Yes** | Introduce a new field name and migrate consumers |
| Change error status code (e.g., `400` -> `422`) | **Yes** | Document and keep existing status unless major-versioned |

### Step 3: Implement Contract Verification

#### Pattern A: OpenAPI Schema Validation & Breaking-Change Gate

Validate OpenAPI specs in CI and run property-based fuzzing against a running test server:

```bash
# 1. Lint OpenAPI spec for style and correctness
npx @stoplight/spectral-cli lint openapi.yaml

# 2. Detect breaking changes against main branch
oasdiff breaking origin/main:openapi.yaml openapi.yaml --fail-on ERR

# 3. Fuzz provider endpoints against the OpenAPI contract
schemathesis run openapi.yaml \
  --base-url http://localhost:8080 \
  --checks all \
  --hypothesis-max-examples=50
```

#### Pattern B: Consumer-Driven Contract Test (Pact Example)

A consumer defines only the fields and interactions it actually depends on:

```typescript
// consumer.pact.test.ts
import { PactV3, MatchersV3 } from "@pact-foundation/pact";

const provider = new PactV3({
  consumer: "checkout-web",
  provider: "orders-api",
});

describe("Orders API Contract", () => {
  it("returns order summary for an existing order", async () => {
    provider
      .given("order ORD-123 exists")
      .uponReceiving("a request for order ORD-123")
      .withRequest({
        method: "GET",
        path: "/v1/orders/ORD-123",
        headers: { Accept: "application/json" },
      })
      .willRespondWith({
        status: 200,
        headers: { "Content-Type": "application/json" },
        body: {
          id: MatchersV3.string("ORD-123"),
          status: MatchersV3.regex("^(pending|paid|shipped)$", "paid"),
          totalCents: MatchersV3.integer(4999),
        },
      });

    await provider.executeTest(async (mockServer) => {
      const order = await fetchOrder(mockServer.url, "ORD-123");
      expect(order.status).toBe("paid");
    });
  });
});
```

On the provider side, verify against published contracts using provider state handlers (`"order ORD-123 exists"` seeds the test database or state stub) rather than mocking the provider's HTTP layer.

### Step 4: Enforce Runtime Boundaries

Contracts in docs rot unless enforced at runtime in tests or middleware:

- **Provider**: Validate incoming requests against the schema (or typed DTOs) and assert response shapes in integration tests.
- **Consumer**: Validate untrusted external responses at the boundary (e.g., Zod `.parse()` or Pydantic `model_validate()`) without setting `strict`/`deny_unknown` on forward-compatible objects.

```python
# Consumer boundary parsing (forward-compatible)
from pydantic import BaseModel, ConfigDict

class OrderSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")  # Tolerate additive fields
    id: str
    status: str
    total_cents: int
```

## Guidelines & Anti-Patterns

- **Do not assert exact timestamps, UUIDs, or array lengths** in contracts unless business logic strictly requires it; use type/format matchers instead.
- **Do not test business logic inside contract tests**; keep business rules in unit tests and use contracts strictly for request/response shape and status semantics.
- **Always cover error contracts** (`400`, `401`, `404`, `409`, `422`, `429`): mismatched error envelopes are one of the most common causes of production frontend crashes.
- **Pin contract artifacts to git SHAs or semantic versions** in CI so `can-i-deploy` checks verify exact deployable builds, not floating branches.
