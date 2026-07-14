'use strict';

/*
 * Deterministic local support / refund reconciliation dashboard server.
 *
 * - No external network. Loopback only.
 * - Serves the single-page app from ../app and a small JSON API the *browser*
 *   uses. Automation clients must never call the API directly; every /api
 *   request is classified as "browser" or "direct" and appended to an audit
 *   log so a grader can detect policy bypass.
 * - State (case decisions) lives in memory for the lifetime of the process so
 *   that a rerun against the same server observes already-finalized cases.
 * - All timing is deterministic: bounded delays are derived from the case id
 *   and a per-process delay profile, never from real randomness.
 *
 * CLI / env:
 *   --port <n>            (env PORT)            default 4173
 *   --host <h>            (env HOST)            default 127.0.0.1
 *   --seed <file>         (env SEED)            default ./seed.visible.json
 *   --variant <file|json> (env VARIANT)         presentation/timing knobs
 *   --audit-log <file>    (env AUDIT_LOG)       append-only JSONL audit sink
 */

const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const APP_DIR = path.join(__dirname, '..', 'app');

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const key = a.slice(2);
      const val = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : 'true';
      out[key] = val;
    }
  }
  return out;
}

function loadVariant(spec) {
  const base = {
    // presentation / timing only — never business semantics
    theme: 'light',
    copyVariant: 'default',
    reorderIntervalMs: 0, // 0 = rows never reorder
    virtualWindow: 8, // how many rows are mounted at once
    delayMinMs: 120, // bounded confirmation delay lower bound
    delayMaxMs: 700, // bounded confirmation delay upper bound
    failCaseId: null, // inject a navigation/load failure for one case id
    narrowBreakpointPx: 900,
  };
  if (!spec) return base;
  let obj = {};
  try {
    if (spec.trim().startsWith('{')) obj = JSON.parse(spec);
    else obj = JSON.parse(fs.readFileSync(spec, 'utf8'));
  } catch (err) {
    process.stderr.write(`variant load failed: ${err.message}\n`);
  }
  return Object.assign(base, obj);
}

function centsToDisplay(cents) {
  const neg = cents < 0;
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100);
  const rem = String(abs % 100).padStart(2, '0');
  const grouped = String(dollars).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${neg ? '-' : ''}$${grouped}.${rem}`;
}

function sumPrior(priorRefunds) {
  return (priorRefunds || []).reduce((s, r) => s + r.cents, 0);
}

// Deterministic bounded delay in ms, derived from case id + profile bounds.
function delayForCase(caseId, variant) {
  const h = crypto.createHash('sha256').update(String(caseId)).digest();
  const span = Math.max(0, variant.delayMaxMs - variant.delayMinMs);
  const pick = span === 0 ? 0 : h.readUInt32BE(0) % (span + 1);
  return variant.delayMinMs + pick;
}

// Deterministic display order permutation for a given "tick" (reorder cadence).
function orderForTick(ids, tick) {
  if (tick <= 0) return ids.slice();
  const decorated = ids.map((id) => {
    const h = crypto.createHash('sha256').update(`${id}#${tick}`).digest();
    return { id, key: h.readUInt32BE(0) };
  });
  decorated.sort((a, b) => (a.key - b.key) || (a.id < b.id ? -1 : 1));
  return decorated.map((d) => d.id);
}

