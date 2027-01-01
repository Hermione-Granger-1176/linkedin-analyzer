# Architecture decision records

These records preserve the reasoning behind choices that affect the repository's architecture, privacy boundary, dependency policy, and release process. They are historical records. Update the current product, development, or operations guide when a decision changes user or maintainer behavior.

## Records

- [ADR-001: npm overrides for transitive dependency gaps](001-npm-overrides-for-transitive-dependency-gaps.md)
- [ADR-002: No-framework hash-routed SPA](002-no-framework-hash-routed-spa.md)
- [ADR-003: IndexedDB storage with session TTL and in-memory fallback](003-indexeddb-storage-with-session-ttl.md)
- [ADR-004: Opt-in-only telemetry with layered PII scrubbing](004-opt-in-telemetry-with-pii-scrubbing.md)
- [ADR-005: Dual-runtime cleaner with parity fixtures](005-dual-runtime-cleaner-with-parity-fixtures.md)
- [ADR-006: hatch-vcs tag-driven versioning and CI-gated trusted publishing](006-hatch-vcs-versioning-and-gated-publishing.md)
- [ADR-007: npm override for the unpatched brace-expansion 2.x line](007-brace-expansion-override-for-unpatched-2x-line.md)
- [ADR-008: jsPDF for the Save as PDF export](008-jspdf-for-the-save-as-pdf-export.md)
- [ADR-009: Device tiers for effects](009-device-tiers-for-effects.md)
- [ADR-010: Stream uploads and store original files](010-stream-uploads-and-store-original-files.md)
- [ADR-011: Svelte for screen views](011-svelte-for-screen-views.md)
- [ADR-012: Try GraphQL first and fall back to REST for local GitHub tooling](012-graphql-first-rest-fallback.md)
- [ADR-013: npm override for patched minimatch](013-minimatch-override.md)
- [ADR-014: Noise-controlled benchmark gate in CI](014-noise-controlled-benchmark-gate.md)
- [ADR-015: Large-export investigation, October 2026](015-large-export-investigation.md)
- [ADR-016: npm override for minimatch under archiver-node](016-minimatch-override-under-archiver-node.md)
- [ADR-017: Patch for the Sentry upload filter under glob 15](017-sentry-glob-15-patch.md)
- [ADR-018: One schedule and stricter checks for dependency pull requests](018-dependency-pull-request-schedule.md)
- [ADR-019: Dependency pull requests merge themselves](019-self-merging-dependency-pull-requests.md)

When adding a record, use the next number, keep the file name descriptive, and link it from this page. Use the existing sections for context, decision, consequences, and validation when they apply.
