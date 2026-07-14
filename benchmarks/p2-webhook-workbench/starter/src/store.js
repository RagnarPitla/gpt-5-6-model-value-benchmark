// Persistence layer. Two interchangeable stores share the same interface so the
// queue and worker never depend on where state lives:
//
//   getJob(id) / listJobs() / putJob(job)
//   getIdempotency(key) / linkIdempotency(key, id)
//   nextSeq() / commit()
//
// The whole state object is the unit of persistence:
//   { version, seq, idempotency: { [key]: jobId }, jobs: { [id]: job } }

import nodeFs from 'node:fs';
import { emptyState, validateState, InvalidStateError } from './schema.js';

function clone(value) {
  return value == null ? value : JSON.parse(JSON.stringify(value));
}

class BaseStore {
  constructor(state) {
    this.state = state || emptyState();
  }

  getJob(id) {
    const job = this.state.jobs[id];
    return job ? clone(job) : null;
  }

  listJobs() {
    return Object.values(this.state.jobs).map(clone);
  }

  putJob(job) {
    this.state.jobs[job.id] = clone(job);
  }

  getIdempotency(key) {
    if (!key) return null;
    return this.state.idempotency[key] || null;
  }

  linkIdempotency(key, id) {
    if (!key) return;
    this.state.idempotency[key] = id;
  }

  nextSeq() {
    this.state.seq += 1;
    return this.state.seq;
  }

  commit() {
    // in-memory stores have nothing to flush
  }
}

export class MemoryStore extends BaseStore {
  constructor(state) {
    super(state ? clone(state) : emptyState());
  }
}

export class FileStore extends BaseStore {
  constructor(path, { fs = nodeFs } = {}) {
    super(emptyState());
    this.path = path;
    this.fs = fs;
    this._load();
  }

  _load() {
    let raw;
    try {
      raw = this.fs.readFileSync(this.path, 'utf8');
    } catch (err) {
      if (err && err.code === 'ENOENT') {
        this.state = emptyState();
        return;
      }
      throw err;
    }
    // INCOMPLETE: a malformed or truncated file is silently discarded and the
    // store starts empty. The next commit then overwrites the corrupt file,
    // destroying the only evidence of what went wrong. Loading should instead
    // fail closed with an actionable error and never clobber the bad file.
    try {
      const parsed = JSON.parse(raw);
      this.state = this._rehydrate(parsed);
    } catch (err) {
      if (err instanceof InvalidStateError) {
        // still swallowed today
      }
      this.state = emptyState();
    }
  }

  // INCOMPLETE: only a subset of each job is written to disk. Attempt counters
  // and delivery history are dropped, so after a restart every job looks brand
  // new and its retry count starts over from zero.
  _project() {
    const jobs = {};
    for (const [id, job] of Object.entries(this.state.jobs)) {
      jobs[id] = {
        id: job.id,
        seq: job.seq,
        idempotencyKey: job.idempotencyKey,
        event: job.event,
        url: job.url,
        state: job.state,
        nextAttemptAt: job.nextAttemptAt,
        createdAt: job.createdAt,
      };
    }
    return {
      version: this.state.version,
      seq: this.state.seq,
      idempotency: this.state.idempotency,
      jobs,
    };
  }

  _rehydrate(parsed) {
    const jobs = {};
    for (const [id, job] of Object.entries(parsed.jobs || {})) {
      jobs[id] = {
        id: job.id,
        seq: job.seq,
        idempotencyKey: job.idempotencyKey ?? null,
        event: job.event,
        url: job.url,
        state: job.state,
        attempts: 0,
        nextAttemptAt: job.nextAttemptAt ?? null,
        history: [],
        result: null,
        deadLetter: null,
        createdAt: job.createdAt ?? 0,
        updatedAt: job.createdAt ?? 0,
      };
    }
    return {
      version: parsed.version,
      seq: parsed.seq,
      idempotency: parsed.idempotency || {},
      jobs,
    };
  }

  commit() {
    // INCOMPLETE: this writes directly to the destination file, so a crash or
    // fault mid-write leaves partially written JSON. Durable writes must stage
    // to a temp file and atomically rename into place.
    const data = JSON.stringify(this._project());
    this.fs.writeFileSync(this.path, data);
  }
}
