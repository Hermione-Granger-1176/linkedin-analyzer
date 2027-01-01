// @vitest-environment node
import { spawnSync } from "node:child_process";
import {
    chmodSync,
    copyFileSync,
    existsSync,
    mkdirSync,
    mkdtempSync,
    readFileSync,
    rmSync,
    symlinkSync,
    writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, expect, it } from "vitest";

// The checker lists each tree's audit findings through scripts/ci/run_npm_audit.py, so the
// temporary project carries the same Python policy modules the repository uses.
const AUDIT_MODULES = [
    "scripts/__init__.py",
    "scripts/ci/__init__.py",
    "scripts/ci/run_npm_audit.py",
    "scripts/ci/security_audit_policy.py",
];
const LEFTOVER = "deepmerge GHSA-GCQX-W48M-W2H4";

const roots = [];
afterEach(() => {
    for (const root of roots.splice(0)) {
        rmSync(root, { recursive: true, force: true });
    }
});

/**
 * A reviewed exception for the leftover deepmerge advisory, valid unless overridden.
 * @param {Record<string, unknown>} fields
 */
function deepmergeException(fields = {}) {
    return {
        id: "ghsa-gcqx-w48m-w2h4",
        package: "deepmerge",
        reason: "Synthetic reviewed advisory that no override can fix.",
        review_by: "2999-12-31",
        ...fields,
    };
}

