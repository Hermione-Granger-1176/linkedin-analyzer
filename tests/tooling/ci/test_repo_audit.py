"""Cover the GitHub repository settings audit.

Check expected settings, malformed API responses, and missing protection.
Distinguish settings drift from failures that prevent the audit from reading
the settings.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from scripts.ci import repo_audit, workflow_helpers
from scripts.gh.gh_runner import GhError

from tests.support.gh import FakeGh, completed_process, has

if TYPE_CHECKING:
    from pathlib import Path

REPO = "owner/name"
REPO_PATH = f"repos/{REPO}"
PROTECTION_PATH = f"{REPO_PATH}/branches/main/protection"
VARIABLES_PATH = f"{REPO_PATH}/actions/variables?per_page=30"
SECRETS_PATH = f"{REPO_PATH}/actions/secrets?per_page=100"
ACTIONS_PERMISSIONS_PATH = f"{REPO_PATH}/actions/permissions"
SELECTED_ACTIONS_PATH = f"{ACTIONS_PERMISSIONS_PATH}/selected-actions"
PYPI_ENVIRONMENT_PATH = f"{REPO_PATH}/environments/{repo_audit.PYPI_ENVIRONMENT_NAME}"
DEPLOYMENT_POLICIES_PATH = f"{PYPI_ENVIRONMENT_PATH}/deployment-branch-policies"
APPROVAL_ENVIRONMENT_PATH = f"{REPO_PATH}/environments/dependency-approval"
UPDATES_ENVIRONMENT_PATH = f"{REPO_PATH}/environments/dependency-updates"
UPDATES_POLICIES_PATH = f"{UPDATES_ENVIRONMENT_PATH}/deployment-branch-policies"
APPROVAL_POLICIES_PATH = f"{APPROVAL_ENVIRONMENT_PATH}/deployment-branch-policies"
RULESETS_PATH = f"{REPO_PATH}/rulesets"
RULESET_DETAIL_PATH = f"{RULESETS_PATH}/42"
EXPECTED_CHECKS = sorted(repo_audit.EXPECTED_REQUIRED_CHECKS)

HEALTHY_REPOSITORY: dict[str, object] = {
    "default_branch": "main",
    "allow_squash_merge": True,
    "allow_merge_commit": False,
    "allow_rebase_merge": False,
    "delete_branch_on_merge": True,
    "security_and_analysis": {
        name: {"status": "enabled"} for name in repo_audit.EXPECTED_SECURITY_FEATURES
    },
}

HEALTHY_PROTECTION: dict[str, object] = {
    "required_status_checks": {
        "strict": True,
        "contexts": sorted(repo_audit.EXPECTED_REQUIRED_CHECKS),
    },
    "required_pull_request_reviews": {
        "required_approving_review_count": 1,
        "dismiss_stale_reviews": True,
        "require_last_push_approval": True,
    },
    "required_signatures": {"enabled": True},
    "required_linear_history": {"enabled": True},
    "required_conversation_resolution": {"enabled": True},
    "allow_force_pushes": {"enabled": False},
    "allow_deletions": {"enabled": False},
}

HEALTHY_VARIABLES = {"variables": [{"name": name} for name in repo_audit.EXPECTED_VARIABLES]}
HEALTHY_SECRETS = {"secrets": [{"name": name} for name in repo_audit.EXPECTED_SECRETS]}
HEALTHY_ACTIONS_PERMISSIONS = {
    "enabled": True,
    "allowed_actions": repo_audit.EXPECTED_ACTIONS_ALLOWED,
    "sha_pinning_required": repo_audit.EXPECTED_ACTIONS_SHA_PINNING,
}
HEALTHY_SELECTED_ACTIONS = {
    "github_owned_allowed": repo_audit.EXPECTED_GITHUB_OWNED_ACTIONS,
    "verified_allowed": repo_audit.EXPECTED_VERIFIED_ACTIONS,
    "patterns_allowed": sorted(repo_audit.EXPECTED_ACTION_PATTERNS),
}
SELECTED_REFS_POLICY = {"protected_branches": False, "custom_branch_policies": True}
HEALTHY_DEPLOYMENT_POLICIES = {
    "branch_policies": [
        {"type": entry.split(" ", 1)[0], "name": entry.split(" ", 1)[1]}
        for entry in sorted(repo_audit.EXPECTED_PYPI_DEPLOYMENT_POLICIES)
    ]
}
HEALTHY_MAIN_ONLY_ENVIRONMENT = {"deployment_branch_policy": SELECTED_REFS_POLICY}
HEALTHY_MAIN_ONLY_POLICIES = {"branch_policies": [{"type": "branch", "name": "main"}]}
HEALTHY_PYPI_ENVIRONMENT = {
    "can_admins_bypass": repo_audit.EXPECTED_PYPI_CAN_ADMINS_BYPASS,
    "deployment_branch_policy": SELECTED_REFS_POLICY,
    "protection_rules": [
        {
            "type": "required_reviewers",
            "prevent_self_review": repo_audit.EXPECTED_PYPI_PREVENT_SELF_REVIEW,
            "reviewers": [
                {
                    "type": "User",
                    "reviewer": {"login": reviewer},
                }
                for reviewer in sorted(repo_audit.EXPECTED_PYPI_REVIEWERS)
            ],
        }
    ],
}
HEALTHY_RULESET_DETAIL = {
    "id": 42,
    "name": repo_audit.RELEASE_TAG_RULESET_NAME,
    "target": repo_audit.EXPECTED_RELEASE_TAG_RULESET_TARGET,
    "enforcement": repo_audit.EXPECTED_RELEASE_TAG_RULESET_ENFORCEMENT,
    "conditions": {
        "ref_name": {
            "include": sorted(repo_audit.EXPECTED_RELEASE_TAG_PATTERNS),
            "exclude": [],
        }
    },
    "rules": [{"type": rule} for rule in sorted(repo_audit.EXPECTED_RELEASE_TAG_RULES)],
}
HEALTHY_RULESETS = [
    {
        "id": 42,
        "name": repo_audit.RELEASE_TAG_RULESET_NAME,
        "target": repo_audit.EXPECTED_RELEASE_TAG_RULESET_TARGET,
        "enforcement": repo_audit.EXPECTED_RELEASE_TAG_RULESET_ENFORCEMENT,
    }
]


def _repository(**overrides: object) -> dict[str, object]:
    """Return the healthy repository payload with fields replaced."""
    return {**HEALTHY_REPOSITORY, **overrides}


def _protection(**overrides: object) -> dict[str, object]:
    """Return the healthy branch protection payload with fields replaced."""
    return {**HEALTHY_PROTECTION, **overrides}


def _pypi_environment(**overrides: object) -> dict[str, object]:
    """Return the healthy PyPI environment payload with fields replaced."""
    return {**HEALTHY_PYPI_ENVIRONMENT, **overrides}


def _runner(
    *,
    repository: object = None,
    protection: object = None,
    variables: object = None,
    secrets: object = None,
    actions_permissions: object = None,
    selected_actions: object = None,
    pypi_environment: object = None,
    deployment_policies: object = None,
    rulesets: object = None,
    ruleset_detail: object = None,
) -> FakeGh:
    """Return a fake gh runner answering all repository audit calls.

    Any argument may be an exception, which the fake raises for that call.
    """
    return FakeGh(
        [
            (has(RULESET_DETAIL_PATH), _response(ruleset_detail, HEALTHY_RULESET_DETAIL)),
            (has(RULESETS_PATH), _response(rulesets, HEALTHY_RULESETS)),
            (has(SELECTED_ACTIONS_PATH), _response(selected_actions, HEALTHY_SELECTED_ACTIONS)),
            (
                has(ACTIONS_PERMISSIONS_PATH),
                _response(actions_permissions, HEALTHY_ACTIONS_PERMISSIONS),
            ),
            (
                has(DEPLOYMENT_POLICIES_PATH),
                _response(deployment_policies, HEALTHY_DEPLOYMENT_POLICIES),
            ),
            (has(PYPI_ENVIRONMENT_PATH), _response(pypi_environment, HEALTHY_PYPI_ENVIRONMENT)),
            *MAIN_ONLY_ENVIRONMENT_ROUTES,
            (has(PROTECTION_PATH), _response(protection, HEALTHY_PROTECTION)),
            (has(VARIABLES_PATH), _response(variables, HEALTHY_VARIABLES)),
            (has(SECRETS_PATH), _response(secrets, HEALTHY_SECRETS)),
            (has(REPO_PATH), _response(repository, HEALTHY_REPOSITORY)),
        ]
    )


def _response(payload: object, healthy: object) -> object:
    """Turn a payload into a fake gh response, passing exceptions through."""
    if payload is None:
        payload = healthy
    if isinstance(payload, Exception):
        return payload
    return completed_process(0, json.dumps(payload))


MAIN_ONLY_ENVIRONMENT_ROUTES = [
    (has(APPROVAL_POLICIES_PATH), _response(None, HEALTHY_MAIN_ONLY_POLICIES)),
    (has(APPROVAL_ENVIRONMENT_PATH), _response(None, HEALTHY_MAIN_ONLY_ENVIRONMENT)),
    (has(UPDATES_POLICIES_PATH), _response(None, HEALTHY_MAIN_ONLY_POLICIES)),
    (has(UPDATES_ENVIRONMENT_PATH), _response(None, HEALTHY_MAIN_ONLY_ENVIRONMENT)),
]


def _audit(**kwargs: object) -> list[str]:
    """Run the full audit against a fake runner built from ``kwargs``."""
    return repo_audit.audit_repo_settings(repo=REPO, run_fn=_runner(**kwargs))  # type: ignore[arg-type]


def test_the_expected_configuration_produces_no_findings() -> None:
    """The expected repository fixture produces no findings."""
    assert _audit() == []


def test_every_audited_setting_is_read_from_the_api() -> None:
    """Every settings payload is fetched, so no expectation is silently unchecked."""
    runner = _runner()
    repo_audit.audit_repo_settings(repo=REPO, run_fn=runner)
    requested = {call[-1] for call in runner.calls}
    assert requested == {
        REPO_PATH,
        PROTECTION_PATH,
        VARIABLES_PATH,
        SECRETS_PATH,
        ACTIONS_PERMISSIONS_PATH,
        SELECTED_ACTIONS_PATH,
        PYPI_ENVIRONMENT_PATH,
        DEPLOYMENT_POLICIES_PATH,
        APPROVAL_ENVIRONMENT_PATH,
        APPROVAL_POLICIES_PATH,
        UPDATES_ENVIRONMENT_PATH,
        UPDATES_POLICIES_PATH,
        RULESETS_PATH,
        RULESET_DETAIL_PATH,
    }


def test_an_unprotected_branch_is_a_finding_not_a_failure_to_look() -> None:
    """A 'Branch not protected' 404 is reported as a finding."""
    findings = _audit(protection=GhError("gh api failed: Branch not protected (HTTP 404)"))
    assert findings == ["main has no branch protection at all"]


@pytest.mark.parametrize(
    ("error", "match"),
    [
        ("gh api failed: Branch not found (HTTP 404)", "Branch not found"),
        ("gh api was refused: token missing a permission", "was refused"),
        ("gh api failed: Not Found (HTTP 404)", "Not Found"),
    ],
    ids=["missing-branch", "no-permission", "missing-repository"],
)
def test_only_an_unprotected_branch_is_softened_into_a_finding(error: str, match: str) -> None:
    """Only the 'Branch not protected' message becomes a finding. Other errors raise GhError.

    Missing branches, refused requests, and missing repositories are not findings.
    """
    with pytest.raises(GhError, match=match):
        _audit(protection=GhError(error))


def test_a_renamed_required_check_is_reported_by_name() -> None:
    """A required check missing from protection is named in the finding."""
    kept = sorted(repo_audit.EXPECTED_REQUIRED_CHECKS - {"CodeQL"})
    findings = _audit(protection=_protection(required_status_checks={"contexts": kept}))
    assert findings == ["main branch protection is missing required checks: CodeQL"]


def test_checks_pinned_to_an_app_id_count_the_same_as_plain_contexts() -> None:
    """Checks listed with an app ID count the same as plain contexts."""
    checks = [{"context": name} for name in repo_audit.EXPECTED_REQUIRED_CHECKS]
    pinned = {"strict": True, "checks": checks}
    assert _audit(protection=_protection(required_status_checks=pinned)) == []


@pytest.mark.parametrize(
    "required_status_checks",
    [
        {},
        {"contexts": None, "checks": None},
        {"contexts": ["", 7], "checks": [{"context": ""}, {"context": 7}, "not-a-dict"]},
        "not-an-object",
        # A mapping keyed by the expected names. It must be rejected, not iterated
        # as a list.
        {"contexts": dict.fromkeys(EXPECTED_CHECKS, 1)},
        {"checks": dict.fromkeys(EXPECTED_CHECKS, 1)},
        {"contexts": "CodeQL", "checks": "CodeQL"},
    ],
    ids=[
        "absent",
        "null-lists",
        "unusable-entries",
        "wrong-shape",
        "contexts-as-a-mapping",
        "checks-as-a-mapping",
        "lists-as-strings",
    ],
)
def test_an_unusable_required_checks_payload_reports_every_check_missing(
    required_status_checks: object,
) -> None:
    """No check name can be certified from a payload that does not name it."""
    findings = _audit(protection=_protection(required_status_checks=required_status_checks))
    expected = ", ".join(sorted(repo_audit.EXPECTED_REQUIRED_CHECKS))
    assert findings == [f"main branch protection is missing required checks: {expected}"]


@pytest.mark.parametrize(
    "reviews",
    [None, "not-an-object", {}, {"required_approving_review_count": 0}],
    ids=["null", "wrong-shape", "empty", "zero"],
)
def test_review_requirements_below_one_approval_are_reported(reviews: object) -> None:
    """A review requirement with a count below one is reported."""
    findings = _audit(protection=_protection(required_pull_request_reviews=reviews))
    assert findings == ["main branch protection does not require at least 1 approving review"]


@pytest.mark.parametrize(
    ("block", "rule", "finding"),
    [
        ("required_status_checks", "strict", "does not require branches to be up to date"),
        (
            "required_pull_request_reviews",
            "dismiss_stale_reviews",
            "keeps an approval after a new push",
        ),
        (
            "required_pull_request_reviews",
            "require_last_push_approval",
            "does not require approval of the last push",
        ),
    ],
)
def test_a_rule_that_self_merging_needs_is_reported_when_off(
    block: str, rule: str, finding: str
) -> None:
    """The dependency merge relies on GitHub to enforce these."""
    settings = HEALTHY_PROTECTION[block] | {rule: False}  # type: ignore[operator]
    findings = _audit(protection=_protection(**{block: settings}))
    assert findings == [f"main branch protection {finding}"]


def test_a_boolean_approval_count_is_not_mistaken_for_one_approval() -> None:
    """A boolean is not accepted as an approval count."""
    reviews = {"required_approving_review_count": True}
    findings = _audit(protection=_protection(required_pull_request_reviews=reviews))
    assert findings == ["main branch protection does not require at least 1 approving review"]


@pytest.mark.parametrize("block", sorted(repo_audit.REQUIRED_PROTECTION_BLOCKS))
@pytest.mark.parametrize("value", [{"enabled": False}, "not-an-object"], ids=["off", "wrong-shape"])
def test_each_required_protection_block_is_reported_when_it_is_not_enabled(
    block: str, value: object
) -> None:
    """A required protection block that is disabled or unreadable is reported."""
    findings = _audit(protection=_protection(**{block: value}))
    assert findings == [f"main branch protection {repo_audit.REQUIRED_PROTECTION_BLOCKS[block]}"]


@pytest.mark.parametrize("block", sorted(repo_audit.FORBIDDEN_PROTECTION_BLOCKS))
def test_each_forbidden_protection_block_is_reported_when_it_is_enabled(block: str) -> None:
    """A forbidden protection block that is enabled is reported."""
    findings = _audit(protection=_protection(**{block: {"enabled": True}}))
    assert findings == [f"main branch protection {repo_audit.FORBIDDEN_PROTECTION_BLOCKS[block]}"]


def test_a_non_default_branch_is_audited_under_its_own_name() -> None:
    """The branch argument is used in the API paths and in the findings."""
    runner = FakeGh(
        [
            (has(RULESET_DETAIL_PATH), _response(None, HEALTHY_RULESET_DETAIL)),
            (has(RULESETS_PATH), _response(None, HEALTHY_RULESETS)),
            (has(SELECTED_ACTIONS_PATH), _response(None, HEALTHY_SELECTED_ACTIONS)),
            (has(ACTIONS_PERMISSIONS_PATH), _response(None, HEALTHY_ACTIONS_PERMISSIONS)),
            (has(DEPLOYMENT_POLICIES_PATH), _response(None, HEALTHY_DEPLOYMENT_POLICIES)),
            (has(PYPI_ENVIRONMENT_PATH), _response(None, HEALTHY_PYPI_ENVIRONMENT)),
            *MAIN_ONLY_ENVIRONMENT_ROUTES,
            (has(f"{REPO_PATH}/branches/release/protection"), _response(None, HEALTHY_PROTECTION)),
            (has(VARIABLES_PATH), _response(None, HEALTHY_VARIABLES)),
            (has(SECRETS_PATH), _response(None, HEALTHY_SECRETS)),
            (has(REPO_PATH), _response(_repository(default_branch="release"), None)),
        ]
    )
    assert repo_audit.audit_repo_settings(repo=REPO, default_branch="release", run_fn=runner) == []


def test_a_changed_default_branch_is_reported() -> None:
    """A default branch other than main is reported."""
    findings = _audit(repository=_repository(default_branch="master"))
    assert findings == ["default branch is 'master' instead of 'main'"]


@pytest.mark.parametrize(
    "field",
    ["allow_squash_merge", "allow_merge_commit", "allow_rebase_merge", "delete_branch_on_merge"],
)
def test_a_field_only_a_writing_token_can_read_is_not_judged(field: str) -> None:
    """Merge and branch-deletion fields are not judged.

    GitHub returns them as ``null`` to the audit token, which lacks push access.
    """
    assert field not in repo_audit.JUDGED_REPOSITORY_FIELDS
    assert _audit(repository=_repository(**{field: None})) == []


def test_a_disabled_security_feature_is_reported_by_name() -> None:
    """Report disabled repository security settings."""
    features = {name: {"status": "enabled"} for name in repo_audit.EXPECTED_SECURITY_FEATURES}
    features["secret_scanning_push_protection"] = {"status": "disabled"}
    findings = _audit(repository=_repository(security_and_analysis=features))
    assert findings == ["missing security and analysis features: secret_scanning_push_protection"]


@pytest.mark.parametrize(
    "security_and_analysis",
    [None, "not-an-object", {"secret_scanning": "not-an-object"}],
    ids=["absent", "wrong-shape", "wrong-entry-shape"],
)
def test_security_features_that_cannot_be_read_are_reported_as_missing(
    security_and_analysis: object,
) -> None:
    """An absent or unreadable security block reports every feature as missing."""
    findings = _audit(repository=_repository(security_and_analysis=security_and_analysis))
    expected = ", ".join(sorted(repo_audit.EXPECTED_SECURITY_FEATURES))
    assert findings == [f"missing security and analysis features: {expected}"]


def test_actions_policy_drift_is_reported() -> None:
    """Drift in Actions enablement, allowed policy, and SHA pinning is reported."""
    findings = _audit(
        actions_permissions={
            "enabled": False,
            "allowed_actions": "all",
            "sha_pinning_required": False,
        }
    )
    assert findings == [
        "GitHub Actions are not enabled",
        "Actions allowed policy is 'all' instead of 'selected'",
        "Actions are not required to use full-length commit SHAs",
    ]


def test_selected_actions_drift_is_reported() -> None:
    """The selected Actions policy reports missing and unexpected patterns."""
    findings = _audit(
        selected_actions={
            "github_owned_allowed": False,
            "verified_allowed": True,
            "patterns_allowed": ["astral-sh/setup-uv@*", "example/unused-action@*"],
        }
    )
    assert "GitHub-owned Actions are not allowed" in findings
    assert "Verified Marketplace Actions are allowed" in findings
    assert "missing allowed Actions patterns" in findings[2]
    assert findings[3] == "unexpected allowed Actions patterns: example/unused-action@*"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (None, "must be a JSON object"),
        ({}, "patterns_allowed must be a JSON array"),
        ({"patterns_allowed": [7]}, "must contain non-empty strings"),
        ({"patterns_allowed": [""]}, "must contain non-empty strings"),
    ],
    ids=["not-an-object", "missing-patterns", "non-string-pattern", "empty-pattern"],
)
def test_selected_actions_malformed_patterns_fail_closed(payload: object, message: str) -> None:
    """Malformed selected-Actions pattern data raises GhError."""
    with pytest.raises(GhError, match=message):
        repo_audit.extract_allowed_action_patterns(payload)


def test_pypi_environment_drift_is_reported() -> None:
    """Checks the PyPI environment's reviewers, admin bypass, and self-review settings."""
    findings = _audit(
        pypi_environment={
            "can_admins_bypass": False,
            "deployment_branch_policy": SELECTED_REFS_POLICY,
            "protection_rules": [
                {
                    "type": "required_reviewers",
                    "prevent_self_review": True,
                    "reviewers": [],
                }
            ],
        }
    )
    assert findings == [
        "missing pypi required reviewers: Hermione-Granger-1176",
        "pypi administrator bypass is disabled",
        "pypi prevents self-review",
    ]


