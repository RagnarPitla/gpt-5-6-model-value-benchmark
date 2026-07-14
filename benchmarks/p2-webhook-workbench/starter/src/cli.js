// CLI entry point and status projection.
//
// Usage: node src/cli.js status --store <path>
//
// main(argv, io) is exported for tests. io supplies { stdout, stderr, fs } so
// output is fully capturable and no globals are touched.

import nodeProcess from 'node:process';
import { FileStore } from './store.js';
import { JOB_STATES } from './schema.js';

// Build a deterministic status document from a persisted state object.
//
// INCOMPLETE: this leaks the absolute store path and embeds raw error stacks
// from history, so output is neither host-independent nor free of stack traces.
export function buildStatus(state, { storePath } = {}) {
  const counts = {};
  for (const value of Object.values(JOB_STATES)) counts[value] = 0;

  const jobs = Object.values(state.jobs)
    .sort((a, b) => a.seq - b.seq)
    .map((job) => {
      counts[job.state] = (counts[job.state] || 0) + 1;
      const last = job.history[job.history.length - 1] || null;
      return {
        id: job.id,
        state: job.state,
        attempts: job.attempts,
        idempotencyKey: job.idempotencyKey,
        nextAttemptAt: job.nextAttemptAt,
        lastError: last ? last.error : null,
      };
    });

  return {
    version: state.version,
    storePath,
    counts,
    jobs,
  };
}

export async function main(argv, io = {}) {
  const stdout = io.stdout || nodeProcess.stdout;
  const stderr = io.stderr || nodeProcess.stderr;
  const args = argv.slice(2);
  const command = args[0];

  if (command !== 'status') {
    stderr.write(`unknown command: ${command || '(none)'}\n`);
    return 2;
  }

  const storePath = readOption(args, '--store');
  if (!storePath) {
    stderr.write('status requires --store <path>\n');
    return 2;
  }

  const store = new FileStore(storePath, io.fs ? { fs: io.fs } : {});
  const status = buildStatus(store.state, { storePath });
  stdout.write(`${JSON.stringify(status)}\n`);
  return 0;
}

function readOption(args, name) {
  const idx = args.indexOf(name);
  if (idx === -1 || idx === args.length - 1) return null;
  return args[idx + 1];
}

const isMain = import.meta.url === `file://${process.argv[1]}`;
if (isMain) {
  main(process.argv).then((code) => {
    process.exitCode = code;
  });
}
