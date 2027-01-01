#!/usr/bin/env python3
"""Choose one dependency pull request to merge or to update from main.

Reads GitHub and changes nothing. ``merge-dependency-prs.yml`` acts on the choice.
The rules are in docs/ci.md, under "Dependency pull requests that merge themselves".
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from scripts.ci.repo_audit import EXPECTED_REQUIRED_CHECKS
from scripts.ci.workflow_helpers import append_github_output
from scripts.gh import gh_runner
from scripts.gh.gh_runner import GhError

if TYPE_CHECKING:
    from collections.abc import Iterable

BASE_BRANCH = "main"
DEPENDABOT = "dependabot[bot]"
ESCALATION_APP = "harryp1176[bot]"
PRIMARY_APP = "hermione1176[bot]"
OPENERS = frozenset({DEPENDABOT, ESCALATION_APP})
PASSED = frozenset({"success", "neutral", "skipped"})

DEPENDENCY_ENTRY = re.compile(r"^- dependency-name: ", re.MULTILINE)
VERSION_CHANGE = re.compile(r"^(?:Bumps|Updates) .* from (\S+) to (\S+?)\.?$", re.MULTILINE)


@dataclass(frozen=True)
class Verdict:
    """What to do with one pull request: merge, update, wait, or leave it open."""

    action: str
    reason: str


def _major(version: str) -> str:
    """Return the major version, or ``digest`` for a backquoted image digest."""
    if version.startswith("`"):
        return "digest"
    return re.split(r"[.-]", version.removeprefix("v"))[0]


def holds_no_major(message: str) -> bool:
    """Return whether the commit message names every version change and none is a major.

    A message in an unknown format, or with fewer version changes than dependencies,
    does not count as free of majors.
    """
    changes = VERSION_CHANGE.findall(message)
    return len(changes) >= max(1, len(DEPENDENCY_ENTRY.findall(message))) and all(
        _major(old) == _major(new) for old, new in changes
    )


def judge_checks(results: dict[str, str]) -> Verdict:
    """Judge the checks of one commit, given each check's conclusion or ``pending``."""
    failed = sorted(name for name, result in results.items() if result not in PASSED | {"pending"})
    if failed:
        return Verdict("leave", "failed: " + ", ".join(failed))
    pending = sorted(
        {name for name, result in results.items() if result == "pending"}
        | (EXPECTED_REQUIRED_CHECKS - results.keys())
    )
    if pending:
        return Verdict("wait", "not finished: " + ", ".join(pending))
    return Verdict("merge", f"{len(results)} checks finished and none failed")


def _fetch_checks(repo: str, sha: str) -> dict[str, str]:
    """Return every check run and commit status on a commit, required or not.

    Of two check runs with the same name, one that stops the merge wins.
    """
    commit = f"repos/{repo}/commits/{sha}"
    results: dict[str, str] = {}
    for run in gh_runner.rest_pages(f"{commit}/check-runs", items_key="check_runs"):
        result = run["conclusion"] if run["status"] == "completed" else "pending"
        if results.get(run["name"], "success") in PASSED:
            results[run["name"]] = result
    for status in gh_runner.rest_pages(f"{commit}/status", items_key="statuses"):
        results[f"{status['context']} (status)"] = status["state"]
    return results


def _stranger_pushed(repo: str, pull: dict[str, Any]) -> str | None:
    """Return why the branch may hold someone else's commit, or None when it cannot.

    Reads GitHub's record of pushes to the branch. Only the account that opened the pull
    request and the primary App may be in it.
    """
    branch = pull["head"]["ref"]
    pushes = [
        push
        for push in gh_runner.rest(
            f"repos/{repo}/activity", fields={"ref": f"refs/heads/{branch}", "per_page": 100}
        )
        if push["activity_type"] != "branch_deletion"
    ]
    pushers = {(push["actor"] or {}).get("login", "a deleted account") for push in pushes}
    others = sorted(pushers - {pull["user"]["login"], PRIMARY_APP})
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


def judge(repo: str, pull: dict[str, Any]) -> Verdict:
    """Judge one open dependency pull request at its current head commit."""
    number, sha = pull["number"], pull["head"]["sha"]
    stranger = _stranger_pushed(repo, pull)
    if stranger:
        return Verdict("leave", stranger)

    commits = gh_runner.rest_pages(f"repos/{repo}/pulls/{number}/commits")
    if not holds_no_major("\n".join(commit["commit"]["message"] for commit in commits)):
        return Verdict("leave", "holds a major version, or does not name every version")

    if gh_runner.rest(f"repos/{repo}/pulls/{number}")["mergeable"] is False:
        return Verdict("leave", f"conflicts with {BASE_BRANCH}")
    if gh_runner.rest(f"repos/{repo}/compare/{BASE_BRANCH}...{sha}")["behind_by"]:
        return Verdict("update", f"is behind {BASE_BRANCH}")
    verdict = judge_checks(_fetch_checks(repo, sha))
    if verdict.action == "merge" and _approved_by_an_app(repo, pull):
        return Verdict("leave", "approved, but GitHub did not merge it")
    return verdict


def choose(
    verdicts: Iterable[tuple[dict[str, Any], Verdict]],
) -> tuple[dict[str, Any], Verdict] | None:
    """Return the first pull request to merge, or else the first one to update."""
    ranked = [entry for entry in verdicts if entry[1].action in {"merge", "update"}]
    return min(ranked, key=lambda entry: entry[1].action, default=None)


def main() -> int:
    """Print a verdict for each dependency pull request and output the chosen step."""
    try:
        repo = gh_runner.resolve_repo()
        pulls = [
            pull
            for pull in gh_runner.rest_pages(
                f"repos/{repo}/pulls", fields={"state": "open", "base": BASE_BRANCH}
            )
            if pull["user"]["login"] in OPENERS
        ]
        verdicts = [(pull, judge(repo, pull)) for pull in pulls]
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
    sys.exit(main())
