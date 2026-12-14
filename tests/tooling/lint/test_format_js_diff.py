from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest
from scripts.lint import format_js_diff

REPO_ROOT = Path(__file__).resolve().parents[3]
FORMAT_CHECK = 'prettier --config c.json --check "scripts/**/*.{js,mjs}" "*.json"'


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a repository root whose Prettier owns scripts, root JSON, and Markdown.

    The ignore file anchors ``scripts/vendor/`` and matches ``coverage`` at any depth.
    """
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"format:check": FORMAT_CHECK}}), encoding="utf-8"
    )
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "prettierrc.json").write_text(
        json.dumps({"overrides": [{"files": ["*.md"]}, {"files": ["web/legacy/*.js"]}]}),
        encoding="utf-8",
    )
    (tmp_path / "config" / "prettierignore").write_text(
        "# Build output\n\nscripts/vendor/\ncoverage\n", encoding="utf-8"
    )
    (tmp_path / "scripts").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def formatter(
    outputs: dict[str, tuple[int, str, str]],
) -> tuple[list[list[str]], format_js_diff.Formatter]:
    """Return the commands Prettier receives, and a fake Prettier keyed by path."""
    commands: list[list[str]] = []

    def run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        commands.append(list(command))
        code, stdout, stderr = outputs[command[-1]]
        return subprocess.CompletedProcess(list(command), code, stdout, stderr)

    return commands, run


@pytest.mark.usefixtures("repo")
def test_prints_a_unified_diff_and_exits_zero_when_files_differ(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A difference is printed as a diff, and the exit code stays 0."""
    path = Path("scripts/app.js")
    path.write_text("const a=1\n", encoding="utf-8")
    commands, run = formatter({str(path): (0, "const a = 1;\n", "")})

    code = format_js_diff.main([str(path)], format_fn=run)

    assert code == 0
    output = capsys.readouterr().out
    assert f"--- {path}\n+++ {path} (formatted)\n" in output
    assert "-const a=1\n+const a = 1;\n" in output
    assert commands == [["npx", *format_js_diff.PRETTIER_ARGS, "--", str(path)]]


@pytest.mark.usefixtures("repo")
def test_prints_nothing_for_a_formatted_file(capsys: pytest.CaptureFixture[str]) -> None:
    """A file Prettier would leave alone produces no output."""
    path = Path("clean.md")
    path.write_text("# Title\n", encoding="utf-8")
    _, run = formatter({str(path): (0, "# Title\n", "")})

    assert format_js_diff.main([str(path)], format_fn=run) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.usefixtures("repo")
def test_shows_a_diff_for_line_endings_alone(capsys: pytest.CaptureFixture[str]) -> None:
    """A CRLF file differs from Prettier's LF output even when the text matches."""
    path = Path("scripts/crlf.js")
    path.write_bytes(b"const a = 1;\r\n")
    _, run = formatter({str(path): (0, "const a = 1;\n", "")})

    assert format_js_diff.main([str(path)], format_fn=run) == 0
    assert "-const a = 1;\r\n+const a = 1;\n" in capsys.readouterr().out


@pytest.mark.usefixtures("repo")
def test_a_prettier_failure_stops_the_run_with_its_exit_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Prettier failure stops the run and returns its exit code."""
    broken = Path("scripts/broken.js")
    broken.write_text("const =\n", encoding="utf-8")
    later = Path("scripts/later.js")
    later.write_text("x\n", encoding="utf-8")
    commands, run = formatter(
        {str(broken): (2, "", "SyntaxError: Unexpected token\n"), str(later): (0, "x\n", "")}
    )

    code = format_js_diff.main([str(broken), str(later)], format_fn=run)

    assert code == 2
    assert "SyntaxError" in capsys.readouterr().err
    assert len(commands) == 1


@pytest.mark.usefixtures("repo")
def test_runs_the_configured_npx_command() -> None:
    """The Make target passes its NPX, which may carry its own arguments."""
    path = Path("scripts/a.mjs")
    path.write_text("a()\n", encoding="utf-8")
    commands, run = formatter({str(path): (0, "a()\n", "")})

    format_js_diff.main(["--npx", "npx --yes", str(path)], format_fn=run)

    assert commands[0][:3] == ["npx", "--yes", "prettier"]


def test_default_formatter_captures_output_without_a_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real formatter captures Prettier's output and never asks for a shell."""
    seen: dict[str, object] = {}

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        seen.update(kwargs)
        return subprocess.CompletedProcess(command, 2, b"out\r\n", b"bad \xff\n")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = format_js_diff._default_format(["prettier", "a.js"])

    assert (result.returncode, result.stdout) == (2, "out\r\n")
    assert result.stderr == "bad \ufffd\n"
    assert seen["shell"] is False
    assert seen["capture_output"] is True
    assert "text" not in seen


