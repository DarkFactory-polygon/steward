"""DFY-60: a frontmatter value YAML cannot convert ends like broken YAML syntax.

``created: 2026-99-99`` is valid YAML *syntax*, but PyYAML's SafeLoader
constructor raises ``ValueError: month must be in 1..12`` while converting it —
not a ``yaml.YAMLError``, which is all the vendored ``split_frontmatter``
catches. Other tags fail with other exception types (``KeyError``,
``AttributeError``, ``IndexError``). Each test here runs the same reader twice:
once with such a value, once with broken syntax (``created: [``), and requires
the same outcome — the same exit code, the same kind of report naming the file,
and the other files still checked.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner, Result

from steward.charter import check_repo, read_charter
from steward.compile.cli import app as compile_app
from steward.frontmatter import split_frontmatter
from steward.gatecheck.acceptance import check_acceptance
from steward.gatecheck.behaviour import check_behaviour_spec, parse_coverage_declarations
from steward.gatecheck.checks import Artifact, Finding, collect_bundle
from steward.gatecheck.cli import app as gate_app
from steward.gatecheck.roles_refs import unresolved_role_refs
from steward.graph import load_profile_data
from steward.meta import MetaError, load_artifact, parse_artifact
from steward.riskclassify.cli import app as steward_app
from steward.riskclassify.waivers import load_waivers
from steward.roles import Role, RolesCatalog

runner = CliRunner()

#: Syntactically valid YAML whose value the SafeLoader cannot convert, with the
#: exception type each one raised before the fix.
UNCONVERTIBLE = [
    pytest.param("created: 2026-99-99", id="month-out-of-range-ValueError"),
    pytest.param("created: 2026-02-30", id="day-out-of-range-ValueError"),
    pytest.param("created: 0000-01-01", id="year-zero-ValueError"),
    pytest.param("created: !!int abc", id="int-tag-ValueError"),
    pytest.param("created: !!bool maybe", id="bool-tag-KeyError"),
    pytest.param("created: !!timestamp nope", id="timestamp-tag-AttributeError"),
    pytest.param("created: !!float ''", id="float-tag-IndexError"),
]
BROKEN_SYNTAX = "created: ["

_ROOT = Path(__file__).resolve().parents[1]
_CANONICAL_RISK_MODEL = _ROOT / "profiles" / "risk-model.yaml"

_CATALOG = RolesCatalog(
    version=1,
    slug_pattern="^[a-z][a-z0-9-]{1,31}$",
    roles=(Role("product", "Product"), Role("architects", "Architecture"), Role("qa", "QA")),
)


def _graph(profile: str):
    return load_profile_data(yaml.safe_load(profile), _CATALOG)


def _requirements(line: str) -> str:
    return f"---\nspec_stage: requirements\n{line}\n---\n# Text\n"


# --- split_frontmatter: the single entry point -------------------------------


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_split_frontmatter_treats_an_unconvertible_value_as_unparseable(line: str) -> None:
    text = _requirements(line)
    assert split_frontmatter(text) == (None, text)
    broken = _requirements(BROKEN_SYNTAX)
    assert split_frontmatter(broken) == (None, broken)  # the outcome it must match


def test_split_frontmatter_of_valid_frontmatter_is_unchanged() -> None:
    meta, body = split_frontmatter("---\nspec_stage: requirements\ncreated: 2026-01-31\n---\nB\n")
    assert meta is not None and str(meta["created"]) == "2026-01-31"
    assert body == "B\n"


# --- steward.meta.parse_artifact ----------------------------------------------


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_parse_artifact_raises_meta_error_like_broken_syntax(line: str) -> None:
    with pytest.raises(MetaError) as broken:
        parse_artifact(_requirements(BROKEN_SYNTAX))
    with pytest.raises(MetaError) as bad:
        parse_artifact(_requirements(line))
    assert str(bad.value) == str(broken.value)


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_load_artifact_raises_meta_error_like_broken_syntax(tmp_path: Path, line: str) -> None:
    (tmp_path / "broken.md").write_text(_requirements(BROKEN_SYNTAX), encoding="utf-8")
    (tmp_path / "bad.md").write_text(_requirements(line), encoding="utf-8")
    with pytest.raises(MetaError) as broken:
        load_artifact(tmp_path / "broken.md")
    with pytest.raises(MetaError) as bad:
        load_artifact(str(tmp_path / "bad.md"))
    assert str(bad.value) == str(broken.value)


# --- gate-check: collect_bundle and the CLI -----------------------------------

_PROFILE = """\
profile: test
solo_auto_approve: false
artifacts:
  - {id: requirements, owner_role: product, upstream: []}
  - {id: design, owner_role: architects, upstream: [requirements]}
