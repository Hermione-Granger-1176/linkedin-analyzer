# ADR-016: npm override for minimatch under archiver-node

**Date:** 2026-12-14 **Status:** Superseded **Resolved:** 2026-12-21 **Deciders:** Aditya Kumar Darak

This decision is superseded because `write-excel-file` 4.1.18 depends on `archiver-node` `^9.0.1`, whose `readdir-glob` 4.0.0 accepts `minimatch` 11. Without the override, every `minimatch` copy resolves to 11.0.18 except `filelist`'s unaffected 5.1.9, so `make check-overrides` reported the override as unnecessary and it has been removed.

## Context

`write-excel-file` 4.1.12 depends on `archiver-node` `^8.0.9`. `archiver-node` 8.0.9 and its child `readdir-glob` 3.0.0 both depend on `minimatch` `^10.2.2`, which resolved to 10.2.6. That version is affected by two advisories, and Dependabot opened alerts 62 and 67 for these copies:

- [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249): a denial of service through glob pattern amplification, fixed in 11.0.1.
- [GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4): `minimatch.escape()` output that matches more or less than the literal input, fixed in 11.0.8.

No upstream release fixes the chain. The latest `write-excel-file`, 4.1.17, still requires `archiver-node` `^8.0.9`, and every 8.x release requires `minimatch` `^10.2.2`. `archiver-node` 9.0.0 moves to `readdir-glob` `^4.0.0`, which uses `minimatch` `^11.0.1`.

The affected copies never reach users. The app imports `write-excel-file/browser`, whose entry does not import `archiver-node`, and the production bundle contains no `archiver-node`, `readdir-glob`, or `minimatch` code.

## Decision

Add this parent-scoped npm override:

```json
{
  "overrides": {
    "archiver-node": {
      "minimatch": "^11.0.8"
    }
  }
}
```

The override applies to the whole `archiver-node` subtree, so it covers the `readdir-glob` copy too. Both packages resolve the hoisted `minimatch` 11.0.10. The override leaves `filelist`'s `minimatch` 5.1.9 unchanged because that version is outside both affected ranges.

The first attempt used ADR-013's range-keyed form, `minimatch@>=7.0.0 <11.0.8`. npm 11 applied it, but `npm ci` under npm 10, which Node 22 ships and CI runs, rejected the lockfile it produced. The parent-scoped form installs under both npm versions.

## Consequences

- `archiver-node` and `readdir-glob` run `minimatch` 11, one major version above their declared range. `readdir-glob` uses only the `Minimatch` class, which `minimatch` 11 keeps. `archiver-node` does not call `minimatch` directly.
- npm keeps an existing nested lockfile entry when you add an override. This change deleted the two `minimatch` 10.2.6 entries under `archiver-node` and `readdir-glob` from `package-lock.json` before refreshing it.
- This change refreshed the lockfile with `make lock-node NPM="npx -y npm@11.21.3"`. npm 10 drops the `libc` fields that npm 11 records, so a refresh with npm 10 adds unrelated changes.
- Remove the override when `make check-overrides` reports it unnecessary. That happens once `write-excel-file` accepts `archiver-node` 9, or an `archiver-node` 8.x release accepts `minimatch` 11. Then run `make ci-web` and `make audit-node`, and mark this ADR as superseded. This happened on 2026-12-21: after the override was removed, `make check-overrides` reported only the `glob` override as necessary, and `make audit-node` and `make ci-web` passed.

## Validation

These checks ran when the override was added on 2026-12-14.

- `make node-install` installs the lockfile under npm 10.9.9, and `make node-install NPM="npx -y npm@11.21.3"` installs it under npm 11. npm reports 0 vulnerabilities.
- The installed dependency tree contains `minimatch` 11.0.10 and `filelist`'s unaffected 5.1.9 copy. No `minimatch` 10 copies remain.
- `make audit-node` passes.
- A Node smoke script ran the overridden code paths outside the app. `archiver-node`'s `includeFilesByMatch` with `**/*.json` zipped exactly the matching files, which exercises `readdir-glob` and `minimatch` 11. `write-excel-file/node` wrote an XLSX file that openpyxl reads back.
- `make check-overrides` reports that the `glob` and `archiver-node` overrides are both still needed.
- `make ci-web` passes all 2,561 tests, the production build, bundle size limits, CSS lint, and dead-code checks.
