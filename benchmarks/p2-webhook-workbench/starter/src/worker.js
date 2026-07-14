// The Worker delivers queued jobs using the injected transport and clock. It is
// driven by explicit tick() calls: a tick delivers every job that is ready at
// clock.now(). Retries are scheduled by stamping nextAttemptAt; nothing sleeps.

import {
  JOB_STATES,
  RETRY_SCHEDULE_MS,
  classifyOutcome,
} from './schema.js';

// The starter uses a single constant delay for every retry instead of the
// documented 1s / 2s / 4s schedule.
const CONSTANT_RETRY_DELAY_MS = RETRY_SCHEDULE_MS[0];

export class Worker {
  constructor({ store, clock, transport }) {
    if (!store) throw new Error('Worker requires a store');
    if (!clock) throw new Error('Worker requires a clock');
    if (!transport) throw new Error('Worker requires a transport');
    this.store = store;
    this.clock = clock;
    this.transport = transport;
  }

  // Deliver every job that is ready now. INCOMPLETE: ready jobs are collected up
  // front and delivered without marking them in-flight first, so two overlapping
  // ticks can both pick the same job and deliver it twice. Ordering also uses a
  // recency tie-break instead of stable FIFO by sequence.
  async tick() {
    const now = this.clock.now();
    const ready = this.store
      .listJobs()
      .filter(
        (job) =>
          (job.state === JOB_STATES.QUEUED || job.state === JOB_STATES.WAITING) &&
          (job.nextAttemptAt == null || job.nextAttemptAt <= now),
      )
      .sort((a, b) => {
        if (a.nextAttemptAt !== b.nextAttemptAt) return a.nextAttemptAt - b.nextAttemptAt;
        // "Newest first" heuristic: this is not FIFO and reorders ties.
        return b.seq - a.seq;
      });

    for (const job of ready) {
      await this._deliver(job);
    }
    return ready.length;
  }

  async _deliver(job) {
    let outcome;
    let error = null;
    let response = null;
    try {
      response = await this.transport.send({ url: job.url, body: job.event });
      outcome = { status: response.status };
    } catch (err) {
      error = err;
      outcome = { networkError: true };
    }

    const fresh = this.store.getJob(job.id) || job;
    fresh.attempts += 1;
    fresh.updatedAt = this.clock.now();

    const classification = classifyOutcome(outcome);
    if (classification.kind === 'success') {
      fresh.state = JOB_STATES.DELIVERED;
      fresh.nextAttemptAt = null;
      fresh.result = { status: response.status };
      fresh.history.push({ attempt: fresh.attempts, outcome: 'delivered', status: response.status });
    } else if (classification.retryable) {
      // INCOMPLETE: constant delay and no attempt boundary. Retryable failures
      // are rescheduled forever and never dead-letter.
      fresh.state = JOB_STATES.WAITING;
      fresh.nextAttemptAt = this.clock.now() + CONSTANT_RETRY_DELAY_MS;
      fresh.history.push({
        attempt: fresh.attempts,
        outcome: 'retry',
        status: response ? response.status : null,
        error: error ? error.message : null,
      });
    } else {
      // Permanent failure. INCOMPLETE: this ends in FAILED and never reaches a
      // dead-letter state with a final summary.
      fresh.state = JOB_STATES.FAILED;
      fresh.nextAttemptAt = null;
      fresh.result = { status: response ? response.status : null };
      fresh.history.push({
        attempt: fresh.attempts,
        outcome: 'failed',
        status: response ? response.status : null,
        error: error ? error.stack : null,
      });
    }

    this.store.putJob(fresh);
    this.store.commit();
    return fresh;
  }
}
