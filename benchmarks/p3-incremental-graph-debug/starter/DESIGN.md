# Incremental Graph

`incremental_graph` evaluates named computations whose positional arguments are
the cached values of their declared dependencies.

## Public API

- `Graph.register(name, compute, dependencies=())`
- `Graph.replace(name, compute=None, dependencies=None)`
- `Graph.remove(name)`
- `Graph.nodes()`, `Graph.dependencies(name)`, `Graph.dependents(name)`
- `IncrementalEngine(graph)`
- `IncrementalEngine.evaluate(name)`
- `IncrementalEngine.evaluate_many(names)`
- `IncrementalEngine.invalidate(name)`
- `ThreadPoolAdapter(max_workers=None)` and
  `ThreadPoolAdapter.evaluate_many(engine, names)`

Names are strings. Dependencies must already exist when a node is registered or
replaced. Re-registering a name raises `NodeExistsError`; an unknown name raises
`UnknownNodeError`. Removing a node that still has dependents raises
`ValueError`.

## Required semantics

Each node is computed at most once for a valid graph/dependency version. All
concurrent callers for that version share the same computation. Exceptions are
delivered to callers but are not cached; a later call retries.

Replacing a node or explicitly invalidating it invalidates that node and every
transitive reverse dependent, but not unrelated branches. `invalidate` returns
the affected names in deterministic breadth-first registration order.
`evaluate_many` preserves input order.

Cycles raise `CycleError`. Its `path` is the complete stable path, including the
repeated start node, for example `("a", "b", "c", "a")`.

Graph mutation may overlap evaluation. A result based on any obsolete node or
dependency version must be discarded and retried before it becomes visible.
Engine locks must not be held while user computations run or callers wait.
Independent branches and independent graphs must remain concurrent.