def test_pypi_without_required_reviewer_rule_is_reported() -> None:
    """An environment with no required reviewer rule is reported."""
    findings = _audit(
        pypi_environment={
            "can_admins_bypass": True,
            "deployment_branch_policy": SELECTED_REFS_POLICY,
            "protection_rules": [{"type": "wait_timer"}],
        }
    )
    assert findings == [
        "missing pypi required reviewers: Hermione-Granger-1176",
        "pypi has no required reviewer rule",
    ]


def test_pypi_environment_open_to_every_ref_is_reported() -> None:
    """A null deployment branch policy is reported as access from any ref."""
    findings = _audit(pypi_environment=_pypi_environment(deployment_branch_policy=None))
    assert findings == ["pypi allows deployments from any branch or tag"]


def test_pypi_environment_limited_to_protected_branches_is_reported() -> None:
    """Restricting deployments to protected branches is reported, since releases use tags."""
    findings = _audit(
        pypi_environment=_pypi_environment(
            deployment_branch_policy={"protected_branches": True, "custom_branch_policies": False}
        )
    )
    assert findings == ["pypi restricts deployments to protected branches, not release tags"]


def test_pypi_deployment_ref_drift_is_reported() -> None:
    """Deployment refs must be exactly the expected tag pattern."""
    findings = _audit(deployment_policies={"branch_policies": [{"name": "main", "type": "branch"}]})
    assert findings == [
        "missing pypi deployment refs: tag v*",
        "unexpected pypi deployment refs: branch main",
    ]


