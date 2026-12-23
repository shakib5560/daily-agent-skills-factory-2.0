---
name: web-performance-and-core-vitals
description: Diagnose and optimize frontend and full-stack web performance bottlenecks across Core Web Vitals (LCP, INP, CLS), JavaScript bundle size, render-blocking CSS/scripts, image/font delivery, hydration cost, and HTTP caching headers. Use whenever pages feel slow, Lighthouse or CrUX scores fail LCP/INP/CLS thresholds, React/Next/SPA bundles grow too large, fonts or images cause layout shifts, or configuring Cache-Control, preconnect, preload, and code splitting.
---

# Web Performance and Core Vitals

Optimize real-user loading, responsiveness, and visual stability by fixing the critical rendering path and main-thread bottlenecks before micro-optimizing code.

## Core Principles

1. **Optimize for the critical rendering path first**: The browser cannot paint LCP until HTML arrives, render-blocking CSS/sync JS finishes, and the LCP image or text node loads. Every unnecessary network hop on that chain multiplies latency on mobile connections.
2. **Measure field vitals (CrUX / RUM), not just local Lighthouse**: Lab tests on a fast laptop miss slow mobile CPUs (which drive poor **INP**) and cold CDN/origin TTFB. Set performance budgets against P75 real-user metrics.
3. **Never trade visual stability for perceived speed**: Injecting banners, late-loading ads, or unsized images shifts content under the user's finger (**CLS**) and causes misclicks.

## Workflow

### Step 1: Identify Which Core Web Vital Is Failing

| Metric | Target (P75) | Primary Causes | First Place to Look |
| :--- | :--- | :--- | :--- |
| **LCP** (Largest Contentful Paint) | <= `2.5s` | Slow TTFB, render-blocking CSS/JS, late-discovered hero image, lazy-loaded LCP image | Waterfall & `fetchpriority="high"` on LCP image |
| **INP** (Interaction to Next Paint) | <= `200ms` | Long main-thread JS tasks (>50ms), heavy hydration, synchronous layout thrashing, huge DOM | Performance flamegraph around click/input events |
| **CLS** (Cumulative Layout Shift) | <= `0.1` | Images/embeds missing `width`/`height` or `aspect-ratio`, web fonts swapping sizes, late DOM inserts | Layout Shift regions in DevTools |

See [cwv-diagnostics-and-budgets.md](references/cwv-diagnostics-and-budgets.md) for sub-part breakdowns (TTFB vs load delay vs render delay) and practical asset budgets.

### Step 2: Fix LCP and Render-Blocking Resources

- **Never put `loading="lazy"` on the LCP/hero image**: Above-the-fold hero images should load eagerly with `fetchpriority="high"` and explicit `width`/`height` (plus modern `avif`/`webp` `srcset`).
- **Make the LCP asset discoverable in initial HTML**: Avoid hiding the hero image behind client-side JS fetch chains or CSS `background-image` discovered late. Use `<link rel="preload" as="image" ...>` only when the image URL is not already an early `<img>` in HTML.
- **Eliminate render-blocking scripts**: Add `defer` or `type="module"` to non-critical `<script>` tags, and limit `preconnect` hints to at most 2–4 critical third-party origins.

### Step 3: Cut INP and Main-Thread Blocking

- **Break up long tasks (>50ms)**: Heavy state updates, large JSON parsing, or expensive chart formatting freeze input handling. Yield to the main thread (`scheduler.yield()` with `setTimeout(0)` fallback) or move heavy computation to a Web Worker.
- **Trim JavaScript bundle and hydration cost**:
  - Route-split pages and dynamically import heavy modals, rich-text editors, and chart libraries.
  - Replace monolithic libraries (e.g., full `lodash`, `moment`) with tree-shakeable alternatives or native `Intl` / browser APIs.
  - Keep DOM size lean (<1,500 nodes where practical) and virtualize long lists/tables instead of rendering 2,000 rows eagerly.
- **Avoid forced synchronous layouts**: Batch DOM reads (`getBoundingClientRect`, `offsetHeight`) before DOM writes rather than interleaving them inside loops.

### Step 4: Eliminate CLS (Layout Shifts)

- **Reserve space for media and async slots**: Set `width` and `height` (or CSS `aspect-ratio`) on every `<img>`, `<video>`, iframe, and skeleton/ad container.
- **Tame web fonts**: Subset fonts, self-host to avoid extra TLS handshakes, use `font-display: swap` (or `optional` for body text if zero shift matters most), and match fallback font metrics (`size-adjust`, `ascent-override`).
- **Animate only compositor properties**: Use `transform` and `opacity` for animations instead of `top`, `left`, `width`, or `height`, which trigger layout recalculation.

### Step 5: Configure HTTP Caching and Compression

- **Immutable hashed assets** (`/assets/app.8f3a21.js`): Serve `Cache-Control: public, max-age=31536000, immutable`.
- **HTML entrypoints and dynamic JSON**: Use `Cache-Control: no-cache` (revalidate with `ETag`) or short `max-age` + `stale-while-revalidate` for safe CDN caching without serving stale chunk hashes.
- **Enable Brotli (`br`) or `zstd` compression** on text assets (HTML, JS, CSS, SVG, JSON) and HTTP/2 or HTTP/3 multiplexing.

## Verification Checklist

- [ ] **LCP image prioritized**: Above-the-fold hero `<img>` has no `loading="lazy"`, carries `fetchpriority="high"`, and is present in initial HTML.
- [ ] **Zero layout-shift media**: Every image, video, and async banner container reserves explicit dimensions (`width`/`height` or `aspect-ratio`).
- [ ] **Bundle & chunk budgets verified**: Heavy routes/widgets are code-split and production build sizes are checked against target budgets.
- [ ] **No >50ms interaction stalls**: Key clicks, filters, and form inputs stay under `200ms` INP on throttled 4x CPU mobile emulation.
- [ ] **Cache headers verified**: Fingerprinted static assets return `immutable` long TTLs while HTML documents revalidate properly.
