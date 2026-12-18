import time
from datetime import UTC, datetime
from uuid import uuid4


def random_str():
    """Return a random string."""
    return "cli-test-" + str(uuid4())


def random_bool():
    """Return a random bool."""
    return datetime.now(tz=UTC).microsecond % 2 == 0


def eventually(check, retry_on=AssertionError, timeout=30, interval=1):
    """Call check until it passes, and return its result.

    The API can serve a read from a replica that does not show a recent write yet.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            return check()
        except retry_on:
            if time.monotonic() >= deadline:
                raise
            time.sleep(interval)
