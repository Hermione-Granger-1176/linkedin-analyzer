from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path
from urllib.request import Request

import pytest
from scripts.ci import dependency_merge
from scripts.ci import refresh_ci_pins as pins

DIGEST = f"sha256:{'a' * 64}"


class Response(io.BytesIO):
    """Minimal context-managed HTTP response with headers."""

    def __init__(self, payload: object = None, *, digest: str | None = None) -> None:
        super().__init__(json.dumps(payload).encode("utf-8"))
        self.headers = Message()
        if digest is not None:
            self.headers["Docker-Content-Digest"] = digest

    def __enter__(self) -> Response:
        """Enter the fake response context."""
        return self

    def __exit__(self, *_args: object) -> None:
        """Close the fake response context."""
        self.close()


def test_retry_retries_then_returns() -> None:
    """Retry transient pin-service failures with bounded backoff."""
    attempts = 0
    sleeps: list[float] = []

    def fetch() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("transient")
        return "ready"

    assert pins.retry(fetch, sleep=sleeps.append) == "ready"
    assert attempts == 3
    assert sleeps == [0.25, 0.5]


def test_retry_rejects_empty_budget_and_propagates_final_error() -> None:
    """Reject an empty budget and propagate the final failed attempt."""
    with pytest.raises(ValueError, match="at least 1"):
        pins.retry(lambda: "unused", attempts=0)
    with pytest.raises(RuntimeError, match="final"):
        pins.retry(lambda: (_ for _ in ()).throw(RuntimeError("final")), attempts=1)


@pytest.mark.parametrize(
    ("current", "expected"),
    [("6.0.0", "6.10.0"), ("6.9.0", "6.10.0"), ("6.10.1", "6.10.1")],
)
def test_newest_version_skips_young_releases_and_never_goes_back(
    current: str, expected: str
) -> None:
    """Versions compare as numbers, and a pin that is already newer stays."""
    releases = [
        ("v6.11.0", "2026-12-20T00:00:00Z"),
        ("v6.10.0", "2026-12-19T23:59:59Z"),
        ("v6.9.0", "2026-12-01T00:00:00Z"),
        ("v7.0.0-rc.1", "2026-12-01T00:00:00Z"),
        ("modified", "2026-12-01T00:00:00Z"),
    ]
    cutoff = datetime(2026, 12, 20, tzinfo=UTC)
    assert pins.newest_version(current, releases, before=cutoff) == expected


