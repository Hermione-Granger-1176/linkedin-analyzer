import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setupDom } from "../../helpers/dom.js";

vi.mock("../../../src/features/cleaning/cleaner.js", () => ({
    LinkedInCleaner: {
        configs: {
            shares: { columns: [{ name: "Title" }, { name: "Link" }], outputName: "Shares.xlsx" },
            comments: { columns: [{ name: "Text" }] },
        },
        process: vi.fn(),
    },
}));

vi.mock("../../../src/platform/persistence/data-cache.js", () => {
    const values = new Map();
    return {
        DataCache: {
            get: vi.fn((key) => values.get(key)),
            set: vi.fn((key, value) => values.set(key, value)),
            subscribe: vi.fn(() => () => {}),
        },
    };
});

vi.mock("../../../src/features/cleaning/excel.js", () => ({
    ExcelGenerator: { download: vi.fn(), generate: vi.fn() },
}));

vi.mock("../../../src/features/cleaning/csv-export.js", () => ({
    buildCleanedCsvBlob: vi.fn(() => new Blob(["csv"])),
    cleanedCsvName: vi.fn((type) => `${type}.csv`),
}));

// The stored upload is decoded by the real reader elsewhere; the parser is
// mocked here, so any readable upload decodes whole to the same placeholder
// text rather than streaming.
vi.mock("../../../src/features/upload/read.js", () => ({
    canStreamFileText: vi.fn(() => false),
    readCsvSource: vi.fn(async () => "csv"),
    streamFileText: vi.fn(),
}));

vi.mock("../../../src/platform/persistence/session.js", () => ({
    Session: { waitForCleanup: vi.fn(() => Promise.resolve()) },
}));

vi.mock("../../../src/platform/persistence/storage.js", () => ({
    Storage: { getAllFiles: vi.fn(), getFile: vi.fn() },
}));

vi.mock("../../../src/platform/observability/sentry.js", () => ({
    captureError: vi.fn(),
}));

vi.mock("../../../src/shared/ui/mascot.js", () => ({
    celebrateDownload: vi.fn(),
}));

let CleanPage;
let CsvExport;
let DataCache;
let ExcelGenerator;
let LinkedInCleaner;
let Storage;
let captureError;
let celebrateDownload;

/** Worker stand-in whose replies each test sends by hand. */
class FakeWorker {
    static instances = [];

    constructor() {
        this.listeners = {};
        this.posted = [];
        this.terminate = vi.fn();
        FakeWorker.instances.push(this);
    }

    addEventListener(type, listener) {
        this.listeners[type] = listener;
    }

    removeEventListener(type) {
        delete this.listeners[type];
    }

    postMessage(message) {
        this.posted.push(message);
    }

    reply(payload) {
        const { requestId } = this.posted[this.posted.length - 1];
        this.listeners.message({ data: { type: "cleaned", requestId, payload } });
    }
}

const PREVIEW_OK = {
    success: true,
    error: null,
    rowCount: 1,
    previewRows: [["Hello", "https://example.com"]],
    blob: null,
};

/** Let pending promise callbacks and timers run. */
function flush() {
    return new Promise((resolve) => setTimeout(resolve, 0));
}

