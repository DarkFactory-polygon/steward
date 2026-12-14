"""Run with the installed wheel's Python (-I), outside the editable test environment."""

import hashlib
import json
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory

import steward

ROOT = Path(__file__).resolve().parents[1]


def check_bundle(cwd: Path, expected: str | None = None) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "steward.gatecheck.cli",
            "--act-mode",
            "legacy",
            "--profile",
            "team-exp",
            "--candidate",
            "--format",
            "json",
            "spec",
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if result.returncode != (0 if expected is None else 1):
        raise AssertionError(f"exit {result.returncode}: {result.stdout}\n{result.stderr}")
    findings = json.loads(result.stdout)["findings"]
    errors = {f["rule_id"] for f in findings if f["severity"] == "error"}
    if errors != (set() if expected is None else {expected}):
        raise AssertionError(f"expected {expected}, got {findings}")


def main() -> None:
    package = Path(steward.__file__).resolve().parent
    if package != Path(sysconfig.get_path("purelib")).resolve() / "steward":
        raise AssertionError(f"expected a non-editable installation, found {package}")
    for name in ("intended-graph", "conformance-report"):
        path = Path(f"prograph-{name}/v1/schema.json")
        if (package / "_contracts" / path).read_bytes() != (ROOT / "contracts" / path).read_bytes():
            raise AssertionError(f"wheel differs from pinned copy: {path}")

    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        shutil.copytree(ROOT / "profiles", cwd / "profiles")
        spec = shutil.copytree(ROOT / "workstreams/WS-005-gate-verdicts/spec", cwd / "spec")
        check_bundle(cwd)

        # Exercise each validator independently. Keep the report's digest valid.
        report = spec / "conformance-report.json"
        data = json.loads(report.read_bytes())
        report.write_text(json.dumps({**data, "schema": "invalid"}), encoding="utf-8")
        check_bundle(cwd, "GC-ARCH-CONFORMANCE")

        manifest = spec / "intended-graph.yaml"
        manifest.write_bytes(b"unexpected_key: true\n" + manifest.read_bytes())
        data["manifest"]["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        report.write_text(json.dumps(data), encoding="utf-8")
        check_bundle(cwd, "GC-ARCH-SCHEMA")


if __name__ == "__main__":
    main()
