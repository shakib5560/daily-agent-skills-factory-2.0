# JWT Verification and Cookie Security Reference

Deep-dive reference for production JWT/JWKS validation, reverse-proxy cookie issues, and session revocation.

## 1. JWKS Key Rotation & Caching Rules

- **Cache JWKS responses**: Fetch `.well-known/jwks.json` once and cache by `kid` (Respect HTTP `Cache-Control`, typically 5–60 minutes). Fetching JWKS on every API request introduces huge latency and takes down your API if the IdP blips.
- **Rate-limit unknown `kid` refreshes**: When a JWT arrives with an unfamiliar `kid` (key rotation in progress), trigger at most one background/coalesced JWKS refresh per 30–60 seconds so attackers cannot trigger a JWKS DDoS by sending random `kid` values.
- **Validate `kid` and key `use`**: Ensure the selected JWK has `use: "sig"` (if present) and matches the expected `alg` family before verifying.
- **Never trust `jku` or `x5u` headers dynamically**: Fetching signing keys from URLs embedded inside an untrusted JWT header enables trivial key-injection and SSRF attacks.

## 2. Reverse Proxy & TLS Termination Pitfalls

If your app runs behind NGINX, ALB, Envoy, or Cloudflare:
- **`Secure` cookies dropped by Express/Django/FastAPI**: If TLS terminates at the load balancer and traffic to the app is HTTP, frameworks may refuse to set `Secure` cookies unless configured to trust `X-Forwarded-Proto` (e.g., Express `app.set('trust proxy', 1)` or Uvicorn `--proxy-headers`). Only trust proxy headers from your actual load balancer CIDR, never directly from the public internet.
- **`SameSite=Lax` vs. `POST` OAuth callbacks (`response_mode=form_post`)**: Standard `response_mode=query` redirects work with `SameSite=Lax`, whereas `form_post` sends a cross-site `POST` from the IdP to your callback URL, which browsers strip `SameSite=Lax` cookies from. If you must use `form_post`, use a short-lived `SameSite=None; Secure` state-binding cookie strictly for the callback endpoint.

## 3. JWT Revocation & Logout Patterns

Stateless JWT access tokens cannot be revoked individually without state, so combine two mechanisms:
1. **Short access token TTL (5–15 minutes)**: Limits the blast radius of a leaked access token without hitting a database on every read.
2. **Stateful revocation for sensitive flows**: Maintain a Redis `revoked_jti:<jti>` (or `user_tokens_valid_after:<user_id>` timestamp) check for logout-all-devices, password resets, role demotions, and admin endpoints.

## 4. SPA vs. BFF Architecture Selection

| Architecture | Token Storage | Trade-off |
| :--- | :--- | :--- |
| **BFF (Backend-for-Frontend)** | `HttpOnly` encrypted session cookie; OAuth tokens stay server-side | Strongest XSS resilience; requires lightweight auth proxy/API gateway |
| **Pure SPA + In-Memory Token** | Access token in JS closure/memory only; refresh via rotating `HttpOnly` cookie or silent auth | Avoids `localStorage`, though XSS can still call authenticated APIs while page is open |
| **`localStorage` Tokens** | Avoid for sensitive apps | Any XSS or compromised npm analytics script exfiltrates long-lived credentials |
