// Injectable HTTP transport. No real network is ever used. A transport is any
// object with `async send({ url, body })` that resolves to { status, body } or
// rejects with a NetworkError.

export class NetworkError extends Error {
  constructor(message = 'network error') {
    super(message);
    this.name = 'NetworkError';
    this.code = 'ERR_NETWORK';
  }
}

// Build a transport from a script. The script may be:
//   - an array of responses consumed in call order, or
//   - a function (request, callIndex) => response
// A response is { status, body } to resolve, or { networkError: true } / an
// Error instance to reject with a NetworkError.
export function createScriptedTransport(script) {
  let index = 0;
  const calls = [];

  function toResult(entry, request) {
    if (entry instanceof Error) {
      throw entry;
    }
    if (entry && entry.networkError) {
      throw new NetworkError(entry.message || 'scripted network error');
    }
    if (!entry || typeof entry.status !== 'number') {
      throw new NetworkError('scripted transport exhausted');
    }
    return { status: entry.status, body: entry.body === undefined ? null : entry.body };
  }

  return {
    calls,
    async send(request) {
      const callIndex = index++;
      calls.push({ url: request.url, body: request.body });
      const entry = typeof script === 'function' ? script(request, callIndex) : script[callIndex];
      return toResult(entry, request);
    },
  };
}
