# ADR-017: Patch for the Sentry upload filter under glob 15

**Date:** 2027-01-01 **Status:** Accepted **Deciders:** Aditya Kumar Darak

## Context

The `glob` override resolves to version 15 because two advisories have no fix in version 14. `@sentry/bundler-plugins` declares `glob` `^14.0.6`. Its upload filter passes `Ignore.ignored()` an object without `isDirectory()`, which version 15 calls. A build with `sourcemaps.delete: true` and either `sourcemaps.ignore` or `sourcemaps.assets` fails with `TypeError: e.isDirectory is not a function`. `web/vite.config.mjs` sets none of these options.

Release 11.30.0 has the same code and the same `glob` range.

## Decision

Replace that call with `Ignore.ignoredPath()`, which takes the two paths as strings. `scripts/setup/patch-sentry-glob.mjs` makes the change in `node_modules`, and npm runs it after every install.

`patch-package` can apply the same change, but it adds 27 packages to the lockfile. When a patch no longer fits, it exits with status 0 outside CI unless a flag changes that.

## Consequences

- Every install prints `Sentry glob patch: applied`. An install with lifecycle scripts disabled skips the patch, and the integration test then fails.
- A Sentry update keeps the patch while the patched code is the same. The install fails when Sentry changes that code or declares a `glob` range other than `^14.x.y`, which also blocks the other updates in the same Dependabot group.
- The range check is stricter than a semver comparison. It also stops on a range such as `<15.0.0`, and a maintainer then reads the range. A semver comparison needs `semver` as a direct dependency, which changes more than 100 lines in the lockfile.
- Lockfile-only installs, such as `make lock-node`, and installs without development dependencies skip the patch when the Sentry package is missing. If a full install lacks the package, the integration test fails.
- CI caches `node_modules`, so the cache key includes the patch script.

Remove the patch when Sentry declares a range that accepts `glob` 15:

1. Delete `scripts/setup/patch-sentry-glob.mjs` and `web/tests/integration/patch-sentry-glob.test.js`.
2. Remove the `postinstall` script from `package.json`. Remove the script path from the cache key in `.github/actions/ci-setup/action.yml` and from `tests/tooling/ci/test_cache_contracts.py`.
3. Run `make lock-node` with npm 11 or newer. Then run `make node-install`, `make ci-web`, and `make check-overrides`.
4. Mark this ADR as superseded.