@pytest.mark.parametrize("name", ["dependency-approval", "dependency-updates"])
def test_an_environment_open_to_other_branches_is_reported(name: str) -> None:
    """Only a list that holds main alone keeps an App's key from every other branch."""
    policies = {"branch_policies": [{"type": "branch", "name": "dependabot/**"}]}
    for policy in (None, {"protected_branches": True, "custom_branch_policies": False}):
        assert repo_audit.audit_main_only_environment(
            name, {"deployment_branch_policy": policy}, None
        ) == [f"{name} is not limited to selected branches"]

    runner = _runner()
    runner.routes.insert(
        0,
        (
            has(f"{REPO_PATH}/environments/{name}/deployment-branch-policies"),
            _response(policies, None),
        ),
    )
    assert repo_audit.audit_repo_settings(repo=REPO, run_fn=runner) == [
        f"missing {name} deployment refs: branch main",
        f"unexpected {name} deployment refs: branch dependabot/**",
    ]


def test_pypi_deployment_policies_are_only_fetched_when_they_exist() -> None:
    """An unrestricted environment does not request the deployment policy list."""
    runner = _runner(pypi_environment=_pypi_environment(deployment_branch_policy=None))
    repo_audit.audit_repo_settings(repo=REPO, run_fn=runner)
    assert DEPLOYMENT_POLICIES_PATH not in {call[-1] for call in runner.calls}


