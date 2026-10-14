class RepositoryError(RuntimeError):
    """Base error for learning persistence operations."""


class TaskNotFoundError(RepositoryError):
    pass


class IdempotencyConflictError(RepositoryError):
    pass


class VersionConflictError(RepositoryError):
    pass


class ActiveRunConflictError(RepositoryError):
    pass


class UnknownEvidenceSourceError(RepositoryError):
    pass


class UnknownEvidenceError(RepositoryError):
    pass
