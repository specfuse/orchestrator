"""Contract tests for shared/schemas/test-plan.schema.json (FEAT-2026-0003/T01).

Loads the schema directly from shared/schemas/, not paths.substrate(...), which
can be a stale build artifact in a source checkout.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import jsonschema
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "shared" / "schemas" / "test-plan.schema.json"
EXAMPLE_PATH = REPO_ROOT / "shared" / "schemas" / "examples" / "test-plan.json"

EVENTS_DIR = REPO_ROOT / "shared" / "schemas" / "events"
EXAMPLES_DIR = REPO_ROOT / "shared" / "schemas" / "examples"
COMPLETED_SCHEMA_PATH = EVENTS_DIR / "qa_execution_completed.schema.json"
FAILED_SCHEMA_PATH = EVENTS_DIR / "qa_execution_failed.schema.json"
COMPLETED_EXAMPLE_PATH = EXAMPLES_DIR / "qa_execution_completed.json"
FAILED_EXAMPLE_PATH = EXAMPLES_DIR / "qa_execution_failed.json"
COMPLETED_MANIFEST_EXAMPLE_PATH = EXAMPLES_DIR / "qa_execution_completed_manifest.json"


@pytest.fixture
def validator():
    schema = json.loads(SCHEMA_PATH.read_text())
    return jsonschema.Draft202012Validator(schema)


@pytest.fixture
def example_plan():
    return json.loads(EXAMPLE_PATH.read_text())


def test_plan_tier_components_validate(validator, example_plan):
    plan = copy.deepcopy(example_plan)
    plan["tests"][0]["tier"] = "journey"
    plan["tests"][0]["components"] = ["api", "web"]
    validator.validate(plan)


def test_plan_existing_example_still_valid(validator, example_plan):
    validator.validate(example_plan)


def test_plan_bad_tier_rejected(validator, example_plan):
    plan = copy.deepcopy(example_plan)
    plan["tests"][0]["tier"] = "e2e"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(plan)


def _event_validator(schema_path):
    schema = json.loads(schema_path.read_text())
    return jsonschema.Draft202012Validator(schema)


def test_event_stack_manifest_validates():
    validator = _event_validator(COMPLETED_SCHEMA_PATH)
    event = json.loads(COMPLETED_MANIFEST_EXAMPLE_PATH.read_text())
    payload = event["payload"]
    assert "commit_sha" not in payload
    validator.validate(payload)


def test_event_commit_sha_only_still_valid():
    completed_validator = _event_validator(COMPLETED_SCHEMA_PATH)
    completed_event = json.loads(COMPLETED_EXAMPLE_PATH.read_text())
    completed_validator.validate(completed_event["payload"])

    failed_validator = _event_validator(FAILED_SCHEMA_PATH)
    failed_event = json.loads(FAILED_EXAMPLE_PATH.read_text())
    failed_validator.validate(failed_event["payload"])


def test_event_neither_key_rejected():
    completed_validator = _event_validator(COMPLETED_SCHEMA_PATH)
    completed_payload = copy.deepcopy(
        json.loads(COMPLETED_EXAMPLE_PATH.read_text())["payload"]
    )
    del completed_payload["commit_sha"]
    with pytest.raises(jsonschema.ValidationError):
        completed_validator.validate(completed_payload)

    failed_validator = _event_validator(FAILED_SCHEMA_PATH)
    failed_payload = copy.deepcopy(
        json.loads(FAILED_EXAMPLE_PATH.read_text())["payload"]
    )
    del failed_payload["commit_sha"]
    with pytest.raises(jsonschema.ValidationError):
        failed_validator.validate(failed_payload)


def test_event_short_sha_rejected():
    completed_validator = _event_validator(COMPLETED_SCHEMA_PATH)
    completed_payload = copy.deepcopy(
        json.loads(COMPLETED_EXAMPLE_PATH.read_text())["payload"]
    )
    completed_payload["commit_sha"] = "abc123"
    with pytest.raises(jsonschema.ValidationError):
        completed_validator.validate(completed_payload)

    failed_validator = _event_validator(FAILED_SCHEMA_PATH)
    failed_payload = copy.deepcopy(
        json.loads(FAILED_EXAMPLE_PATH.read_text())["payload"]
    )
    failed_payload["commit_sha"] = "abc123"
    with pytest.raises(jsonschema.ValidationError):
        failed_validator.validate(failed_payload)


@pytest.mark.parametrize("schema_path,example_path", [
    (COMPLETED_SCHEMA_PATH, COMPLETED_EXAMPLE_PATH),
    (FAILED_SCHEMA_PATH, FAILED_EXAMPLE_PATH),
])
def test_event_bare_initiative_feature_id_validates(schema_path, example_path):
    """A Model B QA feature has no work units; its result names the feature itself (#122)."""
    payload = copy.deepcopy(json.loads(example_path.read_text())["payload"])
    payload["task_correlation_id"] = "INIT-2026-0012/F14"
    _event_validator(schema_path).validate(payload)


@pytest.mark.parametrize("schema_path,example_path", [
    (COMPLETED_SCHEMA_PATH, COMPLETED_EXAMPLE_PATH),
    (FAILED_SCHEMA_PATH, FAILED_EXAMPLE_PATH),
])
def test_event_feature_suffixed_plan_path_validates(schema_path, example_path):
    """A plan recorded by test_plan_authored as INIT-YYYY-NNNN-FNN.md can have its execution recorded (#138)."""
    payload = copy.deepcopy(json.loads(example_path.read_text())["payload"])
    payload["task_correlation_id"] = "INIT-2026-0012/F14"
    payload["plan_path"] = "/product/test-plans/INIT-2026-0012-F19.md"
    _event_validator(schema_path).validate(payload)


@pytest.mark.parametrize("schema_path", [COMPLETED_SCHEMA_PATH, FAILED_SCHEMA_PATH])
def test_event_plan_path_matches_test_plan_authored(schema_path):
    """Execution events accept exactly the plan paths test_plan_authored does (#138)."""
    authored = json.loads((schema_path.parent / "test_plan_authored.schema.json").read_text())
    executed = json.loads(schema_path.read_text())
    assert (executed["properties"]["plan_path"]["pattern"]
            == authored["properties"]["plan_path"]["pattern"])


# The test-plan file name (#192): the plan's feature_correlation_id with every
# "/" replaced by "-", one flat file under /product/test-plans/.
PLAN_FILE_NAMES = {
    "INIT-2026-0001/F02": "INIT-2026-0001-F02.md",
    "INIT-2026-0001": "INIT-2026-0001.md",
    "FEAT-2026-0001": "FEAT-2026-0001.md",
}

# Every surface that states where a QA plan lives: role, skills, plugin agent.
QA_PLAN_RULE_SURFACES = [
    REPO_ROOT / "agents" / "qa" / "CLAUDE.md",
    REPO_ROOT / "agents" / "qa" / "README.md",
    *sorted((REPO_ROOT / "agents" / "qa" / "skills").glob("*/SKILL.md")),
    REPO_ROOT / "plugins" / "specfuse-orchestrator" / "agents" / "qa.md",
]

# The three rules that disagreed before #192.
STALE_PLAN_PATHS = (
    "test-plans/FEAT-YYYY-NNNN.md",
    "test-plans/<feature_correlation_id>.md",
    "test-plans/<initiative-id>.md",
    "test-plans/<feature>.md",
)


@pytest.mark.parametrize("feature_correlation_id,file_name", sorted(PLAN_FILE_NAMES.items()))
def test_plan_file_name_is_correlation_id_with_slashes_dashed(
    validator, example_plan, feature_correlation_id, file_name
):
    """A plan for each ID form validates, and its path is one every QA event accepts (#192)."""
    assert feature_correlation_id.replace("/", "-") + ".md" == file_name
    plan = copy.deepcopy(example_plan)
    plan["feature_correlation_id"] = feature_correlation_id
    validator.validate(plan)
    plan_path = f"/product/test-plans/{file_name}"
    for name in ("test_plan_authored", "qa_execution_completed", "qa_execution_failed"):
        schema = json.loads((EVENTS_DIR / f"{name}.schema.json").read_text())
        assert re.fullmatch(schema["properties"]["plan_path"]["pattern"], plan_path), (name, plan_path)


@pytest.mark.parametrize("path", QA_PLAN_RULE_SURFACES, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_qa_surfaces_state_one_plan_file_rule(path):
    """Role, skills and plugin agree on the plan file name; none states a superseded rule (#192)."""
    text = path.read_text(encoding="utf-8")
    stale = [rule for rule in STALE_PLAN_PATHS if rule in text]
    assert not stale, f"{path.relative_to(REPO_ROOT)} still names a plan {stale}; use <plan-file>.md (#192)"


@pytest.mark.parametrize("rel", [
    "agents/qa/CLAUDE.md",
    "agents/qa/skills/qa-authoring/SKILL.md",
    "agents/qa/skills/qa-execution/SKILL.md",
    "plugins/specfuse-orchestrator/agents/qa.md",
])
def test_qa_plan_rule_carries_its_examples(rel):
    """Where the rule is stated, the INIT-…/FNN and initiative-wide examples are given (#192)."""
    text = (REPO_ROOT / rel).read_text(encoding="utf-8")
    for feature_correlation_id, file_name in PLAN_FILE_NAMES.items():
        assert f"`{feature_correlation_id}`" in text and f"{file_name}`" in text, (rel, file_name)


def test_regression_inbox_file_takes_the_dashed_feature_id():
    """#197: the inbox artifact is named like a plan, `/` replaced by `-`, never nested."""
    import json
    import re
    from pathlib import Path

    schema = json.loads((Path(__file__).resolve().parents[1] / "shared" / "schemas" / "events"
                         / "qa_regression_filed.schema.json").read_text(encoding="utf-8"))
    pattern = re.compile(schema["properties"]["regression_inbox_file"]["pattern"])
    assert pattern.match("inbox/qa-regression/INIT-2026-0001-F02-login-fails.md")
    assert pattern.match("inbox/qa-regression/INIT-2026-0001-login-fails.md")
    assert pattern.match("inbox/qa-regression/FEAT-2026-0061-export-429.md")
    assert not pattern.match("inbox/qa-regression/INIT-2026-0001/F02-login-fails.md")


# --- #244: the qa-execution idempotence key carries the plan's identity ----------------------

PLAN_HASH = "a" * 40


@pytest.mark.parametrize("schema_path,example_path", [
    (COMPLETED_SCHEMA_PATH, COMPLETED_EXAMPLE_PATH),
    (FAILED_SCHEMA_PATH, FAILED_EXAMPLE_PATH),
    (COMPLETED_SCHEMA_PATH, COMPLETED_MANIFEST_EXAMPLE_PATH),
])
def test_event_plan_hash_validates(schema_path, example_path):
    """A run records the blob hash of the plan it executed, so a changed plan is a new run (#244)."""
    payload = copy.deepcopy(json.loads(example_path.read_text())["payload"])
    payload["plan_hash"] = PLAN_HASH
    _event_validator(schema_path).validate(payload)


@pytest.mark.parametrize("schema_path,example_path", [
    (COMPLETED_SCHEMA_PATH, COMPLETED_EXAMPLE_PATH),
    (FAILED_SCHEMA_PATH, FAILED_EXAMPLE_PATH),
])
@pytest.mark.parametrize("bad", ["abc123", PLAN_HASH.upper(), PLAN_HASH + "0"])
def test_event_malformed_plan_hash_rejected(schema_path, example_path, bad):
    payload = copy.deepcopy(json.loads(example_path.read_text())["payload"])
    payload["plan_hash"] = bad
    with pytest.raises(jsonschema.ValidationError):
        _event_validator(schema_path).validate(payload)


@pytest.mark.parametrize("schema_path", [COMPLETED_SCHEMA_PATH, FAILED_SCHEMA_PATH])
def test_event_plan_hash_stays_optional(schema_path):
    """Events recorded before #244 carry no plan_hash and must still validate."""
    schema = json.loads(schema_path.read_text())
    assert "plan_hash" not in schema["required"]


def test_qa_execution_idempotence_key_names_the_plan():
    """Step 3's key includes plan_hash; a prior event without one never matches (#244)."""
    text = (REPO_ROOT / "agents/qa/skills/qa-execution/SKILL.md").read_text(encoding="utf-8")
    step3 = text.split("### Step 3", 1)[1].split("### Step 4", 1)[0]
    assert "plan_hash" in step3
    assert "git hash-object" in text
    assert "no `plan_hash`" in step3


@pytest.mark.parametrize("schema_path,example_path", [
    (COMPLETED_SCHEMA_PATH, COMPLETED_EXAMPLE_PATH),
    (FAILED_SCHEMA_PATH, FAILED_EXAMPLE_PATH),
])
def test_event_recorded_before_plan_hash_still_validates(schema_path, example_path):
    payload = copy.deepcopy(json.loads(example_path.read_text())["payload"])
    del payload["plan_hash"]
    _event_validator(schema_path).validate(payload)