function runChecker({
    configured = true,
    blocked = false,
    silent = false,
    upstreamFixed = false,
    fork = false,
    temporary = fork,
    fix = false,
    leftover = null,
    copies = null,
    second = null,
    conflict = null,
    rawReport = null,
    exceptions = [],
    auditPython = process.env.AUDIT_PYTHON || "python3",
    withPolicy = true,
    setup = () => {},
} = {}) {
    const root = mkdtempSync(join(tmpdir(), "override-check-test-"));
    roots.push(root);
    const scriptDir = join(root, "scripts/checks");
    const binDir = join(root, "bin");
    mkdirSync(scriptDir, { recursive: true });
    mkdirSync(join(root, "scripts/ci"));
    mkdirSync(binDir);
    const script = join(scriptDir, "check-overrides.mjs");
    copyFileSync(join(process.cwd(), "scripts/checks/check-overrides.mjs"), script);
    for (const module of withPolicy ? AUDIT_MODULES : []) {
        copyFileSync(join(process.cwd(), module), join(root, module));
    }
    setup(root);
    const manifest = fork
        ? {
              overrides: { braces: "$braces" },
              devDependencies: {
                  braces: "https://example.test/braces.tar.gz",
                  stylelint: "^17.0.0",
              },
          }
        : { overrides: { braces: "3.0.3", ...(second && { glob: "15.0.14" }) } };
    writeFileSync(join(root, "package.json"), JSON.stringify(manifest));
    writeFileSync(join(root, "package-lock.json"), JSON.stringify({ packages: {} }));
    mkdirSync(join(root, "config"));
    const policy = {
        npm_override_dev_dependencies: temporary ? ["braces"] : [],
        npm_vulnerability_exceptions: exceptions,
    };
    writeFileSync(join(root, "config/security_audit.json"), JSON.stringify(policy));
    const config = configured ? "engine-strict=true\nallow-remote=root\n" : null;
    if (configured) {
        writeFileSync(join(root, ".npmrc"), config);
    }
    const log = join(root, "npm-calls.jsonl");
    const npm = join(binDir, "npm");
    // Fake npm: `audit --json` reports the braces advisory when the override is
    // gone but still needed, plus an optional leftover advisory no override can fix.
    // The glob advisory appears without its override ("needed"), or only when the
    // braces override is gone too ("pair").
    writeFileSync(
        npm,
        `#!/usr/bin/env node
const fs = require("node:fs");
const config = fs.existsSync(".npmrc") ? fs.readFileSync(".npmrc", "utf8") : null;
const manifest = JSON.parse(fs.readFileSync("package.json", "utf8"));
fs.appendFileSync(process.env.OVERRIDE_TEST_LOG, JSON.stringify({ command: process.argv[2], config, manifest, lock: fs.existsSync("package-lock.json") }) + "\\n");
if (process.env.OVERRIDE_TEST_BLOCKED === "true") {
    console.error("npm error code EALLOWREMOTE");
    process.exit(1);
}
if (process.env.OVERRIDE_TEST_SILENT === process.argv[2]) {
    process.exit(1);
}
const conflict = process.env.OVERRIDE_TEST_CONFLICT;
if (conflict === "always" || (conflict === "trial" && !manifest.overrides?.braces)) {
    console.error("npm error code ERESOLVE");
    process.exit(1);
}
// OVERRIDE_TEST_COPIES lists the vulnerable braces copies with the override and without it.
// Each value is a version, then an optional source.
const copies = JSON.parse(process.env.OVERRIDE_TEST_COPIES)?.[manifest.overrides?.braces ? 0 : 1];
if (process.argv[2] !== "audit") {
    const packages = Object.entries(copies ?? { "node_modules/braces": "3.0.2" }).map(([path, copy]) => {
        const [version, resolved = "fork"] = copy.split(" ");
        return [path, { version, resolved }];
    });
    fs.writeFileSync("package-lock.json", JSON.stringify({ packages: Object.fromEntries(packages) }));
    process.exit(0);
}
const fixed = process.env.OVERRIDE_TEST_FIXED === "true" && !manifest.devDependencies?.braces;
const vulnerable = !fixed && !manifest.overrides?.braces;
if (process.env.OVERRIDE_TEST_RAW) {
    console.log(process.env.OVERRIDE_TEST_RAW);
    process.exit(1);
}
const advisory = (id, source, severity) => ({ source, severity, url: \`https://github.com/advisories/\${id}\` });
const vulnerabilities = {};
const nodes = copies ? Object.keys(copies) : vulnerable ? ["node_modules/braces"] : [];
if (nodes.length > 0) {
    vulnerabilities.braces = { name: "braces", nodes, via: [advisory("GHSA-GRV7-FG5C-XMJG", 2, "high")], fixAvailable: false };
}
const second = process.env.OVERRIDE_TEST_SECOND;
if (!manifest.overrides?.glob && (second === "needed" || (second === "pair" && !manifest.overrides?.braces))) {
    vulnerabilities.glob = { name: "glob", via: [advisory("GHSA-5J98-MCP5-4VW2", 3, "high")], fixAvailable: false };
}
if (process.env.OVERRIDE_TEST_LEFTOVER) {
    const [name, id] = process.env.OVERRIDE_TEST_LEFTOVER.split(" ");
    vulnerabilities[name] = { name, via: [advisory(id, 1, "low")], fixAvailable: false };
}
console.log(JSON.stringify({ vulnerabilities }));
process.exit(Object.keys(vulnerabilities).length > 0 ? 1 : 0);
`,
    );
    chmodSync(npm, 0o755);
    const result = spawnSync(process.execPath, [script, ...(fix ? ["--fix"] : [])], {
        encoding: "utf8",
        env: {
            ...process.env,
            PATH: `${binDir}:${process.env.PATH}`,
            OVERRIDE_TEST_LOG: log,
            OVERRIDE_TEST_BLOCKED: String(blocked),
            OVERRIDE_TEST_SILENT: String(silent),
            OVERRIDE_TEST_FIXED: String(upstreamFixed),
            OVERRIDE_TEST_LEFTOVER: leftover ?? "",
            OVERRIDE_TEST_COPIES: JSON.stringify(copies),
            OVERRIDE_TEST_SECOND: second ?? "",
            OVERRIDE_TEST_CONFLICT: conflict ?? "",
            OVERRIDE_TEST_RAW: rawReport ?? "",
            AUDIT_PYTHON: auditPython,
        },
    });
    const calls = existsSync(log)
        ? readFileSync(log, "utf8")
              .trim()
              .split("\n")
              .map((line) => JSON.parse(line))
        : [];
    return { result, calls, root, config, manifest, policy };
}

/** @param {ReturnType<typeof runChecker>} run */
function expectOverridesKept({ result, root, manifest }) {
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("still needed (audit failure)");
    expect(JSON.parse(readFileSync(join(root, "package.json"), "utf8"))).toEqual(manifest);
}

