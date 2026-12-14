#!/usr/bin/env python3
"""Show the changes Prettier would make to files, without changing them.

``make format-js-diff`` feeds this the paths from stdin through
``scripts.lib.stdin_paths``. Each path is formatted with the repository's
Prettier configuration and compared with the file on disk as a unified diff.

The run accepts only files Prettier formats: paths that match the globs of the
``format:check`` script in ``package.json``, and files that an ``overrides``
entry in ``config/prettierrc.json`` names, minus the paths that
``config/prettierignore`` lists. Any other path stops the run with exit code 2
before Prettier starts, because there is no Prettier format to compare it with.

A difference is the expected result and exits 0. A Prettier failure, such as a
syntax error or an unreadable file, stops the run and returns Prettier's exit
code.

Both sides are decoded without newline translation, so CRLF-only differences
produce a diff.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

PRETTIER_ARGS = (
    "prettier",
    "--config",
    "config/prettierrc.json",
    "--ignore-path",
    "config/prettierignore",
)

PACKAGE_JSON = Path("package.json")
PRETTIER_CONFIG = Path("config/prettierrc.json")
PRETTIER_IGNORE = Path("config/prettierignore")
REFUSED_EXIT = 2

# A formatter takes the command vector and returns the completed process.
# Tests pass a fake formatter.
Formatter = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


def _default_format(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run Prettier without a shell, capturing its output with line endings intact."""
    result = subprocess.run(list(command), check=False, shell=False, capture_output=True)
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        result.stdout.decode("utf-8"),
        result.stderr.decode("utf-8", errors="replace"),
    )


def glob_regex(pattern: str) -> re.Pattern[str]:
    """Translate a Prettier glob into a regex that must match a whole relative path.

    ``**/`` spans folders, ``*`` and ``?`` stay inside one folder, and ``{a,b}`` lists
    alternatives.
    """
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        elif pattern[index] == "{":
            end = pattern.index("}", index)
            options = pattern[index + 1 : end].split(",")
            parts.append("(?:" + "|".join(re.escape(option) for option in options) + ")")
            index = end + 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def owned_patterns(root: Path) -> tuple[list[re.Pattern[str]], list[re.Pattern[str]]]:
    """Return the path patterns and file-name patterns that Prettier formats under ``root``.

    Path patterns are the ``format:check`` globs and the override globs that contain a
    slash. File-name patterns are the override globs without one, which match a file
    in any folder.
    """
    package = json.loads((root / PACKAGE_JSON).read_text(encoding="utf-8"))
    tokens = shlex.split(package["scripts"]["format:check"])
    globs = [token for token in tokens[tokens.index("--check") + 1 :] if not token.startswith("-")]
    config = json.loads((root / PRETTIER_CONFIG).read_text(encoding="utf-8"))
    overrides = [name for entry in config.get("overrides", []) for name in entry["files"]]
    paths = [glob_regex(glob) for glob in [*globs, *(name for name in overrides if "/" in name)]]
    names = [glob_regex(name) for name in overrides if "/" not in name]
    return paths, names


def ignore_patterns(root: Path) -> list[re.Pattern[str]]:
    """Return regexes for the entries of ``config/prettierignore`` under ``root``.

    The file uses ``.gitignore`` rules. Blank lines and ``#`` comments are skipped. An
    entry with a slash before its end is anchored at the root, and any other entry
    matches at any depth. An entry ending in a slash matches only a folder's contents,
    and any other entry matches a file of that name or the contents of such a folder.
    """
    patterns: list[re.Pattern[str]] = []
    for line in (root / PRETTIER_IGNORE).read_text(encoding="utf-8").splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        body = entry.strip("/")
        glob = body if "/" in entry.rstrip("/") else f"**/{body}"
        patterns.append(glob_regex(f"{glob}/**/*"))
        if not entry.endswith("/"):
            patterns.append(glob_regex(glob))
    return patterns


def refused_paths(paths: Sequence[str], root: Path) -> list[str]:
    """Return the paths that Prettier does not format, in their original spelling."""
    path_patterns, name_patterns = owned_patterns(root)
    ignored = ignore_patterns(root)
    refused: list[str] = []
    for path in paths:
        try:
            relative = Path(path).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            refused.append(path)
            continue
        name = relative.rsplit("/", 1)[-1]
        owned = any(pattern.match(relative) for pattern in path_patterns) or any(
            pattern.match(name) for pattern in name_patterns
        )
        if not owned or any(pattern.match(relative) for pattern in ignored):
            refused.append(path)
    return refused


def diff_for(path: str, formatted: str) -> str:
    """Return a unified diff from the file on disk to ``formatted``, or an empty string."""
    original = Path(path).read_bytes().decode("utf-8")
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            formatted.splitlines(keepends=True),
            fromfile=path,
            tofile=f"{path} (formatted)",
        )
    )


def main(argv: Sequence[str] | None = None, *, format_fn: Formatter | None = None) -> int:
    """Print the Prettier diff of every path.

    Return 0 after the diffs, 2 when a path is refused, or Prettier's failure code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--npx", default="npx", help="Command that runs Prettier (default: npx)")
    parser.add_argument("paths", nargs="+", help="Files to compare with their formatted form")
    args = parser.parse_args(argv)
    refused = refused_paths(args.paths, Path.cwd())
    if refused:
        listed = "".join(f"  {path}\n" for path in refused)
        sys.stderr.write(
            f"Prettier does not format these paths, so there is no diff to show:\n{listed}"
            f"It formats the format:check globs in {PACKAGE_JSON} and the files that "
            f"{PRETTIER_CONFIG} overrides, except the paths in {PRETTIER_IGNORE}.\n"
        )
        return REFUSED_EXIT
    formatter = format_fn or _default_format
    for path in args.paths:
        result = formatter([*shlex.split(args.npx), *PRETTIER_ARGS, "--", path])
        if result.returncode != 0:
            sys.stderr.write(result.stderr)
            return result.returncode
        sys.stdout.write(diff_for(path, result.stdout))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