def test_pypi_deployment_policies_must_be_fetched_before_they_are_audited() -> None:
    """audit_pypi_environment raises GhError when the policy list was not fetched."""
    with pytest.raises(GhError, match="deployment branch policies were not fetched"):
        repo_audit.audit_pypi_environment(HEALTHY_PYPI_ENVIRONMENT)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (None, "deployment branch policies must be a JSON object"),
        ({}, "branch_policies must be a JSON array"),
        ({"branch_policies": ["bad"]}, "contains a non-object entry"),
        ({"branch_policies": [{"type": "tag"}]}, "contains an entry without a name"),
        ({"branch_policies": [{"name": "v*"}]}, "contains an entry without a type"),
    ],
    ids=["not-object", "not-array", "non-object-entry", "no-name", "no-type"],
)
def test_pypi_deployment_policies_malformed_entries_fail_closed(
    payload: object, message: str
) -> None:
    """Malformed deployment branch policy data raises GhError."""
    with pytest.raises(GhError, match=message):
        repo_audit.extract_deployment_policies(payload)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (None, "must be a JSON object"),
        ({}, "protection_rules must be a JSON array"),
        ({"protection_rules": ["bad"]}, "contain a non-object entry"),
        ({"protection_rules": [{}]}, "contain an entry without a type"),
        (
            {"protection_rules": [{"type": "required_reviewers"}]},
            "invalid self-review policy",
        ),
        (
            {"protection_rules": [{"type": "required_reviewers", "prevent_self_review": False}]},
            "required reviewers must be a JSON array",
        ),
        (
            {
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "prevent_self_review": False,
                        "reviewers": ["bad"],
                    }
                ]
            },
            "required reviewers contains a non-object entry",
        ),
        (
            {
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "prevent_self_review": False,
                        "reviewers": [{"type": "Team"}],
                    }
                ]
            },
            "must contain User entries",
        ),
        (
            {
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "prevent_self_review": False,
                        "reviewers": [{"type": "User"}],
                    }
                ]
            },
            "without a reviewer",
        ),
        (
            {
                "protection_rules": [
                    {
                        "type": "required_reviewers",
                        "prevent_self_review": False,
                        "reviewers": [{"type": "User", "reviewer": {}}],
                    }
                ]
            },
            "without a login",
        ),
        (
            {
                "protection_rules": [
                    {"type": "required_reviewers", "prevent_self_review": False, "reviewers": []},
                    {"type": "required_reviewers", "prevent_self_review": False, "reviewers": []},
                ]
            },
            "multiple required reviewer rules",
        ),
    ],
    ids=[
        "not-an-object",
        "missing-rules",
        "non-object-rule",
        "missing-rule-type",
        "missing-self-review-policy",
        "missing-reviewers",
        "non-object-reviewer",
        "team-reviewer",
        "missing-reviewer-object",
        "missing-login",
        "multiple-rules",
    ],
)
def test_pypi_environment_malformed_reviewers_fail_closed(payload: object, message: str) -> None:
    """Malformed environment reviewer data raises GhError."""
    with pytest.raises(GhError, match=message):
        repo_audit.extract_environment_reviewers(payload)


