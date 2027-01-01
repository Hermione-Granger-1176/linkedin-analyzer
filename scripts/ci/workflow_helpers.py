"""Step-output helpers for the CI scripts that GitHub Actions workflows run."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

GITHUB_OUTPUT_ENV = "GITHUB_OUTPUT"
CHECKED_OUTPUT = "checked"


def append_github_output(lines: Iterable[str], *, env: Mapping[str, str] | None = None) -> None:
    """Append ``name=value`` lines to the step output file when running in GitHub Actions.

    Write nothing outside Actions, where ``GITHUB_OUTPUT`` is unset.
    """
    path = (os.environ if env is None else env).get(GITHUB_OUTPUT_ENV)
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.writelines(f"{line}\n" for line in lines)


def report_checked(reached_verdict: bool, *, env: Mapping[str, str] | None = None) -> None:
    """Record whether a check reached a verdict, for the calling workflow to read.

    Make reports a failing recipe as exit status 2, so exit codes cannot tell a
    finding from a failure to check. The workflow reads this output to choose the
    alert type.
    """
    value = "true" if reached_verdict else "false"
    append_github_output([f"{CHECKED_OUTPUT}={value}"], env=env)
