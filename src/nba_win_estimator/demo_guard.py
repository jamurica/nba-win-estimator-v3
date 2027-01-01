"""While the app shows the Demo, nothing is saved, fetched or started.

The pages already disable their buttons on the Demo. This second lock holds even when a browser sends a click on a
disabled button, which matters once strangers can open the Demo.
"""

import os

DEMO_ENV = "NBA_APP_DEMO"
REFUSED = "This is the Demo: nothing can be saved, fetched or run."


class DemoIsReadOnly(ValueError):
    """A save, a download or an operation was asked for on the Demo."""


def refuse_on_demo() -> None:
    if os.environ.get(DEMO_ENV) == "1":
        raise DemoIsReadOnly(REFUSED)
