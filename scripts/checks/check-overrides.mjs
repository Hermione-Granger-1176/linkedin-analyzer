#!/usr/bin/env node

/**
 * Checks whether configured npm overrides are still necessary.
 *
 * Approach: copies package.json and .npmrc into a temporary directory, runs
 * `npm install --package-lock-only`, then runs the policy-driven audit from
 * scripts/ci/run_npm_audit.py. It does this once with every override in place
 * and again with overrides removed. An override is stale when removing it adds
 * no audit problem and no affected copy of a package. A problem that is there
 * either way does not count.
 * Temporary dev dependencies listed in config/security_audit.json are removed
 * alongside their overrides.
 *
 * This script is fully generic. It reads overrides dynamically from
 * package.json. No package names or versions are hardcoded.
 *
 * Flags:
 *   --fix   Remove stale overrides from package.json and update the
 *           lockfile.  Without this flag the script only reports.
 *
 * Exit codes:
 *   0: overrides are still needed, or none exist, or --fix succeeded
 *   1: overrides are stale and --fix was not requested, or evaluation failed
 */

import {
    copyFileSync,
    existsSync,
    readFileSync,
    writeFileSync,
    mkdtempSync,
    rmSync,
} from "node:fs";
import { execSync } from "node:child_process";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";

const fix = process.argv.includes("--fix");
const rootDir = resolve(import.meta.dirname, "..", "..");
const pkgPath = join(rootDir, "package.json");
const pkg = JSON.parse(readFileSync(pkgPath, "utf-8"));
const overrides = pkg.overrides ?? {};
const names = Object.keys(overrides);
const policyPath = join(rootDir, "config", "security_audit.json");
// A bare name such as python3 is looked up on PATH; a path is resolved against
// the repository, because each trial audit runs inside a temporary directory.
const configuredPython = process.env.AUDIT_PYTHON || "python3";
const auditPython = /[\\/]/u.test(configuredPython)
    ? resolve(rootDir, configuredPython)
    : configuredPython;
const auditEnv = { ...process.env, PYTHONPATH: rootDir };
const policy = existsSync(policyPath) ? JSON.parse(readFileSync(policyPath, "utf8")) : {};
const temporaryDevDependencies = policy.npm_override_dev_dependencies ?? [];
if (
    !Array.isArray(temporaryDevDependencies) ||
    temporaryDevDependencies.some(
        (name) =>
            typeof name !== "string" ||
            overrides[name] !== `$${name}` ||
            typeof pkg.devDependencies?.[name] !== "string",
    )
) {
    console.error(
        "npm_override_dev_dependencies must name direct dev dependencies with matching $name overrides.",
    );
    process.exit(1);
}

if (names.length === 0) {
    console.log("No overrides in package.json. Nothing to check.");
    process.exit(0);
}

console.log(`Found ${names.length} override(s):\n`);
for (const [name, value] of Object.entries(overrides)) {
    const display = typeof value === "string" ? value : JSON.stringify(value);
    console.log(`  ${name}: ${display}`);
}
console.log("\nTesting whether they are still needed...\n");

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */
const extractLines = (err, pattern, max = 8) => {
    const out = (err.stderr ?? err.stdout ?? "").toString();
    return out
        .split("\n")
        .filter((l) => pattern.test(l))
        .slice(0, max)
        .join("\n");
};

const requireValidInstall = (result, { allowConflict = true } = {}) => {
    if (result.phase !== "install") return;
    const output = (result.err.stderr ?? result.err.stdout ?? "").toString();
    if (allowConflict && /npm (?:error|ERR!) code ERESOLVE/u.test(output)) return;
    console.error("Unable to evaluate overrides because npm installation failed.");
    console.error(extractLines(result.err, /npm (?:error|ERR!)/u));
    process.exit(1);
};

const removeOverrides = (manifest, overridesToRemove) => {
    for (const name of overridesToRemove) {
        delete manifest.overrides[name];
        if (temporaryDevDependencies.includes(name)) {
            delete manifest.devDependencies[name];
        }
    }
    if (Object.keys(manifest.overrides).length === 0) {
        delete manifest.overrides;
    }
};

const saveRemoval = (overridesToRemove) => {
    removeOverrides(pkg, overridesToRemove);
    writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + "\n");
    if (overridesToRemove.some((name) => temporaryDevDependencies.includes(name))) {
        policy.npm_override_dev_dependencies = temporaryDevDependencies.filter(
            (name) => !overridesToRemove.includes(name),
        );
        writeFileSync(policyPath, JSON.stringify(policy, null, 2) + "\n");
    }
};

/**
 * Maps each problem the audit policy printed to its number of affected copies.
 * @param {{ stdout?: Buffer | string }} err
 */
const auditProblems = (err) => {
    const lines = (err.stdout ?? "").toString().split("\n");
    const heading = lines.indexOf("npm dependency audit failed:");
    return new Map(
        lines
            .slice(heading + 1)
            .filter((line) => line.startsWith("- "))
            .map((line) => {
                const copies = / \((\d+) copies\)$/u.exec(line);
                return [line.slice(0, copies?.index), Number(copies?.[1] ?? 1)];
            }),
    );
};

