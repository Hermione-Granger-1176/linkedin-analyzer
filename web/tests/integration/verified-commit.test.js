import path from "node:path";
import { pathToFileURL } from "node:url";

import { describe, expect, it } from "vitest";

import {
    CREATE_COMMIT_MUTATION,
    isCliEntrypoint,
    parseDiffOutput,
    runVerifiedCommit,
    selectReusablePull,
} from "../../../.github/actions/verified-commit/verified-commit.mjs";

const stagedReads = {
    existsSync: () => false,
    readFileSync: (filePath) => Buffer.from(`working-tree:${filePath}`),
    readStagedFileSync: (filePath) => Buffer.from(`staged:${filePath}`),
};

/**
 * Build the GraphQL addition for a path read from the index.
 * @param {string} filePath - Path added by the commit
 * @returns {{ path: string, contents: string }}
 */
function stagedAddition(filePath) {
    return { path: filePath, contents: Buffer.from(`staged:${filePath}`).toString("base64") };
}

describe("verified commit action helpers", () => {
    it("keeps the createCommitOnBranch mutation fully closed", () => {
        expect(CREATE_COMMIT_MUTATION).toContain("mutation ($input: CreateCommitOnBranchInput!)");
        expect(CREATE_COMMIT_MUTATION.trim().endsWith("}")).toBe(true);

        const opens = [...CREATE_COMMIT_MUTATION.matchAll(/\{/gu)].length;
        const closes = [...CREATE_COMMIT_MUTATION.matchAll(/\}/gu)].length;
        expect(closes).toBe(opens);
    });

    it("detects direct CLI execution from absolute or relative argv paths", () => {
        const actionPath = ".github/actions/verified-commit/verified-commit.mjs";
        const moduleUrl = pathToFileURL(path.resolve(actionPath)).href;

        expect(isCliEntrypoint(moduleUrl, actionPath)).toBe(true);
        expect(isCliEntrypoint(moduleUrl, path.resolve(actionPath))).toBe(true);
        expect(isCliEntrypoint(moduleUrl, "scripts/other.mjs")).toBe(false);
        expect(isCliEntrypoint(moduleUrl, undefined)).toBe(false);
    });

    it("uses the destination path for copied files in GraphQL additions", () => {
        const result = parseDiffOutput("C100\told.txt\tnew.txt", {
            existsSync: () => false,
            readFileSync: (filePath) => Buffer.from(`working-tree:${filePath}`),
            readStagedFileSync: (filePath) => Buffer.from(`staged:${filePath}`),
        });

        expect(result.deletions).toEqual([]);
        expect(result.additions).toEqual([
            {
                path: "new.txt",
                contents: Buffer.from("staged:new.txt").toString("base64"),
            },
        ]);
    });

    it("deletes the old path and adds the new path for a rename", () => {
        const result = parseDiffOutput("R100\told.txt\tnew.txt", stagedReads);

        expect(result.deletions).toEqual([{ path: "old.txt" }]);
        expect(result.additions).toEqual([stagedAddition("new.txt")]);
    });

    it("deletes a removed path without reading it", () => {
        const result = parseDiffOutput("D\tgone.txt", {
            existsSync: () => false,
            readFileSync: () => {
                throw new Error("a deleted path must not be read");
            },
        });

        expect(result).toEqual({ additions: [], deletions: [{ path: "gone.txt" }] });
    });

    it("adds modified and added paths from the working tree", () => {
        const result = parseDiffOutput("M\tchanged.txt\nA\tnew.txt", {
            existsSync: () => true,
            readFileSync: (filePath) => Buffer.from(`working-tree:${filePath}`),
        });

        expect(result.deletions).toEqual([]);
        expect(result.additions.map((addition) => addition.path)).toEqual([
            "changed.txt",
            "new.txt",
        ]);
        expect(result.additions[0].contents).toBe(
            Buffer.from("working-tree:changed.txt").toString("base64"),
        );
    });

    it("skips additions whose content cannot be read from the working tree", () => {
        const result = parseDiffOutput(
            "M\tmissing.txt\nR100\told.txt\tmissing-new.txt\nC100\tsrc.txt\tmissing-copy.txt",
            { existsSync: () => false, readFileSync: () => Buffer.from("") },
        );

        expect(result).toEqual({ additions: [], deletions: [] });
    });

    it("skips lines that lack the paths their status needs", () => {
        const result = parseDiffOutput("R100\told.txt\nC100\tsrc.txt\nD\nM", stagedReads);

        expect(result).toEqual({ additions: [], deletions: [] });
    });

    it("returns no changes for blank output", () => {
        expect(parseDiffOutput(" \n ", stagedReads)).toEqual({ additions: [], deletions: [] });
    });

    it("reuses the pull request the branch reset closed instead of opening another", () => {
        const closedByReset = { number: 217, state: "closed", merged_at: null };

        expect(selectReusablePull([closedByReset])).toBe(closedByReset);
    });

    it("prefers an open pull request and never revives a merged one", () => {
        const merged = { number: 214, state: "closed", merged_at: "2026-08-01T07:00:00Z" };
        const open = { number: 219, state: "open", merged_at: null };

        expect(selectReusablePull([merged, open])).toBe(open);
        expect(selectReusablePull([merged])).toBeUndefined();
        expect(selectReusablePull([])).toBeUndefined();
    });

    it("picks the newest reusable pull request when several exist", () => {
        const older = { number: 217, state: "closed", merged_at: null };
        const newer = { number: 219, state: "closed", merged_at: null };

        expect(selectReusablePull([older, newer])).toBe(newer);
    });

    it("sends the commit body with the headline", async () => {
        const requests = [];
        const env = {
            GITHUB_OUTPUT: "output",
            GITHUB_REPOSITORY: "owner/repo",
            GH_TOKEN_INPUT: "token",
            BASE_BRANCH: "main",
            COMMIT_HEADLINE: "Refresh CI pins",
            COMMIT_BODY: "Updates `package` from 1.0.0 to 1.1.0",
            COMMIT_MODE: "direct",
        };
        await runVerifiedCommit({
            env,
            execFileSyncImpl: (_command, args) =>
                args[0] === "diff" ? "M\tMakefile" : Buffer.from("content"),
            appendFileSyncImpl: () => {},
            consoleObj: { log: () => {} },
            fetchDependencies: {
                fetchImpl: async (_url, options) => {
                    requests.push(JSON.parse(options.body));
                    const commit = { oid: "a", url: "https://example.test/commit" };
                    return Response.json({ data: { createCommitOnBranch: { commit } } });
                },
            },
        });

        expect(requests).toHaveLength(1);
        expect(requests[0].variables.input.message).toEqual({
            headline: env.COMMIT_HEADLINE,
            body: env.COMMIT_BODY,
        });
    });
});
