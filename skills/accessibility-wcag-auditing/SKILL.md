---
name: accessibility-wcag-auditing
description: Audit and remediate web UI accessibility (WCAG 2.2 AA) across HTML, React/JSX, Vue, and CSS for keyboard navigation, semantic landmarks, ARIA usage, focus management, and color contrast. Use whenever building or reviewing UI components, forms, modals, menus, or data tables, fixing screen-reader or Tab-order bugs, running accessibility audits, replacing clickable divs with accessible controls, or ensuring focus-visible and reduced-motion compliance.
---

# Accessibility and WCAG Auditing

Build and audit web interfaces so keyboard users, screen readers, and assistive technologies can operate every flow without traps, silent failures, or missing semantics.

## Core Principles

1. **Native HTML beats custom ARIA**: A native `<button>`, `<a>`, `<input>`, or `<dialog>` ships with keyboard activation (`Enter`/`Space`), focusability, and implicit roles for free. Using `<div role="button">` without `tabindex="0"`, `keydown` handling, and disabled-state logic breaks keyboard users immediately—always prefer native elements first.
2. **Focus must remain visible and predictable**: Removing browser focus rings (`outline: none`) leaves keyboard users blind on the page. Always style `:focus-visible` with high contrast, trap focus cleanly inside open modal dialogs, and restore focus to the trigger element when a modal or popover closes.
3. **State changes need programmatic announcements**: Visual spinners, inline form errors, and toast banners are invisible to screen readers unless wired via `aria-invalid`, `aria-describedby`, or polite/assertive live regions (`role="status"`, `aria-live="polite"`).

## Workflow

### Step 1: Run the Static Markup Auditor

Before inspecting components manually, scan HTML, JSX, TSX, or Vue templates for high-confidence structural defects:

```bash
python3 scripts/audit_a11y_markup.py path/to/src/
```

Add `--json` for CI reporting or `--strict` to fail on `MEDIUM` findings as well as `HIGH`. Static analysis catches common markup bugs quickly, then follow Steps 2–5 for runtime focus, contrast, and screen-reader behavior.

### Step 2: Fix Landmarks, Headings, and Document Structure

- **One `<main>` and clear landmarks**: Wrap primary page content in `<main>`, navigation links in `<nav aria-label="...">`, top-level chrome in `<header>`, and site info in `<footer>` so screen-reader landmark navigation works.
- **Logical heading hierarchy**: Start page content with one `<h1>` and step sequentially (`h1` -> `h2` -> `h3`) without skipping levels just for font size—use CSS classes for visual scale.
- **Include a skip link**: Place an `<a href="#main-content" class="skip-link">Skip to main content</a>` as the first focusable element in the layout so keyboard users bypass repetitive nav bars.

### Step 3: Make Interactive Controls and Modals Keyboard-Complete

Use native controls wherever possible, and verify every custom widget supports full keyboard interaction:

| Component | Required Semantics & Keyboard Behavior | Common Pitfall |
| :--- | :--- | :--- |
| **Action trigger** | `<button type="button">` (`Enter` & `Space` activate) | `<div onClick={...}>` or `<a href="#">` without `href` target |
| **Navigation** | `<a href="/path">` (`Enter` activates, supports open-in-new-tab) | `<button>` navigating via JS router, hiding link context |
| **Modal dialog** | `<dialog>` or `role="dialog" aria-modal="true" aria-labelledby="..."` | Focus escapes behind backdrop, `Escape` fails, or trigger loses focus on close |
| **Dropdown / Menu** | Toggle sets `aria-expanded` & `aria-controls`; `Escape` closes | Menu stays open on `Tab` out or lacks arrow-key navigation |
| **Icon-only button** | `<button aria-label="Close dialog"><svg aria-hidden="true" .../></button>` | Screen reader announces "button" with no label, or reads raw SVG paths |

Example of an accessible icon button and live validation field:

```tsx
<button
  type="button"
  aria-label="Delete invoice #4021"
  onClick={handleDelete}
>
  <TrashIcon aria-hidden="true" />
</button>

<label htmlFor="work-email">Work email</label>
<input
  id="work-email"
  type="email"
  aria-invalid={Boolean(error)}
  aria-describedby={error ? "work-email-error" : undefined}
/>
{error && (
  <p id="work-email-error" role="alert">
    {error}
  </p>
)}
```

### Step 4: Verify Forms, Labels, and Error Handling

- **Explicitly associate every input**: Pair `<label htmlFor="...">` with matching `id`, or wrap the input inside `<label>`. Never rely on `placeholder` as the only label—placeholders vanish once typing begins and often fail contrast checks.
- **Describe errors and hints**: Connect helper text and validation errors using `aria-describedby` and set `aria-invalid="true"` when invalid.
- **Group related controls**: Wrap radio buttons and checkbox groups in `<fieldset>` with a `<legend>` so the group question is announced on each option.

### Step 5: Enforce Contrast, Focus Styles, and Motion Preferences

- **Text and UI contrast (WCAG 2.2 AA)**: Ensure normal text meets at least `4.5:1` contrast (`3:1` for large text >= 18pt / 14pt bold, icons, and input borders). Never encode status solely by color (pair red/green with icons or text).
- **Visible focus indicators**: Never write `outline: none` without a replacement. Prefer `:focus-visible` with a `2px` solid outline and `2px` offset (`outline-offset: 2px`) so focus rings remain crisp over dark and light backgrounds.
- **Respect `prefers-reduced-motion`**: Disable or simplify non-essential transforms, parallax, and auto-playing animations inside `@media (prefers-reduced-motion: reduce)`.
- **Target size (WCAG 2.2 SC 2.5.8)**: Keep interactive hit targets at least `24x24` CSS pixels (prefer `44x44` on touch UIs) with adequate spacing.

## Verification Checklist

- [ ] **Static audit passes**: `python3 scripts/audit_a11y_markup.py` reports zero `HIGH` findings across templates and components.
- [ ] **Keyboard-only walkthrough**: Every flow (navigation, forms, modals, menus, tables) works with `Tab`, `Shift+Tab`, `Enter`, `Space`, `Escape`, and arrow keys with no focus traps.
- [ ] **Focus visibility**: Tabbing through the page shows a clear focus ring on every interactive control; closing a modal returns focus to its opener.
- [ ] **Zoom and reflow**: At 200% browser zoom and 320px viewport width, content reflows without overlapping text or horizontal page scrolling.
- [ ] **Screen-reader sanity check**: Form labels, error messages, button names, and async status updates (`role="status"` / `aria-live`) announce accurately.
