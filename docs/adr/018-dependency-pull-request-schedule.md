# ADR-018: One schedule and stricter checks for dependency pull requests

**Date:** 2027-01-01 **Status:** Accepted **Deciders:** Aditya Kumar Darak

## Context

Dependabot opened this repository's update pull requests at whatever time GitHub picked for each entry, and the CI pin refresh ran hours after its cron time. In December 2026 that came to 18 pull requests at scattered times, and each one needed a person to look at it.

The next step is to let a pull request merge itself when every check passes. Three gaps made that unsafe:

- Nothing in CI built the container image. The last release was on July 3, 2026, so no Docker or container pip update since then had been built, including the move to Python 3.15.
- `make check-overrides` ran only in the Monday audit, after the merge. Pull request #373 in December passed with an override that was no longer needed, and removing the override took a second pull request, #375.
- `make check-overrides` kept every override whenever the audit failed for any reason. On November 23, 2026 an unused `deepmerge` exception failed the audit, and the check called the `minimatch` override still needed. The next Monday it reported the same override as unneeded.

## Decision

- Every scheduled Dependabot pull request opens at 09:00 India time, on Monday or on the first day of the month.
- Minor and patch npm updates stay weekly and apart from majors. In March 2026, two majors in one grouped pull request (#28) blocked six safe updates.
- GitHub Actions, the Docker base image, and the container build tools share one monthly pull request. Python keeps its own.
- Dependabot's scheduled updates wait 7 days after a release. Most malicious releases are found and removed sooner. Security updates do not wait.
- The CI pin refresh starts from Dependabot's pull requests on the first day of the month, because GitHub starts cron runs hours late.
- CI checks npm overrides and the container image in two new jobs. `scripts/ci/job_gating.py` decides which changes need them.
- The override check lists the npm advisories with and without each override, starting from `package-lock.json`. An override stays when removing it adds an advisory or another affected copy of a package. Reviewed exceptions play no part.
- `make lock-check` in the quick gates replaces the two workflows that refreshed `uv.lock` on Dependabot branches. They last changed `uv.lock` on July 1, 2026 (#119), because Dependabot now updates it. On August 1 they pushed 38 empty commits to #215 before someone disabled them, and #216 fixed the loop.

## Rejected alternatives

- One pull request for everything. One broken update would hold back all the others.
- Weekly GitHub Actions updates, as before. They were 5 of December's 18 pull requests.
- Renovate. Its hosted app checks a repository about every three hours, so it cannot open pull requests at a fixed time, and it needs write access for another company.

## Consequences

- GitHub sends no security alerts for Actions that are pinned to a commit SHA, so a fixed Action can wait up to a month.
- Both new jobs also use live registries. npm looks up the packages that a removed override releases, and the image installs its runtime packages from PyPI. A new release elsewhere can make either job fail on a pull request that did not cause it.
- An override that a newer release of the parent package makes unnecessary stays until `package-lock.json` has that release.
- npm counts the affected copies of a package, not the copies each advisory affects. When another copy of the same package is vulnerable, the check can judge an override wrongly in either direction.
- `container-image` builds for amd64 only. A release also builds for arm64, so a package without an arm64 wheel still fails there first.
- The CI pin refresh takes new releases without a wait. It needs one before its pull requests can merge themselves.
- Nothing repairs a stale `uv.lock` automatically. Run `make lock` and commit the result.

## Validation

The fixed check ran against the manifest and lockfile of four past states, with npm limited to the versions published by that date:

| State                                                                                         | Old check                               | Fixed check |
| --------------------------------------------------------------------------------------------- | --------------------------------------- | ----------- |
| #370, December 14: the `archiver-node` override was needed                                    | Needed                                  | Needed      |
| #370 with the releases of December 22: a fix existed, but `package-lock.json` did not have it | Not tested                              | Needed      |
| #373, December 21: the override was no longer needed                                          | Needed, because of unrelated advisories | Not needed  |
| `main` on November 23: the `minimatch` override was no longer needed                          | Needed, because of an unused exception  | Not needed  |
