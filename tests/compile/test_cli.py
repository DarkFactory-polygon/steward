"""CLI tests for steward-compile: unreadable input files are config errors (exit 2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from steward.compile.cli import app

runner = CliRunner()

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

_NOT_UTF8 = b"\xff\xfe-\x00-\x00-\x00\n\x00"


def _bundle(tmp_path: Path) -> Path:
    spec = tmp_path / "spec"
    spec.mkdir()
    (spec / "40-decomposition.md").write_text(_DECOMPOSITION, encoding="utf-8")
    return spec


def _assert_config_error(result, path: Path) -> None:
    assert result.exit_code == 2, result.output
    assert "config error:" in result.output
    assert str(path) in result.output
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)


def test_valid_bundle_emits(tmp_path: Path) -> None:
    spec = _bundle(tmp_path)
    for command in ("project-yaml", "delegation"):
        result = runner.invoke(app, [command, str(spec)])
        assert result.exit_code == 0, result.output


@pytest.mark.parametrize("command", ["project-yaml", "delegation"])
def test_bundle_file_not_utf8_exits_two(tmp_path: Path, command: str) -> None:
    spec = _bundle(tmp_path)
    bad = spec / "50-notes.md"
    bad.write_bytes(_NOT_UTF8)
    _assert_config_error(runner.invoke(app, [command, str(spec)]), bad)


@pytest.mark.parametrize("command", ["project-yaml", "delegation"])
def test_bundle_decomposition_not_utf8_exits_two(tmp_path: Path, command: str) -> None:
    spec = tmp_path / "spec"
    spec.mkdir()
    bad = spec / "40-decomposition.md"
    bad.write_bytes(b"\xff\xfe" + _DECOMPOSITION.encode("utf-16-le"))
    _assert_config_error(runner.invoke(app, [command, str(spec)]), bad)


@pytest.mark.parametrize("command", ["project-yaml", "delegation"])
def test_bundle_file_unreadable_exits_two(tmp_path: Path, command: str) -> None:
    spec = _bundle(tmp_path)
    # A directory matching *.md makes read_text raise an OSError, even as root.
    bad = spec / "zz.md"
    bad.mkdir()
    _assert_config_error(runner.invoke(app, [command, str(spec)]), bad)


def test_base_not_utf8_exits_two(tmp_path: Path) -> None:
    spec = _bundle(tmp_path)
    base = tmp_path / "base.yaml"
    base.write_bytes(b"\xff\xfe" + "repo: x\n".encode("utf-16-le"))
    result = runner.invoke(app, ["project-yaml", str(spec), "--base", str(base)])
    _assert_config_error(result, base)
