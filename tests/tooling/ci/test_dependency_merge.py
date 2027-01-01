"""Checks which dependency pull requests merge, get an update, or stay open."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from scripts.ci import dependency_merge as merge
from scripts.ci.repo_audit import EXPECTED_REQUIRED_CHECKS
from scripts.gh.gh_runner import GhError
from scripts.gh.pr_commands import CheckRow

REPO = "o/r"
SHA = "a" * 40
DEPENDABOT = merge.DEPENDABOT
PIN_REFRESH = merge.ESCALATION_APP
PRIMARY_APP = merge.PRIMARY_APP
ONE_UPDATE = """\
build(deps-dev): bump eslint from 10.1.0 to 10.2.0

Bumps [eslint](https://github.com/eslint/eslint) from 10.1.0 to 10.2.0.
- [Release notes](https://github.com/eslint/eslint/releases)

---
updated-dependencies:
- dependency-name: eslint
  dependency-version: 10.2.0
  update-type: version-update:semver-minor
...
"""
GREEN = dict.fromkeys(EXPECTED_REQUIRED_CHECKS, "pass")


def _group(*changes: str) -> str:
    """Return a grouped Dependabot commit message with one entry for each change."""
    updates = "\n".join(f"Updates `package` {change}" for change in changes)
    entries = "- dependency-name: package\n" * len(changes)
    return f"Bumps the tooling group with some updates.\n\n{updates}\n\n---\n{entries}...\n"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (ONE_UPDATE, True),
        (ONE_UPDATE.replace("10.1.0", "9.1.0"), False),
        (_group("from 1.1.0 to 1.2.0", "from 0.17.6 to 0.18.0"), True),
        (_group("from 1.1.0 to 1.2.0", "from v6 to v7"), False),
        (_group("from 3.14-slim to 3.15-slim", "from `08a4c22` to `0f67aa5`"), True),
        (_group("from `08a4c22` to 4.0.0"), False),
        ("Updates `actions/checkout` from `08a4c22` to `0f67aa5`", False),
        (_group("from 1.1.0 to 1.2.0") + "- dependency-name: unexplained\n", False),
        ("Updates `@playwright/test` from 1.65.2 to 1.66.1", True),
        ("Updates `pre-commit-hooks` from 6.0.0 to 7.0.0", False),
        ("Refresh CI pins", False),
    ],
)
def test_a_major_or_an_unexplained_version_is_never_called_safe(
    message: str, expected: bool
) -> None:
    """A message must name both versions of every dependency, with no change of major."""
    assert merge.holds_no_major(message) is expected


@pytest.mark.parametrize(
    ("buckets", "action", "reason"),
    [
        (GREEN | {"Docs": "skipping"}, "merge", "none failed"),
        (GREEN | {"Optional": "fail", "Slow": "pending"}, "leave", "failed: Optional"),
        (GREEN | {"Optional": "cancel"}, "leave", "failed: Optional"),
        (GREEN | {"Optional": "pending"}, "wait", "not finished: Optional"),
        ({name: "pass" for name in GREEN if name != "CodeQL"}, "wait", "CodeQL"),
        ({}, "wait", "CI result"),
    ],
)
def test_every_check_counts_even_when_github_does_not_require_it(
    buckets: dict[str, str], action: str, reason: str
) -> None:
    """A merge needs each required check present and every check finished without failing."""
    rows = [CheckRow(name, bucket, "", "") for name, bucket in buckets.items()]
    verdict = merge.judge_checks(rows)
    assert verdict.action == action
    assert reason in verdict.reason


def _push(actor: str | None, after: str = SHA, kind: str = "push") -> dict[str, Any]:
    """Return one entry of a branch's activity log."""
    return {"activity_type": kind, "actor": actor and {"login": actor}, "after": after}


def _pull(number: int = 7, opener: str = DEPENDABOT) -> dict[str, Any]:
    """Return an open pull request as the list endpoint reports it."""
    return {
        "number": number,
        "title": "Bump eslint",
        "user": {"login": opener},
        "head": {"sha": SHA, "ref": f"dependabot/{number}"},
    }


class FakeGitHub:
    """Answers the REST calls for pull requests that share one healthy state."""

    def __init__(self, *pulls: dict[str, Any]) -> None:
        self.pulls = pulls or (_pull(),)
        self.reviews: list[dict[str, Any]] = []
        self.pushes = [_push(DEPENDABOT)]
        self.message = ONE_UPDATE
        self.mergeable: bool | None = True
        self.behind = 0
        self.runs = [self.run(name) for name in sorted(EXPECTED_REQUIRED_CHECKS)]
        self.statuses = [{"context": "Vercel", "state": "success"}]

    @staticmethod
    def run(name: str, conclusion: str | None = "success", suite: int = 1) -> dict[str, Any]:
        """Return a check run, still in progress when it has no conclusion."""
        status = "completed" if conclusion else "in_progress"
        return {
            "id": suite,
            "name": name,
            "status": status,
            "conclusion": conclusion,
            "check_suite": {"id": suite},
        }

    def rest(self, endpoint: str, *, fields: dict[str, object] | None = None, **_: object) -> Any:
        """Answer an endpoint that returns one object, or the activity log."""
        if endpoint == f"repos/{REPO}/activity":
            assert fields == {
                "ref": f"refs/heads/{self.pulls[0]['head']['ref']}",
                "per_page": 100,
            }
            return self.pushes
        if endpoint == f"repos/{REPO}/compare/main...{SHA}":
            return {"behind_by": self.behind}
        assert endpoint.startswith(f"repos/{REPO}/pulls/")
        return {"mergeable": self.mergeable}

    def rest_pages(
        self,
        endpoint: str,
        *,
        items_key: str | None = None,
        fields: dict[str, object] | None = None,
        **_: object,
    ) -> list[dict[str, Any]]:
        """Answer an endpoint that returns a list."""
        if endpoint == f"repos/{REPO}/pulls":
            assert fields == {"state": "open", "base": "main"}
            return list(self.pulls)
        if endpoint.endswith("/commits"):
            return [{"commit": {"message": self.message}}]
        if endpoint.endswith("/reviews"):
            return self.reviews
        assert endpoint.startswith(f"repos/{REPO}/commits/{SHA}/")
        return {"check_runs": self.runs, "statuses": self.statuses}[str(items_key)]


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """Replace GitHub with one dependency pull request that can merge."""
    fake = FakeGitHub()
    monkeypatch.setattr(merge.gh_runner, "resolve_repo", lambda: REPO)
    monkeypatch.setattr(merge.gh_runner, "rest", fake.rest)
    monkeypatch.setattr(merge.gh_runner, "rest_pages", fake.rest_pages)
    return fake


def test_a_passing_pull_request_merges(github: FakeGitHub) -> None:
    """The opener and the App that updates branches are the only ones who may push."""
    assert merge.judge(REPO, _pull()).action == "merge"

    github.pushes = [_push(PRIMARY_APP), _push(DEPENDABOT, "b" * 40)]
    github.mergeable = None
    assert merge.judge(REPO, _pull()).action == "merge"

    github.pushes = [_push("owner", kind="branch_deletion"), _push(PIN_REFRESH)]
    assert merge.judge(REPO, _pull(opener=PIN_REFRESH)).action == "merge"


@pytest.mark.parametrize(
    ("pushes", "reason"),
    [
        ([_push("owner"), _push(DEPENDABOT, "b" * 40)], "pushed to by owner"),
        ([_push(DEPENDABOT), _push("owner", "b" * 40)], "pushed to by owner"),
        (
            [_push(DEPENDABOT), _push("owner", "b" * 40, "force_push")],
            "pushed to by owner",
        ),
        ([_push(PIN_REFRESH)], f"pushed to by {PIN_REFRESH}"),
        ([_push(None)], "pushed to by a deleted account"),
        ([_push(DEPENDABOT, "b" * 40)], "does not show who pushed the head commit"),
        ([], "does not show who pushed the head commit"),
        ([_push(DEPENDABOT)] * 100, "too many pushes"),
    ],
)
def test_a_push_by_anyone_else_keeps_it_open(
    github: FakeGitHub, pushes: list[dict[str, Any]], reason: str
) -> None:
    """GitHub's own record of pushes decides, not the author written in a commit."""
    github.pushes = pushes
    verdict = merge.judge(REPO, _pull())
    assert verdict.action == "leave"
    assert reason in verdict.reason


def test_a_major_or_a_conflict_keeps_it_open_even_behind_main(github: FakeGitHub) -> None:
    """A pull request that cannot merge itself is not updated either."""
    github.behind = 3
    github.mergeable = False
    assert merge.judge(REPO, _pull()) == merge.Verdict("leave", "conflicts with main")
    github.message = ONE_UPDATE.replace("10.1.0", "9.1.0")
    assert "major" in merge.judge(REPO, _pull()).reason


def test_a_branch_behind_main_is_updated_whatever_its_checks_say(github: FakeGitHub) -> None:
    """A failure on an old base says nothing about the branch on today's main."""
    github.behind = 1
    github.runs = [github.run("CI result", "failure")]
    assert merge.judge(REPO, _pull()).action == "update"


def test_a_failure_hides_behind_neither_a_status_nor_a_second_run(github: FakeGitHub) -> None:
    """Commit statuses count, and so does each check suite that reuses a name."""
    github.statuses = [{"context": "Vercel", "state": "error"}]
    assert merge.judge(REPO, _pull()).reason == "failed: Vercel"
    github.statuses = []
    github.runs.append(github.run("CI result", "failure", suite=2))
    assert merge.judge(REPO, _pull()).reason == "failed: CI result"
    github.runs = [github.run(name, None) for name in EXPECTED_REQUIRED_CHECKS]
    assert merge.judge(REPO, _pull()).action == "wait"


def test_a_commit_that_github_refused_to_merge_is_not_approved_again(github: FakeGitHub) -> None:
    """An App's approval of the head commit means that an earlier merge failed."""
    review = {"state": "APPROVED", "commit_id": SHA, "user": {"type": "Bot"}}
    github.reviews = [
        review | {"user": {"type": "User"}},
        review | {"user": None},
        review | {"commit_id": "b" * 40},
        review | {"state": "COMMENTED"},
    ]
    assert merge.judge(REPO, _pull()).action == "merge"
    github.reviews.append(review)
    assert merge.judge(REPO, _pull()).reason == "approved, but GitHub did not merge it"


def test_main_chooses_a_merge_before_an_update(
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A merge goes first, and an update waits for the next run."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    github.pulls = (_pull(2), _pull(3), _pull(4))
    actions = {2: "update", 3: "merge", 4: "merge"}
    monkeypatch.setattr(
        merge, "judge", lambda _repo, pull: merge.Verdict(actions[pull["number"]], "because")
    )

    assert merge.main() == 0
    assert output.read_text(encoding="utf-8") == f"action=merge\nnumber=3\nsha={SHA}\n"
    assert capsys.readouterr().out.splitlines() == [
        f"- #{number} Bump eslint: {action}, because" for number, action in actions.items()
    ]


@pytest.mark.parametrize(
    ("opener", "branch", "pushers"),
    [
        ("owner", "new-feature", ["owner"]),
        ("owner", "claude/session-branch", ["owner"]),
        ("Copilot", "copilot/session-branch", ["Copilot"]),
        ("owner", "dependabot/npm_and_yarn/minor-patch-1", [DEPENDABOT]),
        ("owner", "ci/refresh-ci-pins-20270101", [PIN_REFRESH]),
        (PRIMARY_APP, "dependabot/npm_and_yarn/minor-patch-1", [PRIMARY_APP]),
        (DEPENDABOT, "dependabot/npm_and_yarn/minor-patch-1", [DEPENDABOT, "owner"]),
        (PIN_REFRESH, "ci/refresh-ci-pins-20270101", ["owner", PIN_REFRESH]),
    ],
)
def test_only_an_untouched_bot_pull_request_can_be_approved(
    github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    opener: str,
    branch: str,
    pushers: list[str],
) -> None:
    """Every check passes on these, and still no job that approves or merges starts."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    pull = _pull(opener=opener)
    pull["title"] = "build(deps): bump eslint from 10.1.0 to 10.2.0"
    pull["head"]["ref"] = branch
    github.pulls = (pull,)
    github.pushes = [_push(pusher) for pusher in pushers]

    assert merge.main() == 0
    assert not output.exists()
    assert "Nothing to merge or update." in capsys.readouterr().out


def test_main_fails_when_github_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable answer stops the run instead of counting as a pass."""

    def refuse() -> str:
        raise GhError("HTTP 403")

    monkeypatch.setattr(merge.gh_runner, "resolve_repo", refuse)
    assert merge.main() == 1
    assert "HTTP 403" in capsys.readouterr().err
