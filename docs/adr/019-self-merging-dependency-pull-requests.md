# ADR-019: Dependency pull requests merge themselves

**Date:** 2027-01-01 **Status:** Accepted **Deciders:** Aditya Kumar Darak

## Context

Most dependency pull requests need a person only to press merge. [ADR-018](018-dependency-pull-request-schedule.md) closed the gaps that made merging them unread unsafe: CI now builds the container image, and a pull request fails when it leaves an unneeded npm override behind.

Branch protection on `main` requires one approval from someone other than the last person who pushed, a branch that is up to date, and signed commits. Those rules stay as they are, and they apply to every pull request.

## Decision

- `merge-dependency-prs.yml` merges a pull request from Dependabot or the CI pin refresh when nobody else pushed to it, no major version changes, and every check passes. Every other pull request waits for a person. The exact rules are in [CI and repository automation](../ci.md#dependency-pull-requests-that-merge-themselves).
- A new GitHub App gives the approval and does nothing else. The primary App updates branches and merges. Each App has one job, so the name on a pull request shows what happened.
- The approvals App's key is in an environment that only `main` can use. A workflow on any other branch cannot read it, even one that an App pushed.
- The workflow starts when other workflows finish, and GitHub takes it from `main` for those runs. It does not check out a pull request or read anything from the event.
- The CI pin refresh waits 7 days after a Playwright or hook release, as Dependabot's scheduled updates do, and its commit message lists each version change.

## Rejected alternatives

- GitHub's auto-merge. It waits only for the required checks, and it needs the same approval.
- A merge with `GITHUB_TOKEN`. GitHub starts no workflows for it, so CI would not run on `main` after the merge.
- Removing the approval rule for bots. It would also weaken the rule for everyone else who can push.
- Reading Dependabot's `update-type` field alone. Security updates of indirect dependencies and Docker updates leave it out, so the workflow compares the version numbers.

## Consequences

- No person reads an update that passes. A bad release that CI does not catch reaches `main`, and the web app with it.
- Security updates do not wait 7 days, so one can merge minutes after its release.
- The keys of the primary App and the escalation App are repository secrets, which a workflow on any branch can read. Someone who can push a branch could use them to open or change a pull request as one of those Apps, and it would merge itself. Moving both keys into environments that only `main` can use would close that.
- One failed update holds back the whole group it is in.
- A failed pull request gets every later commit of `main`, so it can pass and merge without a change of its own when the cause was on `main`.
- Updates of 0.x packages merge themselves, although such a release may break compatibility.
- The account names of the two Apps are in `scripts/ci/dependency_merge.py`. Renaming an App stops self-merging until that file changes.

## Validation

The rules ran against all 373 pull requests in this repository's history, with GitHub's own record of pushes and checks. Each bot pull request was judged as it was first opened. Whether the branch was behind `main` cannot be replayed, so those runs count it as up to date.

| Pull requests                                                                 | Number | Result                         |
| ----------------------------------------------------------------------------- | ------ | ------------------------------ |
| Opened by a person or a coding session                                        | 198    | Never judged                   |
| Opened by a bot, every check passed                                           | 96     | Merge                          |
| Opened by a bot, holds a major or names no versions                           | 37     | Stay open                      |
| Opened by a bot, a check failed                                               | 7      | Stay open                      |
| Opened by a bot, someone else pushed or the record of pushes does not say who | 4      | Stay open                      |
| Opened by a bot before today's required checks existed                        | 30     | Wait, because they are missing |
| Opened by a bot, no commits left to judge                                     | 1      | Not replayed                   |

The replay could not confirm four things:

- GitHub counts the App's approval. If it does not, the merge fails and the pull request stays open.
- The primary App may update and merge a branch that changes a workflow file.
- A CI pin refresh merges. The six in the history name no versions in their commit messages.
- Dependabot names both versions in a pull request that mixes Actions and Docker updates. If it does not, the pull request stays open as a possible major.