"""

_DESIGN = "---\nspec_stage: design\nstatus: draft\nversion: 1\ntraces_to: [REQ-001]\n---\n"


def _gate_bundle(tmp_path: Path, line: str) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "test.yaml").write_text(_PROFILE)
    spec = tmp_path / "spec"
    spec.mkdir()
    (spec / "10-requirements.md").write_text(_requirements(line))
    (spec / "20-design.md").write_text(_DESIGN)
    return spec


def _findings(spec: Path) -> list[tuple[str, str, str | None]]:
    graph = _graph(_PROFILE)
    artifacts, findings = collect_bundle(graph, spec, act_mode="legacy")
    assert [a.path for a in artifacts] == ["20-design.md"]  # the scan went on
    return [(f.rule_id, f.message, f.artifact) for f in findings]


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_collect_bundle_reports_gc_meta_and_scans_the_rest(tmp_path: Path, line: str) -> None:
    bad = _findings(_gate_bundle(tmp_path / "bad", line))
    broken = _findings(_gate_bundle(tmp_path / "broken", BROKEN_SYNTAX))
    assert bad == broken
    assert [(rule, path) for rule, _, path in bad] == [("GC-META", "10-requirements.md")]


def _gate_candidate(spec: Path, fmt: str) -> object:
    return runner.invoke(
        gate_app,
        [
            str(spec),
            "--candidate",
            "--act-mode",
            "legacy",
            "--profile",
            str(spec.parent / "test.yaml"),
            "--format",
            fmt,
        ],
    )


def _roles(tmp_path: Path, write_roles: Path, write_role_assignments: Path, sub: str) -> None:
    # roles.yaml / role-assignments.yaml are mandatory siblings of the profile.
    (tmp_path / sub).mkdir()
    for src in (write_roles, write_role_assignments):
        (tmp_path / sub / src.name).write_bytes(src.read_bytes())


@pytest.mark.parametrize("line", UNCONVERTIBLE)
@pytest.mark.parametrize("fmt", ["text", "json"])
def test_gate_check_candidate_reports_the_file_and_exits_like_broken_syntax(
    tmp_path: Path, write_roles: Path, write_role_assignments: Path, line: str, fmt: str
) -> None:
    _roles(tmp_path, write_roles, write_role_assignments, "bad")
    _roles(tmp_path, write_roles, write_role_assignments, "broken")
    bad = _gate_candidate(_gate_bundle(tmp_path / "bad", line), fmt)
    broken = _gate_candidate(_gate_bundle(tmp_path / "broken", BROKEN_SYNTAX), fmt)

    assert isinstance(bad.exception, SystemExit) or bad.exception is None, bad.exception
    assert "Traceback" not in bad.output
    assert bad.exit_code == broken.exit_code == 1, bad.output
    if fmt == "json":
        # The snapshot digest binds the bytes, which differ; the findings do not.
        payload = json.loads(bad.stdout)  # the candidate declaration is on stderr
        assert payload["findings"] == json.loads(broken.stdout)["findings"]
        assert ("GC-META", "10-requirements.md") in [
            (f["rule_id"], f["artifact"]) for f in payload["findings"]
        ]
    else:
        assert bad.output == broken.output  # same report, file named the same way
        assert "GC-META" in bad.output and "10-requirements.md" in bad.output


_MATRIX_PROFILE = """\
profile: beh
solo_auto_approve: true
artifacts:
  - {id: requirements, owner_role: product, upstream: []}
  - {id: behaviour-spec, owner_role: qa, upstream: [requirements]}
