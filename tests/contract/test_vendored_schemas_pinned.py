"""Copy-integrity guarantee for every vendored schema (offline PR-gate).

Any ``contracts/<name>/v*/`` directory carrying a ``PIN`` file is a vendored
pinned copy (prograph, impresario, …) and is discovered automatically —
adding a vendored contract without this guarantee is unrepresentable.
Upstream-drift is the OTHER guarantee — scheduled observation outside PR CI
(two-guarantees rule); this test must never call out to the sibling repo.
"""

import hashlib
import json
import re
from pathlib import Path

import pytest

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
VENDORED = sorted(pin.parent for pin in CONTRACTS.glob("*/v*/PIN"))
assert VENDORED, "no PIN-carrying contract dirs found — discovery is broken"


def _pinned_sha(pin_text: str) -> str:
    for line in pin_text.splitlines():
        if line.startswith("sha256:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError("PIN file has no sha256: line")


@pytest.mark.parametrize("vdir", VENDORED, ids=lambda p: p.parent.name)
def test_vendored_schema_matches_pin(vdir: Path) -> None:
    schema_bytes = (vdir / "schema.json").read_bytes()
    assert hashlib.sha256(schema_bytes).hexdigest() == _pinned_sha(
        (vdir / "PIN").read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("vdir", VENDORED, ids=lambda p: p.parent.name)
def test_vendored_schema_is_valid_json_schema(vdir: Path) -> None:
    import jsonschema

    schema = json.loads((vdir / "schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def _assert_prograph_source(name: str, pin_text: str) -> None:
    lines = pin_text.splitlines()
    sources = [line for line in lines if ":" in line and line.partition(":")[0].strip() == "source"]
    assert len(sources) == 1
    assert re.fullmatch(
        rf"source: https://github\.com/DarkFactory-polygon/prograph@[0-9a-f]{{40}} "
        rf"contracts/{name}/v1/schema\.json",
        sources[0],
    )


@pytest.mark.parametrize("name", ["intended-graph", "conformance-report"])
def test_prograph_pin_source(name: str) -> None:
    _assert_prograph_source(name, (CONTRACTS / f"prograph-{name}/v1/PIN").read_text())


_COMMIT = "a" * 40
_SOURCE = (
    f"source: https://github.com/DarkFactory-polygon/prograph@{_COMMIT} "
    "contracts/intended-graph/v1/schema.json"
)


@pytest.mark.parametrize(
    "pin_text",
    [
        pytest.param("purpose: fixture", id="missing"),
        pytest.param(_SOURCE + "\nsource: alternate", id="duplicate"),
        pytest.param(_SOURCE + "\n source: alternate", id="indented-duplicate"),
        pytest.param(_SOURCE + "\nsource : alternate", id="spaced-duplicate"),
        pytest.param(" " + _SOURCE, id="noncanonical-single"),
        pytest.param(_SOURCE.replace("DarkFactory-polygon", "other"), id="repository"),
        pytest.param(_SOURCE.replace(_COMMIT, "abcdef0"), id="short-sha"),
        pytest.param(_SOURCE.replace(_COMMIT, "g" * 40), id="invalid-sha"),
        pytest.param(_SOURCE.replace("intended-graph", "conformance-report"), id="wrong-path"),
    ],
)
def test_invalid_prograph_source(pin_text: str) -> None:
    with pytest.raises(AssertionError):
        _assert_prograph_source("intended-graph", pin_text)


def test_discovery_covers_known_vendored_contracts() -> None:
    names = {p.parent.name for p in VENDORED}
    assert {
        "prograph-intended-graph",
        "prograph-conformance-report",
        "impresario-product-proposal",
        "impresario-gate-decision",
    } <= names