it.each([
    { configured: true, blocked: false },
    { configured: false, blocked: false },
    { configured: true, blocked: true },
])("uses npm config=$configured, blocked=$blocked", ({ configured, blocked }) => {
    const { result, calls: rawCalls, config } = runChecker({ configured, blocked });
    const calls = rawCalls.map(({ command, config: npmConfig }) => ({
        command,
        config: npmConfig,
    }));
    expect(result.status).toBe(blocked ? 1 : 0);
    if (blocked) {
        expect(result.stderr).toContain("Unable to evaluate overrides");
        expect(result.stdout).not.toContain("All overrides are still needed.");
        expect(calls).toEqual([{ command: "install", config }]);
        return;
    }
    expect(result.stdout).toContain("still needed (audit failure)");
    // One install and audit with the override in place, then two trials without it.
    expect(calls).toEqual(
        Array.from({ length: 3 }, () => [
            { command: "install", config },
            { command: "audit", config },
        ]).flat(),
    );
});

it.each([false, true])("detects upstream fix=%s without the temporary fork", (upstreamFixed) => {
    const { result, calls, root, manifest } = runChecker({ fork: true, upstreamFixed });
    expect(result.status).toBe(upstreamFixed ? 1 : 0);
    expect(result.stdout).toContain(
        upstreamFixed ? "All overrides are stale" : "still needed (audit failure)",
    );
    // The first install and audit keep the override. The trials after them remove it.
    expect(calls[0].manifest).toEqual(manifest);
    for (const call of calls.slice(2)) {
        expect(call.manifest.overrides).toBeUndefined();
        expect(call.manifest.devDependencies).toEqual({ stylelint: "^17.0.0" });
    }
    expect(JSON.parse(readFileSync(join(root, "package.json"), "utf8"))).toEqual(manifest);
});

it("preserves direct dependencies that are not marked as temporary", () => {
    const { result, calls } = runChecker({ fork: true, temporary: false, upstreamFixed: true });
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("still needed (audit failure)");
    for (const call of calls) {
        expect(call.manifest.devDependencies.braces).toBe("https://example.test/braces.tar.gz");
    }
});

it("removes the temporary fork and its maintenance entry only when fixing a stale override", () => {
    const exceptions = [deepmergeException()];
    const { result, root } = runChecker({
        fork: true,
        upstreamFixed: true,
        fix: true,
        leftover: LEFTOVER,
        exceptions,
    });
    expect(result.status).toBe(0);
    expect(JSON.parse(readFileSync(join(root, "package.json"), "utf8"))).toEqual({
        devDependencies: { stylelint: "^17.0.0" },
    });
    expect(JSON.parse(readFileSync(join(root, "config/security_audit.json"), "utf8"))).toEqual({
        npm_override_dev_dependencies: [],
        npm_vulnerability_exceptions: exceptions,
    });
});

// npm reports the leftover advisory with and without the override, so neither it nor
// an exception for it says anything about the override.
const UNRELATED_FINDINGS = [
    { label: "an unreviewed advisory", leftover: LEFTOVER },
    { label: "a reviewed advisory", leftover: LEFTOVER, exceptions: [deepmergeException()] },
    { label: "an unused exception", exceptions: [deepmergeException()] },
    {
        label: "an expired exception",
        leftover: LEFTOVER,
        exceptions: [deepmergeException({ review_by: "2000-01-01" })],
    },
];

it.each(UNRELATED_FINDINGS)("finds a stale override despite $label", ({ label: _, ...options }) => {
    const { result } = runChecker({ upstreamFixed: true, ...options });
    expect(result.status).toBe(1);
    expect(result.stdout).toContain("All overrides are stale");
    expect(result.stdout.includes("with every override in place")).toBe(Boolean(options.leftover));
});

it.each(UNRELATED_FINDINGS)("keeps a needed override despite $label", ({ label: _, ...options }) => {
    expectOverridesKept(runChecker({ ...options, fix: true }));
});

const NESTED = "node_modules/other/node_modules/braces";
const OTHER = { [NESTED]: "3.0.2" };

it.each([
    { label: "adds a copy", without: { ...OTHER, "node_modules/braces": "3.0.2" } },
    { label: "moves a copy", without: { "node_modules/braces": "3.0.2" } },
    { label: "downgrades a copy", without: { [NESTED]: "3.0.1" } },
    { label: "replaces a patched fork", without: { [NESTED]: "3.0.2 registry" } },
])("keeps an override when removing it $label, reviewed or not", ({ without }) => {
    const reviewed = deepmergeException({ id: "GHSA-grv7-fg5c-xmjg", package: "braces" });
    for (const exceptions of [[], [reviewed]]) {
        expectOverridesKept(runChecker({ copies: [OTHER, without], exceptions, fix: true }));
    }
});

