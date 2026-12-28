"""How an ingestion fails, which tells docnalyze-api what to do next. Messages never contain document text or links."""


class Rejected(Exception):
    """The file cannot be indexed, and trying again would not help."""


class Outdated(Exception):
    """A newer version of the file is already indexed."""


class Unavailable(Exception):
    """Something this service needs is not working. Worth another try, after `retry_after` seconds when known."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after
