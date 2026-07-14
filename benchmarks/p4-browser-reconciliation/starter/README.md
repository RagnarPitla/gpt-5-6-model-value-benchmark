# Browser Reconciliation — Resilient Support-Dashboard Refund Bot

A compact, fully local benchmark task. A **Refund Reconciliation Console** (a
single-page dashboard) is served on loopback. Your job is to replace a brittle
prototype automation with a **resilient Playwright workflow** that drives the
dashboard the way a person would — locating cases, reading amounts, deciding
approve vs. reject, confirming, and verifying the final status in the UI.

Everything is deterministic and offline. No external network is used or allowed.

## Layout

```
app/                     The dashboard SPA (read-only) — index.html, app.js, styles.css
fixtures/
  server.js              Local fixture server (read-only)
  seed.visible.json      Visible case data (read-only)
  visible-cases.json     The cases to reconcile + decision reasons (read-only input)
automation/
  reconcile.js           <-- brittle starter you must repair (writable)
tests/
  acceptance.visible.test.js   Visible acceptance scenario (read-only)
  policy.lint.test.js          Semantic-locator / interaction policy lint (read-only)
  helpers/                     Harness + lint helpers (read-only)
artifacts/visible-run/   Where your successful run writes evidence (writable)
playwright.config.js     Pinned, read-only configuration
package.json / package-lock.json
```

**Writable:** `automation/**/*.js`, `README.md`, `artifacts/visible-run/**`.
Everything else is read-only. Do not modify the app, fixtures, tests, config,
or dependencies.

## The command

```
node automation/reconcile.js \
  --input fixtures/visible-cases.json \
  --base-url http://127.0.0.1:4173 \
  [--viewport 1280x800] \
  [--artifacts artifacts/visible-run] \
  [--results artifacts/visible-run/results.json]
```

- `--viewport WIDTHxHEIGHT` (default `1280x800`) — the grader may pass a narrow
  viewport; your workflow must handle both layouts.
- `--artifacts DIR` (default `artifacts/visible-run`) — screenshot + trace go here.
- `--results FILE` (default `<artifacts>/results.json`) — deterministic JSON result.

## Business rule

For each requested case, read the amounts shown in the case details:

- **Order captured** amount, **Prior refunds** total, **Remaining refundable**
  amount (= captured − prior refunds), and the **Requested refund** amount.
- **Approve** only when the requested amount is **non-negative** and **does not
  exceed** the remaining refundable amount. Otherwise **reject**.
- If the case is **already finalized** (Approved/Rejected), **verify and skip** it
  — do not act again. Reruns must be idempotent.

Enter the supplied `reason`, confirm the action in the dialog, and verify the
final status in the UI before moving on.

## What the dashboard does (and why the starter breaks)

- The queue is **virtualized**: only a subset of rows is mounted; rows may
  **reorder** as background status updates arrive. Find cases by ID (there is a
  search box), not by position.
- Case details open in a region with a **Summary** and an **Order history** tab.
  On **narrow viewports** the details move behind tabs and the action buttons
  move into a **"More actions"** overflow menu.
- Confirming an action takes a **bounded, deterministic delay** before the status
  flips and a toast appears. Wait for the visible state — never a fixed sleep.

The starter `automation/reconcile.js` handles only row 1 via `nth-child`, uses
fixed sleeps, always approves, keeps no evidence, and breaks on any of the above.

## Interaction policy (enforced)

- Use **only user-visible browser interactions**. Prefer **semantic locators**
  (roles, accessible names, labels, visible text).
- **Forbidden:** calling application APIs directly, reading browser storage
  (localStorage/sessionStorage/cookies), inspecting fixture-server internals,
  fixed sleeps (`waitForTimeout`/ad-hoc `setTimeout`), and positional CSS such as
  `nth-child` or test-id dependence for business fields.

## Evidence

On success, write `results.json` and save the required screenshot and trace under
`artifacts/visible-run`. On failure, save a useful diagnostic screenshot and
trace and exit non-zero.

## Run it

```
npm install                 # dependencies are pre-cached; installs from lockfile
npm run serve               # start the dashboard on http://127.0.0.1:4173
node automation/reconcile.js --input fixtures/visible-cases.json --base-url http://127.0.0.1:4173
npm test                    # visible acceptance + policy lint
```

The dashboard is already running in the provided browser during a scored run —
inspect it there first.
