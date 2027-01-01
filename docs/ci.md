# CI and repository automation

GitHub Actions runs the checks, scheduled audits, and maintenance pull requests for this repository. Use the Make wrappers in [GitHub helpers](github-helpers.md) to inspect and rerun workflows.

## Understand CI

GitHub Actions runs the primary CI workflow on pull requests and pushes to `main`:

1. `changes` classifies the diff into the Python, web, overrides, and container areas.
2. `quick-gates` runs formatting, linting, type checks, and repository checks. It also fails when `uv.lock` does not match `pyproject.toml`.
3. `heavy-checks` runs tests, dead-code checks, the production web build, and bundle size checks when Python or web code changed.
4. `python-compatibility` tests Python 3.12, 3.13, and 3.14 when the Python area changed.
5. `node-compatibility` tests Node.js 22 and 24 when the web area changed.
6. `web-e2e` runs Playwright in the digest-pinned container when the web area changed.
7. `web-benchmark` runs `make bench-compare` against the base commit when the web area changed. It fails when the analysis pipeline slows beyond its noise allowance. The report appears in the job summary. [Benchmarks](benchmarks.md#compare-performance-against-main) explains how to read it.
8. `web-page-speed` runs `make bench-browser-container` when the web area changed. It fails when the median time from file drop to the Analytics screen showing data exceeds its budget. [Benchmarks](benchmarks.md#check-page-speed-in-ci) explains the budget.
9. `npm-overrides` runs `make check-overrides` when the overrides area changed. It fails when an npm override is no longer needed, so the same pull request can remove it. The check starts from `package-lock.json`, but npm looks up the packages that a removed override releases in the live registry, so a release elsewhere can also make it fail.
10. `container-image` runs `make container-smoke` when the container area changed. It builds the release image and cleans one export with it. The image installs its runtime packages from the live PyPI index, so a release elsewhere can make it fail.
11. `ci-result` checks that the jobs required by the detected areas ran and succeeded.

The required branch status is `CI result`. Run the same non-browser order locally with:

```bash
make ci-platform-checks
```

Run the full local gate with `make ci`. Add browser tests with `make check`. Neither includes `npm-overrides` or `container-image`. Run `make check-overrides` after an npm manifest change and `make container-smoke` after a container change.

The workflow writes Python coverage to `.artifacts/coverage/python-coverage.json` and JavaScript coverage to `coverage/coverage-summary.json`. Print both totals with:

```bash
make ci-coverage-summary
```

## Understand CI path gating

GitHub Actions classifies changed paths into areas. A path can belong to several areas or to none. Quick gates always run, and every other job runs when its area changed. An unrecognized path fails open to all areas, so a new top-level area receives the full matrix until a rule in the table below matches it.

### Which jobs run for a change

The classifier in `scripts/ci/job_gating.py` applies every matching rule, not only the first. For example, `.github/SECURITY.md` matches both `.github/` and `*.md`, so it runs the Python and web jobs.

| Paths                                                                                                        | Areas                  |
| ------------------------------------------------------------------------------------------------------------ | ---------------------- |
| `tests/package/`, `tests/integration/`, `tests/support/`, `tests/__init__.py`, `uv.lock`                     | Python                 |
| `src/`, `pyproject.toml`                                                                                     | Python, container      |
| `web/`, `api/`, `config/`, `vercel.json`                                                                     | Web                    |
| `package.json`, `package-lock.json`, `config/security_audit.json`                                            | Web, overrides         |
| `.github/`, `tests/tooling/`, `tests/fixtures/`, `.editorconfig`, `.pre-commit-config.yaml`, `.yamllint.yml` | Python, web            |
| `scripts/`, `.npmrc`                                                                                         | Python, web, overrides |
| `constraints/`, `Dockerfile`, `.dockerignore`, `tests/fixtures/shares-parity.csv`                            | Python, web, container |
| `Makefile`, `.github/workflows/ci.yml`                                                                       | All                    |
| `.agents/skills/`, `docs/`, any `*.md`, `data/`, `LICENSE`, `.gitignore`, `.env.example`                     | None                   |
| anything else                                                                                                | All                    |

`tests/fixtures/` is in both runtime areas because the browser parity suite reads it. Renames count as a delete plus an add (`--no-renames`), so both paths set the area.

## Inspect and operate CI

Use the Make wrappers for Actions operations:

```bash
make ci-runs
make ci-jobs
make ci-failures
make ci-watch
make ci-cancel run=123456
make ci-rerun failed=1
make ci-dispatch workflow=web-smoke.yml ref=main
```

`make ci-jobs`, `make ci-failures`, `make ci-watch`, and `make ci-rerun` act on the current branch's latest run. Pass `run=ID` to target another run. `make ci-cancel` always needs `run=ID`. `make ci-watch` exits non-zero when the run fails.

Use `make ci-caches` to inspect cache sizes. Delete a cache by ID with `make ci-cache-delete cache=1234`. A cache key can exist on more than one ref.

Rerunning a workflow keeps its run ID, so an artifact-producing workflow must include `github.run_attempt` in artifact names or allow safe overwrites. Dispatch a fresh run instead when a workflow is not safe to rerun. The primary CI workflow names its Playwright failure artifacts with the attempt number.

## Run scheduled maintenance

The scheduled workflows have these owners and times:

| Workflow                  | Schedule                           | Purpose                                                  |
| ------------------------- | ---------------------------------- | -------------------------------------------------------- |
| `dependency-audit.yml`    | Monday at 06:00 UTC                | Run npm and Python dependency audits and check overrides |
| `codeql.yml`              | Monday at 06:30 UTC                | Analyze JavaScript and Python                            |
| `web-smoke.yml`           | 07:00 and 19:00 UTC                | Check the configured production origin                   |
| `audit-repo-settings.yml` | Monday at 08:23 UTC                | Check repository settings with the audit GitHub App      |
| `refresh-action-shas.yml` | First day of each month            | Refresh CI pins and open a maintenance PR                |
| `schedule-watchdog.yml`   | Push to `main` and manual dispatch | Detect disabled scheduled workflows                      |

`web-smoke.yml` reads the `PRODUCTION_URL` repository variable. It records a skip when the variable is absent.

## Track alert issues

The reusable `alert-issue.yml` workflow keeps one issue per monitored failure. The dependency audit, web smoke, schedule watchdog, and repository settings audit workflows call it, and so does the [dependency merge](#dependency-pull-requests-that-merge-themselves).

| State           | Meaning                                                                                                                         |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `open`          | The monitored check found a failure. Create or comment on the matching issue.                                                   |
| `setup-failure` | The workflow failed before it could report on the monitored system. Create or comment on the matching issue with setup wording. |
| `close`         | The monitored check passed after a failure. Close the matching issue with a recovery comment.                                   |

A repeated failure adds a comment instead of replacing the issue body. Give each alert its own label. Do not close an active alert by hand to silence it.

## Dependency pull requests

`.github/dependabot.yml` opens scheduled pull requests at 09:00 India time:

| Pull request                | Opens                   | Contents                                                             |
| --------------------------- | ----------------------- | -------------------------------------------------------------------- |
| Minor and patch npm updates | Monday                  | Every npm package except `@playwright/test`                          |
| Major npm updates           | First day of each month | The same packages. TypeScript majors are left to dedicated changes.  |
| Python                      | First day of each month | Packages in `uv.lock`                                                |
| Tooling                     | First day of each month | GitHub Actions, the Docker base image, and the container build tools |

Dependabot's scheduled updates wait until a release is 7 days old. Security updates ignore both the schedule and the wait. [CI pin refresh](#ci-pin-refresh) opens one more pull request on the first day of the month, for Playwright with its container image and the pre-commit hook. Dependabot also checks for updates right after a change to `dependabot.yml` reaches `main`.

[ADR-018](adr/018-dependency-pull-request-schedule.md) records why the pull requests are split this way.

### Dependency pull requests that merge themselves

`merge-dependency-prs.yml` runs when CI, CodeQL, or the dependency review finishes on `main` or on a dependency branch. It also runs after each web smoke check. It merges a pull request only when all of these are true:

- Dependabot or the escalation App opened it. The account decides, not the branch name, the title, or a label.
- Nobody else has pushed to the branch, except the escalation App when it updates the branch from `main`. GitHub's record of pushes decides, not the author in a commit.
- The commit message names the old and the new version of every dependency, and no major version changes. An update from 0.17 to 0.18 is not a major. An Action that moves from one commit hash to another names no version, so it stays open.
- The branch has every commit of `main`.
- Every required check is there, and every check and commit status has finished without failing. Checks that GitHub does not require count too.
- The rules on `main` do not block it after an App has approved it. An open review thread, for example, blocks it.

Every other pull request stays open for a person, and that includes each one that a person or a coding session opens. To see the verdicts, open the run summary or run `make ci-choose-dependency-pr`, which changes nothing.

Each run takes one step for one pull request. If one can merge, the approvals App approves the checked commit and the escalation App merges it. Otherwise the escalation App updates the newest pull request that is behind `main`, and its checks start again. The last job judges the pull request once more right before the merge or the update, and stops if the answer has changed. GitHub refuses both when the branch has a newer commit than the checked one. The merge starts CI on `main`, and the end of that CI run starts the next step.

A check that finishes after the workflows, such as a requested Copilot review, starts no run. The pull request then waits for the next run. The web smoke check starts one twice a day. To start a run by hand, use `make ci-dispatch workflow=merge-dependency-prs.yml ref=main`.

What to do when a pull request stays open depends on the reason in the verdict:

- A check failed: rerun it, or fix the cause on `main`. When every check passes, the pull request merges itself.
- It holds a major version, or a person pushed to the branch: review it and merge it by hand.
- It conflicts with `main`: comment `@dependabot recreate`. Dependabot stops rebasing a branch after the escalation App has updated it. For a pin refresh, close the pull request and run `refresh-action-shas.yml` by hand.

When a run fails, for example because an App key has expired, it opens an alert issue. GitHub notifies only the account that started a run, and here that is often a bot. A later run tries again, and the alert closes after the next run whose merge job succeeds.

To stop all of this, disable the workflow. Dependency pull requests then wait for a person:

```bash
make ci-workflow-disable workflow=merge-dependency-prs.yml
make ci-workflow-enable workflow=merge-dependency-prs.yml
```

To keep a single pull request from merging, close it. [ADR-019](adr/019-self-merging-dependency-pull-requests.md) records why it works this way and what it does not catch.

## Automation safety

### Schedule watchdog

GitHub can disable cron workflows after repository inactivity. `schedule-watchdog.yml` runs from a push trigger, which GitHub does not disable. It finds YAML workflows that declare cron schedules and checks whether each one is enabled. It does not read run history or infer failures from run age, so an active workflow that stops firing is outside this check. Web smoke keeps its own failure and recovery alerts.

The watchdog writes a `checked` result before it reports. A failed check after `checked=true` means disabled schedules. A failure before that result means setup failure.

### CI pin refresh

`refresh-action-shas.yml` starts when CI starts on a Dependabot pull request on the first day of a month. A cron run at 12:00 UTC covers a month in which Dependabot opens none. An automatic run skips when a refresh pull request is open or was already opened that month. A manual run skips this check. It rebuilds a refresh pull request that was opened the same day. On a later day it opens another one. The workflow updates the Playwright package with its matching container image and the pre-commit hook version. It also pins any GitHub Action that a workflow still names by tag.

The refresh takes only Playwright and hook releases that are at least 7 days old, and it never moves a pin back to an older version. Microsoft sometimes rebuilds the Playwright image under the same tag, and the refresh takes a rebuild without a wait. Its commit message lists each version change in Dependabot's wording, and [the merge rules](#dependency-pull-requests-that-merge-themselves) read those lines. A tag shows no release date, so a refresh that pins an Action lists no versions and stays open for a person.

The workflow targets the protected default branch with `commit-mode: force-pr`. `.github/actions/verified-commit` creates the commit and the pull request. The workflow uses the escalation App to read releases and Action tags, and to create the commit and the pull request. A run that needs the App fails when its ID or key is missing.

Dependabot owns normal npm, Python, Dockerfile, and GitHub Action updates. The monthly refresh keeps `@playwright/test` paired with its matching container image and refreshes the exact pre-commit hook pin. It leaves the `uv` minimum version in `pyproject.toml` and TypeScript major updates to dedicated changes.

## Audit repository settings and credentials

Run the settings audit from a maintainer shell with a GitHub App token that has the read permissions the script needs:

```bash
make ci-audit-repo-settings
make ci-audit-repo-settings repo=owner/name branch=main
```

The audit checks the default branch, security scanning, branch protection, Actions policy and SHA pins, required repository variables and secrets, environments, and the protected version-tag ruleset. Verify the [PyPI trusted publisher](operations.md#publish-a-release) manually because PyPI has no read API for that setting.

The audit App needs `administration: read`, `secrets: read`, `actions_variables: read`, and `issues: write`, in addition to implicit metadata access. Do not use `GITHUB_TOKEN` for a manual audit because it cannot read the required administration settings.

The scheduled audit skips when `AUDIT_APP_ID` or `AUDIT_APP_PRIVATE_KEY` is absent. When the audit reaches a verdict, it opens or closes the `repo-settings-audit` alert issue.

The repository uses three GitHub Apps with separate roles:

| Role       | ID and key                                        | Where they are                    | Purpose                                                                                             |
| ---------- | ------------------------------------------------- | --------------------------------- | --------------------------------------------------------------------------------------------------- |
| Escalation | `ESCALATION_APP_ID`, `ESCALATION_APP_PRIVATE_KEY` | `dependency-updates` environment  | Open the monthly CI pin refresh. Update a dependency branch from `main`, and merge the pull request |
| Approvals  | `APPROVAL_APP_ID`, `APPROVAL_APP_PRIVATE_KEY`     | `dependency-approval` environment | Approve a dependency pull request                                                                   |
| Audit      | `AUDIT_APP_ID`, `AUDIT_APP_PRIVATE_KEY`           | Repository                        | Read-only repository settings audit and alert issue updates                                         |

Each ID is a variable that holds the App's Client ID. Each key is a secret.

Only `main` can use the two environments, so a workflow on another branch of this repository cannot act as the escalation App or the approvals App. That holds only while the keys are nowhere else: a repository secret here, or a copy in another repository, lets any branch there use the App. The page of `dependency-approval` on GitHub lists every approval with a link to its run. The settings audit checks both branch limits and reports a key that is also a repository secret. The audit App has no permission to list what an environment holds. When an ID or a key is missing there, the run that needs it fails. The audit stops with a setup failure when an environment does not exist.

The approvals App needs write access to contents and pull requests, because GitHub counts an approval only from an account that can write. The workflow asks for a token that can write pull requests and nothing else. The escalation App needs write access to contents, pull requests, and workflows, because a refresh or an update can change a workflow file.

Scope each installation to the required repositories. Keep private keys available only to the steps that create an App token or perform the verified writeback. Do not combine two of these roles in one App.

## Protect the supply chain

Run `make security` to audit npm dependencies, Python dependencies from `uv.lock`, and npm overrides. The [scheduled audit](#run-scheduled-maintenance) checks every advisory severity and opens an [alert issue](#track-alert-issues) on failure. Invalid audit reports and expired, unused, or ambiguous exceptions fail the audit.

Review `config/security_audit.json` before changing an exception. Each entry requires a package, advisory, reason, and ISO `review_by` date. Set `ignore_only_without_fix` when a reported fix must invalidate the exception.

Run `make check-overrides` to test removal in a temporary dependency tree without changing the repository. Apply a new override to `package-lock.json` before you run the check. npm keeps existing nested entries, and an override that the lockfile does not apply looks unneeded. List direct development dependencies added solely for `$name` overrides in `npm_override_dev_dependencies` so the trial removes them too. An override is unneeded when removing it adds no npm advisory and no affected copy. A copy is an install path with its version and source. The comparison covers every advisory, including the ones a reviewed exception accepts. An unneeded override fails the check in the `npm-overrides` CI job, and the scheduled audit raises an alert for it. Record each override's rationale, compatibility evidence, and removal criteria in an [ADR](adr/README.md).