describe("CleanPage", () => {
    beforeEach(async () => {
        setupDom(`
            <div id="cleanEmpty"></div>
            <div id="cleanPanel" hidden></div>
            <div id="cleanerHint"></div>
            <section id="cleanPreviewSection" hidden>
                <table id="cleanPreviewTable">
                    <thead></thead>
                    <tbody></tbody>
                </table>
                <div id="cleanFileInfo"></div>
                <div id="cleanPreviewNote"></div>
            </section>
            <section id="cleanDownloadSection" hidden></section>
            <button id="cleanDownloadBtn"></button>
            <button id="cleanCsvBtn"></button>
            <div id="cleanErrorMessage" hidden><span id="cleanErrorText"></span></div>
            <label><input type="radio" name="cleanFileType" value="shares" checked /></label>
            <label><input type="radio" name="cleanFileType" value="comments" /></label>
            <label><input type="radio" name="cleanFileType" value="messages" /></label>
            <label><input type="radio" name="cleanFileType" value="connections" /></label>
        `);

        vi.resetModules();
        ({ CleanPage } = await import("../../../src/features/cleaning/screen.js"));
        CsvExport = await import("../../../src/features/cleaning/csv-export.js");
        ({ DataCache } = await import("../../../src/platform/persistence/data-cache.js"));
        ({ ExcelGenerator } = await import("../../../src/features/cleaning/excel.js"));
        ({ LinkedInCleaner } = await import("../../../src/features/cleaning/cleaner.js"));
        ({ Storage } = await import("../../../src/platform/persistence/storage.js"));
        ({ captureError } = await import("../../../src/platform/observability/sentry.js"));
        ({ celebrateDownload } = await import("../../../src/shared/ui/mascot.js"));

        DataCache.get.mockReturnValue(null);
        // renderPreview loads the selected upload on demand; the parser is
        // mocked, so the contents are irrelevant as long as the load resolves.
        Storage.getFile.mockResolvedValue({ blob: new Blob(["csv"]) });
        LinkedInCleaner.process.mockReset();
        ExcelGenerator.generate.mockReset();
        ExcelGenerator.generate.mockResolvedValue(new Blob(["xlsx"]));
        ExcelGenerator.download.mockReset();
        CsvExport.buildCleanedCsvBlob.mockClear();
        captureError.mockReset();
        celebrateDownload.mockReset();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        FakeWorker.instances = [];
    });

    it("shows empty state when no files are loaded", async () => {
        Storage.getAllFiles.mockResolvedValue([]);

        await CleanPage.init();

        expect(document.getElementById("cleanEmpty").hidden).toBe(false);
        expect(document.getElementById("cleanPanel").hidden).toBe(true);
        expect(document.getElementById("cleanerHint").textContent).toContain("Upload");
    });

    it("renders preview and download when file parses", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 10 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 2,
            cleanedData: [
                { Title: "Hello", Link: "https://example.com" },
                { Title: "World", Link: "https://example.com/2" },
            ],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanPreviewSection").hidden).toBe(false);
        expect(document.getElementById("cleanDownloadSection").hidden).toBe(false);
        expect(document.getElementById("cleanFileInfo").textContent).toContain("Shares");
        expect(document.querySelector("#cleanPreviewTable tbody").innerHTML).toContain("Hello");
    });

    it("keeps uploaded preview values inert when they contain attribute syntax", async () => {
        const maliciousValue = '" onmouseover="globalThis.previewInjected=true';
        delete globalThis.previewInjected;
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 11 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: maliciousValue, Link: "https://example.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        const cell = document.querySelector("#cleanPreviewTable tbody td");
        cell.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));

        expect(cell.title).toBe(maliciousValue);
        expect(cell.textContent).toBe(maliciousValue);
        expect(cell.hasAttribute("onmouseover")).toBe(false);
        expect(globalThis.previewInjected).toBeUndefined();
    });

    it("shows parse error when cleaning fails", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 12 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: false,
            error: "Bad CSV",
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain("Bad CSV");
        expect(document.getElementById("cleanDownloadSection").hidden).toBe(true);
    });

    it("celebrates once the Excel download has landed", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 2 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "Hello", Link: "https://example.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));
        document.getElementById("cleanDownloadBtn").click();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
        expect(celebrateDownload).toHaveBeenCalledTimes(1);
        expect(celebrateDownload).toHaveBeenCalledWith("xlsx");
    });

    it("reports Excel generation errors", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 2 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "Hello", Link: "https://example.com" }],
        });
        ExcelGenerator.generate.mockRejectedValue(new Error("Failed"));

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));
        document.getElementById("cleanDownloadBtn").click();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        // Only fixed text is shown, never the thrown value.
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Error generating Excel: Unable to parse file.",
        );
        expect(celebrateDownload).not.toHaveBeenCalled();
    });

    describe("with a worker", () => {
        beforeEach(async () => {
            vi.stubGlobal("Worker", FakeWorker);
            Storage.getAllFiles.mockResolvedValue([
                { type: "shares", updatedAt: 6 },
                { type: "comments", updatedAt: 6 },
            ]);
            await CleanPage.init();
            await flush();
        });

        it("ignores a download that a newer one cancelled", async () => {
            FakeWorker.instances[0].reply(PREVIEW_OK);
            await flush();
            document.getElementById("cleanDownloadBtn").click();
            await flush();
            document.getElementById("cleanCsvBtn").click();
            await flush();
            // The Excel request was cancelled and its worker stopped.
            expect(FakeWorker.instances[0].terminate).toHaveBeenCalled();
            FakeWorker.instances[1].reply({ ...PREVIEW_OK, blob: new Blob(["csv"]) });
            await flush();

            expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
            expect(captureError).not.toHaveBeenCalled();
            expect(ExcelGenerator.download).toHaveBeenCalledTimes(1);
            expect(ExcelGenerator.download).toHaveBeenCalledWith(expect.any(Blob), "shares.csv");
        });

        it("keeps a failed download's error off a file type the user moved to", async () => {
            FakeWorker.instances[0].reply(PREVIEW_OK);
            await flush();
            document.getElementById("cleanDownloadBtn").click();
            await flush();
            /** @type {HTMLInputElement} */ (
                document.querySelector('input[name="cleanFileType"][value="comments"]')
            ).checked = true;
            FakeWorker.instances[0].reply({
                ...PREVIEW_OK,
                success: false,
                error: "Unable to parse file.",
            });
            await flush();

            expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
            expect(captureError).not.toHaveBeenCalled();
        });

        it("hides a replaced upload's preview and downloads while the new one loads", async () => {
            FakeWorker.instances[0].reply(PREVIEW_OK);
            await flush();
            expect(document.getElementById("cleanDownloadSection").hidden).toBe(false);

            Storage.getAllFiles.mockResolvedValue([
                { type: "shares", updatedAt: 9 },
                { type: "comments", updatedAt: 6 },
            ]);
            await CleanPage.onRouteChange();
            await flush();

            expect(document.getElementById("cleanPreviewSection").hidden).toBe(true);
            expect(document.getElementById("cleanDownloadSection").hidden).toBe(true);
            FakeWorker.instances[0].reply(PREVIEW_OK);
            await flush();
            expect(document.getElementById("cleanDownloadSection").hidden).toBe(false);
        });

        it("drops a download whose read finishes after the user picked another file type", async () => {
            FakeWorker.instances[0].reply(PREVIEW_OK);
            await flush();
            let finishRead;
            Storage.getFile.mockImplementationOnce(
                () => new Promise((resolve) => (finishRead = resolve)),
            );
            document.getElementById("cleanDownloadBtn").click();
            await flush();
            const comments = /** @type {HTMLInputElement} */ (
                document.querySelector('input[name="cleanFileType"][value="comments"]')
            );
            comments.checked = true;
            comments.dispatchEvent(new Event("change"));
            await flush();
            const posted = FakeWorker.instances[0].posted.length;

            finishRead({ blob: new Blob(["csv"]) });
            await flush();

            // The Comments preview keeps its worker, and the late download posts nothing.
            expect(FakeWorker.instances[0].terminate).not.toHaveBeenCalled();
            expect(FakeWorker.instances[0].posted).toHaveLength(posted);
            expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
        });

        it("leaves the screen alone when stored data is cleared mid-preview", async () => {
            // The latest subscription belongs to this test's client.
            const listener = DataCache.subscribe.mock.calls.at(-1)[0];
            listener({ type: "storageCleared" });
            await flush();

            expect(FakeWorker.instances[0].terminate).toHaveBeenCalled();
            expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
            expect(document.getElementById("cleanPreviewSection").hidden).toBe(true);
        });
    });

    it("refuses an Excel file over the export limit and points to CSV", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", updatedAt: 3 }]);
        // Only the stored upload's size decides the limit.
        Storage.getFile.mockResolvedValue({ blob: { size: 10 * 1024 * 1024 + 1 } });
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "Hello", Link: "https://example.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));
        document.getElementById("cleanDownloadBtn").click();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(ExcelGenerator.generate).not.toHaveBeenCalled();
        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "over 10 MB, too large to build an Excel file",
        );
        expect(captureError).not.toHaveBeenCalled();
    });

    it("downloads the cleaned rows as CSV and celebrates", async () => {
        const cleanedData = [{ Title: "Hello", Link: "https://example.com" }];
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", updatedAt: 4 }]);
        LinkedInCleaner.process.mockReturnValue({ success: true, rowCount: 1, cleanedData });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));
        document.getElementById("cleanCsvBtn").click();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(CsvExport.buildCleanedCsvBlob).toHaveBeenCalledWith(cleanedData, "shares");
        expect(ExcelGenerator.download).toHaveBeenCalledWith(expect.any(Blob), "shares.csv");
        expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
        expect(celebrateDownload).toHaveBeenCalledTimes(1);
        expect(celebrateDownload).toHaveBeenCalledWith("csv");
    });

    it("reports CSV generation errors", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", updatedAt: 5 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "Hello", Link: "https://example.com" }],
        });
        CsvExport.buildCleanedCsvBlob.mockImplementationOnce(() => {
            throw new Error("boom");
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));
        document.getElementById("cleanCsvBtn").click();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Error generating CSV",
        );
        expect(captureError).toHaveBeenCalledWith(expect.any(Error), {
            module: "clean",
            operation: "csv-generate",
            fileType: "shares",
        });
        expect(celebrateDownload).not.toHaveBeenCalled();
    });

    it("shows an error when a CSV download is attempted with no cached data", async () => {
        Storage.getAllFiles.mockResolvedValue([]);

        await CleanPage.init();
        document.getElementById("cleanCsvBtn").click();

        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "No data to download",
        );
        expect(CsvExport.buildCleanedCsvBlob).not.toHaveBeenCalled();
    });

    it("shows an error when download is attempted with no cached data", async () => {
        // Load no files so cache[type] remains null
        Storage.getAllFiles.mockResolvedValue([]);

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        // Clicking download when there is no cached result triggers an error state.
        document.getElementById("cleanDownloadBtn").click();

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "No data to download",
        );
    });

    it("uses cached result on a second route change without re-processing", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 5 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "Cached", Link: "https://example.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        const callCountAfterInit = LinkedInCleaner.process.mock.calls.length;

        // A second route change reuses the cached parse when the file timestamp is unchanged.
        await CleanPage.onRouteChange();
        await new Promise((resolve) => setTimeout(resolve, 0));

        // process() should not be called again because updatedAt has not changed.
        expect(LinkedInCleaner.process.mock.calls.length).toBe(callCountAfterInit);
    });

    it('shows the "many files" hint when 2-3 files are loaded', async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", text: "csv", updatedAt: 1 },
            { type: "comments", text: "csv", updatedAt: 2 },
        ]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "T", Link: "L" }],
        });

        await CleanPage.init();

        const hint = document.getElementById("cleanerHint").textContent;
        expect(hint).toContain("2 files loaded");
    });

    it('shows the "single file" hint when exactly 1 file is loaded', async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 1 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "T", Link: "L" }],
        });

        await CleanPage.init();

        const hint = document.getElementById("cleanerHint").textContent;
        expect(hint).toContain("Only one file");
    });

    it("onRouteChange calls init when not yet initialized", async () => {
        Storage.getAllFiles.mockResolvedValue([]);

        // onRouteChange before init(), should call init internally
        await CleanPage.onRouteChange();

        expect(document.getElementById("cleanEmpty").hidden).toBe(false);
    });

    it("returns early on a second init call without reinitializing", async () => {
        Storage.getAllFiles.mockResolvedValue([]);

        await CleanPage.init();
        const firstCallCount = Storage.getAllFiles.mock.calls.length;

        // A second init should be a no-op.
        await CleanPage.init();
        expect(Storage.getAllFiles.mock.calls.length).toBe(firstCallCount);
    });

    it("falls back to the first loaded type when the selected type has no file", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "comments", text: "csv", updatedAt: 1 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Text: "Hi" }],
        });

        // The default radio selection has no file, so the first loaded type should take over.
        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        // The preview should render with the fallback file type and update the selected radio.
        expect(document.getElementById("cleanPreviewSection").hidden).toBe(false);
        expect(document.getElementById("cleanFileInfo").textContent).toContain("Comments");
        expect(document.querySelector('input[value="comments"]').checked).toBe(true);
    });

    it('shows the "all files" hint when all 4 file types are loaded', async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", text: "csv", updatedAt: 1 },
            { type: "comments", text: "csv", updatedAt: 2 },
            { type: "messages", text: "csv", updatedAt: 3 },
            { type: "connections", text: "csv", updatedAt: 4 },
        ]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "T", Link: "L" }],
        });

        await CleanPage.init();

        const hint = document.getElementById("cleanerHint").textContent;
        expect(hint).toContain("All files loaded");
    });

    it("uses cached files from DataCache when available", async () => {
        const files = [{ type: "shares", text: "csv", updatedAt: 1 }];
        DataCache.get.mockImplementation((key) => (key === "storage:files" ? files : null));
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "T", Link: "L" }],
        });

        const callsBefore = Storage.getAllFiles.mock.calls.length;
        await CleanPage.init();

        // Storage.getAllFiles should not be called when DataCache already has the data.
        expect(Storage.getAllFiles.mock.calls.length).toBe(callsBefore);
    });

    it('shows "Showing all N rows" when row count is within the preview limit', async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 1 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 3,
            cleanedData: [
                { Title: "A", Link: "https://a.com" },
                { Title: "B", Link: "https://b.com" },
                { Title: "C", Link: "https://c.com" },
            ],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        const note = document.getElementById("cleanPreviewNote").textContent;
        expect(note).toBe("Showing all 3 rows");
    });

    it('uses singular "row" in preview text for one row', async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 1 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "A", Link: "https://a.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanFileInfo").textContent).toBe("Shares - 1 row");
        expect(document.getElementById("cleanPreviewNote").textContent).toBe("Showing all 1 row");
    });

    it("truncates long cell values in the preview table", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 99 }]);
        // Use a value that clearly exceeds the preview cell limit.
        const longText = "A".repeat(200);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: longText, Link: "https://example.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        const tbody = document.querySelector("#cleanPreviewTable tbody");
        // The cell text content (not title attribute) must be truncated
        const cellText = tbody.querySelector("td").textContent;
        expect(cellText.length).toBeLessThan(longText.length);
        expect(cellText).toContain("...");
    });

    it("shows load error state when storage read fails", async () => {
        Storage.getAllFiles.mockRejectedValue(new Error("idb-failed"));

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to load saved files",
        );
        expect(captureError).toHaveBeenCalled();
    });

    it("shows parse error state when cleaner throws unexpectedly", async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", text: "csv", updatedAt: 10, name: "Shares.csv" },
        ]);
        LinkedInCleaner.process.mockImplementation(() => {
            throw new Error("cleaner-crashed");
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to parse file",
        );
        expect(captureError).toHaveBeenCalled();
    });

    it("shows load error state when the on-demand text read fails", async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", updatedAt: 10, rowCount: 1, name: "Shares.csv" },
        ]);
        // The metadata loads, but loading the selected file's text for preview fails.
        Storage.getFile.mockRejectedValue(new Error("idb-read-failed"));

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to load file",
        );
        expect(LinkedInCleaner.process).not.toHaveBeenCalled();
        expect(captureError).toHaveBeenCalled();
    });

    it("shows load error state when the stored text record is missing", async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", updatedAt: 10, rowCount: 1, name: "Shares.csv" },
        ]);
        // Metadata is present, but the on-demand text load resolves without a
        // text record (cleared in another tab / degraded persistence).
        Storage.getFile.mockResolvedValue({ type: "shares" });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to load file",
        );
        expect(LinkedInCleaner.process).not.toHaveBeenCalled();
        expect(captureError).toHaveBeenCalled();
    });

    it("abandons a stale preview render when the selection changes mid-load", async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", updatedAt: 10, rowCount: 1, name: "Shares.csv" },
            { type: "comments", updatedAt: 20, rowCount: 1, name: "Comments.csv" },
        ]);
        // Hold the on-demand text load open so we can switch the selection
        // before it resolves, simulating an out-of-order UI update.
        let resolveText;
        Storage.getFile.mockReturnValue(
            new Promise((resolve) => {
                resolveText = resolve;
            }),
        );

        await CleanPage.init();

        // The user switches from the (checked) shares radio to comments while
        // the shares text is still loading.
        document.querySelector('input[value="shares"]').checked = false;
        document.querySelector('input[value="comments"]').checked = true;

        resolveText({ blob: new Blob(["csv"]) });
        await new Promise((resolve) => setTimeout(resolve, 0));

        // The stale shares render must bail after the await instead of parsing.
        expect(LinkedInCleaner.process).not.toHaveBeenCalled();
    });

    it("drops a stale load failure instead of replacing the newer selection", async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", updatedAt: 10, rowCount: 1, name: "Shares.csv" },
            { type: "comments", updatedAt: 20, rowCount: 1, name: "Comments.csv" },
        ]);
        let rejectLoad;
        Storage.getFile.mockReturnValue(
            new Promise((_resolve, reject) => {
                rejectLoad = reject;
            }),
        );

        await CleanPage.init();

        document.querySelector('input[value="shares"]').checked = false;
        document.querySelector('input[value="comments"]').checked = true;

        rejectLoad(new Error("read failed"));
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(true);
        expect(captureError).not.toHaveBeenCalled();
    });

    it("defaults a missing updatedAt to 0 when caching the parse", async () => {
        // No updatedAt on the metadata exercises the `file.updatedAt || 0` fallback.
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv" }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "A", Link: "https://a.com" }],
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanPreviewSection").hidden).toBe(false);
    });

    it("renders the preview when no radio is checked", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 3 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "A", Link: "https://a.com" }],
        });

        // Clear the default selection so updateView sees no checked input.
        document.querySelector('input[value="shares"]').checked = false;

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanPreviewSection").hidden).toBe(false);
    });

    it("reports a load failure even when the file metadata has no name", async () => {
        // Missing name exercises the `file.name || null` fallback in the load path.
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", updatedAt: 10, rowCount: 1 }]);
        Storage.getFile.mockResolvedValue({ type: "shares" });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to load file",
        );
        expect(captureError).toHaveBeenCalledWith(
            expect.any(Error),
            expect.objectContaining({ fileName: null }),
        );
    });

    it("reports a parse crash even when the file metadata has no name", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", updatedAt: 10, rowCount: 1 }]);
        LinkedInCleaner.process.mockImplementation(() => {
            throw new Error("boom");
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to parse file",
        );
        expect(captureError).toHaveBeenCalledWith(
            expect.any(Error),
            expect.objectContaining({ fileName: null }),
        );
    });

    it("falls back to a generic message when a parse failure carries no error text", async () => {
        Storage.getAllFiles.mockResolvedValue([
            { type: "shares", text: "csv", updatedAt: 4, name: "S.csv" },
        ]);
        LinkedInCleaner.process.mockReturnValue({ success: false });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorText").textContent).toContain(
            "Unable to parse file",
        );
    });

    it("shows a truncated-count note when the row count exceeds the preview limit", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 1 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 9,
            cleanedData: Array.from({ length: 9 }, (_, i) => ({
                Title: `T${i}`,
                Link: "https://x.com",
            })),
        });

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanPreviewNote").textContent).toBe(
            "Showing first 5 of 9 rows",
        );
    });

    it("falls back to a generic Excel error message when none is provided", async () => {
        Storage.getAllFiles.mockResolvedValue([{ type: "shares", text: "csv", updatedAt: 2 }]);
        LinkedInCleaner.process.mockReturnValue({
            success: true,
            rowCount: 1,
            cleanedData: [{ Title: "Hello", Link: "https://example.com" }],
        });
        ExcelGenerator.generate.mockResolvedValue(null);

        await CleanPage.init();
        await new Promise((resolve) => setTimeout(resolve, 0));
        document.getElementById("cleanDownloadBtn").click();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(document.getElementById("cleanErrorMessage").hidden).toBe(false);
        expect(document.getElementById("cleanErrorText").textContent).toContain("Try again.");
        expect(captureError).toHaveBeenCalled();
    });
});
