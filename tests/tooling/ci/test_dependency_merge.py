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
DEPENDABOT = "dependabot[bot]"
ESCALATION_APP = "harryp1176[bot]"
OTHER_APP = "another-app[bot]"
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
    updates = "\n".join(f"Updates `package-{i}` {change}" for i, change in enumerate(changes))
    entries = "".join(f'- dependency-name: "package-{i}"\n' for i in range(len(changes)))
    return f"Bumps the tooling group with some updates.\n\n{updates}\n\n---\n{entries}...\n"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (ONE_UPDATE, True),
        (ONE_UPDATE.replace("10.1.0", "9.1.0"), False),
        (_group("from 1.1.0 to 1.2.0", "from 0.17.6 to 0.18.0"), True),
        (_group("from 1.1.0 to 1.2.0", "from 6.1.0 to 7.0.0"), False),
        (_group("from 3.14-slim to 3.15-slim", "from `08a4c22` to `0f67aa5`"), True),
        (_group("from `08a4c22` to 4.0.0"), False),
        ("Updates `actions/checkout` from `08a4c22` to `0f67aa5`", False),
        (_group("from 1.1.0 to 1.2.0") + "- dependency-name: unexplained\n", False),
        (
            _group("from 1.1.0 to 1.2.0")
            + "Updates `package-0` from 1.1.0 to 1.2.0\n- dependency-name: unexplained\n",
            False,
        ),
        (_group("from 1.1.0 to 1.2.0") + '- dependency-name: "package-0"\n', False),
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


def _push(actor: str | None, after: str = SHA, kind: str = "branch_creation") -> dict[str, Any]:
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
        self.messages = [ONE_UPDATE]
        self.mergeable: bool | None = True
        self.mergeable_state = "blocked"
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
        assert endpoint == f"repos/{REPO}/pulls/{self.pulls[0]['number']}"
        return {"mergeable": self.mergeable, "mergeable_state": self.mergeable_state}

    def rest_pages(
        self,
        endpoint: str,
        *,
        items_key: str | None = None,
        fields: dict[str, object] | None = None,
        **options: object,
    ) -> list[dict[str, Any]]:
        """Answer an endpoint that returns a list, which the caller must read in full."""
        assert "limit" not in options
        if endpoint == f"repos/{REPO}/pulls":
            assert fields == {"state": "open", "base": "main"}
            return list(self.pulls)
        if endpoint == f"repos/{REPO}/pulls/{self.pulls[0]['number']}/commits":
            return [{"commit": {"message": message}} for message in self.messages]
        if endpoint == f"repos/{REPO}/pulls/{self.pulls[0]['number']}/reviews":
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

    github.pushes = [_push(ESCALATION_APP), _push(DEPENDABOT, "b" * 40)]
    github.mergeable = None
    assert merge.judge(REPO, _pull()).action == "merge"

    github.pushes = [_push(ESCALATION_APP)]
    assert merge.judge(REPO, _pull(opener=ESCALATION_APP)).action == "merge"


def test_a_reused_branch_name_does_not_inherit_old_pushes(github: FakeGitHub) -> None:
    """Dependabot reuses branch names. Whoever restores a deleted branch is a new pusher."""
    old = [_push("owner", kind="branch_deletion"), _push("owner", "b" * 40)] * 60
    github.pushes = [_push(DEPENDABOT), *old[:99]]
    assert merge.judge(REPO, _pull()).action == "merge"
    github.pushes = [_push("owner"), _push("owner", kind="branch_deletion"), _push(DEPENDABOT)]
    assert merge.judge(REPO, _pull()).reason == "pushed to by owner"


@pytest.mark.parametrize(
    ("pushes", "reason"),
    [
        ([_push("owner"), _push(DEPENDABOT, "b" * 40)], "pushed to by owner"),
        ([_push(DEPENDABOT), _push("owner", "b" * 40)], "pushed to by owner"),
        (
            [_push(DEPENDABOT), _push("owner", "b" * 40, "force_push")],
            "pushed to by owner",
        ),
        ([_push(OTHER_APP)], f"pushed to by {OTHER_APP}"),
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
    github.messages.append("Updates `second` from 1.0.0 to 2.0.0")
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


def test_an_approved_commit_waits_only_while_github_blocks_it(github: FakeGitHub) -> None:
    """A failed merge job is tried again, and a commit that a rule blocks is not."""
    review = {"state": "APPROVED", "commit_id": SHA, "user": {"type": "Bot"}}
    github.reviews = [
        review | {"user": {"type": "User"}},
        review | {"user": None},
        review | {"commit_id": "b" * 40},
        review | {"state": "COMMENTED"},
    ]
    assert merge.judge(REPO, _pull()).action == "merge"
    github.reviews.append(review)
    assert merge.judge(REPO, _pull()).reason == "approved, but a rule on main blocks it"
    assert merge.judge(REPO, _pull(), just_approved=True).action == "merge"
    github.mergeable_state = "unknown"
    assert merge.judge(REPO, _pull()).action == "merge"


def test_an_update_is_chosen_when_nothing_can_merge() -> None:
    """A pull request that waits or stays open does not hold back the others."""
    verdicts = [
        ({"number": number}, merge.Verdict(action, ""))
        for number, action in enumerate(["wait", "leave", "update", "update"])
    ]
    assert merge.choose(verdicts) == verdicts[2]
    assert merge.choose(verdicts[:2]) is None


def test_the_judgment_before_the_merge_covers_only_the_chosen_commit(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A check that failed, a newer commit, or a closed pull request leaves no step."""
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    github.reviews = [{"state": "APPROVED", "commit_id": SHA, "user": {"type": "Bot"}}]

    assert merge.main(["7", "b" * 40]) == 0
    assert merge.main(["8", SHA]) == 0
    assert merge.main([]) == 0
    assert not output.exists()
    assert merge.main(["7", SHA]) == 0
    assert output.read_text(encoding="utf-8") == f"action=merge\nnumber=7\nsha={SHA}\n"

    output.unlink()
    github.runs.append(github.run("Optional", "failure"))
    assert merge.main(["7", SHA]) == 0
    assert not output.exists()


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
        merge, "judge", lambda _repo, pull, **_: merge.Verdict(actions[pull["number"]], "because")
    )

    assert merge.main([]) == 0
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
        ("owner", "ci/refresh-ci-pins-20270101", [ESCALATION_APP]),
        (OTHER_APP, "dependabot/npm_and_yarn/minor-patch-1", [OTHER_APP]),
        (DEPENDABOT, "dependabot/npm_and_yarn/minor-patch-1", [DEPENDABOT, "owner"]),
        (ESCALATION_APP, "ci/refresh-ci-pins-20270101", ["owner", ESCALATION_APP]),
        (ESCALATION_APP, "ci/refresh-ci-pins-20270101", [DEPENDABOT, ESCALATION_APP]),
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
    assert frozenset({DEPENDABOT, ESCALATION_APP}) == merge.OPENERS
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    pull = _pull(opener=opener)
    pull["title"] = "build(deps): bump eslint from 10.1.0 to 10.2.0"
    pull["head"]["ref"] = branch
    github.pulls = (pull,)
    github.pushes = [_push(pusher) for pusher in pushers]

    assert merge.main([]) == 0
    assert not output.exists()
    assert "Nothing to merge or update." in capsys.readouterr().out


def test_main_fails_when_github_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable answer stops the run instead of counting as a pass."""

    def refuse() -> str:
        raise GhError("HTTP 403")

    monkeypatch.setattr(merge.gh_runner, "resolve_repo", refuse)
    assert merge.main([]) == 1
    assert "HTTP 403" in capsys.readouterr().err
