#!/usr/bin/env python3
"""Decide which CI jobs a change needs, then check that exactly those jobs ran.

``changed-areas`` classifies changed paths into the ``python``, ``web``,
``overrides``, and ``container`` areas. A path can belong to several areas or to
none. The workflow uses those results to select area-specific jobs.

Path filtering belongs in job conditions, not the workflow trigger. A workflow
that does not run leaves required checks pending. A job skipped through ``if:``
reports a conclusion that the aggregate check validates.

Unrecognized paths, unavailable diffs, and missing base commits select every
area. New directories therefore receive the full matrix until a rule identifies
which jobs they require.

``check-results`` compares each job conclusion with the detected areas. A job
that skips when its area changed fails the aggregate check, as does a failed job.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from scripts.ci.workflow_helpers import append_github_output

# A runner takes the git command vector and returns the completed process.
# Tests pass a fake runner.
GitRunner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]

PYTHON_AREA = "python"
WEB_AREA = "web"
OVERRIDES_AREA = "overrides"
CONTAINER_AREA = "container"

AREAS = (PYTHON_AREA, WEB_AREA, OVERRIDES_AREA, CONTAINER_AREA)

PYTHON_ONLY = frozenset({PYTHON_AREA})
WEB_ONLY = frozenset({WEB_AREA})
OVERRIDES_ONLY = frozenset({OVERRIDES_AREA})
CONTAINER_ONLY = frozenset({CONTAINER_AREA})
BOTH_RUNTIMES = PYTHON_ONLY | WEB_ONLY
ALL_AREAS = frozenset(AREAS)
NO_AREA: frozenset[str] = frozenset()

TRUE = "true"
FALSE = "false"


def run_git(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one git command without a shell and capture its output."""
    return subprocess.run(["git", *command], capture_output=True, text=True, check=False)


@dataclass(frozen=True)
class PathRule:
    """One path pattern and the areas a file matching it belongs to.

    A pattern ending in ``/`` matches a directory and everything under it, a
    pattern starting with ``*`` matches a suffix, and anything else matches one
    exact path.
    """

    pattern: str
    areas: frozenset[str]

    def matches(self, path: str) -> bool:
        """Report whether a repository-relative path matches this rule."""
        if self.pattern.endswith("/"):
            return path.startswith(self.pattern)
        if self.pattern.startswith("*"):
            return path.endswith(self.pattern[1:])
        return path == self.pattern


# Every matching rule contributes, and the union of their areas decides, so order
# carries no meaning. For example, `.github/SECURITY.md` matches both the
# `.github/` rule and the `*.md` rule, and is treated as infrastructure.
PATH_RULES: tuple[PathRule, ...] = (
    # The published package and the suites that exercise it. The container image
    # installs the package from `src/` and `pyproject.toml`.
    PathRule("src/", PYTHON_ONLY | CONTAINER_ONLY),
    PathRule("tests/package/", PYTHON_ONLY),
    PathRule("tests/integration/", PYTHON_ONLY),
    PathRule("tests/support/", PYTHON_ONLY),
    PathRule("tests/__init__.py", PYTHON_ONLY),
    PathRule("pyproject.toml", PYTHON_ONLY | CONTAINER_ONLY),
    PathRule("uv.lock", PYTHON_ONLY),
    # The web app, its Vercel functions, and the shared JavaScript tool
    # configuration that decides what gets linted, typed, and bundled. The npm
    # manifests and the audit policy also decide whether an override is needed.
    PathRule("web/", WEB_ONLY),
    PathRule("api/", WEB_ONLY),
    PathRule("config/", WEB_ONLY),
    PathRule("config/security_audit.json", WEB_ONLY | OVERRIDES_ONLY),
    PathRule("package.json", WEB_ONLY | OVERRIDES_ONLY),
    PathRule("package-lock.json", WEB_ONLY | OVERRIDES_ONLY),
    PathRule("vercel.json", WEB_ONLY),
    # Shared infrastructure. Anything here can change how either runtime is
    # built, linted, or tested, so it runs both matrices. `tests/fixtures/`
    # holds the cross-runtime parity corpus that both `tests/integration/` and
    # `web/tests/integration/parity.test.js` read. `make container-smoke` also
    # cleans `shares-parity.csv`.
    PathRule("Makefile", ALL_AREAS),
    PathRule(".github/", BOTH_RUNTIMES),
    PathRule(".github/workflows/ci.yml", ALL_AREAS),
    PathRule("scripts/", BOTH_RUNTIMES | OVERRIDES_ONLY),
    PathRule("tests/tooling/", BOTH_RUNTIMES),
    PathRule("tests/fixtures/", BOTH_RUNTIMES),
    PathRule("tests/fixtures/shares-parity.csv", BOTH_RUNTIMES | CONTAINER_ONLY),
    PathRule("constraints/", BOTH_RUNTIMES | CONTAINER_ONLY),
    PathRule("Dockerfile", BOTH_RUNTIMES | CONTAINER_ONLY),
    PathRule(".dockerignore", BOTH_RUNTIMES | CONTAINER_ONLY),
    PathRule(".editorconfig", BOTH_RUNTIMES),
    PathRule(".npmrc", BOTH_RUNTIMES | OVERRIDES_ONLY),
    PathRule(".pre-commit-config.yaml", BOTH_RUNTIMES),
    PathRule(".yamllint.yml", BOTH_RUNTIMES),
    # Prose, agent skills, and local scratch space. These rules match the path
    # without selecting any area. Matching keeps the path out of the fail-open
    # default. Markdown, YAML, and formatting checks still run, because the
    # quick-gates job is never gated.
    PathRule(".agents/skills/", NO_AREA),
    PathRule("*.md", NO_AREA),
    PathRule("docs/", NO_AREA),
    PathRule("data/", NO_AREA),
    PathRule("LICENSE", NO_AREA),
    PathRule(".gitignore", NO_AREA),
    PathRule(".env.example", NO_AREA),
)