"""

_BEH_BUNDLE_SPEC = (
    "---\nspec_stage: behaviour-spec\n---\n"
    "#### BEH-01: Renders `traces: [FR-01]`\n"
    "- **checked_by**: `status: planned` `kind: e2e` `owner: @qa` `target: tests/ui.py::t1`\n"
)


def _trace_matrix(
    tmp_path: Path, write_roles: Path, line: str, broken_file: str, *args: str
) -> Result:
    tmp_path.mkdir(parents=True, exist_ok=True)
    if write_roles.parent != tmp_path:  # roles.yaml is a mandatory profile sibling
        (tmp_path / write_roles.name).write_bytes(write_roles.read_bytes())
    profile = tmp_path / "beh.yaml"
    profile.write_text(_MATRIX_PROFILE)
    spec = tmp_path / "spec"
    spec.mkdir()
    requirements = "---\nspec_stage: requirements\n---\n#### FR-01: X\n**Priority**: 🔴 Must\n"
    files = {
        "10-requirements.md": requirements,
        "15-behaviour.md": _BEH_BUNDLE_SPEC,
        "notes.md": "---\ntitle: notes\n---\n",
    }
    head, rest = files[broken_file].split("\n", 1)
    files[broken_file] = f"{head}\n{line}\n{rest}"
    for name, text in files.items():
        (spec / name).write_text(text, encoding="utf-8")
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"default_branch_files": [], "approvals": {}, "blob_hashes": {}}))
    return runner.invoke(
        gate_app,
        [
            "--act-mode",
            "legacy",
            str(spec),
            "--profile",
            str(profile),
            "--no-fs",
            str(facts),
            "--trace-matrix",
            *args,
        ],
    )


@pytest.mark.parametrize("line", UNCONVERTIBLE)
@pytest.mark.parametrize("broken_file", ["15-behaviour.md", "10-requirements.md"])
def test_gate_check_trace_matrix_names_the_file_like_broken_syntax(
    tmp_path: Path, write_roles: Path, line: str, broken_file: str
) -> None:
    bad = _trace_matrix(tmp_path / "bad", write_roles, line, broken_file)
    broken = _trace_matrix(tmp_path / "broken", write_roles, BROKEN_SYNTAX, broken_file)
    assert isinstance(bad.exception, SystemExit), bad.exception
    assert bad.exit_code == broken.exit_code == 2, bad.output
    assert bad.output == broken.output.replace(str(tmp_path / "broken"), str(tmp_path / "bad"))
    assert "config error:" in bad.output and broken_file in bad.output


@pytest.mark.parametrize("output", ["text", "json"])
@pytest.mark.parametrize("line", [*UNCONVERTIBLE, BROKEN_SYNTAX])
def test_gate_check_trace_matrix_names_an_unread_file_it_does_not_need(
    tmp_path: Path, write_roles: Path, line: str, output: str
) -> None:
    args = ("--format", output)
    good = _trace_matrix(tmp_path / "good", write_roles, "created: 2026-01-31", "notes.md", *args)
    bad = _trace_matrix(tmp_path / "bad", write_roles, line, "notes.md", *args)
    assert (good.exit_code, bad.exit_code) == (0, 1), bad.output
    assert bad.stdout == good.stdout  # the matrix, and nothing else
    assert "not read" not in good.stderr
    assert "not read (GC-META): notes.md" in bad.stderr


def test_unread_files_of_a_failed_trace_matrix_leave_out_a_charter_that_was_read(
    tmp_path: Path, write_roles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A later check reports GC-META about a file `collect_bundle` did read.
    later = Finding("error", "GC-META", "00-charter.md", "unknown charter schema")
    monkeypatch.setattr("steward.gatecheck.cli.run_checks", lambda *a, **k: [later])
    result = _trace_matrix(tmp_path, write_roles, "created: 2026-99-99", "10-requirements.md")
    assert result.exit_code == 2, result.output
    assert "not read (GC-META): 10-requirements.md" in result.output
    assert "00-charter.md" not in result.output


def test_gate_check_trace_matrix_of_a_valid_bundle_is_rendered(
    tmp_path: Path, write_roles: Path
) -> None:
    result = _trace_matrix(tmp_path, write_roles, "created: 2026-01-31", "15-behaviour.md")
    assert result.exit_code == 0, result.output
    assert "Trace matrix" in result.output and "GC-META" not in result.output


# --- gate-check internals that re-read an artifact's frontmatter --------------
#
# Each takes an Artifact whose ``meta`` was parsed already; the text is read
# again for fields steward keeps outside ArtifactMeta. The value there must
# not raise either, and must read like broken syntax.


def _artifact(node: str, text: str) -> Artifact:
    meta = parse_artifact(f"---\nspec_stage: {node}\nstatus: draft\nversion: 1\n---\n")
    assert meta is not None
    return Artifact(path=f"{node}.md", node_id=node, meta=meta, text=text)


def _beh_text(line: str) -> str:
    return (
        "---\nspec_stage: behaviour-spec\nstatus: draft\nversion: 1\n"
        "structural_coverage:\n  - fr: FR-01\n    obligation: {owner_role: ghost}\n"
        f"{line}\n---\n#### BEH-01\n\n`traces: [FR-01]`\n\n- **checked_by**: planned\n"
    )


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_parse_coverage_declarations_like_broken_syntax(line: str) -> None:
    broken = parse_coverage_declarations(_beh_text(BROKEN_SYNTAX))
    assert parse_coverage_declarations(_beh_text(line)) == broken == ([], [])


_BEH_PROFILE = """\
profile: beh
solo_auto_approve: false
artifacts:
  - {id: requirements, owner_role: product, upstream: []}
  - {id: behaviour-spec, owner_role: qa, upstream: [requirements]}
