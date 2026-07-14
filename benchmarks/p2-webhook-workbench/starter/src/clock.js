// Injectable clocks. Project logic must depend only on these, never on real
// timers or Date.now(), so retries are fully deterministic under test.

export class SystemClock {
  now() {
    return Date.now();
  }
}

// Deterministic clock. Time only moves when advance() is called; there are no
// real timers. Workers read now() and compare against persisted nextAttemptAt
// timestamps, so no wall-clock sleeps are ever required.
export class FakeClock {
  constructor(start = 0) {
    this._now = start;
  }

  now() {
    return this._now;
  }

  advance(ms) {
    if (typeof ms !== 'number' || ms < 0) {
      throw new TypeError('advance(ms) requires a non-negative number');
    }
    this._now += ms;
    return this._now;
  }

  set(ms) {
    this._now = ms;
    return this._now;
  }
}

export function createFakeClock(start = 0) {
  return new FakeClock(start);
}
