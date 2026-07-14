# Webhook Workbench

A small, dependency-free, local webhook delivery queue. It accepts events,
delivers them over an injectable transport, and is meant to survive process
restarts without external infrastructure. Everything is deterministic: an
injected clock and a scripted transport replace real timers and real network.

## Layout

```
src/
  schema.js      domain types, states, retry policy, classification, validation
  clock.js       SystemClock and deterministic FakeClock
  transport.js   injectable transport + createScriptedTransport + NetworkError
  store.js       MemoryStore and FileStore (whole-state JSON persistence)
  queue.js       Queue: enqueue + idempotency contract + job lookup
  worker.js      Worker: tick()-driven delivery, retries, dead-lettering
  cli.js         `status` command and buildStatus() projection
test/            public tests (read-only)
fixtures/        sample event (read-only)
```

## Public API (stable names)

- `schema.js`: `SCHEMA_VERSION`, `JOB_STATES`, `MAX_ATTEMPTS`, `RETRY_SCHEDULE_MS`,
  `classifyOutcome`, `validateEvent`, `validateState`, `emptyState`, `isTerminal`,
  `InvalidStateError`, `ValidationError`.
- `clock.js`: `SystemClock`, `FakeClock`, `createFakeClock`.
- `transport.js`: `createScriptedTransport`, `NetworkError`.
- `store.js`: `MemoryStore`, `FileStore` (both expose `getJob`, `listJobs`,
  `putJob`, `getIdempotency`, `linkIdempotency`, `nextSeq`, `commit`).
- `queue.js`: `Queue` with `enqueue(event, { idempotencyKey })`, `getJob`, `list`.
- `worker.js`: `Worker` with `async tick()`.
- `cli.js`: `main(argv, io)`, `buildStatus(state, opts)`.

## Job lifecycle

`queued -> delivering -> delivered` on success, or `-> waiting` between retries.
Delivery is pull-based: call `worker.tick()` after advancing the clock; a tick
delivers every job whose `nextAttemptAt <= clock.now()`.

## Persistence

`FileStore` serializes the entire state object
(`{ version, seq, idempotency, jobs }`) to a single JSON file and reloads it on
construction. Restart is modeled by constructing a new `FileStore` over the same
path.

## Running

```
npm test                 # run the public test suite
node src/cli.js status --store ./state.json
```

## Known gaps (the feature is incomplete)

Happy-path in-memory delivery works, but durability and reliability are not yet
correct:

- `enqueue` records an idempotency key but does not deduplicate; repeats create
  duplicate jobs and duplicate deliveries.
- Attempt history is not preserved across restart in a trustworthy way, and
  retries never terminate.
- `FileStore` writes in place, so a crash mid-write can leave partial JSON, and a
  malformed file is silently discarded.
- Retry classification omits 408/429, the backoff is a single constant delay, and
  there is no dead-letter state.
- Overlapping ticks can deliver the same job twice, and tie-breaking is not FIFO.
- `status` leaks absolute paths and raw error stacks.

Completing these behaviors is the task.