def test_release_tag_ruleset_drift_is_reported() -> None:
    """The release tag ruleset reports all of its policy drift in one pass."""
    findings = _audit(
        ruleset_detail={
            "id": 42,
            "name": repo_audit.RELEASE_TAG_RULESET_NAME,
            "target": "branch",
            "enforcement": "disabled",
            "conditions": {
                "ref_name": {
                    "include": ["refs/tags/v*", "refs/tags/beta*"],
                    "exclude": ["refs/tags/v0.*"],
                }
            },
            "rules": [{"type": "creation"}, {"type": "update"}],
        }
    )
    assert findings == [
        "release tag ruleset target is 'branch' instead of 'tag'",
        "release tag ruleset enforcement is 'disabled' instead of 'active'",
        "unexpected release tag patterns: refs/tags/beta*",
        "unexpected excluded release tag patterns: refs/tags/v0.*",
        "missing release tag rules: deletion, non_fast_forward",
        "unexpected release tag rules: update",
    ]


def test_missing_release_tag_ruleset_is_reported() -> None:
    """Removing the release tag ruleset is visible as repository settings drift."""
    assert _audit(rulesets=[]) == ["missing release tag ruleset: Protect version tags"]


def test_unrelated_ruleset_is_ignored() -> None:
    """Rulesets with other names are ignored."""
    detail = {**HEALTHY_RULESET_DETAIL, "name": "Unrelated ruleset"}
    assert _audit(ruleset_detail=detail) == ["missing release tag ruleset: Protect version tags"]


