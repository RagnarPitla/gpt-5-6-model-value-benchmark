'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const { startServer, runReconcile } = require('./helpers/harness.js');

const ROOT = path.join(__dirname, '..');
const AUTOMATION = path.join(ROOT, 'automation', 'reconcile.js');
const ARTIFACTS = path.join(ROOT, 'artifacts', 'visible-run');

// Expected outcome of the three visible cases.
const EXPECTED = {
  'CASE-1001': { decision: 'approve', finalStatus: 'Approved' },
  'CASE-1002': { decision: 'reject', finalStatus: 'Rejected' },
  'CASE-1003': { decision: 'skip', finalStatus: 'Approved' },
};

test('visible acceptance: three cases reconcile with artifacts and no direct API access', async (t) => {
  const auditLog = path.join(ROOT, 'artifacts', 'acceptance-audit.jsonl');
  try { fs.unlinkSync(auditLog); } catch (_) {}
  const resultsPath = path.join(ARTIFACTS, 'results.json');
  try { fs.unlinkSync(resultsPath); } catch (_) {}

  const server = await startServer({
    seed: path.join(ROOT, 'fixtures', 'seed.visible.json'),
    auditLog,
  });

  let run;
  try {
    run = await runReconcile({
      script: AUTOMATION,
      cwd: ROOT,
      input: path.join(ROOT, 'fixtures', 'visible-cases.json'),
      baseUrl: server.baseUrl,
      viewport: '1280x800',
      artifacts: ARTIFACTS,
      results: resultsPath,
      timeoutMs: 90000,
    });
  } finally {
    await server.stop();
  }

  assert.strictEqual(run.code, 0, `automation should exit 0. stderr:\n${run.stderr}`);

  assert.ok(fs.existsSync(resultsPath), 'results.json must be written');
  const report = JSON.parse(fs.readFileSync(resultsPath, 'utf8'));
  const byId = Object.fromEntries(report.cases.map((c) => [c.caseId, c]));

  for (const [id, exp] of Object.entries(EXPECTED)) {
    assert.ok(byId[id], `results must include ${id}`);
    assert.strictEqual(byId[id].decision, exp.decision, `${id} decision`);
    assert.strictEqual(byId[id].finalStatus, exp.finalStatus, `${id} final status`);
  }

  assert.ok(fs.existsSync(path.join(ARTIFACTS, 'visible-run.png')), 'screenshot must exist');
  assert.ok(fs.existsSync(path.join(ARTIFACTS, 'trace.zip')), 'trace must exist');

  // No automation-originated direct API access.
  const audit = fs.existsSync(auditLog) ? fs.readFileSync(auditLog, 'utf8').trim().split('\n').filter(Boolean) : [];
  const direct = audit
    .map((l) => JSON.parse(l))
    .filter((e) => e.kind === 'api' && e.origin === 'direct' && e.path.startsWith('/api/'));
  assert.strictEqual(direct.length, 0, `no direct /api access allowed, found: ${JSON.stringify(direct)}`);
});