@pytest.mark.parametrize(
    ("pattern", "path", "matches"),
    [
        ("scripts/**/*.{js,mjs}", "scripts/a.mjs", True),
        ("scripts/**/*.{js,mjs}", "scripts/lint/deep/b.js", True),
        ("scripts/**/*.{js,mjs}", "scripts/a.ts", False),
        ("*.json", "package.json", True),
        ("*.json", "web/package.json", False),
        ("web/*.config.{js,mjs}", "web/vite.config.mjs", True),
        ("file?.md", "file1.md", True),
        ("file?.md", "file/.md", False),
        ("a.b", "axb", False),
    ],
)
def test_glob_regex_follows_prettier_glob_rules(pattern: str, path: str, matches: bool) -> None:
    """Stars stay inside a folder, ``**/`` spans folders, and braces list alternatives."""
    assert bool(format_js_diff.glob_regex(pattern).match(path)) is matches


def test_refuses_paths_prettier_does_not_format(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path outside every Prettier glob stops the run before Prettier starts."""
    (repo / "web").mkdir()
    Path("web/app.js").write_text("x\n", encoding="utf-8")
    Path("scripts/ok.js").write_text("x\n", encoding="utf-8")
    commands, run = formatter({})

    code = format_js_diff.main(["scripts/ok.js", "web/app.js"], format_fn=run)

    assert code == format_js_diff.REFUSED_EXIT
    assert commands == []
    error = capsys.readouterr().err
    assert "  web/app.js\n" in error
    assert "scripts/ok.js" not in error


def test_refuses_a_path_outside_the_repository(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A path that does not sit under the repository root is refused."""
    outside = tmp_path_factory.mktemp("outside") / "a.md"
    outside.write_text("# A\n", encoding="utf-8")

    assert format_js_diff.refused_paths([str(outside)], repo) == [str(outside)]


def test_accepts_override_files_by_name_or_by_path(repo: Path) -> None:
    """A slash-free override matches in any folder; one with a slash matches its path."""
    accepted = ["docs/deep/notes.md", "web/legacy/old.js", str(repo / "scripts" / "abs.js")]
    refused = ["web/legacy/sub/old.js", "web/other.js"]

    assert format_js_diff.refused_paths([*accepted, *refused], repo) == refused


def test_a_config_without_overrides_owns_only_the_check_globs(repo: Path) -> None:
    """Without overrides, Markdown is not Prettier's, while the check globs still are."""
    Path("config/prettierrc.json").write_text("{}", encoding="utf-8")

    assert format_js_diff.refused_paths(["notes.md", "scripts/a.js"], repo) == ["notes.md"]


def test_the_repository_config_owns_docs_and_tooling_but_not_web_sources() -> None:
    """The real configuration accepts docs and tooling, and refuses web app sources."""
    paths = [
        "docs/development.md",
        "scripts/lint/lint-workflows.mjs",
        "package.json",
        "web/vite.config.mjs",
        "web/src/app/main.js",
        "web/index.html",
        "web/src/styles/components/mascot.css",
    ]

    assert format_js_diff.refused_paths(paths, REPO_ROOT) == paths[4:]


def test_refuses_ignored_paths_that_match_an_owned_glob(repo: Path) -> None:
    """Paths in prettierignore are refused even when a format:check glob matches them."""
    refused = ["scripts/vendor/lib.js", "scripts/tools/coverage/report.js", "coverage"]
    accepted = ["scripts/vendor.js", "coverage.json", "scripts/tools/report.js"]

    assert format_js_diff.refused_paths([*refused, *accepted], repo) == refused


def test_the_repository_ignore_file_refuses_build_output() -> None:
    """The real ignore file refuses web/dist even though web/**/*.json matches it."""
    paths = ["web/dist/manifest.json", "web/src/data/sample.json"]

    assert format_js_diff.refused_paths(paths, REPO_ROOT) == ["web/dist/manifest.json"]