def test_duplicate_release_tag_rulesets_are_reported() -> None:
    """Duplicate release tag rulesets are reported."""
    findings = repo_audit.audit_release_tag_rulesets(
        [HEALTHY_RULESET_DETAIL, HEALTHY_RULESET_DETAIL]
    )
    assert findings == ["multiple release tag rulesets named 'Protect version tags'"]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (None, "must be a JSON object"),
        ({}, "conditions must be a JSON object"),
        ({"conditions": {}}, "ref_name condition must be a JSON object"),
        (
            {"conditions": {"ref_name": {}}},
            "ref_name include must be a JSON array",
        ),
        (
            {"conditions": {"ref_name": {"include": []}}},
            "ref_name exclude must be a JSON array",
        ),
        (
            {"conditions": {"ref_name": {"include": [7], "exclude": []}}},
            "ref_name include must contain non-empty strings",
        ),
        (
            {"conditions": {"ref_name": {"include": [], "exclude": [""]}}},
            "ref_name exclude must contain non-empty strings",
        ),
    ],
    ids=[
        "not-an-object",
        "missing-conditions",
        "missing-ref-name",
        "missing-include",
        "missing-exclude",
        "invalid-include",
        "invalid-exclude",
    ],
)
def test_release_tag_ref_patterns_malformed_data_fail_closed(payload: object, message: str) -> None:
    """Malformed ruleset ref conditions raise GhError."""
    with pytest.raises(GhError, match=message):
        repo_audit.extract_ruleset_ref_patterns(payload)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (None, "must be a JSON object"),
        ({}, "rules must be a JSON array"),
        ({"rules": ["bad"]}, "contain a non-object entry"),
        ({"rules": [{}]}, "contain an entry without a type"),
    ],
    ids=["not-an-object", "missing-rules", "non-object-rule", "missing-rule-type"],
)
def test_release_tag_rules_malformed_data_fail_closed(payload: object, message: str) -> None:
    """Malformed ruleset rule data raises GhError."""
    with pytest.raises(GhError, match=message):
        repo_audit.extract_ruleset_rule_types(payload)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"actions_permissions": []}, "Actions permissions must be a JSON object"),
        ({"selected_actions": []}, "Selected Actions settings must be a JSON object"),
        ({"pypi_environment": []}, "pypi environment must be a JSON object"),
        ({"rulesets": {}}, "Repository rulesets response must be a JSON array"),
        ({"rulesets": ["bad"]}, "contains a non-object entry"),
        (
            {"rulesets": [{"id": "42"}]},
            "contains an entry without a numeric id",
        ),
        ({"ruleset_detail": []}, "repository ruleset 42 must be a JSON object"),
        (
            {"pypi_environment": {"can_admins_bypass": "yes", "protection_rules": []}},
            "can_admins_bypass must be a boolean",
        ),
        ({"ruleset_detail": {"id": 42}}, "contains an entry without a name"),
        (
            {"pypi_environment": _pypi_environment(deployment_branch_policy="all")},
            "deployment_branch_policy must be a JSON object or null",
        ),
        ({"deployment_policies": []}, "pypi deployment branch policies must be a JSON object"),
    ],
    ids=[
        "actions-permissions",
        "selected-actions",
        "pypi-environment",
        "rulesets-not-list",
        "rulesets-not-object",
        "ruleset-id",
        "ruleset-detail",
        "pypi-bypass-policy",
        "ruleset-name",
        "pypi-deployment-policy-shape",
        "pypi-deployment-policies",
    ],
)
def test_malformed_settings_responses_fail_closed(kwargs: object, message: str) -> None:
    """A malformed top-level response stops the audit."""
    with pytest.raises(GhError, match=message):
        _audit(**kwargs)  # type: ignore[arg-type]


