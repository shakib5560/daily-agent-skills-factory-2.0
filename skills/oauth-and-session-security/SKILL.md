---
name: oauth-and-session-security
description: Implement and audit OAuth 2.0, OpenID Connect (OIDC), JWT verification, and browser session cookie security in web and API applications. Use whenever adding social login or SSO, reviewing JWT validation middleware, fixing CORS/SameSite/cookie auth bugs, implementing PKCE or refresh-token rotation, preventing login CSRF or open-redirect token leaks, or auditing authentication endpoints.
---

# OAuth and Session Security

Build and audit web/API authentication flows that resist token theft, login CSRF, algorithm confusion, and session fixation.

## Core Principles

1. **Keep long-lived credentials out of browser JavaScript**: Any token stored in `localStorage` or `sessionStorage` is readable by any XSS payload or third-party script. For browser apps, keep refresh tokens and sessions in `HttpOnly`, `Secure` cookies (ideally via a Backend-for-Frontend / BFF).
2. **Validate cryptographic identity and context together**: Checking a JWT signature alone is unsafe if you accept `alg=none`, confuse `HS256` with `RS256`, or skip `iss` and `aud` validation (allowing a token issued for another app to authenticate against yours).
3. **Bind every OAuth redirect to the initiating user**: Without cryptographic `state` and `PKCE`, an attacker can intercept authorization codes or force a victim's browser to log into the attacker's account (login CSRF).

## Workflow

### Step 1: Enforce Authorization Code + PKCE (`S256`)

Never use the legacy Implicit flow (`response_type=token`) or Resource Owner Password Credentials grant. Always use Authorization Code flow with PKCE (`code_challenge_method=S256`), even for confidential server clients:

1. Generate a 32-byte cryptographically random `code_verifier` and `state` (plus `nonce` for OIDC ID tokens).
2. Store `state`, `nonce`, and `code_verifier` server-side or in an encrypted/signed `HttpOnly`, `SameSite=Lax` cookie tied to the browser session before redirecting.
3. Send `code_challenge = BASE64URL(SHA256(code_verifier))` to `/authorize`.
4. On callback:
   - Verify `state` using constant-time comparison (`hmac.compare_digest` / `crypto.timingSafeEqual`) before exchanging the code.
   - Exchange `code` + `code_verifier` at `/token` over TLS.
   - Verify the OIDC ID token's `nonce` matches the stored nonce.
   - Enforce **exact string matching** on `redirect_uri`—never allow wildcard subdomains or unvalidated `next=/...` open redirects post-login (validate `next` is a relative path starting with `/` and not `//`).

### Step 2: Harden JWT Verification Middleware

Always pin the expected algorithms explicitly in your verifier—never pass the untrusted token header's `alg` directly to the verification function:

```typescript
// Good: explicit algorithm allowlist, issuer, and audience checks (jose)
import { createRemoteJWKSet, jwtVerify } from "jose";

const JWKS = createRemoteJWKSet(new URL("https://auth.example.com/.well-known/jwks.json"));

export async function verifyAccessToken(token: string) {
  const { payload } = await jwtVerify(token, JWKS, {
    algorithms: ["RS256", "ES256"], // Reject "none" and symmetric HS256 confusion
    issuer: "https://auth.example.com/",
    audience: "https://api.myapp.com",
    clockTolerance: "5s",
  });
  return payload;
}
```

See [jwt-and-cookie-checklist.md](references/jwt-and-cookie-checklist.md) for JWKS key-rotation caching rules, reverse-proxy cookie pitfalls, and revocation strategies.

### Step 3: Secure Session Cookies and CSRF Defenses

Use these baseline attributes on every authentication or session cookie:

```http
Set-Cookie: __Host-sid=<opaque_256bit_token>; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=3600
```

Why each attribute matters:
- **`__Host-` prefix**: Forces the browser to reject the cookie unless `Secure` is set, `Path=/`, and `Domain` is omitted—blocking sibling-subdomain cookie tossing.
- **`HttpOnly`**: Blocks `document.cookie` access from JavaScript.
- **`SameSite=Lax`** (or `Strict`): Prevents third-party sites from sending cookies on cross-site `POST`/`fetch` requests while still allowing top-level GET navigations (including OAuth callbacks returning to your site—note that `SameSite=Strict` strips cookies on the OAuth redirect back from the IdP!).
- **Regenerate session ID on login and privilege change**: Issue a fresh session ID after authentication completes so an attacker who planted a pre-login session cookie cannot hijack the authenticated session (session fixation).

When `Access-Control-Allow-Credentials: true` is enabled on CORS responses, never pair it with `Access-Control-Allow-Origin: *` or blindly echo the `Origin` header—validate `Origin` against an exact allowlist of trusted origins.

### Step 4: Implement Refresh Token Rotation with Reuse Detection

Long-lived refresh tokens should be **single-use** and tracked in a token family store:

1. Issue `refresh_token_1` belonging to `family_id = F1` (store a SHA-256 hash of the token in DB, never plaintext).
2. When redeemed, atomically mark `refresh_token_1` as used/revoked and issue `refresh_token_2` in `F1`.
3. **Reuse detection**: If an already-used `refresh_token_1` is presented again, treat it as a theft signal—immediately revoke the entire `family_id = F1` so both attacker and legitimate user must re-authenticate.

## Verification Checklist

- [ ] **Algorithm confusion tested**: Submitting a JWT signed with `alg: none` or `HS256` (signed using the public PEM as HMAC key) fails with `401`.
- [ ] **Audience/Issuer isolation**: A valid token from the same IdP with a different `aud` is rejected with `401`.
- [ ] **Login CSRF blocked**: Replaying an OAuth `/callback?code=...&state=wrong` without the matching `state` cookie fails before hitting `/token`.
- [ ] **Open redirect blocked**: `next=https://evil.com` or `next=//evil.com` is rejected or coerced to `/`.
- [ ] **Session rotated**: The pre-login session cookie value differs from the post-login session cookie value.
- [ ] **Tokens hashed at rest**: Refresh tokens and API keys are stored as cryptographic hashes (`SHA-256` / HMAC), not plaintext.
