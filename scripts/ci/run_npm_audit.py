#!/usr/bin/env python3
"""Run a policy-driven npm dependency security audit.

This module applies reviewed exceptions to ``npm audit --json`` results.
Exceptions expire on their ``review_by`` date. An exception restricted to
unfixed findings stops applying when a fix becomes available. Unused exceptions
produce errors so obsolete entries cannot remain unnoticed.

The wrapper reads JSON findings and applies the severity threshold itself, rather
than using npm's exit code. Every severity is checked by default. ``--audit-level``
narrows a local run. ``--findings-json`` lists what npm reports without judging it.

Exceptions live under ``npm_vulnerability_exceptions`` in
``config/security_audit.json`` and share the schema of the Python entries.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import date

from scripts.ci.security_audit_policy import (
    NPM_EXCEPTIONS_KEY,
    VulnerabilityExceptionEntry,
    exception_error,
    load_security_audit_exceptions,
    print_audit_report,
    unused_exception_errors,
)

_GHSA_PATTERN = re.compile(r"GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}", re.IGNORECASE)

# npm's severity ladder, weakest first. Parsing rejects unknown or absent
# severities, while _is_gated still treats an unexpected value as gated.
SEVERITY_ORDER = ("info", "low", "moderate", "high", "critical")
DEFAULT_AUDIT_LEVEL = SEVERITY_ORDER[0]
EVALUATION_ERROR_EXIT = 2


def _is_gated(severity: str, audit_level: str) -> bool:
    """Return whether one advisory severity is at or above the audit level."""
    if severity not in SEVERITY_ORDER:
        return True
    return SEVERITY_ORDER.index(severity) >= SEVERITY_ORDER.index(audit_level)


@dataclass(frozen=True)
class NpmVulnerabilityFinding:
    """One advisory reported by ``npm audit`` for a package.

    ``nodes`` holds the install paths of the affected copies. npm reports them for
    the package, not for each advisory.
    """

    advisory_id: str
    aliases: tuple[str, ...]
    package: str
    severity: str
    fix_available: bool
    nodes: tuple[str, ...] = ()

    @property
    def all_ids(self) -> tuple[str, ...]:
        """Return the primary advisory id plus any aliases."""
        return (self.advisory_id, *self.aliases)


def _advisory_ids(via: dict[str, object]) -> tuple[str, tuple[str, ...]]:
    """Return the primary advisory id and aliases for one ``via`` advisory.

    npm identifies advisories by a numeric ``source`` id and a GitHub advisory
    ``url``. The GHSA id is the primary id when present. The numeric source id is
    kept as an alias, so either form matches a reviewed exception.
    """
    url_value = via.get("url", "")
    if not isinstance(url_value, str):
        raise ValueError("npm audit advisory 'url' must be a string")
    url = url_value
    ghsa_match = _GHSA_PATTERN.search(url)
    ghsa = ghsa_match.group(0).upper() if ghsa_match else ""

    source_id = ""
    if "source" in via:
        source = via["source"]
        if not isinstance(source, int) or isinstance(source, bool) or source < 0:
            raise ValueError("npm audit advisory 'source' must be a non-negative integer")
        source_id = str(source)

    if ghsa:
        aliases = (source_id,) if source_id else ()
        return ghsa, aliases
    return source_id, ()


def _parse_advisory(
    via: object, *, package: str, fix_available: bool, nodes: tuple[str, ...] = ()
) -> NpmVulnerabilityFinding | None:
    """Parse one ``via`` entry into a finding, or None for a package reference."""
    # ``via`` items are either advisory objects or bare package-name strings
    # that point at another vulnerable dependency.
    if isinstance(via, str) and via.strip():
        return None
    if not isinstance(via, dict):
        raise ValueError(
            f"npm audit 'via' entries must be advisory objects or package names: {package}"
        )

    advisory_id, aliases = _advisory_ids(via)
    if not advisory_id:
        raise ValueError(
            f"npm audit advisory is missing both a GHSA url and a numeric source id: {package}"
        )
    severity = via.get("severity")
    if not isinstance(severity, str) or severity not in SEVERITY_ORDER:
        raise ValueError(f"npm audit advisory has an invalid severity for package: {package}")
    return NpmVulnerabilityFinding(
        advisory_id=advisory_id,
        aliases=aliases,
        package=package,
        severity=severity,
        fix_available=fix_available,
        nodes=nodes,
    )


def _fix_is_available(value: object, *, package: str) -> bool:
    """Validate npm fix metadata and return whether a fix is available."""
    if isinstance(value, bool):
        return value
    if not isinstance(value, dict):
        raise ValueError(f"npm audit 'fixAvailable' must be a boolean or object: {package}")

    for field in ("name", "version"):
        field_value = value.get(field)
        if not isinstance(field_value, str) or not field_value.strip():
            raise ValueError(
                "npm audit 'fixAvailable' object must include non-empty "
                f"name and version strings: {package}"
            )

    is_major = value.get("isSemVerMajor")
    if is_major is not None and not isinstance(is_major, bool):
        raise ValueError(f"npm audit 'fixAvailable.isSemVerMajor' must be a boolean: {package}")
    return True


def _parse_npm_audit(payload: dict[str, object]) -> tuple[NpmVulnerabilityFinding, ...]:
    """Parse ``npm audit --json`` output into vulnerability findings."""
    # A missing ``vulnerabilities`` object or ``fixAvailable`` value is an error.
    vulnerabilities = payload.get("vulnerabilities")
    if not isinstance(vulnerabilities, dict):
        raise ValueError("npm audit 'vulnerabilities' must be an object")

    findings: list[NpmVulnerabilityFinding] = []
    for name, node in vulnerabilities.items():
        if not isinstance(node, dict):
            raise ValueError(f"npm audit vulnerability entries must be objects: {name}")

        # A missing or empty ``via`` is an error.
        via = node.get("via")
        if not isinstance(via, list) or not via:
            raise ValueError(f"npm audit 'via' must be a non-empty list: {name}")

        # ``fixAvailable`` is False, True, or an object describing the fix.
        if "fixAvailable" not in node:
            raise ValueError(f"npm audit vulnerability is missing 'fixAvailable': {name}")
        fix_value = node["fixAvailable"]
        fix_available = _fix_is_available(fix_value, package=str(name))
        package_value = node.get("name", name)
        if not isinstance(package_value, str) or not package_value.strip():
            raise ValueError(f"npm audit vulnerability has an invalid package name: {name}")
        package = package_value.strip()
        node_paths = node.get("nodes")
        nodes = tuple(map(str, node_paths)) if isinstance(node_paths, list) else ()
        for entry in via:
            finding = _parse_advisory(
                entry, package=package, fix_available=fix_available, nodes=nodes
            )
            if finding is not None:
                findings.append(finding)

    return tuple(findings)


def _execute_npm_audit(npm_command: str) -> subprocess.CompletedProcess[str]:
    """Run ``npm audit --json`` and return its completed process.

    ``npm_command`` is a shell-style command string, so an override may carry
    flags (for example ``npm --silent``). It is split with :func:`shlex.split`
    before the ``audit --json`` arguments are appended.
    """
    npm_parts = shlex.split(npm_command)
    if not npm_parts:
        raise ValueError("npm command must not be empty")
    command = [*npm_parts, "audit", "--json"]
    try:
        return subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("npm audit timed out after 120 seconds") from exc
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"npm executable not found: {npm_command}. Install Node.js to run the audit."
        ) from exc


def _audit_payload(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    """Return the JSON object from ``npm audit``, or raise when it reports an error."""
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        stderr = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise RuntimeError(f"npm audit returned invalid JSON: {stderr}") from exc

    if not isinstance(payload, dict):
        raise ValueError("npm audit JSON must be an object")

    error = payload.get("error")
    if error is not None:
        summary_value = error.get("summary") if isinstance(error, dict) else error
        summary = (
            summary_value.strip()
            if isinstance(summary_value, str) and summary_value.strip()
            else "unknown error"
        )
        raise RuntimeError(f"npm audit reported an error: {summary}")
    return payload


def _run_npm_audit(npm_command: str = "npm") -> tuple[NpmVulnerabilityFinding, ...]:
    """Run ``npm audit --json`` and return parsed vulnerability findings.

    A non-zero exit whose report names no advisory is an error.
    """
    result = _execute_npm_audit(npm_command)
    findings = _parse_npm_audit(_audit_payload(result))
    if result.returncode != 0 and not findings:
        raise RuntimeError(
            f"npm audit exited with status {result.returncode} but reported no advisories"
        )
    return findings


def _matches_exception(
    exception: VulnerabilityExceptionEntry, finding: NpmVulnerabilityFinding
) -> bool:
    """Return whether a reviewed exception matches one npm finding.

    Advisory ids compare case-insensitively.
    """
    finding_ids = {advisory_id.upper() for advisory_id in finding.all_ids}
    return (
        exception.package.lower() == finding.package.lower()
        and exception.vulnerability_id.upper() in finding_ids
    )


def _finding_exception_error(
    finding: NpmVulnerabilityFinding,
    matching: tuple[VulnerabilityExceptionEntry, ...],
    today: date,
) -> str | None:
    """Return why the exceptions matching one finding cannot apply, or None."""
    error = exception_error(
        ecosystem="npm",
        package=finding.package,
        advisory_id=finding.advisory_id,
        matching=matching,
        today=today,
    )
    if error is not None:
        return error
    if matching and matching[0].ignore_only_without_fix and finding.fix_available:
        return (
            "npm vulnerability exception must be removed because a fix "
            "is available: "
            f"{finding.package} {finding.advisory_id}"
        )
    return None


def _audit_npm_dependencies(
    *,
    today: date,
    exceptions: tuple[VulnerabilityExceptionEntry, ...],
    findings: tuple[NpmVulnerabilityFinding, ...],
    audit_level: str = DEFAULT_AUDIT_LEVEL,
) -> tuple[
    tuple[tuple[NpmVulnerabilityFinding, VulnerabilityExceptionEntry], ...],
    tuple[str, ...],
]:
    """Run policy checks over npm audit findings and reviewed exceptions."""
    ignored: list[tuple[NpmVulnerabilityFinding, VulnerabilityExceptionEntry]] = []
    errors: list[str] = []
    matched_exception_keys: set[tuple[str, str]] = set()

    for finding in findings:
        matching = tuple(entry for entry in exceptions if _matches_exception(entry, finding))
        matched_exception_keys.update(entry.key for entry in matching)

        # An exception that cannot apply is an error even for a finding below the
        # audit level.
        error = _finding_exception_error(finding, matching, today)
        if error is not None:
            errors.append(error)
            continue

        if not _is_gated(finding.severity, audit_level):
            continue

        if not matching:
            errors.append(
                "Unreviewed npm vulnerability: "
                f"{finding.package} {finding.severity} {finding.advisory_id}"
            )
            continue

        ignored.append((finding, matching[0]))

    errors.extend(unused_exception_errors("npm", exceptions, matched_exception_keys))
    return tuple(ignored), tuple(errors)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Run the npm dependency security audit")
    parser.add_argument(
        "--npm",
        default="npm",
        help=(
            "npm command to invoke, split with shlex so an override may carry "
            "flags such as 'npm --silent' (defaults to 'npm')"
        ),
    )
    parser.add_argument(
        "--audit-level",
        default=DEFAULT_AUDIT_LEVEL,
        choices=SEVERITY_ORDER,
        help=(
            "Lowest advisory severity that fails the audit, mirroring "
            f"`npm audit --audit-level` (defaults to '{DEFAULT_AUDIT_LEVEL}')"
        ),
    )
    parser.add_argument(
        "--findings-json",
        action="store_true",
        help=(
            "Print every advisory with its affected install paths as JSON and exit 0, "
            "without applying exceptions or the audit level"
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the policy-driven npm security audit.

    Returns 0 when the audit passes or ``--findings-json`` lists the findings,
    1 when the policy rejects them, and ``EVALUATION_ERROR_EXIT`` when the config,
    npm, or its report cannot be evaluated.
    """
    args = _parse_args(argv)
    try:
        exceptions = load_security_audit_exceptions(config_key=NPM_EXCEPTIONS_KEY)
        findings = _run_npm_audit(args.npm)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"npm dependency audit could not be evaluated: {exc}", file=sys.stderr)
        return EVALUATION_ERROR_EXIT

    if args.findings_json:
        paths = {
            f"{finding.package} {finding.severity} {finding.advisory_id}": finding.nodes
            for finding in findings
        }
        print(json.dumps(paths))
        return 0

    ignored, errors = _audit_npm_dependencies(
        today=date.today(),
        exceptions=exceptions,
        findings=findings,
        audit_level=args.audit_level,
    )

    return print_audit_report(
        "npm",
        [
            (f"{finding.package} {finding.severity} {finding.advisory_id}", exception)
            for finding, exception in ignored
        ],
        errors,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
