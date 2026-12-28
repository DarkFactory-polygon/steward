"""CLI tests: exit codes and the deterministic --no-fs mode (REQ-207)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from steward.gatecheck import architecture
from steward.gatecheck.cli import app

runner = CliRunner()


@pytest.mark.parametrize(
    "suffix", ["", "\nsha256: invalid", "\n sha256: invalid", "\nsha256 : invalid"]
)
def test_prograph_pin_counts_normalized_keys(suffix: str) -> None:
    digest = "ab" * 32
    text = f"sha256: {digest}" + suffix
    if suffix:
        with pytest.raises(ValueError, match="canonical sha256"):
            architecture._pin_digest(text)
    else:
        assert architecture._pin_digest(text) == digest


@pytest.mark.parametrize("record", ["", " sha256: ", "sha256 : ", "sha256:", "sha256: BAD"])
def test_noncanonical_pin_digest(record: str) -> None:
    with pytest.raises(ValueError):
        architecture._pin_digest(record + "a" * 64)


@pytest.mark.parametrize("resource", ["intended-graph", "conformance-report"])
def test_schema_digest_rejects_valid_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resource: str
) -> None:
    version = Path(f"prograph-{resource}/v1")
    shutil.copytree(Path(__file__).resolve().parents[2] / "contracts" / version, tmp_path / version)
    # An empty object is a valid, permissive schema. Keep the original PIN.
    (tmp_path / version / "schema.json").write_bytes(b"{}")
    monkeypatch.setattr(architecture, "_schema_root", lambda: tmp_path)
    with pytest.raises(architecture.ArchSchemaError, match="SHA-256 mismatch"):
        architecture._load_schema(resource)


def test_schema_root_requires_matching_editable_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contracts = Path(__file__).resolve().parents[2] / "contracts"
    assert architecture._schema_root() == contracts

    # A foreign src-layout project can have both a pyproject and valid contracts.
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "foreign"\n', encoding="utf-8")
    for name in ("prograph-intended-graph", "prograph-conformance-report"):
        shutil.copytree(contracts / name, tmp_path / "contracts" / name)
    package = tmp_path / "src/steward"
    (package / "gatecheck").mkdir(parents=True)
    monkeypatch.setattr(architecture, "__file__", str(package / "gatecheck/architecture.py"))
    monkeypatch.setattr(architecture, "files", lambda name: tmp_path / "src" / name)
    assert architecture._schema_root() == package / "_contracts"


_PROFILE = """\
profile: test
solo_auto_approve: false
artifacts:
  - {id: requirements, owner_role: product, upstream: []}
  - {id: design, owner_role: architects, upstream: [requirements]}
"""

_CYCLIC = """\
profile: broken
artifacts:
  - {id: a, owner_role: product, upstream: [b]}
  - {id: b, owner_role: product, upstream: [a]}
