"""How an ingestion fails, which decides what happens next. Messages never contain document text or links."""


class Rejected(Exception):
    """The file cannot be indexed, and trying again would not help."""


class Unavailable(Exception):
    """Something this service needs is not working. Worth another try."""


class Postponed(Exception):
    """Not the file's fault, and trying again soon would not help. The file stays pending in docnalyze-api, whose
    `files:sync` sends it again."""


class QuotaUsedUp(Postponed):
    """Workers AI's daily allocation, which resets in `seconds`."""

    def __init__(self, seconds: int) -> None:
        super().__init__("The daily Workers AI allocation is used up.")
        self.seconds = seconds
