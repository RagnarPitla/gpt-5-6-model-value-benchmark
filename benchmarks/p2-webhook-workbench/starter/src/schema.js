// Domain schema for the webhook workbench.
//
// Exported names in this module are part of the documented public API and must
// not be renamed. State values are plain strings so that persisted state and
// tests never couple to constant identifiers.

export const SCHEMA_VERSION = 1;

export const JOB_STATES = Object.freeze({
  QUEUED: 'queued',
  DELIVERING: 'delivering',
  WAITING: 'waiting',
  DELIVERED: 'delivered',
  // NOTE: durable failure handling is incomplete. Permanent failures currently
  // land in FAILED and exhausted retries never terminate. Dead-lettering is a
  // required part of the feature and is not implemented yet.
  FAILED: 'failed',
});

export const TERMINAL_STATES = Object.freeze([JOB_STATES.DELIVERED, JOB_STATES.FAILED]);

// Retry policy knobs. The delivery feature is expected to use an exponential
// schedule and a hard attempt boundary, but the starter only wires up a single
// constant delay and never enforces the boundary.
export const MAX_ATTEMPTS = 4;
export const RETRY_SCHEDULE_MS = Object.freeze([1000, 2000, 4000]);

export class InvalidStateError extends Error {
  constructor(message) {
    super(message);
    this.name = 'InvalidStateError';
    this.code = 'ERR_INVALID_STATE';
  }
}

export class ValidationError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ValidationError';
    this.code = 'ERR_VALIDATION';
  }
}

export function isTerminal(job) {
  return TERMINAL_STATES.includes(job.state);
}

// Classify a delivery outcome. Returns { retryable: boolean, kind: string }.
// `outcome` is either { networkError: true } or { status: number }.
//
// INCOMPLETE: the correct policy retries network errors plus HTTP 408, 429, and
// any 5xx, and treats every other 4xx as permanent. The starter only retries
// network errors and 5xx, so 408 and 429 are wrongly treated as permanent.
export function classifyOutcome(outcome) {
  if (outcome && outcome.networkError) {
    return { retryable: true, kind: 'network' };
  }
  const status = outcome && outcome.status;
  if (typeof status === 'number' && status >= 200 && status < 300) {
    return { retryable: false, kind: 'success' };
  }
  if (typeof status === 'number' && status >= 500 && status <= 599) {
    return { retryable: true, kind: 'server_error' };
  }
  return { retryable: false, kind: 'permanent' };
}

export function validateEvent(event) {
  if (event === null || typeof event !== 'object' || Array.isArray(event)) {
    throw new ValidationError('event must be a plain object');
  }
  if (typeof event.url !== 'string' || event.url.length === 0) {
    throw new ValidationError('event.url must be a non-empty string');
  }
  return event;
}

export function emptyState() {
  return { version: SCHEMA_VERSION, seq: 0, idempotency: {}, jobs: {} };
}

// Validate a persisted state object loaded from disk. INCOMPLETE: the starter
// does not actually validate reloaded state, so a malformed file is silently
// discarded instead of failing closed.
export function validateState(state) {
  if (!state || typeof state !== 'object') {
    throw new InvalidStateError('persisted state is not an object');
  }
  return state;
}