@dataclass(frozen=True)
class GatedJob:
    """One CI job, the variable carrying its result, and the areas that require it.

    An empty ``required_areas`` marks a job that is never gated and must always
    succeed.
    """

    name: str
    variable: str
    required_areas: frozenset[str]

    def expected_result(self, active: frozenset[str]) -> str:
        """Return the only job result acceptable for these changed areas."""
        if not self.required_areas or self.required_areas & active:
            return "success"
        return "skipped"


# Mirrors the job graph in .github/workflows/ci.yml. `changes` and `quick-gates`
# are ungated and must succeed outright. A failed detection job leaves every area
# flag empty, which would otherwise pass every skip.
GATED_JOBS: tuple[GatedJob, ...] = (
    GatedJob("Detect changes", "CHANGES_RESULT", NO_AREA),
    GatedJob("Quick gates", "QUICK_GATES_RESULT", NO_AREA),
    GatedJob("Heavy checks", "HEAVY_CHECKS_RESULT", BOTH_RUNTIMES),
    GatedJob("Python compatibility", "PYTHON_COMPATIBILITY_RESULT", PYTHON_ONLY),
    GatedJob("Node.js compatibility", "NODE_COMPATIBILITY_RESULT", WEB_ONLY),
    GatedJob("Web E2E", "WEB_E2E_RESULT", WEB_ONLY),
    GatedJob("Web benchmark", "WEB_BENCHMARK_RESULT", WEB_ONLY),
    GatedJob("Web page speed", "WEB_PAGE_SPEED_RESULT", WEB_ONLY),
    GatedJob("npm overrides", "NPM_OVERRIDES_RESULT", OVERRIDES_ONLY),
    GatedJob("Container image", "CONTAINER_IMAGE_RESULT", CONTAINER_ONLY),
)

AREA_VARIABLES = {area: f"{area.upper()}_CHANGED" for area in AREAS}


def classify_path(path: str) -> frozenset[str]:
    """Return the areas one changed path belongs to, defaulting to all of them."""
    matched = [rule.areas for rule in PATH_RULES if rule.matches(path)]
    if not matched:
        return ALL_AREAS
    return frozenset().union(*matched)


def classify_paths(paths: Iterable[str]) -> frozenset[str]:
    """Return the union of the areas every changed path belongs to."""
    areas: frozenset[str] = NO_AREA
    for path in paths:
        areas |= classify_path(path)
    return areas


