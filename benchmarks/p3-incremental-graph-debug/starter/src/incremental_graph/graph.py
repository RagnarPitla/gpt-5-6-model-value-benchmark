from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable, Iterable

from .errors import NodeExistsError, UnknownNodeError


Compute = Callable[..., Any]
MutationListener = Callable[[str], None]


@dataclass(frozen=True)
class NodeSpec:
    name: str
    compute: Compute
    dependencies: tuple[str, ...]
    revision: int


class Graph:
    def __init__(self) -> None:
        self._lock = RLock()
        self._nodes: dict[str, NodeSpec] = {}
        self._dependents: dict[str, set[str]] = {}
        self._listeners: list[MutationListener] = []
        self._next_revision = 1

    def register(
        self, name: str, compute: Compute, dependencies: Iterable[str] = ()
    ) -> None:
        deps = tuple(dependencies)
        with self._lock:
            if name in self._nodes:
                raise NodeExistsError(name)
            self._require_dependencies(deps)
            spec = NodeSpec(name, compute, deps, self._take_revision())
            self._nodes[name] = spec
            self._dependents.setdefault(name, set())
            for dependency in deps:
                self._dependents.setdefault(dependency, set()).add(name)
        self._notify(name)

    def replace(
        self,
        name: str,
        compute: Compute | None = None,
        dependencies: Iterable[str] | None = None,
    ) -> None:
        with self._lock:
            old = self._get_unlocked(name)
            deps = old.dependencies if dependencies is None else tuple(dependencies)
            self._require_dependencies(deps)
            for dependency in old.dependencies:
                self._dependents[dependency].discard(name)
            for dependency in deps:
                self._dependents.setdefault(dependency, set()).add(name)
            self._nodes[name] = NodeSpec(
                name,
                old.compute if compute is None else compute,
                deps,
                self._take_revision(),
            )
        self._notify(name)

    def remove(self, name: str) -> None:
        with self._lock:
            spec = self._get_unlocked(name)
            if self._dependents.get(name):
                raise ValueError(f"cannot remove {name!r}: it still has dependents")
            del self._nodes[name]
            self._dependents.pop(name, None)
            for dependency in spec.dependencies:
                self._dependents[dependency].discard(name)
        self._notify(name)

    def snapshot(self, name: str) -> NodeSpec:
        with self._lock:
            return self._get_unlocked(name)

    def nodes(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._nodes)

    def dependencies(self, name: str) -> tuple[str, ...]:
        with self._lock:
            return self._get_unlocked(name).dependencies

    def dependents(self, name: str) -> tuple[str, ...]:
        with self._lock:
            self._get_unlocked(name)
            order = {node: index for index, node in enumerate(self._nodes)}
            return tuple(sorted(self._dependents[name], key=order.__getitem__))

    def add_mutation_listener(self, listener: MutationListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def _notify(self, name: str) -> None:
        with self._lock:
            listeners = tuple(self._listeners)
        for listener in listeners:
            listener(name)

    def _get_unlocked(self, name: str) -> NodeSpec:
        try:
            return self._nodes[name]
        except KeyError:
            raise UnknownNodeError(name) from None

    def _require_dependencies(self, dependencies: tuple[str, ...]) -> None:
        for dependency in dependencies:
            if dependency not in self._nodes:
                raise UnknownNodeError(dependency)

    def _take_revision(self) -> int:
        revision = self._next_revision
        self._next_revision += 1
        return revision
