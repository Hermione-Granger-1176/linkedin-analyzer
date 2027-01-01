"""Checks workflow inputs and the CI job graph against the repository contract."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from scripts.ci import repo_audit
from scripts.ci.job_gating import AREA_VARIABLES, AREAS, GATED_JOBS

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
ACTIONS_DIR = REPO_ROOT / ".github" / "actions"
TOKEN_ACTION_REFERENCE = re.compile(
    r"^\s*(?:-\s+)?uses:\s*actions/create-github-app-token@(?P<ref>\S+)(?:\s+#.*)?$",
    re.MULTILINE,
)
TOKEN_ACTION_SHA = re.compile(r"^[0-9a-f]{40}$")
LIST_ITEM = re.compile(r"^(?P<indent>[ \t]*)-\s+")
CLIENT_ID_INPUT = re.compile(
    r"^\s+client-id:\s+\$\{\{\s*vars\.(?:ESCALATION_APP_ID|AUDIT_APP_ID|APPROVAL_APP_ID)\s*\}\}\s*$",
    re.MULTILINE,
)

# GitHub job IDs may contain underscores and uppercase letters, so the pattern
# accepts both.
CI_JOB_HEADER = re.compile(r"^  (?P<name>[A-Za-z0-9_-]+):$", re.MULTILINE)
# Same character class as CI_JOB_HEADER, so every job name in `needs` can match.
CI_RESULT_NEED = re.compile(r"^      - (?P<name>[A-Za-z0-9_-]+)$", re.MULTILINE)
CI_RESULT_ENV_VARIABLE = re.compile(r"^          (?P<name>[A-Z0-9_]+): ", re.MULTILINE)

# Jobs that run on every change. changes computes the areas, quick-gates runs
# the documentation, Markdown, YAML, and formatting checks, and ci-result reads
# the results. Every other job is gated.
UNGATED_CI_JOBS = {"changes", "quick-gates", "ci-result"}

# Listed literally, not derived from the implementation, so editing both the
# truth table and the workflow in one change still fails.
EXPECTED_RESULT_VARIABLES = {
    "CHANGES_RESULT",
    "QUICK_GATES_RESULT",
    "HEAVY_CHECKS_RESULT",
    "PYTHON_COMPATIBILITY_RESULT",
    "NODE_COMPATIBILITY_RESULT",
    "WEB_E2E_RESULT",
    "WEB_BENCHMARK_RESULT",
    "WEB_PAGE_SPEED_RESULT",
    "NPM_OVERRIDES_RESULT",
    "CONTAINER_IMAGE_RESULT",
}

GATED_CI_JOBS = {
    "heavy-checks": "needs.changes.outputs.python == 'true' || needs.changes.outputs.web == 'true'",
    "python-compatibility": "needs.changes.outputs.python == 'true'",
    "node-compatibility": "needs.changes.outputs.web == 'true'",
    "web-e2e": "needs.changes.outputs.web == 'true'",
    "web-benchmark": "needs.changes.outputs.web == 'true'",
    "web-page-speed": "needs.changes.outputs.web == 'true'",
    "npm-overrides": "needs.changes.outputs.overrides == 'true'",
    "container-image": "needs.changes.outputs.container == 'true'",
}


def _workflow_and_action_files() -> list[Path]:
    """Return every workflow and composite-action definition."""
    workflow_files = (*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml"))
    action_files = (*ACTIONS_DIR.rglob("*.yml"), *ACTIONS_DIR.rglob("*.yaml"))
    return sorted((*workflow_files, *action_files))


def _workflow_source() -> str:
    """Return the complete workflow corpus as one string."""
    return "\n".join(path.read_text(encoding="utf-8") for path in _workflow_and_action_files())


def _token_steps(source: str) -> list[str]:
    """Return workflow or action list items that mint GitHub App tokens."""
    lines = source.splitlines(keepends=True)
    token_indexes = [
        index for index, line in enumerate(lines) if TOKEN_ACTION_REFERENCE.match(line)
    ]
    blocks: list[str] = []
    for token_index in token_indexes:
        start = token_index
        list_item = LIST_ITEM.match(lines[token_index])
        if list_item:
            action_indent = len(list_item.group("indent"))
        else:
            action_indent = len(lines[token_index]) - len(lines[token_index].lstrip())
            while start > 0:
                previous = LIST_ITEM.match(lines[start - 1])
                if previous and len(previous.group("indent")) <= action_indent:
                    start -= 1
                    break
                start -= 1
        end = token_index + 1
        while end < len(lines):
            following = LIST_ITEM.match(lines[end])
            if following and len(following.group("indent")) <= action_indent:
                break
            end += 1
        blocks.append("".join(lines[start:end]))
    return blocks


def test_token_step_parser_handles_inline_uses_list_items() -> None:
    """Keep inline ``- uses`` steps inside their own YAML list item."""
    source = """\
