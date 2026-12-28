"""The time one ingestion has, shared by all its steps."""

import time

from app.errors import Unavailable


class Deadline:
    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def remaining(self, at_most: float = float("inf")) -> float:
        """Seconds left, for a step that may take `at_most` that long. Raises Unavailable when time is up."""
        left = self._end - time.monotonic()
        if left <= 0:
            raise Unavailable("The ingestion took too long.")

        return min(left, at_most)