def changed_paths(
    base: str, head: str, *, merge_base: bool = False, runner: GitRunner = run_git
) -> list[str] | None:
    """Return the paths differing between two commits, or ``None`` when unknown.

    ``--no-renames`` lists both the deleted and added paths of a rename. Without
    it, a move from ``web/`` to ``docs/`` would report only the Markdown destination.

    ``merge_base`` selects the comparison for the event. A pull request uses the
    three-dot range, the commits on the branch since it diverged. A push uses the
    two-dot range, the changes the pushed commits make.

    ``None`` is the fail-open signal. It covers a base GitHub could not supply
    (creating a branch sends an all-zero SHA), a commit missing from a shallow or
    rewritten history, and a ``git`` that could not run at all.
    """
    if not base or not head or set(base) == {"0"}:
        return None
    separator = "..." if merge_base else ".."
    try:
        result = runner(["diff", "--name-only", "--no-renames", f"{base}{separator}{head}"])
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line]


def resolve_areas(
    base: str, head: str, *, merge_base: bool = False, runner: GitRunner = run_git
) -> tuple[frozenset[str], list[str] | None]:
    """Return the areas a diff touches, with the paths behind the verdict for the log."""
    paths = changed_paths(base, head, merge_base=merge_base, runner=runner)
    if paths is None:
        return ALL_AREAS, None
    return classify_paths(paths), paths


def _area_flags(areas: frozenset[str]) -> list[str]:
    """Render the verdict as ``area=value`` lines.

    The job log and the job outputs both use this list, so the logged verdict is
    the one the ``if:`` conditions read.
    """
    return [f"{area}={TRUE if area in areas else FALSE}" for area in AREAS]


def _report_areas(areas: frozenset[str], paths: list[str] | None) -> None:
    """Explain the verdict in the job log."""
    if paths is None:
        print("Could not determine the changed paths; running every area.")
    else:
        print(f"Changed paths ({len(paths)}):")
        for path in paths:
            print(f"  {path}")
    for line in _area_flags(areas):
        print(line)


def active_areas(env: Mapping[str, str]) -> frozenset[str]:
    """Return the areas the detection job reported as changed."""
    return frozenset(area for area, variable in AREA_VARIABLES.items() if env.get(variable) == TRUE)


def result_problems(env: Mapping[str, str]) -> list[str]:
    """Return one message per undetected area and per job result the areas did not ask for.

    An area without a ``true`` or ``false`` flag is a broken output in the workflow.
    Its jobs would skip, and the skip would look correct.
    """
    active = active_areas(env)
    problems = [
        f"{variable} was '{env.get(variable, '')}', expected 'true' or 'false'."
        for variable in AREA_VARIABLES.values()
        if env.get("CHANGES_RESULT") == "success" and env.get(variable) not in (TRUE, FALSE)
    ]
    for job in GATED_JOBS:
        actual = env.get(job.variable, "")
        expected = job.expected_result(active)
        if actual != expected:
            problems.append(f"{job.name} was '{actual}', expected '{expected}'.")
    return problems


def _handle_changed_areas(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    """Classify a diff into CI areas and publish the result."""
    areas, paths = resolve_areas(args.base, args.head, merge_base=args.merge_base)
    _report_areas(areas, paths)
    append_github_output(_area_flags(areas), env=env)
    return 0


def _handle_check_results(_args: argparse.Namespace, env: Mapping[str, str]) -> int:
    """Check every CI job result against the areas the change touched."""
    problems = result_problems(env)
    if not problems:
        print("Every CI job matched the areas this change touched.")
        return 0
    for problem in problems:
        print(f"::error::{problem}")
    return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CI job gating commands")
    subparsers = parser.add_subparsers(dest="command", required=True)

    areas_parser = subparsers.add_parser(
        "changed-areas", help="Report which CI areas a diff touches"
    )
    areas_parser.add_argument("--base", default="")
    areas_parser.add_argument("--head", default="")
    areas_parser.add_argument(
        "--merge-base",
        action="store_true",
        help="Compare against the merge base, as a pull request needs",
    )

    subparsers.add_parser("check-results", help="Check CI job results against changed areas")

    return parser


COMMAND_HANDLERS: dict[str, Callable[[argparse.Namespace, Mapping[str, str]], int]] = {
    "changed-areas": _handle_changed_areas,
    "check-results": _handle_check_results,
}


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    """Run a CI job gating command."""
    args = _build_parser().parse_args(argv)
    handler = COMMAND_HANDLERS[args.command]
    return handler(args, os.environ if env is None else env)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