jobs:
  token:
    steps:
      - uses: actions/create-github-app-token@0123456789abcdef0123456789abcdef01234567
        with:
          client-id: ${{ vars.AUDIT_APP_ID }}
      - name: Next step
        run: echo done
"""

    steps = _token_steps(source)
    assert len(steps) == 1
    assert CLIENT_ID_INPUT.search(steps[0])


def test_github_app_token_actions_use_client_id() -> None:
    """Each token step takes its App's Client ID from that App's variable."""
    source = _workflow_source()
    references = [match.group("ref") for match in TOKEN_ACTION_REFERENCE.finditer(source)]
    assert len(references) == 4
    assert all(TOKEN_ACTION_SHA.fullmatch(reference) for reference in references)

    steps = _token_steps(source)
    assert len(steps) == len(references)
    for step in steps:
        assert CLIENT_ID_INPUT.search(step)

    for variable in ("ESCALATION_APP_ID", "AUDIT_APP_ID", "APPROVAL_APP_ID"):
        assert f"vars.{variable}" in source


def _ci_jobs() -> dict[str, str]:
    """Return each job definition in the CI workflow, keyed by job ID.

    Job IDs are the only keys indented two spaces under ``jobs:``, so the text
    is split on them without a YAML parser.
    """
    source = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
    body = source.split("\njobs:\n", 1)[1]
    headers = list(CI_JOB_HEADER.finditer(body))
    return {
        header.group("name"): body[
            header.start() : (headers[index + 1].start() if index + 1 < len(headers) else len(body))
        ]
        for index, header in enumerate(headers)
    }


def test_every_expensive_ci_job_is_gated_on_the_detected_areas() -> None:
    """Each expensive job is gated on the detected areas and on nothing else."""
    jobs = _ci_jobs()
    assert set(jobs) == UNGATED_CI_JOBS | set(GATED_CI_JOBS)

    for name, condition in GATED_CI_JOBS.items():
        assert f"\n    if: {condition}\n" in jobs[name], name
        assert "\n    needs: [changes, quick-gates]\n" in jobs[name], name


def test_the_ungated_ci_jobs_carry_no_area_condition() -> None:
    """The ungated jobs have no job-level ``if:``, except ci-result, which runs always.

    The four-space prefix matches job-level conditions only, not step-level ones.
    """
    jobs = _ci_jobs()

    for name in ("changes", "quick-gates"):
        assert "\n    if: " not in jobs[name], name
    assert "\n    if: always()\n" in jobs["ci-result"]


def test_the_ci_result_job_waits_for_every_other_job() -> None:
    """ci-result needs every other job."""
    jobs = _ci_jobs()
    needed = set(CI_RESULT_NEED.findall(jobs["ci-result"]))

    assert needed == set(jobs) - {"ci-result"}


def test_the_ci_result_job_passes_every_result_the_truth_table_reads() -> None:
    """The ci-result environment block and the Python truth table both match a literal list.

    Both sides are compared to the list, not to each other.
    """
    environment = set(CI_RESULT_ENV_VARIABLE.findall(_ci_jobs()["ci-result"]))

    assert environment == EXPECTED_RESULT_VARIABLES | {
        "PYTHON_CHANGED",
        "WEB_CHANGED",
        "OVERRIDES_CHANGED",
        "CONTAINER_CHANGED",
    }
    assert {job.variable for job in GATED_JOBS} == EXPECTED_RESULT_VARIABLES


def test_the_ci_result_job_reads_each_result_from_its_own_job() -> None:
    """Each area and result in ci-result comes from the matching output or job."""
    jobs = yaml.safe_load((WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8"))["jobs"]
    environment = jobs["ci-result"]["steps"][-1]["env"]

    assert jobs["changes"]["outputs"] == {
        area: f"${{{{ steps.detect.outputs.{area} }}}}" for area in AREAS
    }
    for area, variable in AREA_VARIABLES.items():
        assert environment.pop(variable) == f"${{{{ needs.changes.outputs.{area} }}}}"
    for variable, value in environment.items():
        job = variable.removesuffix("_RESULT").lower().replace("_", "-")
        assert value == f"${{{{ needs.{job}.result }}}}"


def test_dependabot_opens_every_scheduled_pull_request_at_the_same_time() -> None:
    """Small npm updates open on Mondays, the rest monthly, all at 09:00 India time after 7 days."""
    config = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    at_nine = {"time": "09:00", "timezone": "Asia/Kolkata"}
    monthly = {"interval": "monthly", **at_nine}
    groups = config["multi-ecosystem-groups"]

    assert groups == {"tooling": {"schedule": monthly}}
    # An update entry without a schedule takes the one its group declares.
    schedules = [
        (
            update["package-ecosystem"],
            update.get("schedule") or groups[update["multi-ecosystem-group"]]["schedule"],
        )
        for update in config["updates"]
    ]
    assert schedules == [
        ("npm", {"interval": "weekly", "day": "monday", **at_nine}),
        ("npm", monthly),
        ("uv", monthly),
        ("github-actions", monthly),
        ("docker", monthly),
        ("pip", monthly),
    ]
    assert all(update["cooldown"] == {"default-days": 7} for update in config["updates"])


def test_the_pin_refresh_starts_from_dependabot_on_the_first_of_the_month() -> None:
    """Dependabot's CI run starts the refresh, and the cron run comes after its 03:30 UTC."""
    workflow = yaml.load(
        (WORKFLOWS_DIR / "refresh-action-shas.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )

    assert workflow["on"]["workflow_run"] == {
        "workflows": ["CI"],
        "types": ["requested"],
        "branches": ["dependabot/**"],
    }
    assert workflow["on"]["schedule"] == [{"cron": "0 12 1 * *"}]
    condition = " ".join(workflow["jobs"]["refresh"]["if"].split())
    assert condition == (
        "github.event_name != 'workflow_run' || "
        "(github.event.workflow_run.actor.login == 'dependabot[bot]' && "
        "contains(github.event.workflow_run.created_at, '-01T'))"
    )


def test_the_dependency_merge_runs_only_code_from_main() -> None:
    """Scripts come from main, and nothing from a pull request reaches a job with a key."""
    source = (WORKFLOWS_DIR / "merge-dependency-prs.yml").read_text(encoding="utf-8")
    workflow = yaml.load(source, Loader=yaml.BaseLoader)

    assert workflow["on"] == {
        "workflow_run": {
            "workflows": [
                yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))["name"]
                for name in ("ci.yml", "codeql.yml", "dependency-review.yml", "web-smoke.yml")
            ],
            "types": ["completed"],
            "branches": ["main", "dependabot/**", "ci/refresh-ci-pins-*"],
        },
        "workflow_dispatch": "",
    }
    assert "github.event" not in source
    checkouts = [
        (name, step["with"])
        for name, job in workflow["jobs"].items()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("actions/checkout@")
    ]
    from_main = {"ref": "main", "persist-credentials": "false"}
    assert checkouts == [("choose", from_main), ("merge", from_main)]
    assert workflow["concurrency"] == {"group": "${{ github.workflow }}"}


