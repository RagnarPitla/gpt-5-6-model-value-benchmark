from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable

from .engine import IncrementalEngine


class ThreadPoolAdapter:
    def __init__(self, max_workers: int | None = None) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers)

    def evaluate_many(
        self, engine: IncrementalEngine, names: Iterable[str]
    ) -> dict[str, Any]:
        ordered = tuple(names)
        futures = [self._pool.submit(engine.evaluate, name) for name in ordered]
        return {name: future.result() for name, future in zip(ordered, futures)}

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)

    def __enter__(self) -> ThreadPoolAdapter:
        return self

    def __exit__(self, *unused: object) -> None:
        self.shutdown()
