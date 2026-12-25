"""Version of the installed package, and how it is shown to the user."""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version

_STAGES = {"a": "ALPHA", "b": "BETA", "rc": "RELEASE CANDIDATE"}


def label(number: str) -> str:
    """The number, followed by ALPHA, BETA or RELEASE CANDIDATE for a pre-release."""
    stage = re.search(r"\d(a|b|rc)\d+", number)
    return f"{number} {_STAGES[stage[1]]}" if stage else number


def installed() -> str:
    try:
        return version("bowsim")
    except PackageNotFoundError:
        return "unknown"