const testWithout = (overridesToRemove) => {
    const tmp = mkdtempSync(join(tmpdir(), "override-check-"));
    const cleanup = () => rmSync(tmp, { recursive: true, force: true });
    const run = (cmd) => execSync(cmd, { cwd: tmp, stdio: "pipe", timeout: 120_000 });

    const testPkg = structuredClone(pkg);
    removeOverrides(testPkg, overridesToRemove);
    writeFileSync(join(tmp, "package.json"), JSON.stringify(testPkg, null, 2));
    const npmConfigPath = join(rootDir, ".npmrc");
    if (existsSync(npmConfigPath)) {
        copyFileSync(npmConfigPath, join(tmp, ".npmrc"));
    }

    try {
        run("npm install --package-lock-only --ignore-scripts");
    } catch (err) {
        cleanup();
        return { phase: "install", err };
    }

    try {
        // Runs the policy-driven npm audit that `make audit-node` uses, so reviewed
        // exceptions, expiry, fix limits, ambiguous matches, and npm error reports
        // are judged as CI judges them. Every severity is gated. A higher floor
        // would report an override stale when its advisory sits below the threshold.
        execSync(`"${auditPython}" -m scripts.ci.run_npm_audit`, {
            cwd: tmp,
            stdio: "pipe",
            timeout: 180_000,
            env: auditEnv,
        });
    } catch (err) {
        cleanup();
        // scripts/ci/run_npm_audit.py exits 1 when the policy rejects a completed
        // audit and 2 when it cannot evaluate one. Any status other than 1,
        // including shell 126 or 127, means no verdict was reached.
        if (err.status !== 1) {
            console.error("Unable to evaluate overrides because the npm audit policy failed.");
            console.error((err.stderr ?? err.stdout ?? err.message ?? "").toString().trim());
            process.exit(1);
        }
        return { phase: "audit", problems: auditProblems(err) };
    }

    cleanup();
    return { phase: "audit", problems: new Map() };
};

/* ------------------------------------------------------------------ */
/* 0. Confirm the audit policy can start before judging any trial      */
/* ------------------------------------------------------------------ */
try {
    execSync(`"${auditPython}" -c "import scripts.ci.run_npm_audit"`, {
        cwd: rootDir,
        stdio: "pipe",
        timeout: 60_000,
        env: auditEnv,
    });
} catch (err) {
    console.error(
        `Unable to evaluate overrides because ${auditPython} cannot load the npm audit policy.`,
    );
    console.error((err.stderr ?? err.message ?? "").toString().trim());
    process.exit(1);
}

/* ------------------------------------------------------------------ */
/* 1. Audit with every override in place, to compare each trial with   */
/* ------------------------------------------------------------------ */
const baseline = testWithout([]);
requireValidInstall(baseline, { allowConflict: false });
if (baseline.problems.size > 0) {
    console.log("The audit reports these problems with every override in place, so they do not");
    console.log("count toward keeping one:");
    console.log(`${[...baseline.problems.keys()].join("\n")}\n`);
}

const isStale = (result) =>
    result.phase === "audit" &&
    [...result.problems].every(
        ([problem, copies]) => copies <= (baseline.problems.get(problem) ?? 0),
    );

/* ------------------------------------------------------------------ */
/* 2. Try removing ALL overrides at once (fast path)                   */
/* ------------------------------------------------------------------ */
const allResult = testWithout(names);
requireValidInstall(allResult);

if (isStale(allResult)) {
    console.log("\u2713 npm install succeeds without any overrides");
    console.log("\u2713 npm audit reports nothing new without any overrides");
    console.log("\nAll overrides are stale and can be removed.");

    if (fix) {
        saveRemoval(names);
        console.log("\nRemoved all overrides from package.json.");
        console.log("Updating lockfile...");
        execSync("npm install", { cwd: rootDir, stdio: "inherit" });
        console.log("Done.");
        process.exit(0);
    }

    console.log("Run with --fix to remove them automatically.");
    console.log("See: docs/adr/001-npm-overrides-for-transitive-dependency-gaps.md");
    process.exit(1);
}

/* ------------------------------------------------------------------ */
/* 3. Not all removable: test each override individually              */
/* ------------------------------------------------------------------ */
console.log("\u2717 Cannot remove all overrides at once. Testing individually...\n");

const removable = [];
const needed = [];

for (const name of names) {
    const result = testWithout([name]);
    requireValidInstall(result);
    if (isStale(result)) {
        console.log(`  \u2713 ${name}: no longer needed`);
        removable.push(name);
    } else {
        const reason = result.phase === "install" ? "installation failure" : "audit failure";
        console.log(`  \u2717 ${name}: still needed (${reason})`);
        needed.push(name);
    }
}

console.log("");

if (removable.length === 0) {
    console.log("All overrides are still needed.");
    process.exit(0);
}

console.log(`${removable.length} override(s) can be removed: ${removable.join(", ")}`);
console.log(`${needed.length} override(s) still needed: ${needed.join(", ")}`);

if (fix) {
    saveRemoval(removable);
    console.log(`\nRemoved ${removable.length} override(s) from package.json.`);
    console.log("Updating lockfile...");
    execSync("npm install", { cwd: rootDir, stdio: "inherit" });
    console.log("Done.");
    process.exit(0);
}

console.log("\nRun with --fix to remove them automatically.");
console.log("See: docs/adr/001-npm-overrides-for-transitive-dependency-gaps.md");
process.exit(1);
