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


def check_bundle(
    cwd: Path,
    expected: str | None = None,
    *,
    source: Path | None = None,
    config_error: str | None = None,
) -> None:
    launch = ["-m", "steward.gatecheck.cli"]
    if source is not None:
        launch = [
            "-c",
            "import sys, runpy; from pathlib import Path; src = Path(sys.argv.pop(1)); "
            "sys.path.insert(0, str(src)); import steward; "
            "assert Path(steward.__file__).parent == src / 'steward'; "
            "runpy.run_module('steward.gatecheck.cli', run_name='__main__')",
            str(source),
        ]
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            *launch,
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
    if config_error is not None:
        output = result.stdout + result.stderr
        assert result.returncode == 2 and "config error:" in output and config_error in output, (
            output
        )
        assert "Traceback" not in output, output
        return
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
        for filename in ("schema.json", "PIN"):
            path = Path(f"prograph-{name}/v1/{filename}")
            if (package / "_contracts" / path).read_bytes() != (
                ROOT / "contracts" / path
            ).read_bytes():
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
        manifest_bytes = manifest.read_bytes()
        manifest.write_bytes(b"unexpected_key: true\n" + manifest_bytes)
        data["manifest"]["sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        report.write_text(json.dumps(data), encoding="utf-8")
        check_bundle(cwd, "GC-ARCH-SCHEMA")

        foreign = cwd / "foreign"
        source = foreign / "src"
        installed = shutil.copytree(package, source / "steward")
        packaged = installed / "_contracts"
        (foreign / "pyproject.toml").write_text('[project]\nname = "foreign"\n')
        neighbors = shutil.copytree(packaged, foreign / "contracts")
        for name in ("intended-graph", "conformance-report"):
            if name == "conformance-report":
                manifest.write_bytes(manifest_bytes)
                data["manifest"]["sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
                report.write_text(json.dumps({**data, "schema": "invalid"}))
                check_bundle(cwd, "GC-ARCH-CONFORMANCE", source=source)
            schema = packaged / f"prograph-{name}/v1/schema.json"
            original = schema.read_bytes()
            for changed in (b"{}", original + b"\n"):
                schema.write_bytes(changed)
                check_bundle(cwd, source=source, config_error="SHA-256 mismatch")
            schema.write_bytes(original)
            pin = schema.with_name("PIN")
            pin_bytes = pin.read_bytes()
            pin.unlink()
            check_bundle(cwd, source=source, config_error="PIN")
            for invalid in (b"\xff", b"sha256: invalid", pin_bytes + b" sha256: duplicate\n"):
                pin.write_bytes(invalid)
                check_bundle(cwd, source=source, config_error="PIN")
            pin.write_bytes(pin_bytes)
        report.write_text(json.dumps(data))
        check_bundle(cwd, source=source)
        shutil.rmtree(packaged)
        check_bundle(cwd, source=source, config_error="_contracts")
        adjacent = neighbors / "prograph-intended-graph/v1/schema.json"
        adjacent.write_bytes(b"{}")
        adjacent.with_name("PIN").write_text(f"sha256: {hashlib.sha256(b'{}').hexdigest()}\n")
        check_bundle(cwd, source=source, config_error="_contracts")
        manifest.unlink()
        check_bundle(cwd, source=source)


if __name__ == "__main__":
    main()
