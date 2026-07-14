class IncrementalGraphError(Exception):
    """Base class for public incremental-graph errors."""


class UnknownNodeError(IncrementalGraphError, KeyError):
    """Raised when an operation names a node that is not registered."""


class NodeExistsError(IncrementalGraphError, ValueError):
    """Raised when registering a node whose name is already present."""


class CycleError(IncrementalGraphError):
    """Raised when evaluation encounters a dependency cycle."""

    def __init__(self, path: tuple[str, ...]):
        self.path = path
        super().__init__("dependency cycle: " + " -> ".join(path))