def test_a_missing_variable_is_reported() -> None:
    """A missing repository variable is reported by name."""
    assert _audit(variables={"variables": []}) == ["missing repository variables: AUDIT_APP_ID"]


def test_a_missing_secret_is_reported() -> None:
    """A missing repository secret is reported by name."""
    assert _audit(secrets={"secrets": []}) == ["missing repository secrets: AUDIT_APP_PRIVATE_KEY"]


def test_a_key_that_belongs_in_an_environment_is_reported() -> None:
    """A repository secret is open to workflows on every branch."""
    keys = ("APPROVAL_APP_PRIVATE_KEY", "APP_PRIVATE_KEY", "ESCALATION_APP_PRIVATE_KEY")
    names = ("AUDIT_APP_PRIVATE_KEY", "UNRELATED", *keys)
    assert _audit(secrets={"secrets": [{"name": name} for name in names]}) == [
        f"{key} is a repository secret, which every branch can read" for key in keys
    ]


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("not-a-dict", "contains a non-object entry"),
        ({}, "contains an entry without a name"),
        ({"name": ""}, "contains an entry without a name"),
        ({"name": 7}, "contains an entry without a name"),
    ],
    ids=["non-object", "missing-name", "empty-name", "non-string-name"],
)
def test_an_unreadable_inventory_entry_is_a_failure_to_look(entry: object, message: str) -> None:
    """A malformed inventory entry raises GhError, even when the expected item is present."""
    with pytest.raises(GhError, match=message):
        _audit(variables={"variables": [entry, {"name": "AUDIT_APP_ID"}]})


@pytest.mark.parametrize(
    "payload", [{}, {"variables": "not-a-list"}], ids=["absent", "wrong-shape"]
)
def test_an_inventory_response_without_a_list_is_a_failure_to_look(payload: object) -> None:
    """A response without a variables list raises GhError rather than reporting drift."""
    with pytest.raises(GhError, match="must include a variables list"):
        _audit(variables=payload)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"repository": []}, "repository metadata must be a JSON object"),
        ({"protection": []}, "branch protection for main must be a JSON object"),
        ({"variables": []}, "Actions variables must be a JSON object"),
        ({"secrets": []}, "Actions secrets must be a JSON object"),
    ],
    ids=["repository", "protection", "variables", "secrets"],
)
def test_a_response_that_is_not_an_object_fails_the_audit(kwargs: object, message: str) -> None:
    """Each fetched payload must be a JSON object."""
    with pytest.raises(GhError, match=message):
        _audit(**kwargs)  # type: ignore[arg-type]


def test_every_drifted_setting_is_reported_in_one_pass() -> None:
    """All drift is reported in one audit result."""
    findings = _audit(
        repository=_repository(default_branch="master"),
        protection=_protection(required_signatures={"enabled": False}),
        secrets={"secrets": []},
    )
    assert findings == [
        "default branch is 'master' instead of 'main'",
        "main branch protection does not require signed commits",
        "missing repository secrets: AUDIT_APP_PRIVATE_KEY",
    ]


def _patch_audit(monkeypatch: pytest.MonkeyPatch, result: object) -> None:
    """Replace the audit with one returning ``result`` or raising it."""

    def fake_audit(**_kwargs: object) -> list[str]:
        if isinstance(result, Exception):
            raise result
        assert isinstance(result, list)
        return result

    monkeypatch.setattr(repo_audit, "audit_repo_settings", fake_audit)


