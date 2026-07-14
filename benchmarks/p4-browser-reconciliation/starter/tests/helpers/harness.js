'use strict';

/*
 * Test / evaluation harness helpers: start the fixture server, wait for health,
 * and run an automation script as a child process. Process teardown is done in
 * JS (child.kill) so no shell process-killing is required.
 */

const { spawn } = require('child_process');
const path = require('path');
const net = require('net');

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const port = srv.address().port;
      srv.close(() => resolve(port));
    });
  });
}

async function waitForHealth(baseUrl, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(baseUrl + '/healthz');
      if (res.ok) return true;
    } catch (_) { /* retry */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error('server did not become healthy: ' + baseUrl);
}

async function startServer(opts) {
  const options = opts || {};
  const serverPath = options.serverPath || path.join(__dirname, '..', '..', 'fixtures', 'server.js');
  const port = options.port || (await getFreePort());
  const host = options.host || '127.0.0.1';
  const args = [serverPath, '--port', String(port), '--host', host];
  if (options.seed) args.push('--seed', options.seed);
  if (options.variant) args.push('--variant', options.variant);
  if (options.auditLog) args.push('--audit-log', options.auditLog);

  const proc = spawn(process.execPath, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  proc.stderr.on('data', (d) => { stderr += d; });
  const baseUrl = `http://${host}:${port}`;
  await waitForHealth(baseUrl);
  return {
    proc,
    baseUrl,
    port,
    getStderr: () => stderr,
    stop() {
      return new Promise((resolve) => {
        if (proc.exitCode !== null || proc.signalCode !== null) return resolve();
        proc.once('exit', () => resolve());
        proc.kill('SIGTERM');
        setTimeout(() => { try { proc.kill('SIGKILL'); } catch (_) {} resolve(); }, 1500);
      });
    },
  };
}

function runReconcile(opts) {
  const options = opts || {};
  const args = [
    options.script,
    '--input', options.input,
    '--base-url', options.baseUrl,
  ];
  if (options.viewport) args.push('--viewport', options.viewport);
  if (options.artifacts) args.push('--artifacts', options.artifacts);
  if (options.results) args.push('--results', options.results);

  return new Promise((resolve) => {
    const proc = spawn(process.execPath, args, {
      cwd: options.cwd,
      env: Object.assign({}, process.env, options.env || {}),
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    proc.stdout.on('data', (d) => { stdout += d; });
    proc.stderr.on('data', (d) => { stderr += d; });
    const timer = setTimeout(() => { try { proc.kill('SIGKILL'); } catch (_) {} }, options.timeoutMs || 90000);
    proc.on('exit', (code, signal) => {
      clearTimeout(timer);
      resolve({ code: code === null ? 124 : code, signal, stdout, stderr });
    });
  });
}

module.exports = { getFreePort, waitForHealth, startServer, runReconcile };
