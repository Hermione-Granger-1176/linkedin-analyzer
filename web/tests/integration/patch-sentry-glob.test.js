import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

const SCRIPT = resolve("scripts/setup/patch-sentry-glob.mjs");
const FILTER = "build/esm/core/upload-filter.js";
const INSTALLED = resolve("node_modules/@sentry/bundler-plugins");
const ORIGINAL_CALL = "matcher.ignored({ fullpath: () => fullpath, relative: () => relative })";
const PATCHED_CALL = "matcher.ignoredPath(relative, fullpath, false)";

describe("installed Sentry upload filter", () => {
    it("applies sourcemaps.ignore and sourcemaps.assets with the installed glob", async () => {
        const { createUploadFilter } = await import(pathToFileURL(join(INSTALLED, FILTER)).href);
        const ignore = createUploadFilter({ sourcemaps: { ignore: ["web/dist/vendor/**"] } });
        const assets = createUploadFilter({ sourcemaps: { assets: ["web/dist/assets/**"] } });

        expect(ignore("web/dist/app.js")).toBe(true);
        expect(ignore("web/dist/vendor/lib.js")).toBe(false);
        expect(assets("web/dist/assets/app.js")).toBe(true);
        expect(assets("web/dist/app.js")).toBe(false);
    });
});

describe("patch-sentry-glob", () => {
    let packageDir;

    beforeEach(() => {
        packageDir = mkdtempSync(join(tmpdir(), "sentry-glob-patch-"));
        mkdirSync(join(packageDir, "build/esm/core"), { recursive: true });
    });

    afterEach(() => {
        rmSync(packageDir, { recursive: true });
    });

    function runPatch(call, globRange) {
        const manifest = { version: "1.2.3", dependencies: { glob: globRange } };
        writeFileSync(join(packageDir, "package.json"), JSON.stringify(manifest));
        writeFileSync(join(packageDir, FILTER), `return ${call};\n`);
        return spawnSync(process.execPath, [SCRIPT, packageDir], { encoding: "utf8" });
    }

    it.each([
        ["unpatched", ORIGINAL_CALL],
        ["already patched", PATCHED_CALL],
    ])("leaves %s code patched", (_label, call) => {
        const result = runPatch(call, "^14.0.15");

        expect(result.status).toBe(0);
        expect(readFileSync(join(packageDir, FILTER), "utf8")).toBe(`return ${PATCHED_CALL};\n`);
    });

    it("fails when Sentry changed the patched code", () => {
        const result = runPatch("matcher.matches(relative)", "^14.0.6");

        expect(result.status).toBe(1);
        expect(result.stderr).toContain("1.2.3 changed the patched code");
    });

    it.each(["^15.0.0", "^14.0.6 || ^15.0.0", ">=14.0.6"])(
        "fails when Sentry declares glob %s",
        (range) => {
            const result = runPatch(ORIGINAL_CALL, range);

            expect(result.status).toBe(1);
            expect(result.stderr).toContain(`1.2.3 now declares glob "${range}"`);
            expect(result.stderr).toContain("Remove the patch if that range accepts glob 15");
        },
    );

    it("skips lockfile-only installs, which have no installed package", () => {
        const result = spawnSync(process.execPath, [SCRIPT, join(packageDir, "missing")], {
            encoding: "utf8",
            env: { ...process.env, npm_config_package_lock_only: "true" },
        });

        expect(result.status).toBe(0);
    });
});