"""


def _bundle(tmp_path: Path, design_status: str = "draft") -> tuple[Path, Path]:
    profile = tmp_path / "test.yaml"
    profile.write_text(_PROFILE)
    spec = tmp_path / "spec"
    spec.mkdir()
    (spec / "req.md").write_text(
        "---\nspec_stage: requirements\nstatus: draft\nversion: 1\n---\n## REQ-001\n"
    )
    (spec / "des.md").write_text(
        f"---\nspec_stage: design\nstatus: {design_status}\nversion: 1\ntraces_to: [REQ-001]\n---\n"
    )
    return profile, spec


def _facts(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "facts.json"
    path.write_text(json.dumps(payload))
    return path


def test_clean_bundle_exit_zero(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _bundle(tmp_path)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 0, result.output
    assert "0 error(s)" in result.output


def test_findings_exit_one(tmp_path: Path, write_roles: Path, write_role_assignments: Path) -> None:
    # design approved while requirements is draft and git facts are empty
    profile, spec = _bundle(tmp_path, design_status="approved")
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 1
    assert "GC-UPSTREAM" in result.output
    assert "GC-GIT-BRANCH" in result.output


def test_config_errors_exit_two(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _bundle(tmp_path)
    missing_profile = runner.invoke(app, ["--act-mode", "legacy", str(spec), "--profile", "nope"])
    assert missing_profile.exit_code == 2

    cyclic = tmp_path / "cyclic.yaml"
    cyclic.write_text(_CYCLIC)
    cyclic_result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(cyclic)]
    )
    assert cyclic_result.exit_code == 2

    bad_facts = tmp_path / "bad.json"
    bad_facts.write_text("{not json")
    facts_result = runner.invoke(
        app,
        ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(bad_facts)],
    )
    assert facts_result.exit_code == 2

    missing_dir = runner.invoke(
        app, ["--act-mode", "legacy", str(tmp_path / "absent"), "--profile", str(profile)]
    )
    assert missing_dir.exit_code == 2


@pytest.mark.parametrize("content", [b"\xff\xfep\x00r\x00", b"a: ["])
def test_unreadable_profile_is_config_error(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path, content: bytes
) -> None:
    profile, spec = _bundle(tmp_path)
    profile.write_bytes(content)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 2, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "config error:" in result.output
    assert str(profile) in result.output
    assert "Traceback" not in result.output


def test_non_utf8_facts_file_is_config_error(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _bundle(tmp_path)
    facts = tmp_path / "facts.json"
    facts.write_bytes(b"\xff\xfe{\x00}\x00")
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 2, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "config error:" in result.output
    assert str(facts) in result.output
    assert "Traceback" not in result.output


def test_no_fs_is_deterministic(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _bundle(tmp_path, design_status="approved")
    facts = _facts(
        tmp_path,
        {
            "default_branch_files": ["des.md", "req.md"],
            "approvals": {"des.md": [{"identity": "github:bob"}]},
        },
    )
    args = [
        "--act-mode",
        "legacy",
        str(spec),
        "--profile",
        str(profile),
        "--no-fs",
        str(facts),
        "--format",
        "json",
    ]
    first = runner.invoke(app, args)
    second = runner.invoke(app, args)
    assert first.output == second.output
    payload = json.loads(first.output)
    # upstream gate still fires (req is draft); git checks are satisfied;
    # approved des.md carries no upstream pin, so stale-cascade warns (REQ-206)
    assert [f["rule_id"] for f in payload["findings"]] == ["GC-UPSTREAM", "GC-STALE-UNPINNED"]


def test_stale_pinned_hash_mismatch_exit_one(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    # REQ-206 e2e: approved design pins the requirements blob; facts report a
    # different current blob -> GC-STALE error blocks the PR.
    profile, spec = _bundle(tmp_path)
    (spec / "req.md").write_text(
        "---\nspec_stage: requirements\nstatus: approved\nversion: 1\n---\n## REQ-001\n"
    )
    (spec / "des.md").write_text(
        "---\nspec_stage: design\nstatus: approved\nversion: 1\ntraces_to: [REQ-001]\n"
        "upstream_hashes: {requirements: old123}\n---\n"
    )
    facts = _facts(
        tmp_path,
        {
            "default_branch_files": ["des.md", "req.md"],
            "approvals": {
                "req.md": [{"identity": "github:alice"}],
                "des.md": [{"identity": "github:bob"}],
            },
            "blob_hashes": {"req.md": "new456"},
        },
    )
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 1
    assert "GC-STALE" in result.output


def test_json_format_shape(tmp_path: Path, write_roles: Path, write_role_assignments: Path) -> None:
    profile, spec = _bundle(tmp_path)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(facts),
            "--format",
            "json",
        ],
    )
    payload = json.loads(result.output)
    assert payload["errors"] == 0
    # `mode` joined the shape with the prospective run (steward#140): a consumer
    # must never have to infer from the flags it passed what the exit code
    # actually covered. It is always present and always names the fact source.
    # `not_evaluated` is NOT here on purpose — it is a candidate-mode
    # declaration, and an empty list on a ref-bound run would read as a claim
    # that everything else ran.
    # `act_mode`, `delegated`, `snapshot` (approval-facts v3 §7.2.2): the
    # admission result the run was given, the codes it delegated to the node
    # status provider (none under legacy) and the snapshot it judged.
    assert set(payload) == {
        "mode",
        "findings",
        "errors",
        "warnings",
        "act_mode",
        "delegated",
        "snapshot",
    }
    assert payload["mode"] == "injected"
    assert payload["act_mode"] == "legacy"
    assert payload["delegated"] == []


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_non_utf8_bundle_file_is_a_finding_not_a_crash(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path, fmt: str
) -> None:
    profile, spec = _bundle(tmp_path)
    (spec / "bad.md").write_bytes(b"\xff\xfe-\x00-\x00-\x00\n\x00")
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(facts),
            "--format",
            fmt,
        ],
    )
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    if fmt == "json":
        payload = json.loads(result.output)
        assert [(f["rule_id"], f["artifact"]) for f in payload["findings"]] == [
            ("GC-META", "bad.md")
        ]
    else:
        assert "GC-META" in result.output
        assert "bad.md" in result.output


# --- GC-ARCH-* wiring (Task 4) -----------------------------------------------
#
# profiles/arch-policy.yaml is loaded from a cwd-relative path by cli.py — these
# tests rely on pytest's rootdir being the repo root (per the project's own
# `uv run pytest` convention), same as the CLI's real invocation.

_ARCH_MANIFEST = """\
schema: intended-graph/v1
system: t-sys
components:
  - id: a.svc
    project: alpha
    kind: service
    owner: architects
    responsibility: "serves"
    evidence: [FR-01]