def test_a_clean_audit_exits_healthy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Return a distinct exit status for a report with no findings."""
    _patch_audit(monkeypatch, [])
    assert repo_audit.main(["--repo", REPO]) == repo_audit.EXIT_HEALTHY
    assert "match expectations" in capsys.readouterr().out


def test_drift_exits_with_its_own_code_and_lists_the_findings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drift exits with EXIT_DRIFT_FOUND and prints each finding."""
    _patch_audit(monkeypatch, ["push protection is off"])
    assert repo_audit.main(["--repo", REPO]) == repo_audit.EXIT_DRIFT_FOUND
    assert "- push protection is off" in capsys.readouterr().out


def test_a_failure_to_look_exits_differently_from_drift(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An audit that cannot read the settings exits with EXIT_CHECK_FAILED, not the drift code."""
    _patch_audit(monkeypatch, GhError("token missing a permission"))
    assert repo_audit.main(["--repo", REPO]) == repo_audit.EXIT_CHECK_FAILED
    error = capsys.readouterr().err
    assert "could not complete" in error
    assert "administration: read" in error


def test_the_repository_is_resolved_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Detect the repository when the caller omits it."""
    _patch_audit(monkeypatch, [])
    monkeypatch.setattr(repo_audit.gh_runner, "resolve_repo", lambda: REPO)
    assert repo_audit.main([]) == repo_audit.EXIT_HEALTHY
    assert REPO in capsys.readouterr().out


@pytest.mark.parametrize(
    ("reached_verdict", "expected"),
    [(True, "checked=true"), (False, "checked=false")],
    ids=["reached", "could-not-look"],
)
def test_the_verdict_reaches_the_workflow_as_an_output(
    tmp_path: Path, reached_verdict: bool, expected: str
) -> None:
    """The workflow output records whether the audit reached a verdict."""
    output = tmp_path / "github-output"

    env = {workflow_helpers.GITHUB_OUTPUT_ENV: str(output)}
    repo_audit.report_checked(reached_verdict, env=env)

    assert output.read_text(encoding="utf-8") == f"{expected}\n"


def test_the_verdict_is_appended_beside_any_other_step_output(tmp_path: Path) -> None:
    """The verdict is appended to GITHUB_OUTPUT, keeping existing lines."""
    output = tmp_path / "github-output"
    output.write_text("already=here\n", encoding="utf-8")

    repo_audit.report_checked(True, env={workflow_helpers.GITHUB_OUTPUT_ENV: str(output)})

    assert output.read_text(encoding="utf-8") == "already=here\nchecked=true\n"


@pytest.mark.parametrize("env", [{}, {"GITHUB_OUTPUT": ""}], ids=["unset", "empty"])
def test_nothing_is_written_outside_github_actions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env: dict[str, str]
) -> None:
    """Writes nothing when GITHUB_OUTPUT is unset or empty.

    GITHUB_OUTPUT is set to a real path, so any write would create that file.
    """
    unwanted = tmp_path / "should-not-be-written"
    monkeypatch.setenv(workflow_helpers.GITHUB_OUTPUT_ENV, str(unwanted))

    repo_audit.report_checked(True, env=env)

    assert not unwanted.exists()


def test_a_drift_verdict_is_reported_as_reached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drift reports checked=true."""
    output = tmp_path / "github-output"
    monkeypatch.setenv(workflow_helpers.GITHUB_OUTPUT_ENV, str(output))
    _patch_audit(monkeypatch, ["allow_merge_commit should be disabled"])

    assert repo_audit.main(["--repo", REPO]) == repo_audit.EXIT_DRIFT_FOUND
    capsys.readouterr()

    assert output.read_text(encoding="utf-8") == "checked=true\n"


def test_a_failure_to_look_is_reported_as_unchecked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failure to read the settings reports checked=false."""
    output = tmp_path / "github-output"
    monkeypatch.setenv(workflow_helpers.GITHUB_OUTPUT_ENV, str(output))
    _patch_audit(monkeypatch, GhError("token missing a permission"))

    assert repo_audit.main(["--repo", REPO]) == repo_audit.EXIT_CHECK_FAILED
    capsys.readouterr()

    assert output.read_text(encoding="utf-8") == "checked=false\n"


@pytest.mark.parametrize(
    "omitted",
    sorted(repo_audit.JUDGED_REPOSITORY_FIELDS),
)
def test_a_field_the_response_omitted_is_a_failure_to_look(omitted: str) -> None:
    """An omitted judged repository field raises GhError rather than reading as false."""
    payload = {key: value for key, value in _repository().items() if key != omitted}

    with pytest.raises(GhError, match=f"omitted {omitted}|omitted .*{omitted}"):
        repo_audit.audit_repository(payload, default_branch="main")


def test_the_unreadable_fields_are_all_named_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Names every unreadable judged field in one error.

    The judged set is widened to three fields for this test.
    """
    monkeypatch.setattr(
        repo_audit, "JUDGED_REPOSITORY_FIELDS", frozenset({"default_branch", "homepage", "topics"})
    )
    payload = {
        key: value for key, value in _repository().items() if key not in {"homepage", "topics"}
    }

    with pytest.raises(GhError) as excinfo:
        repo_audit.audit_repository(payload, default_branch="main")

    assert "omitted homepage, topics" in str(excinfo.value)
