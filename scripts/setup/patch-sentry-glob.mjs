#!/usr/bin/env node

/**
 * Patches @sentry/bundler-plugins so that its upload filter works with glob 15.
 *
 * npm runs this script after every install. It replaces one call in the installed
 * package and leaves a patched file unchanged. Lockfile-only installs are skipped
 * because they do not write node_modules.
 *
 * Exit codes:
 *   0: the package is patched, or the install writes only the lockfile
 *   1: the glob range is not ^14.x.y, or the call to replace is missing
 */

import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

if (process.env.npm_config_package_lock_only === "true") {
    process.exit(0);
}

const packageDir = resolve(process.argv[2] ?? "node_modules/@sentry/bundler-plugins");
const filterPath = join(packageDir, "build/esm/core/upload-filter.js");

const ORIGINAL =
    /matcher\.ignored\(\{\s*fullpath: \(\) => fullpath,\s*relative: \(\) => relative\s*\}\)/u;
const PATCHED = "matcher.ignoredPath(relative, fullpath, false)";

function fail(reason) {
    console.error(`Sentry glob patch: ${reason} See docs/adr/017-sentry-glob-15-patch.md.`);
    process.exit(1);
}

const { version, dependencies } = JSON.parse(
    readFileSync(join(packageDir, "package.json"), "utf8"),
);
if (!/^\^14\.\d+\.\d+$/u.test(dependencies.glob)) {
    fail(
        `@sentry/bundler-plugins ${version} now declares glob "${dependencies.glob}". Remove the patch if that range accepts glob 15.`,
    );
}

const source = readFileSync(filterPath, "utf8");
if (!source.includes(PATCHED)) {
    if (!ORIGINAL.test(source)) {
        fail(
            `@sentry/bundler-plugins ${version} changed the patched code, so update or remove the patch.`,
        );
    }
    writeFileSync(filterPath, source.replace(ORIGINAL, PATCHED));
}
console.log(`Sentry glob patch: applied to @sentry/bundler-plugins ${version}.`);