def test_release_lists_come_from_github_and_npm(monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub drafts and prereleases, and deprecated or withdrawn npm versions, are left out."""
    published = "2026-12-01T00:00:00Z"
    stable = {"tag_name": "v6.0.0", "published_at": published, "draft": False, "prerelease": False}
    payloads: dict[str, object] = {
        "https://api.github.com/repos/owner/tool/releases": [
            stable,
            stable | {"draft": True},
            stable | {"prerelease": True},
        ],
        "https://registry.npmjs.org/@scope/tool": {
            "versions": {"1.2.0": {}, "1.2.1": {"deprecated": "Broken build"}},
            "time": dict.fromkeys(("created", "1.2.0", "1.2.1", "1.3.0"), published),
        },
    }

    def fake_urlopen(request: Request | str, timeout: float) -> Response:
        assert timeout == 15
        if isinstance(request, str):
            return Response(payloads[request])
        assert request.get_header("Authorization") == "Bearer secret"
        return Response(payloads[request.full_url])

    monkeypatch.setattr(pins, "urlopen", fake_urlopen)
    assert pins.github_releases("owner/tool", token="secret") == [("v6.0.0", published)]
    assert pins.npm_releases("@scope/tool") == [("1.2.0", published)]


def test_installed_versions_needs_every_pin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fails when a pin is not where the script expects it."""
    config = tmp_path / ".pre-commit-config.yaml"
    config.write_text("repos: []\n", encoding="utf-8")
    monkeypatch.setattr(pins, "PRE_COMMIT_PATH", config)
    with pytest.raises(ValueError, match="No pre-commit-hooks revision"):
        pins.installed_versions()


def test_locked_playwright_version_reads_exact_package(tmp_path: Path) -> None:
    """Read the installed Playwright version instead of the manifest range."""
    path = tmp_path / "package-lock.json"
    path.write_text(
        json.dumps({"packages": {"node_modules/@playwright/test": {"version": "1.62.0"}}}),
        encoding="utf-8",
    )
    assert pins.locked_playwright_version(path) == "1.62.0"


@pytest.mark.parametrize(
    "payload",
    [{}, {"packages": {}}, {"packages": {"node_modules/@playwright/test": {"version": 7}}}],
)
def test_locked_playwright_version_rejects_missing_or_invalid_versions(
    tmp_path: Path, payload: object
) -> None:
    """Fail closed when the lockfile cannot identify one exact Playwright release."""
    path = tmp_path / "package-lock.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="no exact"):
        pins.locked_playwright_version(path)


def test_registry_digest_reads_an_immutable_mcr_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve the exact MCR manifest list digest with a HEAD request."""
    requests: list[Request] = []

    def fake_urlopen(request: Request, timeout: float) -> Response:
        requests.append(request)
        assert timeout == 15
        return Response(digest=DIGEST)

    monkeypatch.setattr(pins, "urlopen", fake_urlopen)
    image = "mcr.microsoft.com/playwright:v1.62.0-noble"

    assert pins.registry_digest(image) == DIGEST
    assert requests[0].method == "HEAD"
    assert requests[0].full_url.endswith("/manifests/v1.62.0-noble")


@pytest.mark.parametrize(
    ("image", "digest"),
    [
        ("docker.io/playwright:v1.62.0", DIGEST),
        ("mcr.microsoft.com/playwright:", DIGEST),
        ("mcr.microsoft.com/playwright:v1.62.0-noble", None),
        ("mcr.microsoft.com/playwright:v1.62.0-noble", "sha256:short"),
    ],
)
def test_registry_digest_rejects_unsupported_images_and_invalid_responses(
    monkeypatch: pytest.MonkeyPatch, image: str, digest: str | None
) -> None:
    """Never write a digest from the wrong registry or an invalid response."""
    monkeypatch.setattr(pins, "urlopen", lambda *_args, **_kwargs: Response(digest=digest))
    with pytest.raises(ValueError, match=r"Unsupported|invalid digest"):
        pins.registry_digest(image)


def test_replace_one_changes_once_and_detects_noop(tmp_path: Path) -> None:
    """Requires exactly one matching pin and skips the write when the text is unchanged."""
    path = tmp_path / "config"
    path.write_text("pin=old\n", encoding="utf-8")
    pattern = pins.re.compile(r"(?m)^pin=\S+$")

    assert pins.replace_one(path, pattern, "pin=new", label="test pin")
    assert not pins.replace_one(path, pattern, "pin=new", label="test pin")


@pytest.mark.parametrize("text", ["none\n", "pin=a\npin=b\n"])
def test_replace_one_rejects_missing_or_duplicate_pins(tmp_path: Path, text: str) -> None:
    """Fails unless exactly one pin matches."""
    path = tmp_path / "config"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="Expected exactly one"):
        pins.replace_one(path, pins.re.compile(r"(?m)^pin=\S+$"), "pin=new", label="test pin")


def test_refresh_project_pins_updates_each_owned_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Update the pre-commit and Playwright pins as one maintenance unit."""
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    makefile = tmp_path / "Makefile"
    pre_commit.write_text(
        "repos:\n  - repo: https://github.com/pre-commit/pre-commit-hooks\n    rev: v4.0.0\n",
        encoding="utf-8",
    )
    makefile.write_text(
        f"PLAYWRIGHT_CI_IMAGE := mcr.microsoft.com/playwright:v1.1.0-noble@{DIGEST}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(pins, "PRE_COMMIT_PATH", pre_commit)
    monkeypatch.setattr(pins, "MAKEFILE_PATH", makefile)

    changed = pins.refresh_project_pins(
        pre_commit_hooks_version="6.0.0",
        playwright_version="1.62.0",
        playwright_digest=f"sha256:{'b' * 64}",
    )

    assert changed == [pre_commit, makefile]
    assert "rev: v6.0.0" in pre_commit.read_text(encoding="utf-8")
    assert "v1.62.0-noble@sha256:" in makefile.read_text(encoding="utf-8")


def test_refresh_project_pins_reports_no_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Leave already current project pins untouched."""
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    makefile = tmp_path / "Makefile"
    pre_commit.write_text(
        "repos:\n  - repo: https://github.com/pre-commit/pre-commit-hooks\n    rev: v6.0.0\n",
        encoding="utf-8",
    )
    makefile.write_text(
        f"PLAYWRIGHT_CI_IMAGE := mcr.microsoft.com/playwright:v1.62.0-noble@{DIGEST}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(pins, "PRE_COMMIT_PATH", pre_commit)
    monkeypatch.setattr(pins, "MAKEFILE_PATH", makefile)

    assert (
        pins.refresh_project_pins(
            pre_commit_hooks_version="6.0.0",
            playwright_version="1.62.0",
            playwright_digest=DIGEST,
        )
        == []
    )


def test_main_requires_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exits 1 without GH_TOKEN, before any refresh runs."""
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert pins.main([]) == 1


def test_main_updates_every_pin_and_reports_the_version_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every pin moves to a release older than the cooldown, in the wording of Dependabot.

    A run that also pins an Action's tag reports nothing, because a tag shows no release date.
    """
    lock = tmp_path / "package-lock.json"
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    makefile = tmp_path / "Makefile"
    workflow = tmp_path / "ci.yml"
    output = tmp_path / "output"

    def write_lock(version: str) -> None:
        packages = {"node_modules/@playwright/test": {"version": version}}
        lock.write_text(json.dumps({"packages": packages}), encoding="utf-8")

    write_lock("1.61.0")
    pre_commit.write_text(
        "repos:\n  - repo: https://github.com/pre-commit/pre-commit-hooks\n    rev: v5.0.0\n"
    )
    makefile.write_text(
        f"PLAYWRIGHT_CI_IMAGE := mcr.microsoft.com/playwright:v1.61.0-noble@{DIGEST}\n"
    )
    workflow.write_text(f"      - uses: actions/checkout@{'a' * 40}\n")
    commands: list[list[str]] = []
    old, young = (
        (datetime.now(UTC) - timedelta(days=7, minutes=sign)).isoformat() for sign in (1, -1)
    )

    def fake_run(command: list[str], *, check: bool) -> None:
        assert check
        commands.append(command)
        write_lock("1.62.0")

    monkeypatch.setenv("GH_TOKEN", "token")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(pins, "PACKAGE_LOCK_PATH", lock)
    monkeypatch.setattr(pins, "PRE_COMMIT_PATH", pre_commit)
    monkeypatch.setattr(pins, "MAKEFILE_PATH", makefile)
    monkeypatch.setattr(pins.subprocess, "run", fake_run)
    npm = {"@playwright/test": [("1.62.0", old), ("1.63.0", young)]}
    hooks = {"pre-commit/pre-commit-hooks": [("v6.0.0", old), ("v6.1.0", young)]}
    images = {"mcr.microsoft.com/playwright:v1.62.0-noble": f"sha256:{'b' * 64}"}
    monkeypatch.setattr(pins, "npm_releases", npm.__getitem__)
    monkeypatch.setattr(pins, "github_releases", lambda repo, **_kwargs: hooks[repo])
    monkeypatch.setattr(pins, "registry_digest", images.__getitem__)
    monkeypatch.setattr(pins.refresh_action_shas, "WORKFLOW_ROOTS", (tmp_path,))
    monkeypatch.setattr(
        pins.refresh_action_shas, "github_fetch", lambda _repo, _ref, **_kwargs: "a" * 40
    )

    assert pins.main(["--npm", "my-npm"]) == 0

    assert commands == [
        ["my-npm", "install", "--package-lock-only", "--save-dev", "@playwright/test@1.62.0"]
    ]
    assert capsys.readouterr().out.splitlines() == [
        f"Updated {path}" for path in sorted([pre_commit, makefile])
    ]
    assert output.read_text(encoding="utf-8").splitlines() == [
        "updates<<END_OF_UPDATES",
        "Updates `@playwright/test` from 1.61.0 to 1.62.0",
        "Updates `playwright-image` from `aaaaaaa` to `bbbbbbb`",
        "Updates `pre-commit-hooks` from 5.0.0 to 6.0.0",
        "END_OF_UPDATES",
    ]
    message = output.read_text(encoding="utf-8")
    assert not dependency_merge.holds_no_major(message)
    assert dependency_merge.holds_no_major(message.replace("from 5", "from 6"))

    output.unlink()
    workflow.write_text("      - uses: actions/checkout@v7\n")
    assert pins.main([]) == 0
    assert f"Updated {workflow}" in capsys.readouterr().out
    assert not output.exists()