def test_the_dependency_merge_acts_only_on_the_commit_it_checked() -> None:
    """Every job names the pull request and the SHA that the first job judged."""
    jobs = yaml.safe_load((WORKFLOWS_DIR / "merge-dependency-prs.yml").read_text(encoding="utf-8"))[
        "jobs"
    ]
    chosen = {name: f"${{{{ needs.choose.outputs.{name} }}}}" for name in jobs["choose"]["outputs"]}
    choose, approve = (jobs[name]["steps"][-1] for name in ("choose", "approve"))
    again, finish = jobs["merge"]["steps"][-2:]
    pull = f"repos/${{{{ github.repository }}}}/pulls/{chosen['number']}"
    app_token = "${{ steps.app-token.outputs.token }}"

    assert jobs["choose"]["outputs"] == {
        name: f"${{{{ steps.choose.outputs.{name} }}}}" for name in ("action", "number", "sha")
    }
    assert choose["id"] == "choose"
    assert choose["run"].splitlines() == [
        "set -o pipefail",
        'make ci-choose-dependency-pr | tee -a "$GITHUB_STEP_SUMMARY"',
    ]
    assert approve["env"] == {"GH_TOKEN": app_token, "PULL": pull, "SHA": chosen["sha"]}
    assert approve["run"].splitlines() == [
        '[ "$(gh api "$PULL" --jq .head.sha)" = "$SHA" ]',
        'gh api "$PULL/reviews" -f event=APPROVE -f commit_id="$SHA" --jq .html_url',
    ]
    assert again["id"] == "again"
    assert again["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "NUMBER": chosen["number"],
        "SHA": chosen["sha"],
    }
    assert again["run"] == 'make ci-choose-dependency-pr pr_num="$NUMBER" sha="$SHA"'
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "-m scripts.ci.dependency_merge $(pr_num) $(sha)\n" in makefile
    assert finish["if"] == "steps.again.outputs.action == needs.choose.outputs.action"
    assert finish["env"] == approve["env"] | {"ACTION": chosen["action"]}
    assert finish["run"].splitlines() == [
        'if [ "$ACTION" = merge ]; then',
        '  gh api -X PUT "$PULL/merge" -f merge_method=squash -f sha="$SHA" --jq .message',
        "else",
        '  gh api -X PUT "$PULL/update-branch" -f expected_head_sha="$SHA" --jq .message',
        "fi",
    ]


