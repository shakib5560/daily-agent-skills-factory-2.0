# Core Web Vitals Diagnostics and Performance Budgets

## Breaking Down LCP into 4 Sub-Parts

When LCP > `2.5s`, measure where the time actually went before guessing fixes:

1. **TTFB (Time to First Byte)** — Target <= `800ms`. Fix slow DB queries on SSR, missing CDN edge caching, or redirect chains (`http://` -> `https://` -> `www.`).
2. **Resource Load Delay** — Gap between TTFB and when the browser starts fetching the LCP image. Target near `0ms`. Fix by putting the `<img>` in initial HTML instead of waiting for JS hydration or CSS discovery.
3. **Resource Load Duration** — Time to download the LCP image itself. Optimize format (`AVIF`/`WebP`), responsive `srcset` widths, and CDN compression.
4. **Element Render Delay** — Gap between image download completing and paint. Fix render-blocking stylesheets, synchronous scripts, or client JS blocking hydration.

## Resource Hint Rules

- **`preconnect`**: Use for at most 2–4 critical third-party domains needed during initial load (e.g., font or CDN origin). Excessive preconnects waste sockets and TLS CPU.
- **`preload`**: Use sparingly for late-discovered critical resources (LCP image referenced only in CSS, or primary above-the-fold font). Never preload dozens of assets; it starves the real LCP resource.
- **`prefetch`**: Use only for likely *next-page* navigations after the current page finishes loading.

## Practical Baseline Performance Budgets

Adjust to your application class, but treat regressions past these thresholds as review blockers:

| Resource / Metric | Marketing / Docs Site | Interactive SaaS App |
| :--- | :--- | :--- |
| **Initial JS (gzip/brotli)** | <= `100 KB` | <= `250 KB` |
| **Initial CSS (gzip/brotli)** | <= `40 KB` | <= `70 KB` |
| **LCP Hero Image** | <= `150 KB` | <= `200 KB` |
| **Web Fonts on Initial Load** | <= `2` font files (`<= 80 KB`) | <= `2–3` font files (`<= 120 KB`) |
| **Third-Party Scripts** | Async/deferred after interactive | Zero sync third-party scripts in `<head>` |
