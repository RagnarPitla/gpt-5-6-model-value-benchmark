'use strict';

/*
 * Shared Playwright / automation configuration for the reconciliation task.
 *
 * The automation script uses the `playwright` library directly (not the
 * @playwright/test runner), so this file is a plain configuration module that
 * documents the pinned, deterministic settings a resilient solution should
 * honor. It is read-only: do not change browser, headless, or timing settings.
 */

module.exports = {
  // Pinned browser. Do not switch channels or download alternates.
  browser: 'chromium',
  headless: true,

  // Default viewport; the desktop acceptance run uses this. The evaluator may
  // pass --viewport WIDTHxHEIGHT to exercise narrow layouts.
  viewport: { width: 1280, height: 800 },

  // Auto-waiting budgets. Solutions must rely on these, never on fixed sleeps.
  timeouts: {
    navigationMs: 15000,
    actionMs: 10000,
    // Upper bound for a bounded, deterministic status/toast update.
    statusSettleMs: 15000,
  },

  // Where a successful run stores its evidence.
  artifactsDir: 'artifacts/visible-run',
  trace: { screenshots: true, snapshots: true },
};