it("finds a stale override when the same copies are vulnerable either way", () => {
    const { result } = runChecker({ copies: [OTHER, OTHER] });
    expect(result.status).toBe(1);
    expect(result.stdout).toContain("All overrides are stale");
});

it.each([
    { label: "the second is needed", second: "needed" },
    { label: "one of the two is needed", second: "pair" },
])("removes only the first of two overrides when $label", ({ second }) => {
    const { result, root } = runChecker({ second, upstreamFixed: true, fix: true });
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("braces: no longer needed");
    expect(result.stdout).toContain("glob: still needed (audit failure)");
    expect(JSON.parse(readFileSync(join(root, "package.json"), "utf8"))).toEqual({
        overrides: { glob: "15.0.14" },
    });
});

it("keeps an override whose removal causes a peer conflict", () => {
    const { result } = runChecker({ upstreamFixed: true, conflict: "trial" });
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("still needed (installation failure)");
});

it("reports an evaluation error when the current tree does not install", () => {
    const { result } = runChecker({ upstreamFixed: true, conflict: "always" });
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("npm installation failed");
});

it.each([
    { label: "starts from the lockfile", fork: false },
    { label: "ignores the lockfile while a temporary fork is installed", fork: true },
])("$label", ({ fork }) => {
    const installs = runChecker({ fork }).calls.filter(({ command }) => command !== "audit");
    expect(installs.map(({ lock }) => lock)).toEqual(installs.map(() => !fork));
});

/** @param {ReturnType<typeof runChecker>} run */
function expectEvaluationError({ result, root, manifest }) {
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("Unable to evaluate overrides");
    expect(result.stdout).not.toContain("still needed (audit failure)");
    expect(result.stdout).not.toContain("stale");
    expect(JSON.parse(readFileSync(join(root, "package.json"), "utf8"))).toEqual(manifest);
}

it.each([
    { label: "an invalid via shape", rawReport: '{"vulnerabilities":{"glob":{"via":{}}}}' },
    { label: "a node without via", rawReport: '{"vulnerabilities":{"glob":{}}}' },
    { label: "no advisories despite failing", rawReport: '{"vulnerabilities":{}}' },
    { label: "an npm error report", rawReport: '{"error":{"summary":"ENOAUDIT"}}' },
    {
        label: "an advisory without ids",
        rawReport: '{"vulnerabilities":{"glob":{"via":[{"severity":"low"}]}}}',
    },
    { label: "non-JSON output", rawReport: "npm error network" },
])("reports an evaluation error after an audit with $label", ({ rawReport }) => {
    expectEvaluationError(runChecker({ upstreamFixed: true, rawReport, fix: true }));
});

it("reports an evaluation error for an invalid exception", () => {
    const exceptions = [deepmergeException({ review_by: undefined })];
    expectEvaluationError(
        runChecker({ upstreamFixed: true, leftover: LEFTOVER, exceptions, fix: true }),
    );
});

it.each([
    { label: "a missing interpreter", options: { auditPython: "missing-python-for-test" } },
    {
        label: "a non-executable interpreter",
        options: {
            auditPython: "tools/python-not-executable",
            setup: (root) => {
                mkdirSync(join(root, "tools"));
                writeFileSync(join(root, "tools/python-not-executable"), "#!/bin/sh\n");
            },
        },
    },
    { label: "missing policy modules", options: { withPolicy: false } },
])("fails before any trial with $label", ({ options }) => {
    const { result, calls } = runChecker({ upstreamFixed: true, fix: true, ...options });
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("cannot load the npm audit policy");
    expect(calls).toEqual([]);
});

it("resolves a relative interpreter path against the repository", () => {
    const python = spawnSync("python3", ["-c", "import sys; print(sys.executable)"], {
        encoding: "utf8",
    }).stdout.trim();
    const { result } = runChecker({
        upstreamFixed: true,
        auditPython: "tools/python",
        setup: (root) => {
            mkdirSync(join(root, "tools"));
            symlinkSync(python, join(root, "tools/python"));
        },
    });
    expect(result.status).toBe(1);
    expect(result.stdout).toContain("All overrides are stale");
});

it("names the failed command when npm prints nothing, as after a timeout", () => {
    const { result } = runChecker({ silent: "install" });
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("npm installation failed");
    expect(result.stderr).toContain("Command failed: npm install --package-lock-only");
});