"""

_REQ_FR = (
    "---\nspec_stage: requirements\nstatus: draft\nversion: 1\n---\n"
    "#### FR-01\n\n**Priority**: Must\n\ntext\n"
)


def _beh_findings(line: str) -> list[tuple[str, str]]:
    graph = _graph(_BEH_PROFILE)
    artifacts = [
        _artifact("requirements", _REQ_FR),
        _artifact("behaviour-spec", _beh_text(line)),
    ]
    return [(f.rule_id, f.artifact) for f in check_behaviour_spec(graph, artifacts)]


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_check_behaviour_spec_like_broken_syntax(line: str) -> None:
    assert _beh_findings(line) == _beh_findings(BROKEN_SYNTAX)


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_unresolved_role_refs_like_broken_syntax(line: str) -> None:
    def refs(text_line: str) -> list[str]:
        return unresolved_role_refs([_artifact("behaviour-spec", _beh_text(text_line))], _CATALOG)

    assert refs(line) == refs(BROKEN_SYNTAX) == []
    assert refs("created: 2026-01-31") != []  # the valid control still resolves


_ACC_PROFILE = """\
profile: acc
solo_auto_approve: false
artifacts:
  - {id: charter, owner_role: product, upstream: []}
  - {id: requirements, owner_role: product, upstream: [charter]}
  - {id: behaviour-spec, owner_role: qa, upstream: [requirements]}
  - {id: acceptance, owner_role: qa, upstream: [requirements, behaviour-spec]}
"""


def _acc_findings(line: str) -> list[tuple[str, str]]:
    graph = _graph(_ACC_PROFILE)
    charter = f"---\nspec_stage: charter\nschema: 2\n{line}\n---\n# Charter\n"
    artifacts = [
        _artifact("charter", charter),
        _artifact("requirements", _REQ_FR),
        _artifact("behaviour-spec", _beh_text("x: 1")),
        _artifact("acceptance", "---\nspec_stage: acceptance\n---\n# Acceptance\n"),
    ]
    return [(f.rule_id, f.artifact) for f in check_acceptance(graph, artifacts)]


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_check_acceptance_charter_schema_like_broken_syntax(line: str) -> None:
    assert _acc_findings(line) == _acc_findings(BROKEN_SYNTAX)


# --- steward-compile -----------------------------------------------------------

_DECOMPOSITION = """\
---
spec_stage: decomposition
---
# Decomposition