interfaces:
  - id: I-01
    producer: a.svc
    consumer: "file:beta/data.txt"
    detector: declared
    evidence: [BEH-01]
constraints:
  - id: C-01
    rule: "forbidden: alpha -> beta"
    detector: import
    evidence: [FR-02]
"""


def _arch_report(manifest_bytes: bytes) -> dict:
    return {
        "schema": "conformance-report/v1",
        "system": "t-sys",
        "generated_at": "2026-08-01T00:00:00Z",
        "manifest": {
            "project": "steward",
            "path": "spec/intended-graph.yaml",
            "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        },
        "snapshot": {
            "id": 1,
            "indexed_at": "2026-08-01T00:00:00Z",
            "content_hash": "prograph-snapshot/v1+sha256:" + "0" * 64,
            "complete": True,
        },
        "tool": {"name": "prograph", "version": "1.0.0", "schema": "intended-graph/v1"},
        "projects": {},
        "elements": [],
        "findings": [],
        "exceptions": [],
        "summary": {
            "verdicts": {"conformant": 0, "violation": 0, "unknown": 0},
            "findings": {
                "missing-required-edge": 0,
                "forbidden-edge": 0,
                "undeclared-edge": 0,
                "orphan-component": 0,
                "expired-waiver": 0,
                "manual-obligation": 0,
            },
        },
    }


def _arch_bundle(tmp_path: Path, *, with_report: bool = True) -> tuple[Path, Path]:
    """A gate-check-shaped bundle (no governance artifacts) plus an arch manifest."""
    profile, spec = _bundle(tmp_path)
    # arch-policy.yaml resolves relative to the profile actually used (CWD-independent),
    # so the tmp profile needs the real policy as its sibling.
    repo_policy = Path(__file__).resolve().parents[2] / "profiles" / "arch-policy.yaml"
    (profile.parent / "arch-policy.yaml").write_bytes(repo_policy.read_bytes())
    manifest_bytes = _ARCH_MANIFEST.encode("utf-8")
    (spec / "intended-graph.yaml").write_bytes(manifest_bytes)
    if with_report:
        (spec / "conformance-report.json").write_text(
            json.dumps(_arch_report(manifest_bytes)), encoding="utf-8"
        )
    return profile, spec


def test_arch_bundle_with_matching_report_exits_zero_at_authoring(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _arch_bundle(tmp_path)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 0, result.output
    assert "GC-ARCH" not in result.output


@pytest.mark.parametrize("resource", ["intended-graph", "conformance-report"])
@pytest.mark.parametrize(
    "content", [None, "{", '{"type": "bogus"}'], ids=["missing", "json", "schema"]
)
def test_broken_arch_resource_is_a_config_error(
    tmp_path: Path,
    write_roles: Path,
    write_role_assignments: Path,
    monkeypatch: pytest.MonkeyPatch,
    resource: str,
    content: str | None,
) -> None:
    profile, spec = _arch_bundle(tmp_path)
    contracts = tmp_path / "contracts"
    shutil.copytree(Path(__file__).resolve().parents[2] / "contracts", contracts)
    broken = contracts / f"prograph-{resource}/v1/schema.json"
    if content is not None:
        broken.write_text(content, encoding="utf-8")
        broken.with_name("PIN").write_text(
            f"sha256: {hashlib.sha256(broken.read_bytes()).hexdigest()}\n"
        )
    else:
        broken.unlink()
    monkeypatch.setattr(architecture, "_schema_root", lambda: contracts)
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(_facts(tmp_path, {})),
        ],
    )
    assert result.exit_code == 2, result.output
    assert "config error:" in result.output
    assert str(broken) in result.output
    assert "SHA-256 mismatch" not in result.output
    assert "Traceback" not in result.output


def test_arch_bundle_missing_report_exits_one_with_conformance_finding(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _arch_bundle(tmp_path, with_report=False)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 1, result.output
    assert "GC-ARCH-CONFORMANCE" in result.output


def test_arch_stage_nonsense_exits_two(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _arch_bundle(tmp_path)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(facts),
            "--arch-stage",
            "nonsense",
        ],
    )
    assert result.exit_code == 2, result.output


def test_bundle_without_manifest_has_no_arch_findings(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _bundle(tmp_path)
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 0, result.output
    assert "GC-ARCH" not in result.output


# --- roles catalog resolution (Task 4, DEC-007 D3) --------------------------


def test_unresolvable_frontmatter_role_is_config_error(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    profile, spec = _bundle(tmp_path)
    (spec / "des.md").write_text(
        "---\nspec_stage: design\nstatus: draft\nversion: 1\n"
        "owner_role: ghost\ntraces_to: [REQ-001]\n---\n"
    )
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(_facts(tmp_path, {})),
        ],
    )
    assert result.exit_code == 2
    err = result.output
    assert "des.md" in err and "owner_role" in err and "ghost" in err
    # The message names the catalog actually consulted (a sibling of the
    # selected profile), not a hardcoded profiles/roles.yaml hint.
    assert str(write_roles) in err


def test_missing_sibling_roles_yaml_is_config_error(tmp_path: Path) -> None:
    # Deliberately does NOT request the write_roles fixture: this is the
    # negative case proving the sibling is mandatory, not a soft skip.
    profile, spec = _bundle(tmp_path)
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(_facts(tmp_path, {})),
        ],
    )
    assert result.exit_code == 2
    assert "roles" in result.output


# --- role-assignments.yaml wiring (Task 3, DEC-007 D7) ----------------------


def test_non_solo_missing_role_assignments_is_config_error(
    tmp_path: Path, write_roles: Path
) -> None:
    # Deliberately does NOT request write_role_assignments: this is the
    # negative case proving the sibling is mandatory for non-solo profiles.
    profile, spec = _bundle(tmp_path)
    result = runner.invoke(
        app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(_facts(tmp_path, {})),
        ],
    )
    assert result.exit_code == 2
    assert "role-assignments.yaml" in result.output


def test_solo_profile_runs_without_role_assignments_file(tmp_path: Path, write_roles: Path) -> None:
    profile = tmp_path / "solo.yaml"
    profile.write_text(
        "profile: solo-test\n"
        "solo_auto_approve: true\n"
        "artifacts:\n"
        "  - {id: requirements, owner_role: product, upstream: []}\n"
    )
    spec = tmp_path / "spec"
    spec.mkdir()
    (spec / "req.md").write_text(
        "---\nspec_stage: requirements\nstatus: draft\nversion: 1\n---\n## REQ-001\n"
    )
    facts = _facts(tmp_path, {})
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 0, result.output


def test_gc_git_role_hit_end_to_end_via_no_fs(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path
) -> None:
    # An approval from an identity whose granted role isn't the node's owner
    # role (and no allowed_approver_roles override) must surface GC-GIT-ROLE
    # through the full --no-fs pipeline, using the new identity-only shape.
    profile, spec = _bundle(tmp_path)
    (spec / "req.md").write_text(
        "---\nspec_stage: requirements\nstatus: approved\nversion: 1\n---\n## REQ-001\n"
    )
    facts = _facts(
        tmp_path,
        {
            "default_branch_files": ["req.md", "des.md"],
            "approvals": {"req.md": [{"identity": "github:quinn"}]},  # qa, not product
        },
    )
    result = runner.invoke(
        app, ["--act-mode", "legacy", str(spec), "--profile", str(profile), "--no-fs", str(facts)]
    )
    assert result.exit_code == 1, result.output
    assert "GC-GIT-ROLE" in result.output
