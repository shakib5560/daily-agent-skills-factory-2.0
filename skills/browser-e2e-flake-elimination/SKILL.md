---
name: browser-e2e-flake-elimination
description: Diagnose and eliminate flaky Playwright, Cypress, and browser end-to-end tests caused by arbitrary sleeps, network-idle races, brittle selectors, hydration timing, and shared test state. Use whenever debugging intermittent CI E2E failures, refactoring waitForTimeout or cy.wait calls, stabilizing locators, setting up isolated test fixtures, or auditing browser test suites.
---

# Browser E2E Flake Elimination

Make end-to-end browser suites deterministic in CI by replacing time-based guesswork with state-driven assertions, resilient selectors, and isolated test data.

## Core Principles

1. **Never fix a flake with `sleep` or `waitForTimeout`**: Fixed delays pass on fast laptops and fail on saturated CI runners, while slowing down every passing build. Synchronize on observable DOM state or specific network responses.
2. **Isolate every test's data and session**: Flakes frequently stem from parallel workers mutating the same user, row, or localStorage key. Every test must own its own unique entity or ephemeral fixture.
3. **Test user-visible behavior, not DOM implementation details**: Selectors tied to CSS utility classes, deep DOM hierarchy, or index positions break silently on harmless UI refactors.

## Workflow

### Step 1: Audit Existing Tests for Flake Anti-Patterns

Run the bundled auditor against your E2E test file or directory to surface fixed sleeps, `networkidle` waits, `force: true` bypasses, and `.only` traps:

```bash
python3 scripts/audit_e2e_tests.py path/to/e2e/
```

### Step 2: Replace Time-Based and `networkidle` Waits

| Flaky Pattern | Why It Fails in CI | Deterministic Replacement |
| :--- | :--- | :--- |
| `await page.waitForTimeout(1500)` / `cy.wait(1500)` | Too short under CI CPU contention, needlessly slow otherwise | Auto-retrying web-first assertion (`await expect(toast).toBeVisible()`) |
| `waitUntil: 'networkidle'` / `waitForLoadState('networkidle')` | Hangs on analytics beacons, WebSockets, or polling; resolves too early before React hydration | Await the specific API call (`waitForResponse`) or the interactive element's ready state |
| `await expect(await btn.isVisible()).toBe(true)` | Evaluates `isVisible()` once immediately without retrying | Use locator assertions: `await expect(btn).toBeVisible()` |
| `click()` immediately before checking API side effect | Navigating or asserting before the POST completes causes race | Register response listener *before* triggering click (`Promise.all([page.waitForResponse(...), btn.click()])`) |

**Hydration race fix**: In SSR frameworks (Next.js, Nuxt, SvelteKit), a button can render in HTML before JS event listeners attach. Avoid `force: true`; instead assert post-hydration readiness (e.g., disabled state clearing, client-populated attribute, or retrying interaction inside a clean assertion boundary).

### Step 3: Harden Locators Without `force: true`

- **Prefer semantic locators in priority order**:
  1. `getByRole('button', { name: 'Save changes' })` / accessible label (`getByLabel`)
  2. `getByTestId('checkout-submit')` for non-semantic containers or duplicate labels
  3. Avoid XPath (`//div[...]`), Tailwind utility classes (`.px-4.bg-blue-500`), or positional indices (`.nth(2)`).
- **Never mask overlapping-element bugs with `force: true`**: If a click fails because a sticky header, loading overlay, or animation covers the button, wait for the overlay/spinner to detach (`await expect(spinner).toBeHidden()`) and disable CSS transitions/animations in the test harness (`reducedMotion: 'reduce'`) rather than forcing clicks through invisible blockers.

### Step 4: Eliminate Cross-Test State Contamination

- **Seed via API/database, not slow UI flows**: Create prerequisite entities (users, projects, orders) via a fast backend helper or API fixture with a unique per-test ID (`crypto.randomUUID()`), rather than clicking through 4 setup screens or reusing a shared `"test@example.com"` account across parallel workers.
- **Reuse auth via `storageState` / session caching**: Log in once per worker role during setup and inject saved cookies/storage rather than hammering the login form in every `beforeEach`.
- **Freeze non-deterministic time and external APIs**: Use `page.clock` / `cy.clock` when testing countdowns, relative dates, or token expiry boundaries, and intercept third-party widgets (analytics, payment iframes, maps) that fail unpredictably in CI.

### Step 5: Verify Stability Under Stress Before Merging

A single local pass proves nothing for timing bugs. Reproduce and verify fixes under CI-like contention:

```bash
# Playwright: run targeted spec 20 times across multiple workers with trace on failure
npx playwright test tests/checkout.spec.ts --repeat-each=20 --workers=4 --trace=retain-on-failure
```

Inspect failed runs using trace timelines (`npx playwright show-trace trace.zip`) to verify the exact millisecond gap between network response, DOM mutation, and user action. Configure `retries: process.env.CI ? 2 : 0` only as a safety net alongside strict flake-rate monitoring—never rely on retries to hide broken tests.

## Verification Checklist

- [ ] **Zero arbitrary sleeps**: `python3 scripts/audit_e2e_tests.py` shows no `waitForTimeout` / numeric `cy.wait` / `.only` calls.
- [ ] **No `networkidle` gates**: Synchronization relies on specific API responses or web-first DOM assertions.
- [ ] **Parallel-safe isolation**: Running the full suite with `--workers=4` passes without data collisions on shared accounts or records.
- [ ] **Stress-tested fix**: Modified tests passed `--repeat-each=10` (or higher) cleanly with trace/video capture configured on failure.
