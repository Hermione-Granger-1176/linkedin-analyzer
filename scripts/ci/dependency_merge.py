#!/usr/bin/env python3
"""Choose one dependency pull request to merge or to update from main.

Reads GitHub and changes nothing. ``merge-dependency-prs.yml`` acts on the choice.
The rules are in docs/ci.md, under "Dependency pull requests that merge themselves".
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from dataclasses import dataclass
from itertools import takewhile
from typing import TYPE_CHECKING, Any

from scripts.ci.repo_audit import EXPECTED_REQUIRED_CHECKS
from scripts.ci.workflow_helpers import append_github_output
from scripts.gh import gh_runner
from scripts.gh.gh_runner import GhError
from scripts.gh.pr_commands import CheckRow, check_rows
from scripts.gh.pr_rest import status_check_rollup

if TYPE_CHECKING:
    from collections.abc import Iterable

BASE_BRANCH = "main"
DEPENDABOT = "dependabot[bot]"
ESCALATION_APP = "harryp1176[bot]"
OPENERS = frozenset({DEPENDABOT, ESCALATION_APP})
ACTIVITY_LIMIT = 100

DEPENDENCY_ENTRY = re.compile(r'^- dependency-name: "?([^"\n]+)', re.MULTILINE)
VERSION_CHANGE = re.compile(
    r"^(?:Bumps|Updates) [`\[]?([^`\]\s]+)\S* from (\S+) to (\S+)$", re.MULTILINE
)


@dataclass(frozen=True)
class Verdict:
    """What to do with one pull request: merge, update, wait, or leave it open."""

    action: str
    reason: str


def _major(name: str, version: str) -> str | None:
    """Return the major version, or None when the version does not show it.

    Dependabot backquotes a hash. For a Docker image it is the digest behind an unchanged
    tag. For a GitHub Action, whose name holds a slash, it can hide a major.
    """
    if version.startswith("`"):
        return None if "/" in name else "digest"
    return version.split(".")[0]


def holds_no_major(message: str) -> bool:
    """Return whether the commit message names every version change and none is a major.

    A message in an unknown format, or one that lists a dependency without its versions,
    does not count as free of majors.
    """
    changes = VERSION_CHANGE.findall(message)
    return (
        bool(changes)
        and Counter(DEPENDENCY_ENTRY.findall(message)) <= Counter(name for name, _, _ in changes)
        and all(_major(name, old) == _major(name, new) is not None for name, old, new in changes)
    )


def judge_checks(rows: list[CheckRow]) -> Verdict:
    """Judge every check run and commit status of one commit, required or not."""
    failed = sorted(row.name for row in rows if row.bucket in {"fail", "cancel"})
    if failed:
        return Verdict("leave", "failed: " + ", ".join(failed))
    pending = {row.name for row in rows if row.bucket == "pending"}
    missing = EXPECTED_REQUIRED_CHECKS - {row.name for row in rows}
    if pending or missing:
        return Verdict("wait", "not finished: " + ", ".join(sorted(pending | missing)))
    return Verdict("merge", f"{len(rows)} checks finished and none failed")


def _stranger_pushed(repo: str, pull: dict[str, Any]) -> str | None:
    """Return why the branch may hold someone else's commit, or None when it cannot.

    Reads GitHub's record of pushes to the branch, newest first, back to the last time a
    branch with this name was deleted. Only the account that opened the pull request and
    the escalation App, which updates branches from main, may be in it.
    """
    log = gh_runner.rest(
        f"repos/{repo}/activity",
        fields={"ref": f"refs/heads/{pull['head']['ref']}", "per_page": ACTIVITY_LIMIT},
    )
    pushes = list(takewhile(lambda push: push["activity_type"] != "branch_deletion", log))
    if len(pushes) == ACTIVITY_LIMIT:
        return "has too many pushes to read in one request"
    pushers = {(push["actor"] or {}).get("login", "a deleted account") for push in pushes}
    others = sorted(pushers - {pull["user"]["login"], ESCALATION_APP})
    if others:
        return "pushed to by " + ", ".join(others)
    if not any(push["after"] == pull["head"]["sha"] for push in pushes):
        return "GitHub does not show who pushed the head commit"
    return None


def _approved_by_an_app(repo: str, pull: dict[str, Any]) -> bool:
    """Return whether an App has already approved the head commit."""
    return any(
        review["state"] == "APPROVED"
        and review["commit_id"] == pull["head"]["sha"]
        and (review["user"] or {}).get("type") == "Bot"
        for review in gh_runner.rest_pages(f"repos/{repo}/pulls/{pull['number']}/reviews")
    )


def judge(repo: str, pull: dict[str, Any], *, just_approved: bool = False) -> Verdict:
    """Judge one open dependency pull request at its current head commit.

    GitHub may still call a pull request blocked right after its approval.
    """
    number, sha = pull["number"], pull["head"]["sha"]
    stranger = _stranger_pushed(repo, pull)
    if stranger:
        return Verdict("leave", stranger)

    commits = gh_runner.rest_pages(f"repos/{repo}/pulls/{number}/commits")
    if not holds_no_major("\n".join(commit["commit"]["message"] for commit in commits)):
        return Verdict("leave", "holds a major version, or does not name every version")

    details = gh_runner.rest(f"repos/{repo}/pulls/{number}")
    if details["mergeable"] is False:
        return Verdict("leave", f"conflicts with {BASE_BRANCH}")
    if gh_runner.rest(f"repos/{repo}/compare/{BASE_BRANCH}...{sha}")["behind_by"]:
        return Verdict("update", f"is behind {BASE_BRANCH}")
    verdict = judge_checks(check_rows(status_check_rollup(repo, sha)))
    if (
        verdict.action == "merge"
        and not just_approved
        and details["mergeable_state"] == "blocked"
        and _approved_by_an_app(repo, pull)
    ):
        return Verdict("leave", f"approved, but a rule on {BASE_BRANCH} blocks it")
    return verdict


def choose(
    verdicts: Iterable[tuple[dict[str, Any], Verdict]],
) -> tuple[dict[str, Any], Verdict] | None:
    """Return the first pull request to merge, or else the first one to update."""
    ranked = [entry for entry in verdicts if entry[1].action in {"merge", "update"}]
    return min(ranked, key=lambda entry: entry[1].action, default=None)


def main(chosen_before: list[str]) -> int:
    """Print a verdict for each dependency pull request and output the chosen step.

    With the number and the SHA of a pull request chosen before, judge only that one.
    """
    try:
        repo = gh_runner.resolve_repo()
        pulls = [
            pull
            for pull in gh_runner.rest_pages(
                f"repos/{repo}/pulls", fields={"state": "open", "base": BASE_BRANCH}
            )
            if pull["user"]["login"] in OPENERS
            and chosen_before in ([], [str(pull["number"]), pull["head"]["sha"]])
        ]
        verdicts = [(pull, judge(repo, pull, just_approved=bool(chosen_before))) for pull in pulls]
    except GhError as exc:
        print(f"Could not judge the dependency pull requests: {exc}", file=sys.stderr)
        return 1

    for pull, verdict in verdicts:
        print(f"- #{pull['number']} {pull['title']}: {verdict.action}, {verdict.reason}")
    chosen = choose(verdicts)
    if chosen is None:
        print("Nothing to merge or update.")
        return 0
    pull, verdict = chosen
    append_github_output(
        [f"action={verdict.action}", f"number={pull['number']}", f"sha={pull['head']['sha']}"]
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