```yaml steward-compile
project: demo
description: demo
workstreams:
  - id: core
    ws: WS-001
    title: "Core"
    description: "base"
    scope: ["src/core/**"]
    depends_on: []
```
"""


def _compile_bundle(tmp_path: Path, line: str) -> tuple[Path, Path]:
    spec = tmp_path / "spec"
    spec.mkdir(parents=True)
    (spec / "40-decomposition.md").write_text(_DECOMPOSITION, encoding="utf-8")
    bad = spec / "10-requirements.md"
    bad.write_text(_requirements(line), encoding="utf-8")
    return spec, bad


@pytest.mark.parametrize("line", UNCONVERTIBLE)
@pytest.mark.parametrize("command", ["project-yaml", "delegation"])
def test_steward_compile_is_a_config_error_naming_the_file(
    tmp_path: Path, line: str, command: str
) -> None:
    spec, bad = _compile_bundle(tmp_path / "bad", line)
    broken_spec, broken_file = _compile_bundle(tmp_path / "broken", BROKEN_SYNTAX)
    result = runner.invoke(compile_app, [command, str(spec)])
    broken = runner.invoke(compile_app, [command, str(broken_spec)])
    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == broken.exit_code == 2, result.output
    assert "Traceback" not in result.output
    assert f"config error: {bad}: malformed frontmatter" in result.output
    assert result.output.replace(str(bad), "<f>") == broken.output.replace(str(broken_file), "<f>")


# --- charter-check -------------------------------------------------------------

_TODO = "# TODO\n\n- [ ] item @id:enc-work\n"
_GOOD_CHARTER = (
    "---\nspec_stage: charter\nschema: 2\ncode: ENC\nplan_item: todo://repo/enc-work\n---\n"
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _charter_repo(tmp_path: Path, line: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "steward-test")
    (repo / "TODO.md").write_text(_TODO)
    for ws, text in (
        ("ws-a", _GOOD_CHARTER),
        ("ws-bad", f"---\nspec_stage: charter\nschema: 2\n{line}\n---\n"),
        ("ws-c", _GOOD_CHARTER.replace("ENC", "bad")),
    ):
        path = repo / "workstreams" / ws / "spec" / "00-charter.md"
        path.parent.mkdir(parents=True)
        path.write_text(text)
    return repo


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_read_charter_is_malformed(line: str) -> None:
    charter = read_charter(f"---\nschema: 2\n{line}\n---\n")
    assert charter == read_charter(f"---\nschema: 2\n{BROKEN_SYNTAX}\n---\n")
    assert charter.malformed


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_charter_check_reports_the_file_and_checks_the_rest(tmp_path: Path, line: str) -> None:
    repo = _charter_repo(tmp_path / "bad", line)
    broken_repo = _charter_repo(tmp_path / "broken", BROKEN_SYNTAX)
    findings = [(f.rule_id, f.path) for f in check_repo(repo, None)]
    assert findings == [(f.rule_id, f.path) for f in check_repo(broken_repo, None)]
    assert ("CHARTER-MALFORMED", "workstreams/ws-bad/spec/00-charter.md") in findings
    assert ("CHARTER-CODE", "workstreams/ws-c/spec/00-charter.md") in findings

    result = runner.invoke(steward_app, ["charter-check", "--repo", str(repo)])
    broken = runner.invoke(steward_app, ["charter-check", "--repo", str(broken_repo)])
    assert isinstance(result.exception, SystemExit) or result.exception is None
    assert result.exit_code == broken.exit_code == 1, result.output
    assert result.output == broken.output
    assert "workstreams/ws-bad/spec/00-charter.md" in result.output


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_charter_check_against_a_base_with_the_value(tmp_path: Path, line: str) -> None:
    repo = _charter_repo(tmp_path, line)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    findings = [(f.rule_id, f.path) for f in check_repo(repo, "HEAD")]
    assert ("CHARTER-MALFORMED", "workstreams/ws-bad/spec/00-charter.md") in findings


# --- waivers: load_waivers and waivers-check ----------------------------------

_SHA = "e" * 40
_VALID_WAIVER = (
    f"---\ngate_id: steward.gate_check\nsha: {_SHA}\ntier: medium\n"
    "waived_by: someone\nreason: tracked flake\n---\n"
)


def _waivers(tmp_path: Path, line: str) -> tuple[Path, Path]:
    d = tmp_path / "waivers"
    d.mkdir(parents=True)
    (d / "a-valid.md").write_text(_VALID_WAIVER, encoding="utf-8")
    bad = d / "b-bad.md"
    text = _VALID_WAIVER.replace("reason: tracked flake\n", f"reason: tracked flake\n{line}\n")
    bad.write_text(text, encoding="utf-8")
    return d, bad


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_load_waivers_skips_the_file_and_keeps_the_others(tmp_path: Path, line: str) -> None:
    d, _ = _waivers(tmp_path, line)
    assert [Path(w.path).name for w in load_waivers(d)] == ["a-valid.md"]


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_load_waivers_strict_names_the_file_like_broken_syntax(tmp_path: Path, line: str) -> None:
    d, bad = _waivers(tmp_path / "bad", line)
    broken_d, broken_file = _waivers(tmp_path / "broken", BROKEN_SYNTAX)
    with pytest.raises(ValueError) as err:
        load_waivers(d, strict=True)
    with pytest.raises(ValueError) as broken:
        load_waivers(broken_d, strict=True)
    assert str(err.value) == f"{bad}: frontmatter is not parseable as a YAML mapping"
    assert str(broken.value) == f"{broken_file}: frontmatter is not parseable as a YAML mapping"


@pytest.mark.parametrize("line", UNCONVERTIBLE)
def test_waivers_check_reports_the_file_like_broken_syntax(tmp_path: Path, line: str) -> None:
    d, bad = _waivers(tmp_path / "bad", line)
    broken_d, broken_file = _waivers(tmp_path / "broken", BROKEN_SYNTAX)
    args = ["--sha", _SHA, "--risk-model", str(_CANONICAL_RISK_MODEL)]
    result = runner.invoke(steward_app, ["waivers-check", str(d), *args])
    broken = runner.invoke(steward_app, ["waivers-check", str(broken_d), *args])
    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == broken.exit_code == 1, result.output
    assert "Traceback" not in result.output
    assert f"error waiver-malformed: {bad}:" in result.output
    assert result.output.replace(str(bad), "<f>") == broken.output.replace(str(broken_file), "<f>")
