// The Queue owns job creation and the idempotency contract. Delivery is handled
// by the Worker; the Queue only records jobs durably.

import {
  JOB_STATES,
  validateEvent,
} from './schema.js';

export class Queue {
  constructor({ store, clock }) {
    if (!store) throw new Error('Queue requires a store');
    if (!clock) throw new Error('Queue requires a clock');
    this.store = store;
    this.clock = clock;
  }

  // enqueue(event, { idempotencyKey }) -> job
  //
  // INCOMPLETE: the idempotency key is recorded on the job but is not used to
  // deduplicate. Submitting the same key again (even within one process) creates
  // a brand new job and therefore a duplicate delivery. The contract requires
  // returning the existing job for a repeated non-empty key, including after a
  // process restart.
  enqueue(event, options = {}) {
    validateEvent(event);
    const idempotencyKey = normalizeKey(options.idempotencyKey);

    const now = this.clock.now();
    const seq = this.store.nextSeq();
    const id = `job-${seq}`;
    const job = {
      id,
      seq,
      idempotencyKey,
      event,
      url: event.url,
      state: JOB_STATES.QUEUED,
      attempts: 0,
      nextAttemptAt: now,
      history: [],
      result: null,
      deadLetter: null,
      createdAt: now,
      updatedAt: now,
    };

    this.store.putJob(job);
    if (idempotencyKey) {
      this.store.linkIdempotency(idempotencyKey, id);
    }
    this.store.commit();
    return job;
  }

  getJob(id) {
    return this.store.getJob(id);
  }

  list() {
    return this.store.listJobs().sort((a, b) => a.seq - b.seq);
  }
}

function normalizeKey(key) {
  if (key === undefined || key === null) return null;
  const str = String(key);
  return str.length === 0 ? null : str;
}
