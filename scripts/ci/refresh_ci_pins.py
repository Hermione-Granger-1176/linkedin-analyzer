#!/usr/bin/env python3
"""Refresh external CI tool and runtime pins that Dependabot cannot couple.

Takes no Playwright or pre-commit-hooks release that is younger than ``COOLDOWN``, and
never moves either one back. The wait does not cover a later rebuild of the Playwright
image under the same tag.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.request import Request, urlopen

from scripts.ci import refresh_action_shas
from scripts.ci.refresh_action_shas import retry
from scripts.ci.workflow_helpers import append_github_output

if TYPE_CHECKING:
    from collections.abc import Iterable

REPO_ROOT = Path()
MAKEFILE_PATH = REPO_ROOT / "Makefile"
PACKAGE_LOCK_PATH = REPO_ROOT / "package-lock.json"
PRE_COMMIT_PATH = REPO_ROOT / ".pre-commit-config.yaml"
COOLDOWN = timedelta(days=7)

PLAYWRIGHT_IMAGE_PATTERN = re.compile(
    r"(?m)^PLAYWRIGHT_CI_IMAGE := "
    r"mcr\.microsoft\.com/playwright:v[^-\s]+-noble@sha256:([0-9a-f]{7})[0-9a-f]{57}$"
)
PRE_COMMIT_HOOKS_PATTERN = re.compile(
    r"(?m)(^\s*-\s+repo:\s+https://github\.com/pre-commit/pre-commit-hooks\s*$"
    r".*?^\s+rev:\s*)(\S+)",
    re.DOTALL,
)
SEMVER_PATTERN = re.compile(r"v?([0-9]+\.[0-9]+\.[0-9]+)")
DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


def newest_version(current: str, releases: Iterable[tuple[str, str]], *, before: datetime) -> str:
    """Return the newest stable version published before a time, or the current one if newer.

    Each release is a version or tag with its publication time.
    """
    settled = [
        match.group(1)
        for version, published in releases
        if (match := SEMVER_PATTERN.fullmatch(version))
        and datetime.fromisoformat(published) < before
    ]
    return max([current, *settled], key=lambda version: [int(part) for part in version.split(".")])


def github_releases(repo: str, *, token: str, timeout: float = 15) -> list[tuple[str, str]]:
    """Return the tag and publication time of a repository's recent stable releases."""
    request = Request(
        f"https://api.github.com/repos/{repo}/releases",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        releases = json.load(response)
    return [
        (release["tag_name"], release["published_at"])
        for release in releases
        if not release["draft"] and not release["prerelease"]
    ]


def npm_releases(package: str, *, timeout: float = 15) -> list[tuple[str, str]]:
    """Return each version of an npm package that is not deprecated, with its publication time.

    npm keeps the time of a withdrawn version, which is missing from ``versions``.
    """
    with urlopen(f"https://registry.npmjs.org/{package}", timeout=timeout) as response:
        payload = json.load(response)
    return [
        (version, payload["time"][version])
        for version, manifest in payload["versions"].items()
        if not manifest.get("deprecated")
    ]


def locked_playwright_version(path: Path) -> str:
    """Read the exact installed Playwright test version from package-lock.json."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    version = payload.get("packages", {}).get("node_modules/@playwright/test", {}).get("version")
    if not isinstance(version, str) or SEMVER_PATTERN.fullmatch(version) is None:
        raise ValueError("package-lock.json has no exact @playwright/test semantic version")
    return version


def registry_digest(image: str, *, timeout: float = 15) -> str:
    """Resolve an MCR Playwright tag to its immutable OCI manifest digest."""
    prefix = "mcr.microsoft.com/playwright:"
    if not image.startswith(prefix) or not image.removeprefix(prefix):
        raise ValueError(f"Unsupported Playwright image reference: {image}")
    tag = image.removeprefix(prefix)
    request = Request(
        f"https://mcr.microsoft.com/v2/playwright/manifests/{tag}",
        method="HEAD",
        headers={
            "Accept": (
                "application/vnd.oci.image.index.v1+json, "
                "application/vnd.docker.distribution.manifest.list.v2+json"
            )
        },
    )
    with urlopen(request, timeout=timeout) as response:
        digest = response.headers.get("Docker-Content-Digest")
    if not isinstance(digest, str) or DIGEST_PATTERN.fullmatch(digest) is None:
        raise ValueError(f"MCR returned an invalid digest for {image}")
    return digest


def replace_one(path: Path, pattern: re.Pattern[str], replacement: str, *, label: str) -> bool:
    """Replace one required pin and report whether the file changed."""
    text = path.read_text(encoding="utf-8")
    new_text, count = pattern.subn(replacement, text)
    if count != 1:
        raise ValueError(f"Expected exactly one {label} in {path}, found {count}")
    if new_text == text:
        return False
    path.write_text(new_text, encoding="utf-8")
    return True


def refresh_project_pins(
    *,
    pre_commit_hooks_version: str,
    playwright_version: str,
    playwright_digest: str,
) -> list[Path]:
    """Refresh every non-Dependabot pin owned by the project."""
    changed: list[Path] = []
    if replace_one(
        PRE_COMMIT_PATH,
        PRE_COMMIT_HOOKS_PATTERN,
        rf"\g<1>v{pre_commit_hooks_version}",
        label="pre-commit-hooks revision",
    ):
        changed.append(PRE_COMMIT_PATH)

    image = f"mcr.microsoft.com/playwright:v{playwright_version}-noble@{playwright_digest}"
    if replace_one(
        MAKEFILE_PATH,
        PLAYWRIGHT_IMAGE_PATTERN,
        f"PLAYWRIGHT_CI_IMAGE := {image}",
        label="Playwright CI image pin",
    ):
        changed.append(MAKEFILE_PATH)
    return changed


def installed_versions() -> dict[str, str]:
    """Return the version of each dependency that this script updates.

    An image has the start of its digest, in backquotes as Dependabot writes one.
    """
    hooks = PRE_COMMIT_HOOKS_PATTERN.search(PRE_COMMIT_PATH.read_text(encoding="utf-8"))
    image = PLAYWRIGHT_IMAGE_PATTERN.search(MAKEFILE_PATH.read_text(encoding="utf-8"))
    if hooks is None or image is None:
        raise ValueError("No pre-commit-hooks revision or no Playwright CI image to refresh")
    return {
        "@playwright/test": locked_playwright_version(PACKAGE_LOCK_PATH),
        "playwright-image": f"`{image.group(1)}`",
        "pre-commit-hooks": hooks.group(2).removeprefix("v"),
    }


def report_updates(before: dict[str, str], after: dict[str, str]) -> None:
    """Output the version changes for the commit message, in Dependabot's wording.

    ``scripts/ci/dependency_merge.py`` reads these lines. It leaves a pull request without
    them open.
    """
    updates = [
        f"Updates `{name}` from {before[name]} to {after[name]}"
        for name in before
        if before[name] != after[name]
    ]
    append_github_output(["updates<<END_OF_UPDATES", *updates, "END_OF_UPDATES"])


def main(argv: list[str] | None = None) -> int:
    """Refresh GitHub Action refs and project-owned CI pins."""
    parser = argparse.ArgumentParser(description="Refresh CI pins that Dependabot cannot couple")
    parser.add_argument("--npm", default="npm", help="npm executable")
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN")
    if not token:
        print("GH_TOKEN is required", file=sys.stderr)
        return 1

    before = installed_versions()
    cutoff = datetime.now(UTC) - COOLDOWN
    playwright_version = newest_version(
        before["@playwright/test"], retry(lambda: npm_releases("@playwright/test")), before=cutoff
    )
    hooks_version = newest_version(
        before["pre-commit-hooks"],
        retry(lambda: github_releases("pre-commit/pre-commit-hooks", token=token)),
        before=cutoff,
    )
    package = f"@playwright/test@{playwright_version}"
    subprocess.run([args.npm, "install", "--package-lock-only", "--save-dev", package], check=True)

    resolve_action = refresh_action_shas.make_resolver(
        lambda repo, ref: refresh_action_shas.github_fetch(repo, ref, token=token)
    )
    pinned = refresh_action_shas.refresh_files(refresh_action_shas.WORKFLOW_ROOTS, resolve_action)

    playwright_image = f"mcr.microsoft.com/playwright:v{playwright_version}-noble"
    refreshed = refresh_project_pins(
        pre_commit_hooks_version=hooks_version,
        playwright_version=playwright_version,
        playwright_digest=retry(lambda: registry_digest(playwright_image)),
    )

    for path in sorted({*pinned, *refreshed}):
        print(f"Updated {path}")
    if not pinned:
        report_updates(before, installed_versions())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
