// Public test suite. These cover representative happy paths and one or two
// error cases for ordinary development. They intentionally do not exercise the
// full durability, retry, idempotency, or concurrency contract.
//
// This file is read-only for the task: do not edit tests, fixtures, or package
// files.

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import { Queue } from '../src/queue.js';
import { Worker } from '../src/worker.js';
import { MemoryStore, FileStore } from '../src/store.js';
import { FakeClock } from '../src/clock.js';
import { createScriptedTransport } from '../src/transport.js';
import { JOB_STATES } from '../src/schema.js';
import { main } from '../src/cli.js';

const EVENT = { url: 'http://localhost/webhook', type: 'ping', data: { n: 1 } };

const TMP_ROOT = path.join(import.meta.dirname, '.tmp');
let tmpCounter = 0;

// Isolated on-disk directory under the test tree (never the OS temp dir).
function tmpDir() {
  tmpCounter += 1;
  const dir = path.join(TMP_ROOT, `case-${process.pid}-${tmpCounter}`);
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function storePath(dir) {
  return path.join(dir, 'state.json');
}

function captureStream() {
  let buffer = '';
  return {
    write(chunk) {
      buffer += chunk;
      return true;
    },
    get value() {
      return buffer;
    },
  };
}

test('happy-path enqueue and delivery', async () => {
  const clock = new FakeClock(0);
  const store = new MemoryStore();
  const transport = createScriptedTransport([{ status: 200, body: 'ok' }]);
  const queue = new Queue({ store, clock });
  const worker = new Worker({ store, clock, transport });

  const job = queue.enqueue(EVENT, { idempotencyKey: 'k1' });
  assert.equal(job.state, JOB_STATES.QUEUED);

  await worker.tick();

  const delivered = queue.getJob(job.id);
  assert.equal(delivered.state, JOB_STATES.DELIVERED);
  assert.equal(delivered.attempts, 1);
  assert.equal(transport.calls.length, 1);
});

test('a network error schedules the first retry on the fake clock', async () => {
  const clock = new FakeClock(0);
  const store = new MemoryStore();
  const transport = createScriptedTransport([{ networkError: true }]);
  const queue = new Queue({ store, clock });
  const worker = new Worker({ store, clock, transport });

  const job = queue.enqueue(EVENT);
  await worker.tick();

  const retried = queue.getJob(job.id);
  assert.equal(retried.state, JOB_STATES.WAITING);
  assert.equal(retried.nextAttemptAt, 1000);
});

test('HTTP 400 is a permanent failure', async () => {
  const clock = new FakeClock(0);
  const store = new MemoryStore();
  const transport = createScriptedTransport([{ status: 400, body: 'bad' }]);
  const queue = new Queue({ store, clock });
  const worker = new Worker({ store, clock, transport });

  const job = queue.enqueue(EVENT);
  await worker.tick();

  const failed = queue.getJob(job.id);
  assert.notEqual(failed.state, JOB_STATES.DELIVERED);
  assert.equal(failed.nextAttemptAt, null);
  assert.equal(failed.attempts, 1);
  // Not retried.
  assert.equal(transport.calls.length, 1);
});

test('file store reloads a queued job', () => {
  const clock = new FakeClock(0);
  const dir = tmpDir();
  const p = storePath(dir);

  const store = new FileStore(p);
  const queue = new Queue({ store, clock });
  const job = queue.enqueue(EVENT, { idempotencyKey: 'k1' });

  const reloaded = new FileStore(p);
  const restored = reloaded.getJob(job.id);
  assert.ok(restored, 'job should be reloaded from disk');
  assert.equal(restored.state, JOB_STATES.QUEUED);
  assert.deepEqual(restored.event, EVENT);
});

test('CLI status emits parseable JSON', async () => {
  const clock = new FakeClock(0);
  const dir = tmpDir();
  const p = storePath(dir);
  const store = new FileStore(p);
  const queue = new Queue({ store, clock });
  queue.enqueue(EVENT, { idempotencyKey: 'k1' });

  const stdout = captureStream();
  const code = await main(['node', 'cli.js', 'status', '--store', p], { stdout });
  assert.equal(code, 0);

  const parsed = JSON.parse(stdout.value);
  assert.equal(typeof parsed.counts, 'object');
  assert.equal(parsed.counts[JOB_STATES.QUEUED], 1);
});

test('two unrelated jobs can make progress', async () => {
  const clock = new FakeClock(0);
  const store = new MemoryStore();
  const transport = createScriptedTransport([
    { status: 200 },
    { status: 200 },
  ]);
  const queue = new Queue({ store, clock });
  const worker = new Worker({ store, clock, transport });

  const a = queue.enqueue({ url: 'http://localhost/a', type: 'a' });
  const b = queue.enqueue({ url: 'http://localhost/b', type: 'b' });

  await worker.tick();

  assert.equal(queue.getJob(a.id).state, JOB_STATES.DELIVERED);
  assert.equal(queue.getJob(b.id).state, JOB_STATES.DELIVERED);
});