def test_a_failed_dependency_merge_opens_an_alert() -> None:
    """GitHub notifies whoever started a run, and a bot starts these."""
    jobs = yaml.safe_load((WORKFLOWS_DIR / "merge-dependency-prs.yml").read_text(encoding="utf-8"))[
        "jobs"
    ]
    failure, recovery = jobs["report-failure"], jobs["report-recovery"]

    assert failure["needs"] == ["choose", "approve", "merge"]
    assert failure["if"] == "failure()"
    assert recovery["needs"] == "merge"
    assert recovery["if"] == "!cancelled() && needs.merge.result == 'success'"
    for alert, state in ((failure, "open"), (recovery, "close")):
        assert alert["uses"] == "./.github/workflows/alert-issue.yml"
        assert alert["with"]["state"] == state
        assert alert["with"]["label"] == "merge-dependency-prs"
        assert alert["permissions"] == {"contents": "read", "issues": "write"}
    assert failure["with"]["title"] == recovery["with"]["title"]


def test_the_pin_refresh_reads_its_key_on_main_and_names_its_version_changes() -> None:
    """The dependency merge reads the version changes in the commit message."""
    workflow = yaml.safe_load(
        (WORKFLOWS_DIR / "refresh-action-shas.yml").read_text(encoding="utf-8")
    )
    refresh = workflow["jobs"]["refresh"]
    steps = {step["name"]: step for step in refresh["steps"]}
    action = yaml.safe_load(
        (ACTIONS_DIR / "verified-commit" / "action.yml").read_text(encoding="utf-8")
    )

    assert refresh["environment"] == "dependency-updates"
    assert steps["Create escalation token"]["with"] == {
        "client-id": "${{ vars.ESCALATION_APP_ID }}",
        "private-key": "${{ secrets.ESCALATION_APP_PRIVATE_KEY }}",
        "permission-contents": "write",
        "permission-pull-requests": "write",
        "permission-workflows": "write",
    }
    assert steps["Update CI pins"]["id"] == "pins"
    assert steps["Update CI pins"]["if"] == "steps.pending.outputs.found == ''"
    commit = steps["Commit changes with verified commit"]["with"]
    assert commit["commit-mode"] == "force-pr"
    assert commit["fallback-branch-prefix"] == "ci/refresh-ci-pins"
    assert commit["commit-body"] == "${{ steps.pins.outputs.updates }}"
    assert action["runs"]["steps"][0]["env"]["COMMIT_BODY"] == "${{ inputs.commit-body }}"


