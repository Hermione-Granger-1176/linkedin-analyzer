#!/usr/bin/env node

/**
 * Patches @sentry/bundler-plugins so that its upload filter works with glob 15.
 *
 * npm runs this script after every install. It replaces one call in the installed
 * package and leaves a patched file unchanged. Installs that leave the package out,
 * such as lockfile-only and production-only installs, have nothing to patch.
 *
 * Exit codes:
 *   0: the package is patched or not installed
 *   1: the glob range is not ^14.x.y, or the call to replace is missing
 */

import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const packageDir = resolve(process.argv[2] ?? "node_modules/@sentry/bundler-plugins");
const manifestPath = join(packageDir, "package.json");
const filterPath = join(packageDir, "build/esm/core/upload-filter.js");

const ORIGINAL =
    /matcher\.ignored\(\{\s*fullpath: \(\) => fullpath,\s*relative: \(\) => relative\s*\}\)/u;
const PATCHED = "matcher.ignoredPath(relative, fullpath, false)";

function fail(reason) {
    console.error(`Sentry glob patch: ${reason} See docs/adr/017-sentry-glob-15-patch.md.`);
    process.exit(1);
}

if (!existsSync(manifestPath)) {
    console.log(
        "Sentry glob patch: @sentry/bundler-plugins is not installed, so nothing to patch.",
    );
    process.exit(0);
}

const { version, dependencies } = JSON.parse(readFileSync(manifestPath, "utf8"));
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
