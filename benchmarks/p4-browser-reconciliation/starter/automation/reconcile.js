'use strict';

/*
 * Refund reconciliation automation — STARTER (incomplete and brittle).
 *
 * This is a throwaway prototype that "worked once" on the desktop demo. It only
 * handles a single hard-coded row using positional CSS selectors and fixed
 * sleeps, always approves, keeps no evidence, and ignores the business rules.
 *
 * It breaks when rows reorder, the viewport changes, or a confirmation takes
 * longer than the guessed sleep. Your job is to replace it with a resilient
 * workflow. See README.md for the full contract.
 *
 * TODO(reconcile): process every requested case from --input, not just row 1.
 * TODO(reconcile): decide approve vs reject from the visible amounts.
 * TODO(reconcile): make reruns idempotent (skip already-finalized cases).
 * TODO(reconcile): handle virtualized/reordered rows, narrow layout, dialogs,
 *                  and bounded delays without fixed sleeps or nth-child.
 * TODO(reconcile): save a screenshot + trace and write results.json.
 */

const { chromium } = require('playwright');

function arg(name, fallback) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 ? process.argv[i + 1] : fallback;
}

async function main() {
  const baseUrl = arg('base-url', 'http://127.0.0.1:4173');

  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await page.goto(baseUrl);

  // Open the first row in the queue. (Assumes CASE-1001 is always row 1.)
  await page.waitForTimeout(1000);
  await page.click('.case-list .case-row:nth-child(1) .open-btn');
  await page.waitForTimeout(1000);

  // Read the "remaining" number from the third metric cell. (Assumes a fixed
  // metric order and desktop layout.)
  const remaining = await page.textContent('.metric-grid .metric:nth-child(3) .metric-value');
  console.log('remaining (unused):', remaining);

  // Always approve. (No reject path, no idempotency, no reason validation.)
  await page.fill('#decision-reason', 'Approved');
  await page.click('.actions .action.primary');
  await page.waitForTimeout(500);
  await page.click('.dialog .dialog-actions .primary');
  await page.waitForTimeout(1500);

  console.log('done (row 1 only)');
  await browser.close();
}

main();