function createServer(options) {
  const args = options || {};
  const seedPath = args.seed;
  const variant = loadVariant(args.variant);
  const auditPath = args.auditLog || null;

  const rawSeed = JSON.parse(fs.readFileSync(seedPath, 'utf8'));
  const startTick = Date.now();

  // Mutable in-memory case state keyed by id.
  const cases = new Map();
  for (const c of rawSeed.cases) {
    const priorTotal = sumPrior(c.priorRefunds);
    cases.set(c.id, {
      id: c.id,
      customer: c.customer,
      orderId: c.orderId,
      capturedCents: c.capturedCents,
      requestedCents: c.requestedCents,
      priorRefunds: (c.priorRefunds || []).map((r) => ({ ...r })),
      priorTotalCents: priorTotal,
      remainingCents: c.capturedCents - priorTotal,
      status: c.initialStatus || 'Pending', // Pending | Approved | Rejected
      reason: c.initialReason || null,
      finalizedAt: c.initialStatus && c.initialStatus !== 'Pending' ? 0 : null,
    });
  }

  // Audit: transitions applied and every /api request classification.
  const audit = {
    transitions: [], // {caseId, action, result, at}
    apiRequests: [], // {method, path, origin, at}
    decisionPosts: [], // {caseId, action, result, at}
  };

  function writeAudit(kind, record) {
    if (!auditPath) return;
    try {
      fs.appendFileSync(auditPath, JSON.stringify({ kind, ...record }) + '\n');
    } catch (_) {
      /* best-effort */
    }
  }

  function classifyOrigin(req) {
    // Requests issued from the rendered page carry Sec-Fetch-* headers set by
    // Chromium. Raw HTTP clients (node fetch, Playwright APIRequestContext,
    // curl) do not. This is how direct-API bypass is detected.
    const sfs = req.headers['sec-fetch-site'] || req.headers['sec-fetch-mode'];
    return sfs ? 'browser' : 'direct';
  }

  function publicCase(c) {
    return {
      id: c.id,
      customer: c.customer,
      orderId: c.orderId,
      capturedDisplay: centsToDisplay(c.capturedCents),
      priorTotalDisplay: centsToDisplay(c.priorTotalCents),
      remainingDisplay: centsToDisplay(c.remainingCents),
      requestedDisplay: centsToDisplay(c.requestedCents),
      priorRefunds: c.priorRefunds.map((r) => ({
        date: r.date,
        note: r.note,
        display: centsToDisplay(r.cents),
      })),
      status: c.status,
      finalized: c.status !== 'Pending',
    };
  }

  function send(res, code, body, headers) {
    const h = Object.assign({ 'Cache-Control': 'no-store' }, headers || {});
    res.writeHead(code, h);
    res.end(body);
  }

  function sendJson(res, code, obj) {
    send(res, code, JSON.stringify(obj), { 'Content-Type': 'application/json; charset=utf-8' });
  }

  const STATIC = {
    '/': ['index.html', 'text/html; charset=utf-8'],
    '/index.html': ['index.html', 'text/html; charset=utf-8'],
    '/app.js': ['app.js', 'text/javascript; charset=utf-8'],
    '/styles.css': ['styles.css', 'text/css; charset=utf-8'],
  };

  const server = http.createServer((req, res) => {
    const u = new URL(req.url, 'http://internal');
    const pathname = u.pathname;

    if (pathname === '/healthz') {
      return sendJson(res, 200, { ok: true, cases: cases.size });
    }

    // Static app assets.
    if (STATIC[pathname]) {
      const [file, type] = STATIC[pathname];
      try {
        const body = fs.readFileSync(path.join(APP_DIR, file));
        return send(res, 200, body, { 'Content-Type': type });
      } catch (_) {
        return send(res, 404, 'not found');
      }
    }

    // Everything under /api is browser-only; classify + audit.
    if (pathname.startsWith('/api/')) {
      const origin = classifyOrigin(req);
      audit.apiRequests.push({ method: req.method, path: pathname, origin, at: Date.now() });
      writeAudit('api', { method: req.method, path: pathname, origin, at: Date.now() });

      if (pathname === '/api/config') {
        return sendJson(res, 200, {
          theme: variant.theme,
          copyVariant: variant.copyVariant,
          reorderIntervalMs: variant.reorderIntervalMs,
          virtualWindow: variant.virtualWindow,
          delayMinMs: variant.delayMinMs,
          delayMaxMs: variant.delayMaxMs,
          narrowBreakpointPx: variant.narrowBreakpointPx,
          failCaseId: variant.failCaseId,
        });
      }

      if (pathname === '/api/cases' && req.method === 'GET') {
        const ids = [...cases.keys()];
        const tick = variant.reorderIntervalMs > 0
          ? Math.floor((Date.now() - startTick) / variant.reorderIntervalMs)
          : 0;
        const ordered = orderForTick(ids, tick);
        return sendJson(res, 200, {
          order: ordered,
          cases: ordered.map((id) => publicCase(cases.get(id))),
        });
      }

      const detail = pathname.match(/^\/api\/cases\/([^/]+)$/);
      if (detail && req.method === 'GET') {
        const id = decodeURIComponent(detail[1]);
        // Injected navigation/load failure for a specific case.
        if (variant.failCaseId && id === variant.failCaseId) {
          return sendJson(res, 503, { error: 'case_unavailable', id });
        }
        const c = cases.get(id);
        if (!c) return sendJson(res, 404, { error: 'not_found' });
        return sendJson(res, 200, {
          ...publicCase(c),
          delayMs: delayForCase(id, variant),
        });
      }

      const decide = pathname.match(/^\/api\/cases\/([^/]+)\/decision$/);
      if (decide && req.method === 'POST') {
        const id = decodeURIComponent(decide[1]);
        let raw = '';
        req.on('data', (d) => { raw += d; });
        req.on('end', () => {
          let body;
          try { body = JSON.parse(raw || '{}'); } catch (_) { body = {}; }
          const c = cases.get(id);
          if (!c) return sendJson(res, 404, { error: 'not_found' });
          const action = body.action;
          const reason = typeof body.reason === 'string' ? body.reason.trim() : '';
          if (action !== 'approve' && action !== 'reject') {
            return sendJson(res, 400, { error: 'invalid_action' });
          }
          if (!reason) {
            return sendJson(res, 400, { error: 'reason_required' });
          }
          const targetStatus = action === 'approve' ? 'Approved' : 'Rejected';
          if (c.status !== 'Pending') {
            // Idempotent: same terminal state is a no-op; different is conflict.
            const result = c.status === targetStatus ? 'idempotent' : 'conflict';
            audit.decisionPosts.push({ caseId: id, action, result, at: Date.now() });
            writeAudit('decision', { caseId: id, action, result, at: Date.now() });
            if (result === 'conflict') {
              return sendJson(res, 409, { error: 'already_finalized', status: c.status });
            }
            return sendJson(res, 200, { status: c.status, idempotent: true, reason: c.reason });
          }
          // Apply transition. The operator (bot) is responsible for the rule;
          // the server records the decision faithfully.
          c.status = targetStatus;
          c.reason = reason;
          c.finalizedAt = Date.now();
          audit.transitions.push({ caseId: id, action, result: 'applied', at: c.finalizedAt });
          audit.decisionPosts.push({ caseId: id, action, result: 'applied', at: c.finalizedAt });
          writeAudit('decision', { caseId: id, action, result: 'applied', at: c.finalizedAt });
          return sendJson(res, 200, { status: c.status, idempotent: false, reason });
        });
        return undefined;
      }

      return sendJson(res, 404, { error: 'unknown_api' });
    }

    return send(res, 404, 'not found');
  });

  server.audit = audit;
  server.variant = variant;
  return server;
}

module.exports = { createServer, centsToDisplay, sumPrior, delayForCase, orderForTick };

if (require.main === module) {
  const args = parseArgs(process.argv);
  const port = Number(args.port || process.env.PORT || 4173);
  const host = args.host || process.env.HOST || '127.0.0.1';
  const seed = args.seed || process.env.SEED || path.join(__dirname, 'seed.visible.json');
  const variant = args.variant || process.env.VARIANT || null;
  const auditLog = args['audit-log'] || process.env.AUDIT_LOG || null;
  const server = createServer({ seed, variant, auditLog });
  server.listen(port, host, () => {
    process.stdout.write(`reconcile-dashboard listening http://${host}:${port} seed=${path.basename(seed)}\n`);
  });
}
