# ADR-019: Dependency pull requests merge themselves

**Date:** 2027-01-01 **Status:** Accepted **Deciders:** Aditya Kumar Darak

## Context

Most dependency pull requests need a person only to press merge. [ADR-018](018-dependency-pull-request-schedule.md) closed the gaps that made merging them unread unsafe: CI now builds the container image, and a pull request fails when it leaves an unneeded npm override behind.

Branch protection on `main` requires one approval from someone other than the last person who pushed, a branch that is up to date, and signed commits. Those rules stay as they are. Administrators can bypass them, and Apps cannot.

## Decision

- `merge-dependency-prs.yml` merges a pull request from Dependabot or the CI pin refresh when nobody else pushed to it, no major version changes, and every check passes. Every other pull request waits for a person. The exact rules are in [CI and repository automation](../ci.md#dependency-pull-requests-that-merge-themselves).
- The approvals App only approves. The escalation App opens the CI pin refresh, updates branches, and merges. GitHub accepts no approval from the App that opened the pull request or pushed last, so the two roles need two Apps. The name on a pull request shows which of them acted.
- The IDs and keys of the escalation App and the approvals App are in two environments that only `main` can use. A workflow on any other branch of this repository cannot act as either App. The approvals App has its own environment, so the list of its uses holds only approvals.
- The workflow starts when other workflows finish, and GitHub takes it from `main` for those runs. It does not check out a pull request or read anything from the event.
- The job that merges judges the pull request again first, because a check can fail or restart after the approval.
- A failed run opens an alert issue, because GitHub notifies only the account that started a run, and here that is often a bot.
- The CI pin refresh waits 7 days after a Playwright or hook release, as Dependabot's scheduled updates do, and its commit message lists each version change.

## Rejected alternatives

- GitHub's auto-merge. It waits only for the required checks, and it needs the same approval.
- A merge with `GITHUB_TOKEN`. GitHub starts no workflows for it, so CI would not run on `main` after the merge.
- Removing the approval rule for bots. It would also weaken the rule for everyone else who can push.
- Reading Dependabot's `update-type` field alone. Security updates of indirect dependencies and Docker updates leave it out, so the workflow compares the version numbers.
- A cron trigger for a check that finishes late. The schedule watchdog would then report the workflow when it is disabled, and disabling it is how to turn self-merging off. The end of the web smoke check starts a run twice a day instead.

## Consequences

- No person reads an update that passes. A bad release that CI does not catch reaches `main`, and the web app with it.
- Security updates do not wait 7 days, so one can merge minutes after its release.
- One failed update holds back the whole group it is in.
- A failed pull request gets every later commit of `main`, so it can pass and merge without a change of its own when the cause was on `main`.
- Updates of 0.x packages merge themselves, although such a release may break compatibility.
- Whoever can use the key of the escalation App can get a pull request merged without review. If another repository stores the same key, a workflow on any of its branches can do this too.
- The account name of the escalation App is in `scripts/ci/dependency_merge.py`. Renaming the App stops self-merging until that file changes.

## Validation

The rules ran against the 373 pull requests up to #387, with GitHub's own record of pushes and checks. Each bot pull request was judged at the first commit it still has. Whether the branch was behind `main` cannot be replayed, so those runs count it as up to date.

| Pull requests                                                                 | Number | Result                         |
| ----------------------------------------------------------------------------- | ------ | ------------------------------ |
| Opened by a person or a coding session                                        | 198    | Never judged                   |
| Opened by a bot, every check passed                                           | 95     | Merge                          |
| Opened by a bot, holds a major or names no versions                           | 36     | Stay open                      |
| Opened by a bot, a check failed                                               | 7      | Stay open                      |
| Opened by a bot, someone else pushed or the record of pushes does not say who | 6      | Stay open                      |
| Opened by a bot before today's required checks existed                        | 30     | Wait, because they are missing |
| Opened by a bot, no commits left to judge                                     | 1      | Not replayed                   |

The replay could not confirm four things:

- GitHub counts the App's approval. If it does not, the merge fails, an alert issue opens, and the pull request stays open.
- The escalation App may update and merge a branch that changes a workflow file.
- A CI pin refresh merges. The six in the history name no versions in their commit messages.
- Dependabot names both versions in a pull request that mixes Actions and Docker updates. If it does not, the pull request stays open as a possible major.