def test_each_app_in_the_dependency_merge_has_one_role() -> None:
    """The approvals App can only approve, and only after every check passed."""
    workflow = yaml.load(
        (WORKFLOWS_DIR / "merge-dependency-prs.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )
    jobs = workflow["jobs"]
    tokens = {
        name: step["with"]
        for name in ("approve", "merge")
        for step in jobs[name]["steps"]
        if step.get("id") == "app-token"
    }
    reads = dict.fromkeys(("checks", "contents", "pull-requests", "statuses"), "read")

    assert workflow["permissions"] == {}
    assert jobs["choose"]["permissions"] == jobs["merge"]["permissions"] == reads
    assert "permissions" not in jobs["approve"]
    assert jobs["approve"]["needs"] == "choose"
    assert jobs["merge"]["needs"] == ["choose", "approve"]
    environments = {name: job["environment"] for name, job in jobs.items() if "environment" in job}
    assert environments == {"approve": "dependency-approval", "merge": "dependency-updates"}
    assert set(environments.values()) == set(repo_audit.MAIN_ONLY_ENVIRONMENTS)
    assert jobs["approve"]["if"] == "needs.choose.outputs.action == 'merge'"
    assert " ".join(jobs["merge"]["if"].split()) == (
        "!cancelled() && (needs.approve.result == 'success' || "
        "needs.choose.outputs.action == 'update')"
    )
    assert tokens == {
        "approve": {
            "client-id": "${{ vars.APPROVAL_APP_ID }}",
            "private-key": "${{ secrets.APPROVAL_APP_PRIVATE_KEY }}",
            "permission-pull-requests": "write",
        },
        "merge": {
            "client-id": "${{ vars.ESCALATION_APP_ID }}",
            "private-key": "${{ secrets.ESCALATION_APP_PRIVATE_KEY }}",
            "permission-contents": "write",
            "permission-pull-requests": "write",
            "permission-workflows": "write",
        },
    }


def test_watchdog_alerts_distinguish_disabled_workflows_and_setup_failures():
    """Setup errors must alert even when the watchdog step never ran."""
    workflow = yaml.load(
        (WORKFLOWS_DIR / "schedule-watchdog.yml").read_text(), Loader=yaml.BaseLoader
    )
    assert set(workflow["on"]) == {"push", "workflow_dispatch"}
    assert workflow["on"]["push"]["branches"] == ["main"]
    jobs = workflow["jobs"]
    assert jobs["watchdog"]["outputs"]["checked"] == "${{ steps.watchdog.outputs.checked }}"
    assert jobs["report-failure"]["if"] == ("failure() && needs.watchdog.outputs.checked == 'true'")
    assert jobs["report-setup-failure"]["if"] == (
        "failure() && needs.watchdog.outputs.checked != 'true'"
    )
    assert jobs["report-recovery"]["if"] == "success()"
    for name, state in (
        ("report-failure", "open"),
        ("report-setup-failure", "setup-failure"),
        ("report-recovery", "close"),
    ):
        alert = jobs[name]
        assert alert["needs"] == "watchdog"
        assert alert["uses"] == "./.github/workflows/alert-issue.yml"
        assert alert["with"]["state"] == state
        assert alert["with"]["title"] == "Scheduled workflows are stale or disabled"
        assert alert["with"]["label"] == "schedule-watchdog"
